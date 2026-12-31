#!/usr/bin/env python3
"""
index.py - fha index: build the SQLite query surface.

  fha index                  Full rebuild of .cache/index.sqlite from scratch
  fha index <id> [<id> ...]  Targeted update of those records and the records
                             that name them (update_index)
  fha index --changed        Targeted update of every file changed since the
                             index last read it (the path manifest)
  fha index --catch-up       The nightly job: --changed, a look through the
                             document folders so `fha report` need not (_catch_up),
                             and a thirtieth of the records proven (_prove_part)
  fha index --source S-xxxx  Upsert one source (incremental, sub-second)
  fha index --schedule-help  Say how to have --catch-up done by itself (`fha helper on`)

The index is a disposable SQLite cache - never authoritative, always rebuildable.
SPEC §8.7, TOOLING §2.

ARCHITECTURE
------------
The index is the query surface for views, find, and report.  It mirrors the
SPEC record model: persons, sources, claims, and derived tables (relationships,
citations, FTS) built for query efficiency.

Two modes:
  Full rebuild (build_index):     re-index everything from scratch into a new
    file, which takes the old one's place at the end.  Use after any structural
    change (new person files, moved records).
  One source (upsert_source):  the older `--source` form of the targeted
    update below, for one source file.
  Targeted update (update_index):  re-read the named or changed files, plus
    the records that refer to a name, alias, id or merge that changed, then
    recalculate events and relationships once.  Rebuilds everything instead
    when it cannot be sure of matching a full rebuild (#658).

Neither mode is allowed to hold less than the files do without saying so.  A
record folder that will not open, and a record whose YAML will not parse, both
mean the index is missing content the archive has - so both are collected
during the walk and reported at the end, and either one ends the run on the
warnings exit (1) rather than a clean 0.  The rows stay dropped; the silence
does not (#62).

The schema lives in _DDL.  Foreign keys are OFF because the archive allows
forward references (a claim can reference a person whose file appears later in
the walk), and referential integrity is enforced by `fha lint` instead.
WAL mode is set for resilience: a crash during indexing leaves the previous
clean index readable rather than corrupting it. A full rebuild is one
transaction, so while it runs, and when it is cut short, everybody else reads
the index as it was.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    AliasLookup,
    NotingNames,
    replace_link_names,
    scan_caches_read_only,
    sqlite_readonly_uri,
    scan_caches_writable,
    claim_role_pairs,
    claim_status,
    read_capture_log_lines,
    capture_log_path,
    get_roots,
    format_size,
    pending_rebuild_add,
    pending_rebuild_clear,
    pending_rebuild_path,
    pending_rebuild_read,
    INDEX_PENDING_TARGET,
    FolderListings,
    index_pending_count,
    index_pending_note,
    index_put_right_text,
    INDEX_REBUILT_KEY,
    index_rounds,
    note_index_rounds,
    open_photo_catalog,
    index_merge_survivors,
    join_claim_roles,
    configure_utf8_stdout,
    SIGNIFICANCE,
    CLAIM_TYPES,
    CACHE_SCHEMA_KEY,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    ID_RE,
    INDEX_SCHEMA_VERSION,
    PICTURE_SUFFIXES,
    site_data_reader,
    source_record_subjects,
    source_site_collection,
    is_system_file,
    person_public_variants,
    plainly_without,
    TEXT_COMPANION_ROLES,
    TRANSCRIPT_TEXT_SUFFIXES,
    FhaConfigError,
    Message,
    Result,
    carries_person_record_fields,
    edtf_bounds, edtf_bounds_or_blank,
    extract_bare_ids,
    id_type_of,
    is_merged_meta,
    is_template_file,
    is_place_note_path,
    is_place_page,
    citation_rows,
    is_place_page_file,
    place_page_files,
    place_page_prose_lines,
    place_page_search_text,
    resolve_map_from_aliases,
    is_valid_id,
    is_working_copy,
    keep_person_names,
    link_field_refs,
    name_items,
    publication_marker,
    readable_place,
    unreadable_names,
    load_fha_yaml,
    normalize_id,
    note_unsaved_images,
    parse_question_blocks,
    optional_scalar,
    parse_place_coords,
    source_copy_of,
    source_display_note,
    source_needs_details,
    source_original,
    source_display_title,
    source_named_as,
    main_files_entry,
    files_entry_role,
    parentage_parties,
    relationship_claim_parties,
    role_meaning,
    parse_filename,
    kept_fingerprint,
    documents_folder_sid,
    loose_files_path,
    fingerprint_of_today,
    place_marker_text,
    place_kind_text,
    person_file_kind,
    read_events,
    read_ahead,
    read_record,
    RECORD_PRIVACY_TABLE,
    TOOLS_FINGERPRINT_KEY,
    privacy_stat_key,
    record_privacy_row,
    tools_fingerprint,
    resolve_event_links,
    resolve_path,
    resolve_ref,
    resolve_root_arg,
    resolve_typed_ref,
    roots_change_orphans,
    format_roots_orphan_warning,
    index_manifest_path,
    file_stamp,
    record_path_manifest,
    social_parties,
    SOCIAL_TIE_SUBTYPES,
    spouse_parties,
    sqlite_cache_schema_status,
    person_surname,
    recorded_surname,
    alias_key_text,
    strip_link_wrapper,
    undecodable_file_recorder,
    unreadable_dir_recorder,
    update_path_manifest,
    vital_subjects,
    walk_files,
    SET_ASIDE_DIR,
    DOCUMENTS_SET_ASIDE_DIR,
    warm_page_text_cache,
    write_path_manifest,
    safe_load_yaml,
    _is_generated_companion,
    GENERATED_COMPANION_KINDS,
    _indexed_record_file,
    _is_generated_companion_parts,
    _scan_md_entries,
    FILE_KINDS_CACHE,
    FileScanCache,
    is_generated_text,
    is_place_page,
    person_body_facts,
    delete_fts_rows,
    event_files,
    locate_claim_records,
    manifest_diff,
    record_freshness_snapshot,
    read_path_manifest,
)
from _lib import add_no_wait_argument, heavy_command  # one long run at a time
from _lib import _replace_retries_permission_errors  # Windows: no rename onto an open file
from _lib import SQLITE_PAGE_BYTES  # large pages: fewer trips to the disk
from _lib import EXTERNAL_DUPLICATES, external_pages  # a person's pages on other sites
from _lib import read_text_waiting  # a read refused mid-swap waits it out
from word_list import fill_word_list  # which words are in which file, for searches

import yaml  # noqa: F401 - a missing PyYAML fails here, where fha.py explains it

configure_utf8_stdout()

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  Schema
#    _DDL                    - CREATE TABLE statements for all index tables,
#                              plus the lookup indexes (upgrade-safe)
#
#  Unreadable records
#    _parse_error_recorder   - shared collector: a record whose YAML would not
#                              parse → one warning naming the file and the loss
#
#  Low-level DB helpers
#    _get_db                 - open (or create) the SQLite file, apply DDL;
#                              with start_over, every table empty (a full rebuild)
#
#  Indexers (one per record type)
#    (claim-block refs resolve via _lib.resolve_typed_ref - K4 shared home)
#    _index_places           - places.yaml → places, place_names, place_history
#    _index_person           - one person .md → persons + person_files
#                              + hypotheses + search_log (research files)
#    _optional_id_ref        - one optional id-reference field (merged_into:/
#                              superseded_by:/hypothesis:) → normalized id | None
#                              (composes _lib.optional_scalar + normalize_id)
#    _merge_survivors        - persons table → {merged P-id: survivor} (SPEC §9)
#    _FiledFiles             - size, time and picture fingerprint kept of a filed file
#    fill_fingerprints       - reads the pictures that have none yet, a minute at a time,
#                              after the heavy-run lock is given back
#    _note_loose_files       - the files in the folders of filed sources that no record lists
#    _text_keys              - a files: list with word keys, so JSON can hold it
#    _index_source           - one source .md → sources + claims + claim_persons
#                              + claim_links + source_files + source_people
#                              (a merged person's refs land on the survivor)
#    _index_events           - events/*.md → events, event_people, event_sources,
#                              event_claims (+ notes_fts, aliases); member claims'
#                              people and sources added as derived rows
#    _clear_event_rows       - drop them all again (upsert re-reads the events)
#    _index_notes            - notes/*.md → notes_fts
#                              + search_log (notes/research-log.md)
#    _index_citations        - all .md → citations (token → file + line)
#
#  Markdown block parsing
#    _parse_md_list_blocks   - generic "- field: value" block parser, shared by
#                              the Research Log section parser
#    _index_question_working_answers - `## Q:` entries with an h- id (SPEC
#                              §17a/b) → hypotheses + hypothesis_persons rows
#                              (notes/questions.md, research files)
#    _index_research_log_block - ## Research Log entries → search_log rows
#                              (research companions only, per SPEC §16)
#
#  Derived tables
#    _insert_parent_edges    - one claim's parent/child pairs → both directions
#    _derive_relationships   - accepted claims → relationships adjacency list
#
#  Top-level build functions
#    _open_index             - open the index file with its write lock, waiting
#                              for another command's update
#    _start_new_index        - the new file a full rebuild fills, the old locked
#    _put_in_place           - give it the old one's name, when nobody has that open
#    _copy_into_old          - or copy it into the old one, when somebody keeps that open
#    build_index             - full rebuild: re-index everything, derive
#    upsert_source           - incremental: re-index one source, re-derive
#    update_index            - targeted: re-read named/changed files and the
#                              records that refer to a changed name or merge,
#                              then events, citations and relationships once;
#                              falls back to build_index (#658)
#    upsert_person           - update_index for one person
#
#  Refresh for the report, and the nightly job
#    refresh_index           - `fha report`: what changed, with a full rebuild's warnings
#    _outside_now / _refresh_plan - what changed outside the record files
#    _Reach / away_text      - the folders nobody can look into now, and the line about them
#    folders_away            - the same question for the helper, before its long work
#    _catch_up               - the nightly look through the document folders
#    _prove_part             - a thirtieth of the records read again and compared
#
#  CLI
#    register                - attach 'index' to the main fha parser
#    _ready_searches         - after a full rebuild: what the first search would read
#    _run_index              - argparse → build_index / upsert_source bridge
#    _run_targeted           - argparse → update_index, in words
#    _standalone_main        - for `python tools/index.py` direct invocation
#
# ─────────────────────────────────────────────────────────────────────────────


def _is_restricted_value(value) -> bool:
    """True when a `restricted:` field value withholds a record from public output.

    The marker is open (SPEC §19): the boolean `true` OR any free-text type
    (`dna`, `by-request`, `deadname`, ...) all mean restricted - and the typed
    values are the strongest markers (`by-request` never opens under any
    export flag), so a narrow `in (True, 'true')` test would flatten exactly
    the wrong ones to unrestricted. Only an absent or explicitly-false value
    is unrestricted. `read_record` coerces YAML booleans to the strings
    'true'/'false'; the bare True/False checks cover direct-dict callers.

    Every `restricted` column write in this file must use this predicate
    (full rebuild and incremental upsert both flow through `_index_source`,
    so one write site keeps the two paths equivalent), and the per-tool
    copies in doctor/lint/gedcom/wikitree/site agree with it exactly
    (tools never import tools - TOOLING §15)."""
    return value not in (None, False, '', 'false')


# ── DDL ───────────────────────────────────────────────────────────────────────
# Schema mirrors the SPEC record model plus derived tables for query speed.
# Foreign keys are OFF - forward references are valid and lint enforces integrity.
# WAL journal mode: a crash during indexing leaves the prior index readable.
# kind column in person_files: profile | research | timeline | sources-index | draft-queue

_SCHEMA = f"""
PRAGMA foreign_keys=OFF;
PRAGMA user_version={INDEX_SCHEMA_VERSION};

-- meta: cache identity and schema version; disposable, rebuilt by `fha index`.
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,       -- setting name, currently schema_version
  value TEXT NOT NULL         -- setting value, stored as text for readability
);
INSERT OR REPLACE INTO meta(key, value)
  VALUES ('{CACHE_SCHEMA_KEY}', '{INDEX_SCHEMA_VERSION}');

-- persons: one row per person profile used by find/views/exports.
CREATE TABLE IF NOT EXISTS persons(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  surname TEXT,
  sex TEXT,
  living TEXT NOT NULL DEFAULT 'unknown',
  tier TEXT NOT NULL DEFAULT 'stub',
  status TEXT DEFAULT 'active',
  merged_into TEXT,
  no_known_marriages INTEGER DEFAULT 0,
  no_known_children INTEGER DEFAULT 0,
  birth TEXT,                 -- provisional, unsourced birth EDTF (non-load-bearing)
  death TEXT,                 -- provisional, unsourced death EDTF (non-load-bearing)
  path TEXT NOT NULL,
  draft_waiting INTEGER,      -- 1 while a drafted biography waits for the owner
  body_cites TEXT             -- the sources and claims the page's words link, as JSON
                              -- (both `_lib.person_body_facts`; NULL when unread)
);
-- person_variants: alternate searchable names from person records.
CREATE TABLE IF NOT EXISTS person_variants(person_id TEXT, variant TEXT);
-- person_face_tags: face-region labels that resolve photos to people.
CREATE TABLE IF NOT EXISTS person_face_tags(person_id TEXT, tag TEXT);
-- person_files: profile and generated companion files for each person.
CREATE TABLE IF NOT EXISTS person_files(
  person_id TEXT,
  kind TEXT,
  path TEXT,
  generated INTEGER DEFAULT 0,
  PRIMARY KEY(person_id, kind)
);
-- person_external: outside-system identifiers attached to people.
CREATE TABLE IF NOT EXISTS person_external(person_id TEXT, system TEXT, ext_id TEXT);
-- person_other_pages: a person's other pages on a site (`external_duplicates:`,
-- SPEC A.7), kept apart so links and exports go on using the main page.
CREATE TABLE IF NOT EXISTS person_other_pages(person_id TEXT, system TEXT, ext_id TEXT);

-- sources: one row per source record and its searchable metadata.
CREATE TABLE IF NOT EXISTS sources(
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  source_type TEXT,
  date_edtf TEXT,
  date_min TEXT,
  date_max TEXT,
  repository TEXT,
  restricted INTEGER DEFAULT 0,
  source_class TEXT,
  publication_ok INTEGER,
  status TEXT DEFAULT 'active',
  superseded_by TEXT,
  path TEXT NOT NULL,
  display_title TEXT,     -- the title written for relatives (SPEC §14), one line;
                          -- NULL when absent or not one line (`_lib.source_display_title`)
  display_note TEXT,      -- a sentence or two for relatives (SPEC §14), as one
                          -- paragraph; NULL when absent (`_lib.source_display_note`)
  needs_info TEXT,        -- why the source still waits to be described (SPEC §14
                          -- `needs_info:`); NULL when not (`_lib.source_needs_details`)
  original TEXT,          -- where the original is held (`original:`, SPEC A.6), as
                          -- JSON; NULL when none (`_lib.source_original`)
  files TEXT,             -- the `files:` list as written, as JSON; NULL when none.
                          -- `fha doctor`'s photo checks weigh every line of it
  site_collection TEXT,   -- the website collection a captured record is from
                          -- ('fs:1417683', 'ancestry:6742'; `_lib.source_site_collection`)
  site_subjects TEXT      -- whose entries it holds, as JSON [[name, age], …]
                          -- (`_lib.source_record_subjects`); both NULL unless both are known.
                          -- `fha process` finds the other site's copy by them
);
-- source_copies: each s-id a source's `copy_of:` names (SPEC Appendix A.6), as
-- written (normalized, not resolved): copies of one record, one piece of
-- evidence. Written on one side and read both ways; readers join the groups.
CREATE TABLE IF NOT EXISTS source_copies(source_id TEXT, copy_of TEXT);
-- source_named_as: how a source prints a person's name (SPEC §14 `named_as:`),
-- one row per entry naming a person: the person resolved as `people:` is, the
-- name as printed, and the `identified_by:` words one per line.
CREATE TABLE IF NOT EXISTS source_named_as(
  source_id TEXT,
  person_id TEXT,
  position INTEGER,
  as_written TEXT,
  identified_by TEXT
);
-- source_files: original/derived evidence files attached to each source.
CREATE TABLE IF NOT EXISTS source_files(
  source_id TEXT,
  path TEXT,
  role TEXT,
  copy TEXT,
  derived INTEGER DEFAULT 0,
  original_filename TEXT,
  date_edtf TEXT,        -- optional per-file date (SPEC §14, #123); NULL when
                          -- the `files:` entry carries no `date:` of its own
  exists_on_disk INTEGER,
  in_inventory INTEGER,
  is_primary INTEGER DEFAULT 0,  -- 1 on the source's main file (SPEC §14)
  size INTEGER,          -- the file as it was when its record was read, for
  mtime_ns INTEGER,      -- `_lib.HeldFiles`; NULL when it was not there
  fingerprint TEXT       -- `_lib.picture_fingerprint` of a picture; '' when it
                          -- has none, NULL while nobody has read it (`_FiledFiles`)
);

-- claims: extracted assertions from sources, with date/place/search fields.
CREATE TABLE IF NOT EXISTS claims(
  id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  type TEXT NOT NULL,
  subtype TEXT,
  date_edtf TEXT,
  date_min TEXT,
  date_max TEXT,
  place_id TEXT,
  place_text TEXT,
  value TEXT NOT NULL,
  status TEXT NOT NULL,
  reviewed TEXT,
  confidence TEXT,
  information TEXT,
  evidence TEXT,
  anchor TEXT,
  hypothesis TEXT,
  negated INTEGER DEFAULT 0,
  notes TEXT,
  value_org TEXT,             -- the organization a claim names (SPEC §8.4), as written
  reviewed_by TEXT            -- who made the review decision (SPEC §8.4), as written
);
-- claim_persons: ordered people and roles named by each claim. One row per
-- persons: entry; `role` holds EVERY role that person carries on the claim,
-- joined by U+001F in roles: order (#266) - read it through _lib.claim_role_pairs.
CREATE TABLE IF NOT EXISTS claim_persons(
  claim_id TEXT,
  person_id TEXT,
  position INTEGER,
  role TEXT
);
-- claim_role_people: a person a claim's `roles:` names who is missing from
-- its `persons:` (lint's W133, a broken map). Nothing derives from them, but
-- a shared site must still know the record names them (SPEC §21): a living
-- informant named only there is never listed, and the claim shows without
-- its wording.
CREATE TABLE IF NOT EXISTS claim_role_people(
  claim_id TEXT,
  person_id TEXT,
  role TEXT
);
-- open_names: a name in a source's `people:` (claim_id '') or on a claim that
-- could not be read as one person: two people go by it, or nobody does. Nothing
-- derives from it, but a shared copy must hold back what it says when one of
-- the people it can mean is private (SPEC §21, `_lib.open_name_people`, which
-- looks the name up in `aliases` when asked). `name` is lowercase, as there.
-- `in_roles` is 1 for a name that stands in the claim once, under `roles:`: it
-- may tell the part of somebody `persons:` links.
CREATE TABLE IF NOT EXISTS open_names(
  source_id TEXT,
  claim_id TEXT,
  name TEXT,
  role TEXT,
  in_roles INTEGER
);
-- claim_links: links from claims to other claims, sources, or hypotheses.
CREATE TABLE IF NOT EXISTS claim_links(
  claim_id TEXT,
  rel TEXT,
  target_id TEXT
);
-- source_people: denormalized source-to-person lookup for fast browsing.
CREATE TABLE IF NOT EXISTS source_people(source_id TEXT, person_id TEXT);

-- relationships: accepted relationship edges derived from accepted claims.
CREATE TABLE IF NOT EXISTS relationships(
  person_id TEXT,
  rel TEXT,
  other_id TEXT,
  claim_id TEXT,
  date_start TEXT,
  date_end TEXT,
  UNIQUE(person_id, rel, other_id, claim_id)
);

-- places: registry places from places/places.yaml.
-- `restricted` keeps the entry's `restricted:` value as written ('true',
-- 'false', a type such as 'by-request'), NULL when the entry has no such key:
-- an explicit `false` keeps an address's derived restriction off (SPEC §15),
-- which a missing key does not, so the two must stay apart.
-- `_lib.restricted_places` reads it.
-- `kind` is the entry's `kind:` word as written, trimmed
-- (`_lib.place_kind_text`), NULL when it has none. Readers fold it with
-- `_lib.place_kind_key` to compare and group; the site shows it as written.
CREATE TABLE IF NOT EXISTS places(
  id TEXT PRIMARY KEY,
  name TEXT,
  hierarchy TEXT,
  within TEXT,
  lat REAL,
  lon REAL,
  notes TEXT,
  restricted TEXT,
  kind TEXT
);
-- place_names: alternate names for each registered place.
CREATE TABLE IF NOT EXISTS place_names(place_id TEXT, alt_name TEXT);
-- place_history: dated hierarchy names for places over time.
CREATE TABLE IF NOT EXISTS place_history(
  place_id TEXT,
  period_edtf TEXT,
  date_min TEXT,
  date_max TEXT,
  hierarchy TEXT
);

-- search_log: prior searches and nil results from research logs/capture.
CREATE TABLE IF NOT EXISTS search_log(
  date TEXT,
  person_id TEXT,
  question TEXT,
  repository TEXT,
  collection TEXT,
  years TEXT,
  terms TEXT,
  result TEXT,
  source_id TEXT,
  path TEXT
);

-- hypotheses: working answers - one row per question entry that carries an
-- h- id (SPEC §17a/b), from notes/questions.md and research files' `## Open
-- Questions`; the entry is the truth, this is its query surface. status is
-- the question's own status. person_id is the first person the entry is
-- about; hypothesis_persons lists them all (the people in its `refs:`).
CREATE TABLE IF NOT EXISTS hypotheses(
  id TEXT PRIMARY KEY,
  person_id TEXT,
  question TEXT,
  guess TEXT,
  basis TEXT,
  verify TEXT,
  origin TEXT,
  status TEXT,
  verified_claim TEXT,
  path TEXT
);
CREATE TABLE IF NOT EXISTS hypothesis_persons(
  hypothesis_id TEXT,
  person_id TEXT,
  UNIQUE(hypothesis_id, person_id)
);

-- citations: citation/cross-link token locations by file and line number.
-- `token` holds the RESOLVED canonical ID - a `[[grandmas-album]]` stem or a
-- `[[Ken Smith]]` name that resolves via the alias map is recorded as the
-- record's ID, so every query is ID-uniform regardless of the surface text.
CREATE TABLE IF NOT EXISTS citations(
  token TEXT,
  kind TEXT,
  path TEXT,
  line INTEGER
);

-- aliases: the resolution surface every front door (find, lint, normalize)
-- shares. One row per string that resolves to a record: its own canonical ID,
-- any human stem, an on-demand C-id (added only when a `[[C-…]]` citation
-- exists), and a person's/place's display name + variants. `alias` is stored
-- lowercased. Pure projection - disposable, rebuilt by `fha index`.
CREATE TABLE IF NOT EXISTS aliases(
  alias TEXT,            -- lowercased reference string
  canonical_id TEXT,     -- the record it resolves to
  kind TEXT              -- id | stem | name | variant | claim
);

-- names_in_sources, names_in_links: who uses a name. When a name or an id comes
-- to mean another record (a rename, a second person of that name, a merge), the
-- quick update asks here which files to read again (`_lib.NotingNames`). One
-- row per name, lowercase, found or not. The first holds every name and id a
-- source's own fields and claims were resolved through, the second every name a
-- file's `[[...]]` links use (a link by id is in `citations`).
CREATE TABLE IF NOT EXISTS names_in_sources(
  name TEXT,
  source_id TEXT,
  PRIMARY KEY(name, source_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS names_in_links(
  name TEXT,
  path TEXT,
  PRIMARY KEY(name, path)
) WITHOUT ROWID;

-- source_places: source-to-place edges from a source's `places:` frontmatter
-- (resolved to L-ids), the location half of the human graph surface.
CREATE TABLE IF NOT EXISTS source_places(source_id TEXT, place_id TEXT);

-- events: one row per readable event file (SPEC §15a) - a wedding, a funeral
-- or a reunion gathered into one record. `subjects` is how the file states
-- whose event it is: 'list', 'none' (a group event), 'blank' or 'bad'
-- (`_lib.SUBJECTS_*`); only 'list' and 'none' can ever publish (SPEC §21a).
-- `unresolved_subjects` holds each `subjects:` entry that names no person, as
-- written, one per line (NULL when all resolve): such a subject counts as
-- living, so the event stays off shared output.
-- `restricted` is 1 for any `restricted:` marker, which `restricted_marker`
-- keeps as written (`true`, `by-request`, ...). A file that will not read
-- has no row: `fha index` names it, and nothing can show what it cannot read.
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  kind TEXT,
  date_edtf TEXT,
  date_min TEXT,
  date_max TEXT,
  place_id TEXT,
  subjects TEXT NOT NULL,
  unresolved_subjects TEXT,
  restricted INTEGER DEFAULT 0,
  restricted_marker TEXT,
  created TEXT,
  story TEXT,
  path TEXT NOT NULL
);
-- event_people: who an event is about and who was there. role is 'subject'
-- (in `subjects:`) or 'attendee' (everyone else). derived = 1 for a person
-- the file does not list but a member claim names (the tools' addition,
-- never written back to the file).
CREATE TABLE IF NOT EXISTS event_people(
  event_id TEXT,
  person_id TEXT,
  role TEXT,
  derived INTEGER DEFAULT 0
);
-- event_sources: the sources that record an event; derived = 1 for the
-- source of a member claim the file does not list.
CREATE TABLE IF NOT EXISTS event_sources(
  event_id TEXT,
  source_id TEXT,
  derived INTEGER DEFAULT 0
);
-- event_claims: the claims that are part of the happening (membership, not
-- `corroborates:`). A claim belongs to at most one event; lint W177 names one
-- on two, and both rows are kept here so the owner can see where.
CREATE TABLE IF NOT EXISTS event_claims(event_id TEXT, claim_id TEXT);

-- record_privacy: what the shared site's privacy readers (`_lib.export_privacy`,
-- site `_load_restriction_markers`) read from each person profile and each
-- source the `restricted` column leaves public, so a site build reads it here
-- instead of reading every record again (`_lib.IndexedPrivacyFacts`). One row
-- per record that read cleanly (`_lib.read_record_privacy_facts`); a record
-- whose marker or claims would not read, or whose marker is not absent,
-- true/false or a word, has no row and is read from its file. `mtime_ns`
-- and `size` are the file's, taken before it was read; a row is used only
-- while the file still has both. JSON text: `marker` as `read_restriction_marker` gives it,
-- `meta_marker` as `read_record` gives it, `restricted_names` a sorted list,
-- `claim_markers` a list of [claim id as written, marker] for each claim
-- that carries one.
CREATE TABLE IF NOT EXISTS {RECORD_PRIVACY_TABLE}(
  path TEXT PRIMARY KEY,
  mtime_ns INTEGER NOT NULL,
  size INTEGER NOT NULL,
  marker TEXT NOT NULL,
  meta_marker TEXT NOT NULL,
  restricted_names TEXT NOT NULL,
  claim_markers TEXT NOT NULL
);

-- notes_fts: full-text search over notes and record prose.
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts
  USING fts5(path, content);
-- transcripts_fts: full-text search over source transcripts.
CREATE VIRTUAL TABLE IF NOT EXISTS transcripts_fts
  USING fts5(source_id, path, content);

-- Lookup indexes. Without them every "the claims on this source", "the people
-- on this claim" and "the files of this source" question reads its whole
-- table, and `fha site` asks them thousands of times: on an archive of ~3,000
-- sources that was most of a minute of the build. Each one below serves a
-- `WHERE col = ?` that a tool asks once per source, claim or person; a table
-- asked only in bulk, or only once per command, is left without one.
-- `relationships` needs none for `person_id`: its UNIQUE constraint already
-- keeps an index that starts with that column.
--
-- IF NOT EXISTS is the upgrade path, not just tidiness. `_get_db` runs this
-- script on every open for writing - the full rebuild AND `fha index
-- --source` - so an index built before these existed gains them the next
-- time anything writes to it, with no schema-version bump. A bump would make
-- every reading tool (`fha site`, `fha find`, `fha packet`, ...) refuse the
-- cache until a rebuild, and an index without these returns the same rows,
-- only more slowly. Readers never create them: a write from a reader would
-- move the cache's modified time past an edited record and hide that the
-- cache is stale (see `_lib.open_index_db`).
--
-- An index can change the order SQLite hands rows back in. A query whose row
-- order reaches a page or a printed list says the order it wants (often
-- `ORDER BY rowid` - the order this build wrote the rows, which is the order
-- they came back in before these indexes existed).
CREATE INDEX IF NOT EXISTS idx_claims_source_id ON claims(source_id);
-- The open facts (`fha claim list`, the workbench's Review page) are a few
-- hundred among tens of thousands, asked for record by record. This keeps only
-- those, in that order; `reviewed` is in it so that counting them, and telling
-- the ones looked at from the rest, never opens the claims table.
CREATE INDEX IF NOT EXISTS idx_claims_open ON claims(source_id, id, reviewed)
  WHERE status = 'suggested';
CREATE INDEX IF NOT EXISTS idx_claim_persons_claim_id ON claim_persons(claim_id);
CREATE INDEX IF NOT EXISTS idx_claim_persons_person_id ON claim_persons(person_id);
CREATE INDEX IF NOT EXISTS idx_source_files_source_id ON source_files(source_id);
CREATE INDEX IF NOT EXISTS idx_source_people_source_id ON source_people(source_id);
CREATE INDEX IF NOT EXISTS idx_source_people_person_id ON source_people(person_id);
-- `fha report` asks for each lead's past searches, and the site for each
-- person's: thousands of questions on a big archive.
CREATE INDEX IF NOT EXISTS idx_search_log_person_id ON search_log(person_id);
-- The quick update (`update_index`) forgets and reads again the rows of a few
-- changed files. These find a file's or a record's rows, so that saving one
-- record reads that record's rows and not every table whole.
CREATE INDEX IF NOT EXISTS idx_persons_path ON persons(path);
-- The workbench's pairs page goes through the people by name, a few at a time.
-- It leaves merged people out, which also keeps SQLite from reading everyone
-- through it for a question that expects the people in the order they were read.
CREATE INDEX IF NOT EXISTS idx_persons_by_name ON persons(name, id)
  WHERE COALESCE(merged_into, '') = '';
CREATE INDEX IF NOT EXISTS idx_persons_merged_into ON persons(merged_into)
  WHERE merged_into IS NOT NULL AND merged_into != '';
CREATE INDEX IF NOT EXISTS idx_person_files_path ON person_files(path);
CREATE INDEX IF NOT EXISTS idx_person_variants_person_id ON person_variants(person_id);
CREATE INDEX IF NOT EXISTS idx_person_face_tags_person_id ON person_face_tags(person_id);
CREATE INDEX IF NOT EXISTS idx_person_external_person_id ON person_external(person_id);
CREATE INDEX IF NOT EXISTS idx_person_other_pages_person_id ON person_other_pages(person_id);
CREATE INDEX IF NOT EXISTS idx_sources_path ON sources(path);
CREATE INDEX IF NOT EXISTS idx_sources_site_collection ON sources(site_collection)
  WHERE site_collection IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_source_places_source_id ON source_places(source_id);
-- A place page asks for the sources at its place; it reads every source's
-- places for that when only the lookup above is there.
CREATE INDEX IF NOT EXISTS idx_source_places_place_id ON source_places(place_id);
CREATE INDEX IF NOT EXISTS idx_source_copies_source_id ON source_copies(source_id);
CREATE INDEX IF NOT EXISTS idx_source_named_as_source_id ON source_named_as(source_id);
CREATE INDEX IF NOT EXISTS idx_claim_role_people_claim_id ON claim_role_people(claim_id);
CREATE INDEX IF NOT EXISTS idx_open_names_source_id ON open_names(source_id);
CREATE INDEX IF NOT EXISTS idx_open_names_claim_id ON open_names(claim_id);
CREATE INDEX IF NOT EXISTS idx_claim_links_claim_id ON claim_links(claim_id);
CREATE INDEX IF NOT EXISTS idx_aliases_alias ON aliases(alias);
CREATE INDEX IF NOT EXISTS idx_aliases_canonical_id ON aliases(canonical_id);
CREATE INDEX IF NOT EXISTS idx_citations_path ON citations(path);
CREATE INDEX IF NOT EXISTS idx_citations_token ON citations(token);
CREATE INDEX IF NOT EXISTS idx_names_in_sources_source_id ON names_in_sources(source_id);
CREATE INDEX IF NOT EXISTS idx_names_in_links_path ON names_in_links(path);
CREATE INDEX IF NOT EXISTS idx_search_log_path ON search_log(path);
CREATE INDEX IF NOT EXISTS idx_hypotheses_path ON hypotheses(path);
-- A full-text table finds words, not files: asked for one file's rows, it reads
-- the text of every record. FTS5 keeps that text in a plain table beside it,
-- `<name>_content`, whose columns c0, c1, ... are the full-text table's own in
-- order, and an ordinary index on it answers at once (`_lib.fts_rowids`).
CREATE INDEX IF NOT EXISTS idx_notes_fts_path ON notes_fts_content(c0);
CREATE INDEX IF NOT EXISTS idx_transcripts_fts_source_id ON transcripts_fts_content(c0);
CREATE INDEX IF NOT EXISTS idx_transcripts_fts_path ON transcripts_fts_content(c1);
"""
_DDL = 'PRAGMA journal_mode=WAL;' + _SCHEMA

# One home for the vocabulary: `_lib.SOCIAL_TIE_SUBTYPES` is both the set of
# subtypes that derive a social edge here and the set of `roles:` keys
# `_lib.social_parties` reads to scope one (#118). A local copy of the words
# would let the branch that MINTS an edge and the rule that SCOPES it drift
# apart, which is precisely the failure this fix is repairing elsewhere.
_RELATIONSHIPS_SOCIAL_SUBTYPES = SOCIAL_TIE_SUBTYPES

# _lib.TEXT_COMPANION_ROLES holds the files: roles whose body belongs in
# transcripts_fts: `extracted-text` (what `fha source extract` stamps on a PDF's
# dumped text layer - source.py's `_EXTRACT_ROLE`) and `transcript` /
# `transcription` (what a transcript written by any other means carries: by
# hand, by the import-recordings skill, by the transcribe-source skill reading a
# scan and typing it out). All of them are the same thing to a search - the
# archive's copy of what the evidence says - and loading only the extract verb's
# own dumps left every other transcript unsearchable through the index (#46).
# The vocabulary lives in _lib because `fha lint` counts the same files this
# loads, and one shared rule is what keeps the two from drifting apart.
#
# _lib.TRANSCRIPT_TEXT_SUFFIXES is the second half of the gate: a transcript is
# only a transcript if it is text. A role tag can land on anything - a `.m4a`
# attached as `role: transcript` by a slip of the hand - and reading a media
# file as UTF-8 would fail on every build and print a "re-save it as UTF-8"
# warning naming a file that was never text at all.
# A tree export (`.ged`) counts as the source's words for lint and is read by
# `fha find --text`, but it is never loaded here: a multi-megabyte family tree
# in the transcript table would swamp every ranked search.


# ── Unreadable records ────────────────────────────────────────────────────────
#
# `read_record` never raises on a malformed record: it hands back whatever it
# could parse and lists what it could not in `parse_errors`.  That is the right
# shape for a walker - one bad file must not take a whole build down - but it
# means a record whose YAML does not parse indexes as an EMPTY record, and for
# a source that is silent data loss: the claims block is dropped, so the claims
# and every relationship edge derived from them simply are not there, while the
# build reports success (#62).  A field report of this cost 16% of an archive's
# spouse edges with nothing on screen to say so.
#
# The claims stay dropped - unparseable YAML cannot be indexed, and guessing at
# it would be worse than losing it.  What changes is that the build now SAYS so,
# through the same collect-then-report seam the unreadable-folder warning uses:
# every record walk shares one recorder, and a non-empty list ends the build on
# the documented warnings exit (§1: 1 = warnings only).  Warning, not error: the
# index is built and usable, the fix is in the human's file rather than in the
# tools, and `fha index` already exits 1 for the strictly worse case of a folder
# it could not open at all.

_LOST_CLAIMS = (
    'its claims could not be read, so none of them are in the index - they '
    'will not appear in `fha find`, on a timeline, in `fha report` or in any '
    'export, and any relationship they record is missing from the family tree'
)

_LOST_SOURCE = (
    'this source could not be read, so it is not in the index at all - neither '
    'it nor its claims will appear in `fha find`, on a timeline, in `fha '
    'report` or in any export'
)

# Deliberately vaguer about the fields than the source phrasing: this text
# covers a person PROFILE (where the frontmatter carries the name, the vitals
# and the living flag) and its generated companions alike, and promising the
# reader a specific loss the file never held would be its own small lie.
_LOST_PERSON_FIELDS = (
    'its frontmatter could not be read, so nothing that block records - a '
    'person record keeps its name, vital dates, living flag and tier there - '
    'reached the index, and what it holds reads as blank wherever the index '
    'is queried'
)

_LOST_PERSON = (
    'this person record could not be read, so it is not in the index at all - '
    'the person will not appear in `fha find`, on a timeline, in `fha report` '
    'or in any export'
)


_LOST_VALUE = 'one value in this record could not be used; the rest of it is in the index'


def _report_field_errors(path: Path, field_errors, on_parse_error, code: str = 'E010') -> None:
    """Tell the build's recorder of each value `read_record` left out of a
    record it did read (`files: 1`), under the code lint gives it."""
    if on_parse_error is not None:
        for _field, detail in field_errors:
            on_parse_error(path, code, detail, _LOST_VALUE)


def _parse_error_recorder(
    collected: list[tuple[str, str, str]], archive_root: Path,
):
    """Return the callback the record walkers report an unreadable record through.

    Mirrors `_lib.unreadable_dir_recorder`: one recorder is shared by every walk
    in a build, so the Result can report "these records did not read" once,
    whichever tree they came from.  Each entry is (archive-relative path, code,
    text) - the path and the code travel separately from the prose because a
    Message carries both as fields, and because index output can end up in a
    committed `fha report`, where a local absolute path has no business.

    The code is `read_record`'s own (E010 today), passed through rather than
    written out here: this build is not minting a new finding, it is reporting
    the one `fha lint` already reports, and the two must never drift into
    describing the same broken file by different names.

    `lost` is the caller's phrase for what the failure actually cost, because
    only the caller knows: a source whose frontmatter parsed but whose claims
    did not is still in the index minus its claims, while one whose frontmatter
    failed is not there at all.  Naming the wrong loss would be worse than
    naming none.
    """
    def record(path: Path, code: str, detail: str, lost: str) -> None:
        rel = _archive_relative(path, archive_root)
        body = (
            f'{lost}. {detail}\n'
            f'Fix that spot in the file, then run `fha index` again - '
            f'`fha lint` reports the same problem ({code}) and points at it too.'
        )
        # Every line after the first is indented two spaces. `detail` carries a
        # worked example whose lines start with '- ', and `fha report` writes
        # these messages into a markdown bullet list: unindented, the example
        # would break out of its own bullet and read as four more findings.
        # The same indent is what makes it a readable block on a terminal.
        collected.append((rel, code, f'{rel}: ' + body.replace('\n', '\n  ')))

    return record


# ── Build helpers ─────────────────────────────────────────────────────────────

_TABLES = (
    'meta',
    'persons', 'person_variants', 'person_face_tags', 'person_files',
    'person_external', 'person_other_pages', 'sources', 'source_files', 'claims', 'claim_persons',
    'claim_role_people', 'open_names', 'claim_links', 'source_people', 'source_places',
    'source_copies', 'source_named_as', 'relationships',
    'places', 'place_names', 'place_history', 'search_log', 'hypotheses',
    'hypothesis_persons', 'citations', 'aliases', 'names_in_sources', 'names_in_links',
    'notes_fts', 'transcripts_fts',
    'events', 'event_people', 'event_sources', 'event_claims',
    RECORD_PRIVACY_TABLE,
)
_DROP_TABLES = ''.join(f'DROP TABLE IF EXISTS {table};\n' for table in _TABLES)
# How long a rebuild waits for another command's update, which can take minutes
# too; how long a quick update waits for the index; and how long a finished
# rebuild waits for the old index to be closed. A backup or a page of the
# workbench has it open for seconds, a virus scanner that reads a large index
# from a hard disk for a minute or two.
_REBUILD_WAIT_SECONDS = 600
_UPDATE_WAIT_SECONDS = 5
_SWAP_WAIT_SECONDS = 120

# Memory for the pages of the index a build or update has open, in KB. SQLite's
# own choice is 2 MB, so on an index of several GB it wrote pages out and read
# them back over and over. Only what is used is taken.
_INDEX_CACHE_KB = 256 * 1024


def _open_index(db_path: Path, begin: str, wait: float, *,
                say_so: bool = False) -> sqlite3.Connection:
    """The index file, open, after running the SQL `begin`, which asks for the
    write lock. While another command has that lock it tries again for `wait`
    seconds, then raises SQLite's own "database is locked"; with `say_so` it
    says after a second that it is waiting.

    Between two tries the file is closed: a full rebuild can only put its new
    file in place while nobody has the old one open, and a command waiting
    here must not be what holds it up."""
    started = time.monotonic()
    told = False
    while True:
        before = _file_number(db_path)
        conn = sqlite3.connect(str(db_path), timeout=0)
        try:
            conn.execute(f'PRAGMA cache_size=-{_INDEX_CACHE_KB}')
            conn.executescript(begin)
            if before in (None, _file_number(db_path)):
                return conn
            conn.close()    # a rebuild put a new file here meanwhile: open that one
            continue
        except sqlite3.OperationalError as e:
            conn.close()
            waited = time.monotonic() - started
            if 'locked' not in str(e) or waited >= wait:
                raise
            if say_so and waited >= 1 and not told:
                told = True
                print('Another command is updating the index. Waiting for it to finish.',
                      file=sys.stderr)
        except BaseException:
            conn.close()
            raise
        time.sleep(0.1)


def _file_number(path: Path) -> int | None:
    """The number the disk knows this file by; another file of the same name
    has another. None when there is no file."""
    try:
        return os.stat(path).st_ino
    except OSError:
        return None


def _get_db(cache_dir: Path, *, start_over: bool = False) -> sqlite3.Connection:
    """The index, open, with every table it needs.

    `start_over`, for a full rebuild inside the file that is there: with every
    table empty, in a transaction that the caller commits once they are
    filled, so other commands see the old rows until then. SQLite reads the
    whole old file to empty its tables, so a rebuild makes a new file
    whenever it can (`_start_new_index`)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    db_path = cache_dir / 'index.sqlite'
    if start_over:
        conn = _open_index(
            db_path, 'PRAGMA journal_mode=WAL;\nBEGIN IMMEDIATE;\n' + _DROP_TABLES + _SCHEMA,
            _REBUILD_WAIT_SECONDS, say_so=True)
        _drop_half_made(db_path)
    else:
        conn = _open_index(db_path, _DDL, _UPDATE_WAIT_SECONDS)
        conn.execute(f'PRAGMA busy_timeout={_UPDATE_WAIT_SECONDS * 1000}')
    _index_claim_places(conn)
    return conn


def _index_claim_places(conn: sqlite3.Connection) -> None:
    # A place page and a place's gallery ask for the claims at one place; with
    # no index that read every claim once per place. It is made here, not in
    # `_DDL`: a cache from before claims had a `place_id` column is still on
    # disk when `fha index` opens it to rebuild, and an index on a column it
    # lacks would stop the rebuild that cures it. Same upgrade path as the
    # indexes in `_DDL` (no schema bump; the next write adds it).
    if any(row[1] == 'place_id' for row in conn.execute('PRAGMA table_info(claims)')):
        conn.execute('CREATE INDEX IF NOT EXISTS idx_claims_place_id ON claims(place_id)')


# ── A full rebuild makes a new file ───────────────────────────────────────────
#
# Emptying the old tables makes SQLite read every page of the old index, which
# on a hard disk takes hours once the index is several GB. So a rebuild fills a
# new file beside the old one and gives it the old one's name at the end:
#
#   1. `_start_new_index` takes the old index's write lock and keeps it. Other
#      commands go on reading the old rows; one that wants to write waits, as
#      for any other update.
#   2. `build_index` fills the new file in one transaction.
#   3. `_put_in_place` swaps the two, once nobody else has the old one open.
#      If somebody keeps it open, the new rows are copied into the old file.
#
# A run that is stopped at any point leaves the old index whole. The next
# rebuild or update removes the half-made file, under the same write lock, so
# it is never one that is still being filled.


def _new_index_path(db_path: Path) -> Path:
    return db_path.with_name('index-new.sqlite')


def _half_made_files(db_path: Path) -> list[Path]:
    """The new file of a rebuild beside this index, and what SQLite keeps beside that."""
    new = _new_index_path(db_path)
    return [new, *(new.with_name(new.name + end) for end in ('-journal', '-wal', '-shm'))]


def _drop_half_made(db_path: Path) -> None:
    """Remove the new file of a rebuild that did not finish. The caller holds
    the index's write lock."""
    for path in _half_made_files(db_path):
        try:
            path.unlink()
        except OSError:
            pass    # there is none, or a scanner has it: the next run tries again


def _room_problem(db_path: Path, was_full: bool = False) -> str | None:
    """What to tell him when the disk has no room for another index, or None.

    It takes the size of the index as it is and a quarter more, for the
    archive may have grown. Filling the old file again needs as much, for its
    `-wal` journal. What a stopped rebuild left counts as free, for the next one
    removes it before anything else. `was_full`: a rebuild has just found the
    disk full, so what is free now was too little."""
    def size_of(paths: list[Path]) -> int:
        return sum(p.stat().st_size for p in paths if p.exists())
    try:
        real = db_path.resolve()        # a linked index is filled on its own disk
        size = size_of([real, real.with_name(real.name + '-wal')])
        free = shutil.disk_usage(real.parent).free
        if not was_full:
            free += size_of(_half_made_files(real))
    except OSError:
        size = free = 0     # it cannot say: then the rebuild finds out
    need = (max(size, free) if was_full else size) * 5 // 4
    if free >= need and not was_full:
        return None
    return ('The disk that holds the search index is too full to rebuild it: that takes about '
            f'{format_size(need)} of free space and there is {format_size(free)}. '
            + ('The index as it was is still in use, without what changed since. ' if size else '')
            + 'Make room on that disk, for instance by emptying the Recycle Bin or Trash, '
            'then run `fha index` again.')


def _start_new_index(db_path: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    """(the old index with its write lock held, the new one with empty tables
    in an open transaction)."""
    old = _open_index(db_path, 'BEGIN IMMEDIATE;', _REBUILD_WAIT_SECONDS, say_so=True)
    try:
        _drop_half_made(db_path)
        # The tables are dropped too: Windows keeps a half-made file that a
        # scanner is reading, and its rows must not end up in this index.
        # The limit on memory is set again after the page size: SQLite holds it
        # as a number of pages of the old size, and as many of these are 4 GB.
        new = _open_index(_new_index_path(db_path), f'PRAGMA page_size={SQLITE_PAGE_BYTES};\n'
                          f'PRAGMA cache_size=-{_INDEX_CACHE_KB};\n'
                          'BEGIN;\n' + _DROP_TABLES + _SCHEMA, 0)
        _index_claim_places(new)
    except BaseException:
        old.close()
        raise
    return old, new


def _data_version(conn: sqlite3.Connection) -> int:
    """A number that changes when another connection commits to this index."""
    return conn.execute('PRAGMA data_version').fetchone()[0]


def _index_head(db_path: Path) -> bytes:
    """The first bytes of an index whose `-wal` journal is off. Every commit
    changes them: SQLite counts it there, or notes that the journal is on."""
    with open(db_path, 'rb') as f:
        return f.read(100)


_STILL_IN_USE = 'The index is still in use'
_CHANGED_MEANWHILE = 'Another command has just updated the index'


def _put_in_place(old: sqlite3.Connection, db_path: Path) -> str | None:
    """Give the finished new index the old one's name; None when done.

    Otherwise the old index is as it was, and the answer says why, for the line
    he sees before it is filled again: another program kept it open for
    `_SWAP_WAIT_SECONDS` and the new rows could not be copied into it either
    (`_copy_into_old`), or a command updated it in a moment when nobody held
    its lock, and the new file does not have that update.

    `locking_mode=EXCLUSIVE` makes SQLite open the transaction only when nobody
    else has the file open, and keep that lock from then on. So nothing can be
    written between the look at `data_version` and the rename. Turning the
    `-wal` journal off writes what it still holds into the old index and
    deletes it; it would otherwise be read as part of the new one."""
    new = _new_index_path(db_path)
    seen, whole = _data_version(old), _stat_key(new)
    started = time.monotonic()
    give_up = started + _SWAP_WAIT_SECONDS
    told = False
    try:
        while True:
            old.rollback()
            old.execute('PRAGMA locking_mode=EXCLUSIVE')
            try:
                old.execute('BEGIN EXCLUSIVE')
                break
            except sqlite3.OperationalError as e:
                if 'locked' not in str(e):
                    return _STILL_IN_USE
            old.execute('PRAGMA locking_mode=NORMAL')
            if time.monotonic() >= give_up:
                return _copy_into_old(old, seen, whole, db_path)
            if not told and time.monotonic() - started >= 1:
                told = True
                print('Another program has the index open. Waiting for it to finish.',
                      file=sys.stderr)
            try:
                old.execute('BEGIN IMMEDIATE')      # nobody updates it while this waits
            except sqlite3.OperationalError:
                return _CHANGED_MEANWHILE           # somebody is
            time.sleep(0.1)
        if _data_version(old) != seen or _stat_key(new) != whole:
            return _CHANGED_MEANWHILE
        old.rollback()
        old.execute('PRAGMA journal_mode=DELETE')
        if not _replace_retries_permission_errors():
            os.replace(new, db_path)
            return None
        # Windows renames onto a file only when nobody has it open, this
        # program included, so the lock has to go first. Until the rename
        # succeeds, each turn looks whether a command wrote to the old index,
        # and whether another rebuild began to fill the new file.
        head = _index_head(db_path)
        old.close()
        while True:
            try:
                if _index_head(db_path) != head or _stat_key(new) != whole:
                    return _CHANGED_MEANWHILE
                os.replace(new, db_path)
                return None
            except PermissionError:
                if time.monotonic() >= give_up:
                    break
                time.sleep(0.1)
        # The journal goes on again, so that others can read while the rows are
        # copied. SQLite counts that as a change of its own.
        old = sqlite3.connect(str(db_path))
        if _index_head(db_path) != head:
            return _CHANGED_MEANWHILE
        old.execute('PRAGMA journal_mode=WAL')
        return _copy_into_old(old, _data_version(old), whole, db_path)
    except FileNotFoundError:
        return _CHANGED_MEANWHILE   # it took the new file for a half-made one
    except sqlite3.OperationalError:
        return _STILL_IN_USE
    finally:
        old.close()


def _copy_into_old(old: sqlite3.Connection, seen: int, whole: list[int] | None,
                   db_path: Path) -> str | None:
    """Copy the finished new index over the old one, which another program
    keeps open; None when done, else as `_put_in_place`.

    SQLite's own backup does it, page by page in one transaction: other
    commands read the old rows until the end, and a copy that is cut short
    leaves them. It has the write lock from its first step to its last, so a
    look at `data_version` after a step sees every update made before that. It
    cannot change the page size of an index in use, so an old index with small
    pages is filled from the records instead."""
    print(f'{_STILL_IN_USE}, so the new rows are being copied into the old file.',
          file=sys.stderr, flush=True)

    class Changed(Exception):
        pass

    def look(status: int, _left: int, _total: int) -> None:
        # Somebody else is writing, or has written. (Any other answer ends the
        # copy by itself, and after the last step the change is this one.)
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or status == sqlite3.SQLITE_OK and (
                _data_version(old) != seen or _stat_key(_new_index_path(db_path)) != whole):
            raise Changed
    try:
        with (contextlib.closing(sqlite3.connect(_new_index_path(db_path))) as source,
              contextlib.closing(sqlite3.connect(db_path)) as target):
            count = source.execute('PRAGMA page_count').fetchone()[0]
            # Never all of it in the first step: that would be done before the look.
            source.backup(target, pages=max(1, min(500, count // 2)), progress=look, sleep=0)
    except Changed:
        return _CHANGED_MEANWHILE
    except sqlite3.Error:
        return _STILL_IN_USE
    try:
        old.execute('BEGIN IMMEDIATE')
        _drop_half_made(db_path)
        old.rollback()
    except sqlite3.OperationalError:
        pass        # who has the lock now removes it
    return None


def _privacy_row(path: Path, archive_root: Path, stat_key: tuple[int, int] | None,
                 rec: dict) -> tuple | None:
    """One record's `record_privacy` row (`_lib.record_privacy_row`), from the
    `read_record` result the indexer just read and the file's time and size
    taken before that read (`_lib.privacy_stat_key`). Worked out before the indexer does anything with `rec`."""
    if rec['undecodable']:
        return None
    return record_privacy_row(str(path.relative_to(archive_root)), path,
                              stat_key=stat_key, rec=rec)


def _index_privacy_facts(conn: sqlite3.Connection, path: Path, archive_root: Path,
                         row: tuple | None = None) -> None:
    """Replace one record's `record_privacy` row: drop it, then write `row`
    (`_privacy_row`) when there is one.

    Called from `_index_person` and `_index_source`, the only places a
    persons or sources row is written, so the full build and every targeted
    path (update_index, upsert_source, write-through) keep the row in step
    with the record. A row left behind is never trusted beyond its file's
    time, but the row a full build writes is the one every path must write."""
    rel = str(path.relative_to(archive_root))
    conn.execute(f'DELETE FROM {RECORD_PRIVACY_TABLE} WHERE path=?', (rel,))
    if row is not None:
        conn.execute(f'INSERT INTO {RECORD_PRIVACY_TABLE} VALUES (?,?,?,?,?,?,?)', row)


# ── Alias resolution surface ──────────────────────────────────────────────────

def _insert_record_aliases(
    conn: sqlite3.Connection,
    canonical_id: str,
    *,
    stems: tuple[str, ...] = (),
    names: tuple[str, ...] = (),
    variants: tuple[str, ...] = (),
) -> None:
    """Insert the alias rows for one record: its own canonical ID (always, so a
    `[[S-…]]` link resolves in every fha reader), plus any human stems,
    display name(s), and name/alt variants. Strings are unwrapped and lowercased;
    blanks and per-record duplicates are skipped."""
    canonical_id = normalize_id(canonical_id)
    if not canonical_id:
        return
    seen: set[str] = set()

    def add(value: str, kind: str) -> None:
        key = alias_key_text(str(value)).lower()
        if not key or key in seen:
            return
        seen.add(key)
        conn.execute(
            'INSERT INTO aliases(alias, canonical_id, kind) VALUES (?,?,?)',
            (key, canonical_id, kind),
        )

    add(canonical_id, 'id')
    for s in stems:
        add(s, 'stem')
    for n in names:
        add(n, 'name')
    for v in variants:
        add(v, 'variant')


def _resolve_map_from_aliases(
    conn: sqlite3.Connection,
    record_types: tuple[str, ...] | None = None,
) -> dict[str, str]:
    """`_lib.resolve_map_from_aliases`: the alias → ID map, clash-aware, with
    the full-build/upsert `record_types` contract documented there."""
    return resolve_map_from_aliases(conn, record_types)


def _resolve_link_field(value: object, alias_map: dict[str, str] | None) -> list[str]:
    """Resolve a link-valued frontmatter field (`people:`/`places:`) to canonical
    IDs. Each entry may be a bare ID, a `[[Name]]`, a `[[P-…|Name]]`, or the
    nested-list shape an unquoted `[[Name]]` parses into. A name that resolves via
    the alias map becomes its ID; an unresolved-but-ID-shaped entry is kept as-is
    (a possibly-dangling bare ID, which lint flags); an unresolved name draws no
    edge (inert until some record claims it as an alias)."""
    out: list[str] = []
    for ref in link_field_refs(value):
        resolved = resolve_ref(ref, alias_map) if alias_map else None
        if resolved:
            out.append(resolved)
        elif id_type_of(ref):
            out.append(normalize_id(ref))
    return out


def _open_names(value: object, alias_map) -> list[str]:
    """The names in a people field that mean no one person, as `aliases` holds
    them, one for each time they stand there. An entry that is no name
    (`_lib.unreadable_names`) is none, but a person's number inside one
    (`{id: p-…, role: child}`) does name them."""
    unread = unreadable_names(value)
    items = value if isinstance(value, list) else [value]
    return [strip_link_wrapper(ref).lower()
            for ref in link_field_refs([item for item in items if item not in unread])
            if not resolve_typed_ref(ref, alias_map, want='P')] + [
                rid for rid in extract_bare_ids(str(unread)) if id_type_of(rid) == 'P']


def _index_places(conn: sqlite3.Connection, archive_root: Path,
                  printed: list | None = None) -> list[str]:
    """Index places/places.yaml → places tables. Returns warning lines.

    Warnings (bad coords shapes) are returned rather than printed so
    build_index can carry them on its Result and the CLI can render them -
    per the structured-result contract, run_* computes, _cmd_* prints. The
    two pre-existing parse-level warnings below still print to stderr
    directly so non-CLI callers (fha report's in-process rebuild) keep
    seeing them; folding those into the Result too is a follow-up."""
    warnings: list[str] = []
    places_path = archive_root / 'places' / 'places.yaml'
    if not places_path.exists():
        return warnings
    try:
        with open(places_path, encoding='utf-8') as f:
            places = safe_load_yaml(f)
    except Exception as exc:
        text = (f'WARNING: places/places.yaml could not be parsed ({exc}); '
                'place registry will be empty until this is fixed.')
        print(text, file=sys.stderr)
        if printed is not None:
            printed.append(text)
        return warnings

    if places is None:
        return warnings
    if not isinstance(places, list):
        text = ('WARNING: places/places.yaml is not a YAML list; '
                'place registry will be empty until this is fixed.')
        print(text, file=sys.stderr)
        if printed is not None:
            printed.append(text)
        return warnings

    for place in places:
        if not isinstance(place, dict):
            continue
        place, problems = readable_place(place)
        warnings.extend(f'places/places.yaml: {problem} Then run `fha index` again.'
                        for problem in problems)
        pid = normalize_id(str(place.get('id', '')))
        if not pid:
            continue
        lat, lon, coord_warning = parse_place_coords(place)
        if coord_warning:
            warnings.append(coord_warning)
        notes_text = str(place.get('notes') or '').strip()
        conn.execute(
            'INSERT OR REPLACE INTO places(id, name, hierarchy, within, lat, lon, notes, '
            'restricted, kind) VALUES (?,?,?,?,?,?,?,?,?)',
            (pid, optional_scalar(place.get('name')), optional_scalar(place.get('hierarchy')),
             optional_scalar(place.get('within')),
             lat, lon, notes_text or None, place_marker_text(place.get('restricted')),
             place_kind_text(place.get('kind'))),
        )
        # Place research notes are prose like any other note, so they join
        # notes_fts too - the JSON/workbench search reads text hits ONLY from
        # there, and without this row a word that appears only in an `fha
        # places note` entry was undiscoverable the moment it was written
        # (P2 codex finding, round 4, PR #31). The registry file is the
        # honest path for every place's row; the ranked search dedupes text
        # hits by path, so a query matching several places' notes still
        # returns one places.yaml hit.
        if notes_text:
            conn.execute(
                'INSERT INTO notes_fts(path, content) VALUES (?,?)',
                ('places/places.yaml', notes_text),
            )
        alt_names = [str(a) for a in name_items(place.get('alt_names'))]
        for alt in alt_names:
            conn.execute('INSERT INTO place_names(place_id, alt_name) VALUES (?,?)', (pid, alt))
        # Register the place's name + alt_names as aliases so a hand-typed
        # `[[Fairview]]` resolves to its L-id in every fha reader.
        place_name = place.get('name')
        _insert_record_aliases(
            conn, pid,
            names=(str(place_name),) if place_name else (),
            variants=tuple(alt_names),
        )
        for h in (place.get('history') or []):
            if isinstance(h, dict):
                # period: normally carries every history entry's reason for
                # being (SPEC §15), but a hand-edited `period:` line left
                # blank is the same YAML-null shape as any other optional
                # scalar - `optional_scalar` keeps it NULL rather than the
                # literal text 'None' feeding `edtf_bounds` or landing in
                # `place_history.period_edtf`.
                period = optional_scalar(h.get('period'))
                mn, mx = edtf_bounds(period) if period else ('', '')
                conn.execute(
                    'INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) VALUES (?,?,?,?,?)',
                    (pid, period, mn, mx, optional_scalar(h.get('hierarchy'))),
                )

    return warnings


_MD_HEADING_RE = re.compile(r'^##\s')
_MD_LIST_ITEM_RE = re.compile(r'^-\s+(\w+):\s*(.*)$')
_MD_CONTINUATION_RE = re.compile(r'^\s{2,}(\w+):\s*(.*)$')


def _parse_md_list_blocks(section_body: str) -> list[dict[str, str]]:
    """
    Parse a markdown section body into a list of `- field: value` entries.

    Each entry starts with a line matching `- field: value` and continues
    with indented `  field: value` continuation lines until the next `- `
    entry, a blank line, or the next `##` heading (the caller is expected to
    have already sliced the body down to one section, but this also bails out
    defensively on a heading so a malformed slice can't bleed into the next
    section's entries).

    Tolerant of the well-formed two-space-indent style (the canonical example,
    SPEC §16) and is otherwise strict about line shape - a continuation line
    that lacks the leading indent is just not picked up, rather than guessed
    at, since the field-name-as-disambiguator trick is fragile prose to rely on.
    Values are returned exactly as written, quotes and all; callers that care
    about quoting strip it themselves.
    """
    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None

    for line in section_body.splitlines():
        if _MD_HEADING_RE.match(line):
            break
        if not line.strip():
            current = None
            continue

        m = _MD_LIST_ITEM_RE.match(line)
        if m:
            current = {m.group(1): m.group(2).strip()}
            entries.append(current)
            continue

        if current is not None:
            cm = _MD_CONTINUATION_RE.match(line)
            if cm:
                current[cm.group(1)] = cm.group(2).strip()
            else:
                # Unindented or unrecognized line inside an entry - the entry
                # is over (matches the "blank line or next `- `" termination
                # rule in spirit: anything that isn't a recognized field line
                # ends the current entry rather than corrupting it).
                current = None

    return entries


def _strip_quotes(value: str) -> str:
    """Strip a single layer of matching quotes a YAML-ish hand-written value may carry."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
        return value[1:-1]
    return value


def _extract_section_body(body: str, heading: str) -> str:
    """Return the text between `## {heading}` and the next `##` heading (or EOF)."""
    pattern = re.compile(
        rf'^##\s*{re.escape(heading)}\s*$(.*?)(?=^##\s|\Z)', re.M | re.S,
    )
    m = pattern.search(body)
    return m.group(1) if m else ''


def _verified_claim_in(status: str) -> str | None:
    """The c-id a status names (`verified -> C-…`), normalized, or None."""
    cm = ID_RE.search(status or '')
    if cm and cm.group(1).upper() == 'C':
        return normalize_id(f"{cm.group(1)}-{cm.group(2)}")
    return None


def _insert_working_answer(
    conn: sqlite3.Connection, hid: str, person_ids: list[str], *,
    question: str, guess: str, basis: str, verify: str, origin: str,
    status: str, rel_path: str,
) -> None:
    """One `hypotheses` row plus its `hypothesis_persons` rows."""
    conn.execute(
        '''INSERT OR REPLACE INTO hypotheses
           (id, person_id, question, guess, basis, verify, origin, status,
            verified_claim, path)
           VALUES (?,?,?,?,?,?,?,?,?,?)''',
        (hid, person_ids[0] if person_ids else None, question, guess, basis,
         verify, origin, status, _verified_claim_in(status), rel_path),
    )
    # An h-id is never reused (SPEC §7; lint W146 names a repeat). If one is,
    # the last entry wins whole: its people replace the earlier entry's, so
    # one guess is never shown with another guess's people.
    conn.execute('DELETE FROM hypothesis_persons WHERE hypothesis_id = ?', (hid,))
    for pid in person_ids:
        conn.execute(
            'INSERT OR IGNORE INTO hypothesis_persons(hypothesis_id, person_id) VALUES (?,?)',
            (hid, pid),
        )


def _index_question_working_answers(
    conn: sqlite3.Connection, text: str, owner_pid: str | None, rel_path: str,
) -> None:
    """Working answers (SPEC §17a/b) from the `## Q:` entries in `text`.

    A question becomes a working answer when its guess is written in, and the
    entry gains an `h-` id: only entries with an id make a row. The people
    are the `p-` ids in `refs:`; a question in a person's research file that
    names nobody is about that person (`owner_pid`). A ruled-out guess is a
    dated context line, not a field, so it makes no row.
    """
    for heading, info in parse_question_blocks(text).items():
        hid = info.get('id') or ''
        if not hid:
            continue
        people = list(dict.fromkeys(r for r in info['refs'] if r.startswith('p-')))
        if not people and owner_pid:
            people = [owner_pid]
        _insert_working_answer(
            conn, hid, people,
            question=heading, guess=info['guess'], basis=info['basis'],
            verify=info['verify'], origin=info['origin'], status=info['status'],
            rel_path=rel_path,
        )


def _index_research_log_block(
    conn: sqlite3.Connection, body: str, pid: str | None, rel_path: str,
    *, whole_file: bool = False,
) -> None:
    """Parse research-log entries and insert rows into search_log.

    A person research file keeps its searches in its `## Research Log`
    section (falling back to the whole body when it has none). The archive's
    own `notes/research-log.md` (SPEC §17c) is ALL log - `whole_file=True` -
    so every list entry counts under whatever headings the human grouped
    them by (`## Hartley line`), and an entry `fha capture` appends at the
    end of the file is read even when an `## Ideas` section comes before it.
    """
    if whole_file:
        # One chunk per heading, so the list parser (which stops at a
        # heading) sees every entry in the file.
        sections = re.split(r'(?m)^#{1,6}\s.*$', body)
    else:
        section = _extract_section_body(body, 'Research Log')
        sections = [section if section.strip() else body]
    entries = [e for s in sections if s.strip() for e in _parse_md_list_blocks(s)]
    for entry in entries:
        date = _strip_quotes(entry.get('date', ''))
        if not date:
            continue
        result = _strip_quotes(entry.get('result', ''))
        source_id = None
        sm = ID_RE.search(result)
        if sm and sm.group(1).upper() == 'S':
            source_id = normalize_id(f"{sm.group(1)}-{sm.group(2)}")
        entry_pid = pid
        if not entry_pid:
            # Multi-person/locality entries (notes/research-log.md) carry no
            # implicit person - only pick one up if the entry explicitly names
            # a person_id or P-id (SPEC §16: "no person_id field there since
            # it's not person-scoped the same way").
            explicit = entry.get('person_id') or ''
            qm = ID_RE.search(explicit) or ID_RE.search(entry.get('question', ''))
            if qm and qm.group(1).upper() == 'P':
                entry_pid = normalize_id(f"{qm.group(1)}-{qm.group(2)}")
        conn.execute(
            '''INSERT INTO search_log
               (date, person_id, question, repository, collection, years, terms, result, source_id, path)
               VALUES (?,?,?,?,?,?,?,?,?,?)''',
            (
                date, entry_pid,
                _strip_quotes(entry.get('question', '')),
                _strip_quotes(entry.get('repository', '')),
                _strip_quotes(entry.get('collection', '')),
                # Stored as written: a loose form ("1911 to 1925") is kept, not rejected.
                _strip_quotes(entry.get('years', '')),
                _strip_quotes(entry.get('terms', '')),
                result,
                source_id,
                rel_path,
            ),
        )


def _note_if_taken(conn: sqlite3.Connection, taken: list[tuple[int, str, str]] | None,
                   rank: int, reason: str, sql: str, args: tuple) -> None:
    """Add `(rank, reason, id)` to `taken` when `sql` finds a row: the row that
    an id (the first of `args`) is about to take the place of, read from another
    file. The index keeps one row per id, so once it is written nothing shows
    there were two. A quick update stops for the lowest rank; a full build
    keeps the last file's row and remembers the id (`_SHARED_IDS_KEY`)."""
    if taken is not None and conn.execute(sql, args).fetchone():
        taken.append((rank, reason, args[0]))


def _note_person_if_taken(conn: sqlite3.Connection, taken: list[tuple[int, str, str]] | None,
                          pid: str, kind: str, rel: Path) -> None:
    """`_note_if_taken` for the person file at `rel`: its id, when it is a
    profile, and its (id, kind)."""
    if kind == 'profile':
        _note_if_taken(conn, taken, 0, f'two person records share the id {pid}',
                       'SELECT 1 FROM persons WHERE id=? AND path != ?', (pid, str(rel)))
    _note_if_taken(conn, taken, 1, f'two {kind} files share the id {pid}',
                   'SELECT 1 FROM person_files WHERE person_id=? AND kind=? AND path != ?',
                   (pid, kind, str(rel)))


def _index_person(
    conn: sqlite3.Connection,
    path: Path,
    archive_root: Path,
    on_parse_error=None,
    on_decode_error=None,
    texts: dict[Path, str] | None = None,
    taken: list[tuple[int, str, str]] | None = None,
) -> None:
    """
    Index one person .md file into persons and person_files.

    Profile files (kind='profile') get a full persons row upsert.  Companion
    files (kind='timeline', 'sources-index', etc.) only get a person_files row
    - they don't create a second persons entry, but views can find them by
    person_id and kind.

    Which of the two a file is comes from its CONTENT first and its filename
    only as a fallback - see `_lib.carries_person_record_fields` for why the
    filename alone cannot answer the question.

    The surname comes from the record, never its file name
    (`_lib.person_surname`, SPEC §13 - "the filename is only a sort handle"):
    a `surname:` line when there is one ('' means no surname), else the last
    word of `name:` after a generational or regnal suffix is set aside, the
    same split `stub_slug_name` files by. Reading it back out of the file name
    used to publish whatever an older slugger had written there: "Winiewska"
    for Halina Wiśniewska (#279), "Vii" for Henry VII (#292), "Mcdonald" for
    McDonald. It is stored as the name spells it, '' for a person with no
    surname, None for a record with no usable name.

    `on_parse_error`, when supplied, is the build's shared recorder (see
    `_parse_error_recorder`).  A person file whose frontmatter will not parse
    does not fail loudly here - it indexes with an empty `meta`, which means the
    name, the vital dates and the `living` flag are quietly gone, or (with no
    P-id in the filename to fall back on) the person is gone entirely.  Either
    way the human has to be told; the argument is optional so the incremental
    and test paths that pass no recorder still work.

    `on_decode_error` is the build's sibling recorder for the failure one step
    earlier: a record whose BYTES are not UTF-8 at all (#68).  #66 fixed the
    three note/log reads; this is the fourth and largest - every person record
    in the archive - and until it was wired the whole build still died with a
    traceback on one file saved in cp1252.  Reported through the same channel
    as the notes (`build_index`'s undecodable-files warning, which already
    says these words are not in the index and names the re-save).

    The person is NOT skipped, though (#267 review): a profile with a P-id in
    its filename keeps a row, exactly as one whose YAML will not parse does -
    name `unknown`, `living: unknown`, the surname from the filename. Skipped,
    the person vanished from every exporter's view while other records still
    named them: a `[[P-id|Their Name]]` link elsewhere rendered its display
    text because the id resolved to nobody, and nothing could withhold a
    person it never saw. With the row there, every exporter's fail-closed
    read of the file (`_lib.read_restriction_marker` cannot decode it)
    withholds them, and `unknown` reads as living everywhere.

    `taken` is a quick update's: see `_note_if_taken`.
    """
    if path.suffix.lower() != '.md':
        # SPEC §13 spells every person record `.md`, and the walker only ever
        # hands us `.md` files.  The guard is here because `parse_filename`
        # reads the companion-kind slot for `.md` alone: give it any other
        # extension and it returns kind=None, which the fallback below would
        # turn into 'profile' - minting a full persons row (name 'unknown')
        # for a stray `.txt` or `.pdf` that happened to land under people/.
        return
    if is_template_file(path):
        return   # `_TEMPLATE.*` is a teaching template, not a record
    _index_privacy_facts(conn, path, archive_root)
    stat_key = privacy_stat_key(path)   # before the read: see `_privacy_row`
    rec = read_record(path, on_decode_error=on_decode_error, keep_text=texts)
    if rec['undecodable']:
        # Nothing was read (the build reports it, #68); keep the row the
        # filename can give (see docstring) so exporters can withhold it.
        parsed_name = parse_filename(path)
        if (parsed_name and parsed_name['id_type'] == 'P'
                and not parsed_name.get('is_companion')):
            pid = parsed_name['id_str']
            stem = path.stem
            surname = (stem.split('__')[0].replace('_', ' ').title()
                       if '__' in stem else None)
            _note_person_if_taken(conn, taken, pid, 'profile', path.relative_to(archive_root))
            conn.execute(
                '''INSERT OR REPLACE INTO persons
                   (id, name, surname, sex, living, tier, status, merged_into,
                    no_known_marriages, no_known_children, birth, death, path)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (pid, 'unknown', surname, '', 'unknown', 'stub', 'active', None,
                 0, 0, None, None, str(path.relative_to(archive_root))),
            )
            conn.execute(
                'INSERT OR REPLACE INTO person_files(person_id, kind, path, generated) '
                'VALUES (?,?,?,?)',
                (pid, 'profile', str(path.relative_to(archive_root)), 0),
            )
        return
    meta = rec['meta']
    parsed_name = parse_filename(path)

    # Identity: the frontmatter id first, the filename's P-id as the fallback.
    # Generated companions (timeline, sources-index, draft-queue) carry no
    # frontmatter id at all - the P-id lives in the filename instead - so the
    # fallback is what puts them in person_files and on `fha find`.
    #
    # Both are checked with `is_valid_id`, not a `p-` prefix test.  A hand-typed
    # `id: P-notanid` passed the prefix test and went straight into persons.id,
    # where it joins to nothing: claim_persons, relationships, citations and
    # every view key off a real Crockford id.  The person read as present in one
    # table and absent from every query built on it.  A malformed id is not an
    # identity, so fall through to the filename - the id the archive's existing
    # `[[P-…]]` links already use - and let `fha lint` E002 name the typo.
    pid = normalize_id(str(meta.get('id', '')))
    if not is_valid_id(pid) or id_type_of(pid) != 'P':
        pid = ''
        if parsed_name and parsed_name['id_type'] == 'P':
            pid = parsed_name['id_str']

    # Reported here rather than straight after read_record because only now do
    # we know which loss to name: the filename P-id fallback decides whether
    # this record lands in the index stripped of its frontmatter or not at all.
    if rec['parse_errors'] and on_parse_error is not None:
        lost = _LOST_PERSON_FIELDS if pid else _LOST_PERSON
        for code, detail in rec['parse_errors']:
            on_parse_error(path, code, detail, lost)
    _report_field_errors(path, rec['field_errors'], on_parse_error)

    if not pid:
        return

    # `name:` is required (SPEC §9), but a hand-blanked line (`name:` with
    # nothing after the colon) still parses as YAML null, not the omitted
    # key `str(meta.get('name', ''))`'s `''` default is waiting for - so the
    # `or` has to run on the raw value, before `str()`, or a blank name
    # indexes as the literal text 'None' rather than falling back to
    # 'unknown' the way an actually-missing name does.
    name = str(meta.get('name') or 'unknown')
    stem = path.stem
    # Content decides, the filename hints.  The rule itself lives in
    # `_lib.person_file_kind` - index and lint reading it differently is what
    # lost a person - and the reasoning is written out in
    # `_lib.carries_person_record_fields`: SPEC §13 puts the companion kind
    # immediately before the P-id (`hartley__thomas_timeline_P-…`), but
    # underscores are legal inside given names, so that slot is shared with the
    # last given name and the grammar cannot separate them.  A file whose
    # frontmatter carries the SPEC §9 person-record fields is a profile whatever
    # its stem says; a kind-suffixed stem with no such frontmatter is the
    # generated companion it looks like.
    #
    # Note the asymmetry: content can only promote a file TO a profile, never
    # demote one.  A profile-named file with sparse frontmatter (a stub carrying
    # just `id:`) stays a profile, which is what it is.
    is_person_record = carries_person_record_fields(meta)
    kind = person_file_kind(path, meta)
    _note_person_if_taken(conn, taken, pid, kind, path.relative_to(archive_root))

    is_companion = kind != 'profile'

    if not is_companion:
        # Primary profile - upsert person row
        surname = person_surname(name, recorded_surname(meta))

        # `living:` is required (SPEC §9), but the same missing-vs-blank hazard
        # every optional field carries still applies to a hand-blanked
        # required one: a bare `living:` with nothing after the colon parses
        # as YAML null just like an omitted key, so `str(None).lower()` here
        # produces 'none' - not one of the three legal values, so the
        # normalization below still catches it and falls back to 'unknown'
        # (the same safe default the omitted-key case already got). No `or`
        # guard needed here specifically because every non-legal string,
        # 'none' included, is caught by the same membership check.
        living_val = str(meta.get('living', 'unknown')).lower()
        if living_val not in ('true', 'false', 'unknown'):
            living_val = 'unknown'

        conn.execute(
            '''INSERT OR REPLACE INTO persons
               (id, name, surname, sex, living, tier, status, merged_into,
                no_known_marriages, no_known_children, birth, death, path,
                draft_waiting, body_cites)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                pid, name, surname,
                # sex: (SPEC §9, optional) - blank must land as '', matching
                # the omitted-key default; `str(meta.get('sex', ''))` alone
                # would store the literal text 'None' for a bare `sex:` line
                # (#157-shape bug, same file, other fields).
                str(meta.get('sex') or ''),
                living_val,
                # tier: defaults to 'stub' when truly absent (SPEC §9); a
                # bare `tier:` line must fall back the same way, not store
                # 'None' as though it were a fourth tier value.
                str(meta.get('tier') or 'stub'),
                # status: defaults to 'active' (merged/superseded are the
                # other legal values, SPEC §9) - same blank-vs-absent fix.
                str(meta.get('status') or 'active'),
                _optional_id_ref(meta.get('merged_into')),
                1 if meta.get('no_known_marriages') in (True, 'true') else 0,
                1 if meta.get('no_known_children') in (True, 'true') else 0,
                # birth:/death: are optional provisional estimates (SPEC §9);
                # `optional_scalar` keeps a blank line and an omitted key both
                # NULL, matching `source_files.date_edtf`'s discipline.
                optional_scalar(meta.get('birth')),
                optional_scalar(meta.get('death')),
                str(path.relative_to(archive_root)),
                *person_body_facts(rec['body']),
            ),
        )
        _index_privacy_facts(conn, path, archive_root,
                             _privacy_row(path, archive_root, stat_key, rec))
        # Restricted variants (deadnames, SPEC §18) go into aliases for internal
        # link resolution only. person_variants feeds public rendering paths
        # (WikiTree fold forms, photo name matching, folder brackets), so it
        # holds only names no name field marks private: a prior name marked
        # restricted in `name_at_birth:` stays out even where `name_variants:`
        # repeats it unmarked (SPEC §9, the rule `aliases:` follows too).
        all_variants: list[str] = []
        for _v in name_items(meta.get('name_variants')):
            if isinstance(_v, dict):
                _val = _v.get('value')
                if _val:
                    all_variants.append(str(_val))
            else:
                all_variants.append(str(_v))
        for v in person_public_variants(meta):
            conn.execute('INSERT INTO person_variants(person_id, variant) VALUES (?,?)', (pid, v))
        # Register this person's resolution surface: the P-id (so `[[P-…]]`
        # resolves), any hand-typed `aliases:` stems, the display name, and
        # each name variant - so `[[Ken Smith]]` resolves to the right P-id.
        # All variants (including restricted) go into aliases so name-wikilinks
        # to former names still resolve internally; render paths redact the display.
        # `also_known_as`, `name_at_birth`, and `married_name` (SPEC person
        # template) are additional resolution surfaces so `[[Peggy]]` /
        # `[[Margaret Cole]]` / `[[Margaret Hartley]]` all resolve to the
        # same P-id. The template documents them as aliases; the indexer folds
        # them into the alias-insertion path so the promise holds.
        # `name_variants` above unwraps the `{value, restricted}` dict form; the
        # same shape is legal here (SPEC §18), so mirror the unwrap - a bare
        # `str(x)` on a dict would insert its Python repr as the alias, which
        # never resolves. Restricted variants still enter aliases so name-links
        # to a former name resolve internally (render paths handle redaction).
        def _variant_value(x):
            if isinstance(x, dict):
                v = x.get('value')
                return str(v) if v else None
            return str(x) if x else None

        extra_alias_names: list[str] = []
        aka = meta.get('also_known_as') or []
        if isinstance(aka, (list, tuple)):
            for a in aka:
                v = _variant_value(a)
                if v:
                    extra_alias_names.append(v)
        elif aka:
            v = _variant_value(aka)
            if v:
                extra_alias_names.append(v)
        for _fld in ('name_at_birth', 'married_name'):
            v = _variant_value(meta.get(_fld))
            if v:
                extra_alias_names.append(v)
        if is_merged_meta(meta):
            # A merged tombstone (SPEC §9) registers ONLY its bare P-id - the
            # same rule as _lib._record_alias_strings. Its name/variants/stems
            # were folded into the survivor by the merge; registering them
            # here too would clash every folded name out of the resolve map,
            # breaking the very [[Name]] links the fold preserved. The bare
            # id keeps resolving, and readers follow merged_into from there.
            _insert_record_aliases(conn, pid)
        else:
            _insert_record_aliases(
                conn, pid,
                stems=tuple(str(a) for a in name_items(meta.get('aliases'))),
                names=(name,) if name and name != 'unknown' else (),
                variants=tuple(all_variants) + tuple(extra_alias_names),
            )
        for t in name_items(meta.get('face_tags')):
            conn.execute('INSERT INTO person_face_tags(person_id, tag) VALUES (?,?)', (pid, str(t)))
        ext_ids = meta.get('external_ids') or {}
        if isinstance(ext_ids, dict):
            for system, ext_id in ext_ids.items():
                conn.execute(
                    'INSERT INTO person_external(person_id, system, ext_id) VALUES (?,?,?)',
                    (pid, system, str(ext_id)),
                )
        if meta.get(EXTERNAL_DUPLICATES):
            conn.executemany(
                'INSERT INTO person_other_pages(person_id, system, ext_id) VALUES (?,?,?)',
                [(pid, system, page['id']) for system, pages in external_pages(meta)[0].items()
                 for page in pages if not page['main']])

    # Always record the file association.  Generated views have no frontmatter id
    # (their id comes from the filename fallback above) so mark them generated=1.
    # A file whose frontmatter names a person is never machine output, even when
    # its id has not been minted yet - a hand-authored record with no id is a
    # legal pre-machine state (SPEC §10), not a generated view.
    is_generated = not meta.get('id') and not is_person_record
    conn.execute(
        'INSERT OR REPLACE INTO person_files(person_id, kind, path, generated) VALUES (?,?,?,?)',
        (pid, kind, str(path.relative_to(archive_root)), 1 if is_generated else 0),
    )

    # FTS index the body.
    #
    # Generated companions are indexed here like any other person file, and
    # that is deliberate: a companion says things no record does. It resolves
    # `place_id: L-…` to the place's NAME and `[[S-…]]` to the source's title,
    # and it attaches all of it to ONE person - so a text search for a town
    # name lands on "Margaret's timeline" where the claim itself only carries
    # an ID. Dropping these bodies would narrow what `fha find --text` can
    # answer, which is why the rows are kept and maintained. The cost is that
    # these rows go stale invisibly - a companion is outside the freshness
    # watermark (#37), so nothing would prompt a rebuild after a regeneration.
    # `fha views` therefore maintains its own rows between rebuilds through
    # `_lib.sync_generated_view_rows`; this insert and that one must keep
    # deriving person_id, kind and generated the same way.
    body = rec['body']
    if body.strip():
        conn.execute(
            'INSERT INTO notes_fts(path, content) VALUES (?,?)',
            (str(path.relative_to(archive_root)), body),
        )

    # Research files' `## Open Questions` and `## Research Log` (SPEC §16).
    # Without this, the report's working-answers and search-log sections
    # always read empty even when the archive has real entries (the report
    # rebuilds the index right before querying these tables).
    if body.strip():
        rel_path = str(path.relative_to(archive_root))
        if kind == 'research':
            # A research file's `## Open Questions` (SPEC §16b) holds this
            # person's questions and working answers in the §17b form.
            _index_question_working_answers(conn, body, pid, rel_path)
            _index_research_log_block(conn, body, pid, rel_path)


def _optional_id_ref(value: object) -> str | None:
    """One optional ID-reference field (`merged_into:`/`superseded_by:`/
    `hypothesis:`) → its normalized id, or None.

    These fields carry the identical missing-vs-blank hazard `_lib.
    optional_scalar` exists for (an omitted key and an explicit YAML null
    - a bare `merged_into:` with nothing after the colon - both parse to
    `None`, and a bare `str()` on that produces the literal text 'None'),
    plus a second step: the surviving text still has to become a *normalized
    id*, not just non-empty text. Composing the two keeps both hazards
    covered in the right order - `optional_scalar` guards the `str()`
    conversion (a `None` stays `None`, never becomes the word 'None'), then
    `normalize_id` lowercases/strips it into the canonical id form (and is
    itself None-safe, so an already-None input just flows through to ''). The
    final `or None` turns that '' back into NULL, matching every other
    optional column in this module."""
    return normalize_id(optional_scalar(value)) or None


def _merge_survivors(conn: sqlite3.Connection) -> dict[str, str]:
    """{merged P-id: survivor P-id} from the persons already indexed.

    Persons are indexed before any source on the full build, and are unchanged
    on a `--source` upsert, so both paths read the same pointers here and keep
    row-for-row equivalence. The rule (`status: merged` plus `merged_into:`,
    chains followed, loops and dangling pointers stop) is
    `_lib.index_merge_survivors`, the same map every privacy gate reads.
    """
    return index_merge_survivors(conn)


# How long one quick update reads pictures for their fingerprint, so that saving
# one fact stays quick when a program changed all photos of its source. The
# rest are read later (`fill_fingerprints`).
_UPDATE_READ_SECONDS = 2.0
# How long a full `fha index`, or the nightly one, goes on reading pictures
# that have no fingerprint yet, once the index is done, and how often it saves.
_FILL_SECONDS = 60.0
_FILL_SAVE_SECONDS = 1.0


class _Reach:
    """Which folders of `roots:` cannot be looked into now: on a drive that is
    away, on a cloud folder that has not synced, or closed to this user.

    A file in such a folder is not there to `os.stat`, exactly like a deleted
    one. So before a file counts as gone, `hides` looks at the folders above
    it. `names` collects the folders met, as the owner knows them."""

    _USUAL = ('documents', 'photos')

    def __init__(self, archive_root: Path, fha_config: dict) -> None:
        self._root = Path(archive_root)
        self._config = fha_config
        roots = get_roots(fha_config) if isinstance(fha_config, dict) else {}
        self._named = set(roots) if isinstance(roots, dict) else set()
        self.names: list[str] = []
        self.away: dict[str, Path] = {}     # alias: its folder, not to be reached
        self.held: list[str] = []           # of `names`: those the index has files from
        self.unused: list[str] = []         # aliases not there that nothing in the index is from

    def place(self, file_path: str) -> Path:
        return resolve_path(file_path, self._config, self._root)

    def add(self, name: str) -> None:
        if name not in self.names:
            self.names.append(name)

    def _root_away(self, alias: str, listed: bool) -> bool:
        """Whether a root folder is out of reach. An empty one is when records
        have files `listed` in it: that is how a drive that is not plugged in
        looks where its folder stays behind (Linux), and a cloud folder before
        it syncs. The system's own files do not count. A folder that fha.yaml
        does not name counts when it is one of the usual two and has files
        listed; any other name is a slip in a record."""
        if alias in self.away:
            return True
        base = self.place(alias)
        try:
            if not _is_empty(base) or not listed:
                return False
        except FileNotFoundError:
            if alias not in self._named and not (listed and alias in self._USUAL):
                return False
        except OSError:
            pass
        self.away[alias] = base
        self.add(self._root_name(alias))
        return True

    def _root_name(self, alias: str) -> str:
        shown = _archive_relative(self.place(alias), self._root)
        return alias if shown == alias else f'{alias} ({shown})'

    def root_names(self) -> dict[str, str]:
        """Every root folder's name as `names` gives it, with its alias."""
        return {self._root_name(alias): alias for alias in sorted({*self._USUAL, *self._named})}

    def look_at_roots(self, conn: sqlite3.Connection) -> None:
        """Ask it of every root at once, by the files the index lists. A
        working copy often has no such folders, and says nothing of it. Nor is
        a folder asked for that no record lists a file in and no link comes
        from: he deleted `photos/`, or has a drive for films and none filed."""
        if is_working_copy(self._root):
            return
        listed = {row[0]: row[1] for row in conn.execute(
            "SELECT substr(p, 1, instr(p, '/') - 1), MAX(seen) FROM (SELECT "
            "replace(path, '\\', '/') AS p, exists_on_disk AS seen FROM source_files) GROUP BY 1")}
        for alias in sorted({*self._USUAL, *self._named}):
            before = len(self.names)
            if not self._root_away(alias, alias in listed):
                continue
            if listed.get(alias):
                self.held += self.names[before:]
            elif (alias not in listed and self.names[before:]     # not one known to be needed
                  and not self._has_links(conn, alias)):
                del self.names[before:], self.away[alias]
                self.unused.append(alias)

    def _has_links(self, conn: sqlite3.Connection, alias: str) -> bool:
        """Whether the index has links from a note in this root folder."""
        folder = _archive_relative(self.place(alias), self._root) + '/'
        return conn.execute("SELECT 1 FROM citations WHERE substr(replace(path, '\\', '/'), 1, ?) = ? "
                            'LIMIT 1', (len(folder), folder)).fetchone() is not None

    def hides(self, file_path: str) -> bool:
        """Whether nobody can say now if this file, listed in a record and not
        found, is still there."""
        alias, _, rest = str(file_path).replace('\\', '/').partition('/')
        if not rest:
            return False
        if self._root_away(alias, True):
            return True
        folder = self.place(alias)
        for part in rest.split('/')[:-1]:
            folder = folder / part
            try:
                with os.scandir(folder):
                    pass
            except (FileNotFoundError, NotADirectoryError, ValueError):
                return False
            except OSError as error:
                if getattr(error, 'winerror', None) == 123 or error.errno == errno.ENAMETOOLONG:
                    return False      # no folder can have that name
                self.add(_archive_relative(folder, self._root))
                return True
        return False


def _is_empty(folder: Path) -> bool:
    """Whether a folder holds nothing, or only files the system or a cloud
    program put there. OSError when it is not there or does not open."""
    with os.scandir(folder) as entries:
        return all(is_system_file(entry.name) for entry in entries)


def _reads(path: Path) -> bool:
    """Whether a file gives its text now. A cloud folder can list a file it
    has not fetched, and another program can hold one."""
    try:
        with open(path, 'rb') as fh:
            fh.read(1)
        return True
    except (OSError, ValueError):
        return False


def away_text(archive_root: Path, fha_config: dict, names) -> str:
    """One line that names the folders nobody could look into (`_Reach.names`),
    says whether the index holds anything from them, and what to do."""
    def listing(some: list[str]) -> str:
        return ', '.join(some[:5]) + (f' and {len(some) - 5} more' if len(some) > 5 else '')

    names = list(names)
    reach = _Reach(archive_root, fha_config)
    kept = _index_has_from(archive_root, reach, names)
    lost = [name for name in names if name not in kept]
    if not lost:
        holds = 'The index keeps what it had from there. '
    elif not kept:
        holds = 'The index has nothing from there now, so search does not find it. '
    else:
        holds = (f'The index keeps what it had from {listing(kept)}. It has nothing from '
                 f'{listing(lost)} now, so search does not find that. ')
    emptied = []
    for name, alias in reach.root_names().items():
        with contextlib.suppress(OSError):
            if name in names and _is_empty(reach.place(alias)):
                emptied.append(name)
    return (f'Could not be reached, and so not looked through: {listing(names)}. {holds}'
            'Connect the drive, or let the cloud folder sync (a folder that has moved needs its '
            'new place under `roots:` in fha.yaml), and the next `fha report` reads it again.'
            + (f' Or, if you emptied {listing(emptied)} yourself, put a file in there, a short note '
               'for example: the next `fha report` then takes the old files as deleted.'
               if emptied else ''))


def _index_has_from(archive_root: Path, reach: _Reach, names: list[str]) -> list[str]:
    """Those of `names` that the index holds something from: a file it has as
    being there, a transcript's text, or the links in a note. A name can also
    be one transcript that did not open; only its text counts then."""
    db_path = archive_root / '.cache' / 'index.sqlite'
    if not db_path.is_file():
        return []
    aliases = reach.root_names()
    place = {name: aliases.get(name, name) for name in names}
    shown = {alias: _archive_relative(reach.place(alias), archive_root) for alias in aliases.values()}
    held: set[str] = set()
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        for path, is_text in conn.execute(
                'SELECT path, 0 FROM source_files WHERE exists_on_disk = 1 '
                'UNION SELECT c1, 1 FROM transcripts_fts_content '
                'UNION SELECT path, 0 FROM citations'):
            path = _posix(path)
            alias, _, rest = path.partition('/')
            # As the record writes it, and as a folder on another drive is named.
            for way in {path, f'{shown.get(alias, alias)}/{rest}'}:
                held.update(name for name, folder in place.items()
                            if way.startswith(f'{folder}/') or (is_text and way == folder))
    return [name for name in names if name in held]


def _warn_away(archive_root: Path, fha_config: dict, result: Result) -> int:
    """Print the line about folders out of reach, if there are any, and return
    the exit code: 1 at least with such a line."""
    away = result.data.get('away')
    if not away:
        return result.exit_code
    print(f'WARNING: {away_text(archive_root, fha_config, away)}', file=sys.stderr)
    return max(result.exit_code, EXIT_WARNINGS)


class _FiledFiles:
    """The size, time and picture fingerprint the index keeps of a filed file.

    `_lib.HeldFiles` picks by them where to look for a copy. A fingerprint
    means reading the whole picture, so it is taken over from the row the index
    had for that source's file while size and time are the same. A file called
    something else now takes over the one of a file its record no longer
    lists, unless two such files were alike in both. A quick update reads the
    pictures that are new or changed, while there is time (`seconds_left`, a
    list of one number that an update starting over hands in again). A full
    rebuild reads none: with no index to take from, it would open every
    picture there is.

    With `reach`, a quick update (`sids`) also keeps the rows of files in a
    folder nobody can look into now, their transcripts' text included, so that
    editing a record while the drive is away loses nothing. Not those of
    `moved_roots`, which fha.yaml has given another place. `unsure` says that
    a file was hidden and there was no row to keep: the document folders then
    have to be looked through again (`_forget_documents_seen`)."""

    def __init__(self, conn: sqlite3.Connection | None = None, sids=None, *,
                 seconds_left: list[float] | None = None,
                 reach: _Reach | None = None, moved_roots=frozenset()) -> None:
        self._seconds_left = seconds_left or [0.0]
        self._had: dict[tuple, dict[str, str | None]] = {}      # -> {path: fingerprint}
        self._reach = reach
        self._rows: dict[tuple[str, str], tuple] = {}    # the files that were there
        self._texts: dict[tuple[str, str], str] = {}
        self._site_facts: dict[str, tuple] = {}
        self.unsure = False
        if conn is None:
            return
        columns = ('SELECT source_id, size, mtime_ns, fingerprint, path, exists_on_disk '
                   'FROM source_files')
        rows = conn.execute(columns) if sids is None else _in_chunks(
            conn, columns + ' WHERE source_id IN ({})', set(sids))
        for sid, size, mtime_ns, fingerprint, path, on_disk in rows:
            fingerprint = fingerprint_of_today(fingerprint)
            self._had.setdefault((sid, size, mtime_ns), {})[path] = fingerprint
            if on_disk and sids is not None and path.replace('\\', '/').partition('/')[0] not in moved_roots:
                self._rows[sid, path] = size, mtime_ns, fingerprint
        if sids is None or reach is None:
            return
        self._site_facts = {sid: facts for sid, *facts in _in_chunks(
            conn, 'SELECT id, site_collection, site_subjects FROM sources WHERE id IN ({})', set(sids))}
        for sid, path in _in_chunks(conn, 'SELECT c0, c1 FROM transcripts_fts_content '
                                    'WHERE c0 IN ({})', set(sids)):
            if (path.replace('\\', '/').partition('/')[0] not in moved_roots
                    and not _reads(reach.place(path))):
                self._texts[sid, path] = conn.execute(
                    'SELECT c2 FROM transcripts_fts_content WHERE c0=? AND c1=?',
                    (sid, path)).fetchone()[0]

    def row_out_of_reach(self, sid: str, file_path: str) -> tuple | None:
        """(size, mtime_ns, fingerprint) to keep for a file that is not found
        because its folder is out of reach, or None."""
        if self._reach is None or not self._reach.hides(file_path):
            return None
        row = self._rows.get((sid, file_path))
        self.unsure = self.unsure or row is None
        return row

    def site_facts_out_of_reach(self, sid: str) -> tuple:
        """(site_collection, site_subjects) as the index has them, for a source
        whose site data is out of reach."""
        return tuple(self._site_facts.get(sid, (None, None)))

    def text_out_of_reach(self, sid: str, file_path: str, there: bool) -> str:
        """The text to keep for a transcript that is not found, or that is
        `there` and does not open; '' when it is gone, or nothing was kept."""
        if self._reach is None:
            return ''
        if there:
            self._reach.add(file_path)
        elif not self._reach.hides(file_path):
            return ''
        self.unsure = self.unsure or (sid, file_path) not in self._texts
        return self._texts.get((sid, file_path), '')

    @classmethod
    def of_index(cls, db_path: Path, reach: _Reach | None = None) -> _FiledFiles:
        """Everything the index at `db_path` keeps; nothing when it cannot be read or is older."""
        if db_path.is_file():
            try:
                conn = sqlite3.connect(str(db_path))
                try:
                    return cls(conn, reach=reach)
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        return cls(reach=reach)

    def facts(self, sid: str, alias: str, path: Path, seen: os.stat_result | None,
              listed: set[str]) -> tuple:
        """(size, mtime_ns, fingerprint) for the file's row (`alias`: its path in
        the record, `listed`: the paths of all files the record has now)."""
        if seen is None or not stat.S_ISREG(seen.st_mode):
            return None, None, None
        had = self._had.get((sid, seen.st_size, seen.st_mtime_ns), {})
        known = ([had[alias]] if alias in had
                 else [kept for was, kept in had.items() if was not in listed])
        fingerprint = known[0] if len(known) == 1 else None
        if len(known) != 1 and self._seconds_left[0] > 0 and path.suffix.lower() in PICTURE_SUFFIXES:
            began = time.monotonic()
            fingerprint = kept_fingerprint(path)
            self._seconds_left[0] -= time.monotonic() - began
        return seen.st_size, seen.st_mtime_ns, fingerprint


def fill_fingerprints(archive_root: Path, fha_config: dict, on_start=None,
                      seconds: float | None = None) -> int:
    """Read filed pictures that have no fingerprint in the index yet, for
    `_FILL_SECONDS` at most (or `seconds`), and return how many. What is left waits for the
    next run; meanwhile `_lib.HeldFiles` reads such a picture when its size
    fits. `on_start(how many are still to read)` is called first, if any are.

    Run after the index is done and the heavy-run lock is given back, so that
    he can go on working in another window. The index is opened only to save
    what was read, about once a second, and no other command waits longer.
    Ctrl+C ends it like a finished run: the index is complete without these."""
    db_path = archive_root / '.cache' / 'index.sqlite'
    read: list[tuple] = []
    done = 0

    def save() -> None:
        if read and db_path.is_file():
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn, conn:
                conn.executemany('UPDATE source_files SET fingerprint = ? WHERE rowid = ? AND path = ? '
                                 'AND size = ? AND mtime_ns = ?', read)
        read.clear()

    try:
        if not db_path.is_file():
            return 0
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
            rows = [row for row in conn.execute(
                'SELECT rowid, path, size, mtime_ns FROM source_files '
                'WHERE fingerprint IS NULL AND size IS NOT NULL ORDER BY path')
                if os.path.splitext(row[1])[1].lower() in PICTURE_SUFFIXES]
        if rows and on_start is not None:
            on_start(len(rows))
        now = time.monotonic()
        until = now + (_FILL_SECONDS if seconds is None else seconds)
        save_at = now + _FILL_SAVE_SECONDS
        for rowid, alias, size, mtime_ns in rows:
            if time.monotonic() > until:
                break
            path = resolve_path(alias, fha_config, archive_root)
            if _stat_key(path) != [mtime_ns, size]:
                continue            # not the file the index saw: the next update's to read
            fingerprint = kept_fingerprint(path)
            if fingerprint is None:
                continue
            read.append((fingerprint, rowid, alias, size, mtime_ns))
            done += 1
            if time.monotonic() > save_at:
                save()
                save_at = time.monotonic() + _FILL_SAVE_SECONDS
        save()
    except (sqlite3.Error, KeyboardInterrupt):
        pass        # the index itself is done, and works without these
    return done


def _note_loose_files(archive_root: Path, fha_config: dict) -> None:
    """Note the files in the folders of filed sources that no record lists, with
    their size, for `_lib.HeldFiles`: it does not open those folders, so a file
    he laid there by hand would not be found when a copy of it comes in.

    This lists the documents folder, so only a full rebuild and a look
    through every filed file (the nightly job's, or that of `fha report`) do
    it, never a quick update. It is
    a file beside the index, not a table in it: a quick update keeps every
    table as a rebuild would write it, and cannot know this."""
    documents = resolve_path('documents', fha_config, archive_root)
    out = loose_files_path(archive_root)
    loose: dict[str, int] = {}
    try:
        with contextlib.closing(sqlite3.connect(str(archive_root / '.cache' / 'index.sqlite'))) as conn:
            listed = {os.path.normcase(str(path).replace('\\', '/'))
                      for (path,) in conn.execute('SELECT path FROM source_files')}
        for here, folders, names in os.walk(documents):
            inside = Path(here).relative_to(documents).parts
            folders[:] = [f for f in folders if not f.startswith('.') and (inside or f != DOCUMENTS_SET_ASIDE_DIR)]
            if not any(documents_folder_sid(part) for part in inside):
                continue
            for name in names:
                alias = '/'.join(('documents', *inside, name))
                if name.startswith('.') or is_template_file(name) or os.path.normcase(alias) in listed:
                    continue
                seen = _stat_key(os.path.join(here, name))
                if seen is not None:
                    loose[alias] = seen[1]
        tmp = out.with_name(out.name + '.tmp')
        tmp.write_text(json.dumps(loose), encoding='utf-8')
        os.replace(tmp, out)
    except (OSError, ValueError, sqlite3.Error):
        pass        # the list stays as it was; the next rebuild writes it


def _text_keys(value: object) -> object:
    """`value` with every key a word, all the way down. YAML reads the line
    `- 1920-05-01: front.jpg` as a map whose key is a date, and JSON refuses
    to write one: a slip in one `files:` line must not stop the whole index."""
    if isinstance(value, dict):
        return {str(key): _text_keys(inner) for key, inner in value.items()}
    if isinstance(value, list):
        return [_text_keys(inner) for inner in value]
    return value


def _index_source(
    conn: sqlite3.Connection,
    path: Path,
    archive_root: Path,
    fha_config: dict,
    alias_map: dict[str, str] | None = None,
    on_parse_error=None,
    on_decode_error=None,
    rec: dict | None = None,
    survivors: dict[str, str] | None = None,
    text_stats: dict | None = None,
    on_text_warning=None,
    rec_stat: tuple[int, int] | None = None,
    texts: dict[Path, str] | None = None,
    taken: list[tuple[int, str, str]] | None = None,
    filed: _FiledFiles | None = None,
) -> None:
    """Index one source markdown file.

    `taken` is a quick update's: see `_note_if_taken`. `filed` has what the
    index kept of the source's files until now.

    `texts`, when given, keeps the file's text for the full build's citation
    scan (`_index_citations`), so it is not opened a second time.

    `text_stats`, when given, collects each transcript's time and size,
    taken before its text is read (`refresh_index` compares them later).
    `on_text_warning` is told of each warning this prints about a
    transcript, so the index remembers a rebuild would print it again.

    `survivors` ({merged P-id: survivor}, `_merge_survivors`) is applied to
    every person this source names - its claims' `persons:`/`roles:` and its
    frontmatter `people:` - so a record filed against a duplicate before the
    merge counts for the survivor in every timeline, tree edge, page and
    export that reads these rows (SPEC §9). The file itself is untouched;
    lint's W107 lists the old reference for gradual cleanup.

    `alias_map`, when supplied, resolves name-first frontmatter link fields
    (`people:`/`places:`) - e.g. `people: ["[[Ken Smith]]"]` → the matching
    P-id. Without it the fields are read the legacy bare-ID way, so this stays
    callable for the incremental and test paths that pass no map.

    `on_parse_error`, when supplied, is the build's shared recorder (see
    `_parse_error_recorder`).  This is the seam #62 was about: `read_record`
    reports a malformed `## Claims` block through `parse_errors` and hands back
    `claims: []`, so without this call the block is dropped and the build says
    nothing.  Optional for the same reason as `alias_map`.

    `on_decode_error` is the same seam one step earlier: a source file whose
    bytes will not decode as UTF-8 is skipped and reported, never indexed as
    an empty source (#68) - see `_index_person` for the full note.

    `rec`, when supplied, is an ALREADY-PARSED `read_record(path, ...)`
    result, used as-is instead of reading `path` again. `upsert_source`
    (audit finding) used to read and UTF-8-decode this same file TWICE per
    call - once via `read_text_or_report`, purely to check decodability
    before its deletes, discarding the text, and again right here via a
    fresh `read_record` - so it now does that one read itself and threads
    the parse through. The full-build path passes nothing, reading the file
    itself here exactly as before. `rec_stat` is the file's time and size
    taken before that read, which the `record_privacy` row needs
    (`_privacy_row`).
    """
    if is_template_file(path):
        return   # `_TEMPLATE.*` is a teaching template, not a record
    _index_privacy_facts(conn, path, archive_root)
    # The time and size before the read, for `_privacy_row`: the caller's
    # `rec_stat` with its `rec` (without one its row reads the file afresh).
    stat_key = rec_stat
    if rec is None:
        stat_key = privacy_stat_key(path)
        rec = read_record(path, on_decode_error=on_decode_error, keep_text=texts)
    privacy_row = _privacy_row(path, archive_root, stat_key, rec)
    if rec['undecodable']:
        return   # nothing was read; the build reports it (#68)
    meta = rec['meta']

    sid = normalize_id(str(meta.get('id', '')))

    # Before the early return below, so a source whose FRONTMATTER failed (and
    # is therefore about to vanish whole) is reported too, not just one whose
    # claims failed. Which of those two happened decides the phrase.
    if rec['parse_errors'] and on_parse_error is not None:
        lost = _LOST_CLAIMS if sid.startswith('s-') else _LOST_SOURCE
        for code, detail in rec['parse_errors']:
            on_parse_error(path, code, detail, lost)
    _report_field_errors(path, rec['field_errors'], on_parse_error)

    if not sid or not sid.startswith('s-'):
        return

    title = optional_scalar(meta.get('title')) or ''
    source_type = optional_scalar(meta.get('source_type')) or ''
    # source_date: is written on nearly every source but is not itself
    # required (an undated artifact is legitimate), and a bare `source_date:`
    # line parses as YAML null the same as any other optional field - so this
    # goes through `optional_scalar` rather than a plain `str(...get(k,''))`,
    # matching `claims.date_edtf` below and keeping a blank line from landing
    # as the literal text 'None' (rendered on the source page as a date, or
    # fed into `edtf_bounds` as an unparseable "date").
    date_edtf = optional_scalar(meta.get('source_date'))
    mn, mx = edtf_bounds_or_blank(date_edtf)
    # Any truthy `restricted:` - including the typed values `dna`/`by-request`,
    # the strongest markers - stores 1, so every SQL prefilter built on this
    # column excludes them. The narrow `in (True, 'true')` idiom used here
    # before flattened typed values to 0 (unrestricted).
    restricted = 1 if _is_restricted_value(meta.get('restricted')) else 0
    # Three-state on purpose: exporters distinguish "explicitly not publishable"
    # from "unset". 1 = rights.publication_ok true; 0 = explicit false; NULL =
    # absent (publishable by default). The redaction predicate consumers share
    # is COALESCE(publication_ok, 1) = 0 (gedcom, wikitree, site), which only
    # fires on a stored 0 - so a false MUST be stored as 0, not folded to NULL.
    pub_ok = publication_marker(meta)
    pub_ok = None if pub_ok is None else int(pub_ok)

    original = source_original(meta)
    _note_if_taken(conn, taken, 0, f'two source records share the id {sid}',
                   'SELECT 1 FROM sources WHERE id=? AND path != ?',
                   (sid, str(path.relative_to(archive_root))))
    conn.execute(
        '''INSERT OR REPLACE INTO sources
           (id, title, source_type, date_edtf, date_min, date_max,
            repository, restricted, source_class, publication_ok,
            status, superseded_by, path, display_title, display_note,
            needs_info, original, files)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (
            sid, title, source_type, date_edtf, mn, mx,
            # repository:/source_class: are both optional (SPEC §14) - blank
            # must land as '', not the literal text 'None'.
            str(meta.get('repository') or ''),
            restricted,
            str(meta.get('source_class') or ''),
            pub_ok,
            # status: defaults to 'active' the same way persons.status does
            # (merged/superseded are the other legal values) - a blank line
            # must fall back the same way an omitted key does.
            str(meta.get('status') or 'active'),
            _optional_id_ref(meta.get('superseded_by')),
            str(path.relative_to(archive_root)),
            source_display_title(meta),
            source_display_note(meta),
            source_needs_details(meta, rec['claims']),
            json.dumps(original, ensure_ascii=False) if original else None,
            json.dumps(_text_keys(meta['files']), ensure_ascii=False, default=str)
            if isinstance(meta.get('files'), list) else None,
        ),
    )
    # The privacy readers skip a source the `restricted` column already
    # withholds, so only the others need their markers kept.
    if not restricted:
        _index_privacy_facts(conn, path, archive_root, privacy_row)

    # Register the source's own resolution surface: the S-id (so `[[S-…]]`
    # resolves) plus any hand-typed `aliases:` stems (`grandmas-album`).
    _insert_record_aliases(
        conn, sid,
        stems=tuple(str(a) for a in name_items(meta.get('aliases'))),
    )

    # People listed on the source - the human graph surface (frontmatter
    # cross-links). Entries may be bare P-ids or name-first `[[Ken Smith]]`
    # links; resolve each to a canonical P-id via the alias map.
    #
    # Every name and id asked from here on is noted (`names_in_sources`).
    asked: set[str] = set()
    alias_map = NotingNames(alias_map, asked)
    survivors = NotingNames(survivors, asked)
    for pid in dict.fromkeys(survivors.get(p, p)
                             for p in _resolve_link_field(meta.get('people'), alias_map)):
        conn.execute(
            'INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
            (sid, pid),
        )

    # Whom `people:` leaves open: a name that two people go by.
    open_names = [('', name, None, 0)
                  for name in dict.fromkeys(_open_names(meta.get('people'), alias_map))]

    # Places the source involves - optional location half of the graph surface.
    for lid in _resolve_link_field(meta.get('places'), alias_map):
        conn.execute(
            'INSERT INTO source_places(source_id, place_id) VALUES (?,?)',
            (sid, lid),
        )

    # Other copies of the same record (SPEC Appendix A.6), as written: a
    # merged-away id is read through the aliases by whoever joins the groups,
    # so these rows depend on this file alone.
    for other in source_copy_of(meta)[0]:
        conn.execute('INSERT INTO source_copies(source_id, copy_of) VALUES (?,?)',
                     (sid, other))

    # How the record prints each person's name (SPEC §14). The person is
    # resolved the way `people:` is, merges followed: an id is kept even when
    # no person has it, and a name the alias map does not know draws no row
    # (lint's W216 names both).
    for position, entry in enumerate(source_named_as(meta)[0]):
        pids = [p for p in _resolve_link_field(entry['person'], alias_map)
                if id_type_of(p) == 'P']
        if not pids:
            continue
        conn.execute(
            'INSERT INTO source_named_as(source_id, person_id, position, as_written, '
            'identified_by) VALUES (?,?,?,?,?)',
            (sid, survivors.get(pids[0], pids[0]), position, entry['as_written'] or None,
             '\n'.join(entry['identified_by_shown']) or None))

    # File inventory. The main file (SPEC §14 `is_primary: true`) is flagged
    # so the site and the workbench open it first.
    files_list = meta.get('files') if isinstance(meta.get('files'), list) else []
    main_entry = main_files_entry(files_list)
    listed = {str(f.get('file', '')) for f in files_list if isinstance(f, dict)}
    site_data_away = False
    for f in files_list:
        if not isinstance(f, dict):
            continue
        file_path = str(f.get('file', ''))
        # A bare `role:` line still parses as null - and `role` is rendered
        # straight onto the source page (`site._role_note`), so a blank line
        # here would show the literal text 'role: None' rather than omitting
        # the label the way a truly-absent role already does.
        role = files_entry_role(f)
        is_main = 1 if f is main_entry else 0
        # `copy: b`/`c`/`d` distinguishes same-day (or same-bundle, #123)
        # file variants (which print a file is), so the column must carry
        # whatever the record actually wrote, not a blanket NULL. `optional_scalar`
        # treats a bare `copy:` (explicit YAML null) the same as an omitted
        # key - both NULL, never the literal text 'None' a plain `str()`
        # would otherwise produce.
        copy_letter = optional_scalar(f.get('copy'))
        # `date:` (SPEC §14, #123) is this file's own EDTF date, distinct
        # from the source's own `source_date:` - for a source that legitimately
        # bundles files from different dates. Stored raw, same discipline as
        # `copy_letter` above and as `claims.date_edtf` (index.py's claim
        # INSERT below): the string the record wrote, unparsed/unvalidated
        # beyond what already happens elsewhere, NULL when the entry carries
        # no `date:` of its own - and, via `optional_scalar`, NULL rather
        # than the literal text 'None' when the entry writes a bare `date:`
        # with nothing after the colon (Codex review on PR #149).
        file_date_edtf = optional_scalar(f.get('date'))
        derived = 1 if f.get('derived') in (True, 'true') else 0
        # original_filename: is normally machine-written (`fha process`
        # records it before renaming a documents-root file), but a hand-edit
        # can still blank the line - same hazard, same fix, as every other
        # optional field in this loop.
        orig_name = optional_scalar(f.get('original_filename'))
        # status: (SPEC §14) "omitted means present" - a `missing`/
        # `missing-fixture` marker is the only thing this field is for. It is
        # computed here but not currently written to any column (source_files
        # has no `status` field yet - see TOOLING §2); left as dead code
        # rather than wired up, since giving it a real destination is a
        # separate design decision, not this bug fix's scope.
        file_status = str(f.get('status', ''))

        filed = filed or _FiledFiles()
        resolved = resolve_path(file_path, fha_config, archive_root)
        # In working-copy mode assets are assumed present on the main machine;
        # store NULL rather than 0 so callers know "unknown" vs "absent".
        try:
            seen = None if is_working_copy(archive_root) else os.stat(resolved)
            exists = None if seen is None else 1
        except (OSError, ValueError):
            seen, exists = None, 0
        facts = filed.facts(sid, file_path, resolved, seen, listed)
        if exists == 0:
            # On a drive that is away it is not gone: it keeps its row.
            kept = filed.row_out_of_reach(sid, file_path)
            if kept is not None:
                exists, facts = 1, kept
                site_data_away = site_data_away or 'site-data' in role

        conn.execute(
            '''INSERT INTO source_files
               (source_id, path, role, copy, derived, original_filename,
                date_edtf, exists_on_disk, in_inventory, is_primary,
                size, mtime_ns, fingerprint)
               VALUES (?,?,?,?,?,?,?,?,1,?,?,?,?)''',
            (sid, file_path, role, copy_letter, derived, orig_name,
             file_date_edtf, exists, is_main, *facts),
        )

        # Text companion (role: transcript / transcription / extracted-text):
        # feed its body into transcripts_fts so JSON/workbench search reaches
        # inside what the evidence actually says. `fha source extract`'s success
        # message promises `fha index` makes its dump searchable, and this is
        # where that promise is kept - but a transcript written by any other
        # means is the same kind of text and earns the same treatment, which is
        # the whole point of #46: an archive can hold a full transcript of a
        # scan and still answer a search as though the scan were mute. This runs
        # inside _index_source, which BOTH build_index and upsert_source call,
        # so full-rebuild and incremental stay symmetric (upsert drops this
        # source's transcripts_fts rows first). Guarded on the file being on
        # disk: a working copy that never synced the companion simply has
        # nothing to read, and skipping is the graceful answer - a full build on
        # the main archive fills it in.
        suffix = Path(file_path.replace('\\', '/')).suffix.lower()
        is_text = (role.strip().lower() in TEXT_COMPANION_ROLES
                   and suffix in TRANSCRIPT_TEXT_SUFFIXES)
        if is_text and text_stats is not None:
            # Before the read: a correction saved while this runs then
            # reads as changed next time, not as already read.
            text_stats[f'{sid}\n{file_path}'] = _stat_key(resolved)
        if is_text:
            try:
                dump_text = resolved.read_text(encoding='utf-8')
            except (FileNotFoundError, NotADirectoryError):
                dump_text = filed.text_out_of_reach(sid, file_path, there=False)
            except OSError:
                # It will not open, or its folder will not. No time and size are
                # kept for it, so the next look reads it again.
                dump_text = filed.text_out_of_reach(sid, file_path, there=os.path.isfile(resolved))
                if text_stats is not None and not os.path.isdir(resolved):
                    text_stats[f'{sid}\n{file_path}'] = None
            except UnicodeDecodeError:
                # A hand-edited or corrupted companion that is not valid UTF-8 must
                # NOT abort the whole build. UnicodeDecodeError is a ValueError, not
                # an OSError, so without this it escapes here, and no full rebuild
                # could finish while the file is there. Skip the malformed dump
                # with a named warning - the rest of the source still indexes.
                warning = (f'WARNING: {file_path} is not valid UTF-8 and was skipped '
                           'for transcript search - re-save it as UTF-8, then re-run '
                           '`fha index`.')
                print(warning, file=sys.stderr)
                if on_text_warning is not None:
                    on_text_warning(warning)
                dump_text = ''
            except ValueError:
                dump_text = ''       # no file can have that name
            if dump_text.strip():
                conn.execute(
                    'INSERT INTO transcripts_fts(source_id, path, content) '
                    'VALUES (?,?,?)',
                    (sid, file_path, dump_text),
                )

    # The website record it was captured from, read from its site data. With
    # that on a drive that is away, what the index had stays.
    if site_data_away:
        site_facts = filed.site_facts_out_of_reach(sid)
    else:
        read = site_data_reader(archive_root, fha_config)
        found = source_site_collection(meta, read)
        subjects = source_record_subjects(meta, read) if found else set()
        site_facts = (':'.join(found), json.dumps(
            sorted(subjects, key=lambda one: (one[0], -1 if one[1] is None else one[1])),
            ensure_ascii=False)) if subjects else (None, None)
    if site_facts[0]:
        conn.execute('UPDATE sources SET site_collection=?, site_subjects=? WHERE id=?', (*site_facts, sid))

    # Claims
    for claim in rec['claims']:
        if not isinstance(claim, dict):
            continue
        cid = normalize_id(str(claim.get('id', '')))
        if not cid or not cid.startswith('c-'):
            continue

        # date: (SPEC §8.4) is "EDTF; omit only if truly undatable" - an
        # explicitly optional field, and a bare `date:` line parses as YAML
        # null exactly like every other optional scalar here.
        # `optional_scalar` keeps that NULL rather than feeding the literal
        # text 'None' into `edtf_bounds` (which would silently treat it as
        # an unparseable date) or into `claims.date_edtf` (rendered on the
        # claim as though it were a real, if odd, date).
        claim_date = optional_scalar(claim.get('date'))
        # A season (`1880-21`) or a day no calendar has (`0001-02-29`) once
        # stopped the whole index (#506). It now files with the undated
        # claims, its text kept, and lint E014 names it.
        cmn, cmx = edtf_bounds_or_blank(claim_date)
        negated = 1 if claim.get('negated') in (True, 'true') else 0
        # place: gets the same tolerance as persons: - a wrapped `[[L-…]]` or an
        # unambiguous registered place name resolves; free text stays out of
        # place_id (it lives in place_text) instead of being stored as garbage.
        place_id_raw = resolve_typed_ref(claim.get('place'), alias_map, want='L')

        # Every field below is explicitly optional (SPEC §8.4's "other
        # optional fields, present only when used" block). All of them used
        # to read `str(claim.get(key, '')) or None` - which looks like it
        # guards the blank-line case but does not: `str()` runs on the raw
        # `.get()` result BEFORE the `or`, so a bare `key:` line (YAML null,
        # key present) becomes the STRING 'None' first, and `'None' or None`
        # stays 'None' - a non-empty string is truthy, so the `or None` never
        # fires. `optional_scalar` fixes the order (checks for None before
        # any `str()` conversion), so both the omitted-key and explicit-null
        # forms land as SQL NULL, never the literal word 'None' rendered on
        # a claim as though it were a real confidence/evidence/note/etc.
        subtype = optional_scalar(claim.get('subtype'))
        place_text = optional_scalar(claim.get('place_text'))
        reviewed = optional_scalar(claim.get('reviewed'))
        confidence = optional_scalar(claim.get('confidence'))
        information = optional_scalar(claim.get('information'))
        evidence = optional_scalar(claim.get('evidence'))
        anchor = optional_scalar(claim.get('anchor'))
        # hypothesis: is a back-pointer id (SPEC §8.4), not free text, so it
        # goes through `_optional_id_ref` (optional_scalar + normalize_id)
        # like `merged_into:`/`superseded_by:` above.
        hypothesis_id = _optional_id_ref(claim.get('hypothesis'))
        notes = optional_scalar(claim.get('notes'))
        value_org = optional_scalar(claim.get('value_org'))
        reviewed_by = optional_scalar(claim.get('reviewed_by'))

        _note_if_taken(conn, taken, 1, f'two source records hold the claim id {cid}',
                       'SELECT 1 FROM claims WHERE id=? AND source_id != ?', (cid, sid))
        conn.execute(
            '''INSERT OR REPLACE INTO claims
               (id, source_id, type, subtype, date_edtf, date_min, date_max,
                place_id, place_text, value, status, reviewed, confidence,
                information, evidence, anchor, hypothesis, negated, notes, value_org,
                reviewed_by)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (
                cid, sid,
                optional_scalar(claim.get('type')) or '',
                subtype,
                claim_date, cmn, cmx,
                place_id_raw,
                place_text,
                optional_scalar(claim.get('value')) or '',
                claim_status(claim),
                reviewed,
                confidence,
                information,
                evidence,
                anchor,
                hypothesis_id,
                negated,
                notes,
                value_org,
                reviewed_by,
            ),
        )

        # claim_persons - entries may be bare P-ids, wrapped `[[P-…|Name]]`
        # links, or `[[Name]]` links (the quickstart's hand-authored form).
        # Each resolves via _lib.resolve_typed_ref; an unresolvable name is an
        # inert note-link and draws no row (TOOLING §3 E004). link_field_refs
        # also flattens the nested-list shape an unquoted `[[Name]]` parses to.
        roles_map = claim.get('roles') or {}
        resolved_roles: list[tuple[str, set[str]]] = []
        if isinstance(roles_map, dict):
            # Pre-resolve roles values once so `roles: {child: "[[Sam Rivera]]"}`
            # matches the same resolved P-id its persons: entry produces.
            for role_name, role_val in roles_map.items():
                role_pids = {
                    survivors.get(rid, rid) for r in link_field_refs(role_val)
                    for rid in [resolve_typed_ref(r, alias_map, want='P')]
                    if rid
                }
                resolved_roles.append((str(role_name), role_pids))

        # One row per PERSON, at the first place they are named: a claim
        # naming both a tombstone and its survivor (or one person by ID and
        # by name) is still one person, and two rows made `fha find` count
        # the claim twice for him (#304 review).
        written: set[str] = set()
        for pos, p_raw in enumerate(link_field_refs(claim.get('persons'))):
            ppid = resolve_typed_ref(p_raw, alias_map, want='P')
            if not ppid:
                continue   # inert note-link: unknown/ambiguous name, no garbage row
            ppid = survivors.get(ppid, ppid)
            if ppid in written:
                continue
            written.add(ppid)
            # Every role this person carries, not just the first one listed:
            # the mother who was also the informant is a parent too (#266).
            role = join_claim_roles(rn for rn, pids in resolved_roles if ppid in pids)
            conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, ppid, pos, role),
            )
        # Anyone `roles:` names whom `persons:` leaves out: no row above, so
        # nothing derives from them, but the record still names them.
        for rpid in sorted({p for _rn, pids in resolved_roles for p in pids} - written):
            conn.execute(
                'INSERT INTO claim_role_people(claim_id, person_id, role) VALUES (?,?,?)',
                (cid, rpid, join_claim_roles(rn for rn, pids in resolved_roles if rpid in pids)),
            )

        # The names nobody could be found for, each with its part when `roles:`
        # gives the same name one.
        open_roles: dict[str, list[str]] = {}
        for role_name, role_val in (roles_map.items() if isinstance(roles_map, dict) else ()):
            for name in _open_names(role_val, alias_map):
                open_roles.setdefault(name, []).append(str(role_name))
        in_persons = _open_names(claim.get('persons'), alias_map)
        for name in dict.fromkeys([*in_persons, *open_roles]):
            parts = open_roles.get(name, ())
            open_names.append((cid, name, join_claim_roles(parts),
                               int(name not in in_persons and len(parts) == 1)))

        # claim_links - targets are C-ids, possibly wrapped (`[[C-…]]`).
        # ID-shaped only, deliberately: the claim-time alias map carries only
        # person/place targets (the _resolve_map_from_aliases equivalence
        # contract), so it could never resolve a name to a C-id anyway - a
        # name here would land on a person and store a cross-type edge.
        # Lint's E004 handles name targets per the inert-note-link contract.
        for link_type in ('corroborates', 'contradicts'):
            for t in link_field_refs(claim.get(link_type)):
                tid = resolve_typed_ref(t, alias_map=None)
                if tid:
                    conn.execute(
                        'INSERT INTO claim_links(claim_id, rel, target_id) VALUES (?,?,?)',
                        (cid, link_type, tid),
                    )

    conn.executemany('INSERT INTO open_names(source_id, claim_id, name, role, in_roles) VALUES (?,?,?,?,?)',
                     [(sid, *row) for row in open_names])

    # OR IGNORE: two files may hold one id until the owner sorts it out.
    conn.executemany('INSERT OR IGNORE INTO names_in_sources(name, source_id) VALUES (?,?)',
                     [(name, sid) for name in sorted(asked)])

    # FTS index body
    body = rec['body']
    if body.strip():
        conn.execute(
            'INSERT INTO notes_fts(path, content) VALUES (?,?)',
            (str(path.relative_to(archive_root)), body),
        )


def _index_notes(conn: sqlite3.Connection, archive_root: Path, on_error=None,
                 on_decode_error=None) -> None:
    """Index notes files for FTS.

    `on_error` is the build's shared unreadable-folder recorder (see
    `build_index`): notes_fts is dropped and rewritten on every build, so a
    notes subfolder that will not list silently takes its research out of
    `fha find --text` with nothing said.
    """
    notes_dir = archive_root / 'notes'
    if not notes_dir.exists():
        return
    for path in walk_files(notes_dir, suffix='.md', on_error=on_error):
        try:
            content = path.read_text(encoding='utf-8')
        except OSError:
            continue
        except UnicodeDecodeError:
            # A note saved in the machine's own codepage rather than UTF-8 -
            # cp1252 is what a Windows editor writes by default, and the names
            # this archive is full of (Krakow, Muller, nee) are exactly the
            # characters that differ. Left uncaught this raised straight out of
            # build_index and took the WHOLE index down: nothing indexed at
            # all, a traceback for an answer. UnicodeDecodeError is a
            # ValueError, not an OSError, so the guard above never saw it -
            # which is why the sibling read at `dump_text` catches it by name
            # and these three did not.
            if on_decode_error is not None:
                on_decode_error(path)
            continue
        conn.execute(
            'INSERT INTO notes_fts(path, content) VALUES (?,?)',
            (str(path.relative_to(archive_root)), content),
        )
    _index_notes_questions_and_log(conn, archive_root, on_decode_error)


def _index_notes_questions_and_log(conn: sqlite3.Connection, archive_root: Path,
                                   on_decode_error=None) -> None:
    """notes/questions.md → hypotheses, notes/research-log.md → search_log.

    Split out of `_index_notes` so a targeted update that touches any note
    re-reads these two files the same way a full rebuild does."""
    notes_dir = archive_root / 'notes'
    # notes/questions.md (SPEC §17): questions spanning people, with their
    # working answers. No owning person - the people come from `refs:`.
    questions_path = notes_dir / 'questions.md'
    if questions_path.exists():
        try:
            qtext = questions_path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            qtext = None   # the notes_fts pass above already reported it
        if qtext:
            _index_question_working_answers(conn, qtext, None, 'notes/questions.md')

    # notes/research-log.md (SPEC §16): multi-person/locality searches log
    # here with the same field shape as a research file's ## Research Log,
    # but no implicit person_id (it isn't person-scoped) - picked up only
    # when an entry explicitly names one.
    research_log_path = notes_dir / 'research-log.md'
    if research_log_path.exists():
        try:
            content = research_log_path.read_text(encoding='utf-8')
        except OSError:
            content = ''
        except UnicodeDecodeError:
            # Same class as the per-note read above; the research log is one
            # file, so losing it silently loses every search ever logged there.
            if on_decode_error is not None:
                on_decode_error(research_log_path)
            content = ''
        if content.strip():
            rel_path = str(research_log_path.relative_to(archive_root))
            _index_research_log_block(conn, content, None, rel_path, whole_file=True)


def _index_place_pages(conn: sqlite3.Connection, archive_root: Path,
                       on_decode_error=None) -> int:
    """places/ pages → notes_fts (SPEC §15): the owner's title and sections,
    so `fha find --text "depot clock"` finds the Fairview page. The facts,
    the three lists the tools keep, the purpose block and the `*(none yet)*`
    of an empty section are left out (`_lib.place_page_search_text`), so a
    word that is only in a list never makes the page a hit. A generated
    place note is not a page and is not read. Returns the pages read."""
    count = 0
    for path in place_page_files(archive_root):
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            # Saved as cp1252 by a Windows editor: the build names it with
            # the re-save fix, as it does an undecodable note, rather than
            # let his page drop out of search without a word.
            if on_decode_error is not None:
                on_decode_error(path)
            continue
        except OSError:
            continue    # lint names a file it cannot read
        if not is_place_page(path, text):
            continue
        count += 1
        search = place_page_search_text(text)
        if search:
            conn.execute('INSERT INTO notes_fts(path, content) VALUES (?,?)',
                         (str(path.relative_to(archive_root)), search))
    return count


def _index_capture_log(conn: sqlite3.Connection, archive_root: Path,
                       on_decode_error=None) -> None:
    """Read the old capture log into search_log.

    `fha capture` now logs each capture in `notes/research-log.md` (read by
    `_index_notes`). Archives from before that still hold earlier captures as
    JSON lines in `notes/capture-log.jsonl`; nothing writes that file any
    more, but a full rebuild empties search_log (`_get_db`), so it is
    replayed here or those searches would drop out of "already searched".
    The index never moves or rewrites it - it is the human's record.
    A file that is not UTF-8 is the ONLY record of the captures in it
    (a full rebuild empties search_log and this replays it), so it
    is named through `on_decode_error` rather than decoded away in silence.
    """
    lines = read_capture_log_lines(archive_root, on_decode_error)
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        conn.execute(
            '''INSERT INTO search_log
               (date, person_id, question, repository, collection, terms, result, source_id, path)
               VALUES (?,?,?,?,?,?,?,?,?)''',
            (
                entry.get('date', ''), None, entry.get('question', ''),
                entry.get('repository', ''), entry.get('collection', ''),
                entry.get('terms', ''), entry.get('result', ''), None,
                entry.get('path', ''),
            ),
        )


_LOST_EVENT = (
    'this event could not be read, so it is not in the index - it will not '
    'appear in `fha find`, and a shared site or packet leaves it out whole '
    'until the file is fixed'
)


class _KnownIds:
    """`rid in known`: whether the index holds a person, source, claim or
    place with that id, asked one id at a time."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def __contains__(self, rid: str) -> bool:
        return any(self._conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (rid,)).fetchone()
                   for table in ('persons', 'sources', 'claims', 'places'))


def _index_events(
    conn: sqlite3.Connection,
    archive_root: Path,
    on_error=None,
    on_parse_error=None,
    on_decode_error=None,
) -> int:
    """events/*.md -> events, event_people, event_sources, event_claims (SPEC §15a).

    So that `fha find` shows the Hartley-Cole wedding with everyone in it,
    each event's links resolve through `_lib.resolve_event_links`, the reader
    lint and every later surface share: a merged person lands on the
    survivor, a source merged away on the kept record (SPEC §9), and a link
    to nothing draws no row (lint W176 names it). The people named on each
    member claim and the source holding it are added as `derived` rows; the
    event file itself is never written.

    Runs after sources, so the claims and the full alias map are in place.
    Returns the number of event files read. A file that will not read is
    reported through `on_parse_error` (or `on_decode_error`) and gets no row.
    """
    alias_map = AliasLookup(conn)
    survivors = _merge_survivors(conn)
    known = _KnownIds(conn)

    # Every event's links are resolved before the first event is written: an
    # event's own `aliases:` go into the same table of names, and one called
    # "Susan Cole" must not hide the person from the events after it.
    events = [(event, resolve_event_links(event, known, alias_map, survivors)
               if event.readable else None)
              for event in read_events(archive_root, on_error=on_error,
                                       on_decode_error=on_decode_error)]
    count = 0
    seen: set[str] = set()
    for event, links in events:
        count += 1
        if not event.readable:
            if on_parse_error is not None and event.reason != 'the file is not saved as UTF-8 text':
                on_parse_error(event.path, 'W175', event.reason, _LOST_EVENT)
            continue
        _report_field_errors(event.path, event.field_errors, on_parse_error, code='W175')
        eid = event.id
        if id_type_of(eid) != 'E' or eid in seen:
            continue   # no usable e-id, or a second file with the same one: lint W175
        seen.add(eid)
        date_edtf = event.date
        dmin, dmax = edtf_bounds_or_blank(date_edtf)
        rel = str(event.path.relative_to(archive_root))
        # A subject that names no person keeps the event off shared output
        # (SPEC §21a); keep it, so `fha find` can say who is missing.
        unresolved_subjects = '\n'.join(
            raw for field, raw in links.unresolved if field == 'subjects') or None
        conn.execute(
            '''INSERT OR REPLACE INTO events
               (id, title, kind, date_edtf, date_min, date_max, place_id,
                subjects, unresolved_subjects, restricted, restricted_marker,
                created, story, path)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (eid, event.title, event.kind or None, date_edtf, dmin, dmax, links.place,
             event.subjects_form, unresolved_subjects,
             1 if event.is_restricted else 0,
             str(event.restricted) if event.is_restricted else None,
             event.created, event.story or None, rel),
        )
        _insert_record_aliases(
            conn, eid, stems=tuple(str(a) for a in name_items(event.meta.get('aliases'))
                                   if not isinstance(a, (list, dict))))

        people: dict[str, tuple[str, int]] = {}
        for pid in links.subjects:
            people[pid] = ('subject', 0)
        for pid in links.people:
            people.setdefault(pid, ('attendee', 0))
        sources: dict[str, int] = {sid: 0 for sid in links.sources}
        for cid in links.claims:
            conn.execute('INSERT INTO event_claims(event_id, claim_id) VALUES (?,?)',
                         (eid, cid))
            row = conn.execute('SELECT source_id FROM claims WHERE id = ?', (cid,)).fetchone()
            if row and row[0]:
                sources.setdefault(normalize_id(str(row[0])), 1)
            for (pid,) in conn.execute(
                    'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position',
                    (cid,)):
                people.setdefault(pid, ('attendee', 1))
        for pid, (role, derived) in people.items():
            conn.execute(
                'INSERT INTO event_people(event_id, person_id, role, derived) VALUES (?,?,?,?)',
                (eid, pid, role, derived))
        for sid, derived in sources.items():
            conn.execute(
                'INSERT INTO event_sources(event_id, source_id, derived) VALUES (?,?,?)',
                (eid, sid, derived))
        # The title, story and notes join `fha find --text`, like a source's
        # title and body: an owner types "Hartley-Cole wedding" to find it.
        search_text = '\n\n'.join(t for t in (event.title, event.body.strip()) if t)
        if search_text:
            conn.execute('INSERT INTO notes_fts(path, content) VALUES (?,?)',
                         (rel, search_text))
    return count


def _clear_event_rows(conn: sqlite3.Connection) -> None:
    """Drop every event row (and each event's search text and aliases), so
    `upsert_source` can re-read the events after a source's claims change:
    a member claim that now names another person must show on the event at
    once, as it would after a full rebuild."""
    for (path,) in conn.execute('SELECT path FROM events').fetchall():
        delete_fts_rows(conn, 'notes_fts', path)
    # GLOB, not LIKE: LIKE ignores letter case, so it cannot use the lookup.
    conn.execute("DELETE FROM aliases WHERE canonical_id GLOB 'e-*'")
    for table in ('events', 'event_people', 'event_sources', 'event_claims'):
        conn.execute(f'DELETE FROM {table}')


# The most record text a full build keeps in memory, in characters. Reading
# every record of a test archive of 7,500 sources came to under 70 MB.
_KEPT_TEXT_LIMIT = 100_000_000


class _KeptTexts(dict):
    """{record file: its text}, up to `_KEPT_TEXT_LIMIT` characters in all. A
    text that would go over is not kept, and the citation scan opens that
    file again."""

    def __init__(self) -> None:
        super().__init__()
        self._room = _KEPT_TEXT_LIMIT

    def __setitem__(self, path: Path, text: str) -> None:
        if len(text) <= self._room:
            self._room -= len(text)
            super().__setitem__(path, text)


def _index_citations(
    conn: sqlite3.Connection,
    archive_root: Path,
    alias_map: dict[str, str] | None = None,
    on_error=None,
    texts: dict[Path, str] | None = None,
) -> None:
    """Scan all .md files for citation tokens and record the RESOLVED canonical ID.

    Two kinds of token are picked up:
      - ID tokens (`[[S-…]]`, legacy `[S-…]`) - stored as their own lowercased ID,
        exactly as before. Dangling IDs are still recorded; lint flags them.
      - name/stem wikilinks (`[[grandmas-album]]`, `[[Ken Smith]]`) - stored as
        the record's ID *only when* `alias_map` resolves them, so a stem citation
        is ID-uniform with an ID citation. An unresolved name link is inert (it's
        an ordinary Obsidian note-link, not a citation) and recorded nowhere.

    As a side effect, a cited `[[C-…]]` registers that C-id as an alias of its
    owning source - the on-demand C-id aliasing (added only when the citation
    actually exists, so a 60-claim interview carries no dead weight).

    `on_error` is the build's shared unreadable-folder recorder: the citations
    table is rebuilt from nothing each time, so a folder that will not list
    drops every `[[S-…]]` written inside it and `fha find --related` quietly
    shows fewer connections than the archive really holds.

    `texts` holds the record files this build has already read: those are
    scanned from memory and let go. Opening every person and source file a
    second time was a third of a full rebuild's wait on a busy disk.
    """
    texts = {} if texts is None else texts
    # archive_root/out/ is fha packet's default, gitignored output directory
    # (TOOLING §8) - disposable export copies, not archive truth, so they
    # must not become citation sites in the index. Only the root-level out/
    # is skipped - a record tree's own 'out' subdirectory (sources/out/, …)
    # is real archive content and must still be scanned.
    packet_out_root = archive_root / 'out'
    cited_cids: set[str] = set()
    pages = set(place_page_files(archive_root))
    # `set-aside/` holds the records the owner set aside (SPEC §9): out of
    # the archive, so their links are not citations either (TOOLING §3g).
    for path in walk_files(archive_root, suffix='.md', on_error=on_error,
                           skip_top=(SET_ASIDE_DIR,)):
        # A documents root inside the archive keeps its own set-aside files
        # in `_set-aside/`: out of the archive too.
        if '.cache' in path.parts or DOCUMENTS_SET_ASIDE_DIR in path.parts:
            continue
        if path.is_relative_to(packet_out_root):
            continue
        # A place note (Obsidian link mode, SPEC §15) mirrors places.yaml,
        # which is read as data, not prose: its links are not citations, and
        # the index must read the same whether `fha views places` has run.
        # A place page is the owner's: its prose is scanned, its lists are not
        # (`_index_citations_for_file`). Any other file of his named with the
        # place's ID is neither, as before.
        if is_place_note_path(path, archive_root) and path not in pages:
            continue
        cited_cids |= _index_citations_for_file(conn, path, archive_root, alias_map,
                                                place_page=path in pages,
                                                text=texts.pop(path, None))

    _register_cited_claim_aliases(conn, cited_cids)


def _index_citations_for_file(
    conn: sqlite3.Connection,
    path: Path,
    archive_root: Path,
    alias_map: dict[str, str] | None = None,
    place_page: bool = False,
    text: str | None = None,
) -> set[str]:
    """Scan one .md file for citation tokens, inserting one citations row per
    occurrence (resolved canonical ID), and return the set of C-ids it cites.

    Shared by the full scan and the incremental upsert so both record citations
    - ID tokens and resolved name/stem wikilinks - identically
    (`_lib.citation_rows`). The caller turns the returned C-ids into on-demand
    source aliases via `_register_cited_claim_aliases`.

    With `place_page`, only the owner's prose is scanned
    (`_lib.place_page_prose_lines`): the page's lists name a source for every
    claim at the place, and counting them would make his Fairview page look
    as if it cites every record in the town. `text` is the file's text when
    the caller has it; without it the file is read here."""
    if is_template_file(path):
        return set()   # `_TEMPLATE.*` placeholder tokens are not citations
    if text is None:
        try:
            text = path.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            return set()
    lines = place_page_prose_lines(text) if place_page else text.splitlines()
    rel = str(path.relative_to(archive_root))
    asked: set[str] = set()
    rows = citation_rows(lines, NotingNames(alias_map, asked))
    replace_link_names(conn, rel, asked)
    conn.executemany('INSERT INTO citations(token, kind, path, line) VALUES (?,?,?,?)',
                     [(token, kind, rel, lineno) for token, kind, lineno in rows])
    return {token for token, kind, _n in rows if kind == 'C'}


def _register_cited_claim_aliases(conn: sqlite3.Connection, cited_cids: set[str]) -> None:
    """On-demand C-id aliasing: for each cited C-id, register it as an alias of
    its owning source so `[[C-…]]` opens the source record (the claim's home,
    SPEC §8.7). Only cited C-ids get a row - a claim nobody links to stays out of
    the alias surface, keeping a many-claim source lean."""
    for cid in sorted(cited_cids):
        row = conn.execute('SELECT source_id FROM claims WHERE id=?', (cid,)).fetchone()
        if row is None:
            continue
        source_id = row[0] if not isinstance(row, sqlite3.Row) else row['source_id']
        if source_id:
            conn.execute(
                'INSERT INTO aliases(alias, canonical_id, kind) VALUES (?,?,?)',
                (cid, normalize_id(str(source_id)), 'claim'),
            )


def _insert_parent_edges(
    conn: sqlite3.Connection, child_ids: list[str], parent_ids: list[str],
    cid: str, dmin: str | None, dmax: str | None,
) -> None:
    """Write one claim's parent/child edges, both directions, for every pair.

    Two branches of `_derive_relationships` mint parentage - a `relationship`
    claim and a `birth` claim - and they must produce byte-identical rows, or
    the same fact written two ways would reach the tree as two different
    shapes. One writer, so they cannot drift.

    Both directions always: the child's parent list and the parents' child list
    are read by different consumers (the Ahnentafel walk follows `parent`, the
    couple-folder bracket lists follow `child`), so an edge written one way
    only is half-invisible rather than merely wrong.

    The self-edge guard is belt and braces, the same one the spouse loops
    carry: `roles: {child: [P-a], parent: [P-a]}` is a typo, but nobody is
    their own parent, and a self-edge is exactly the shape lint cannot see
    (W126 needs two distinct people to speak) while every consumer reads it
    back as fact.
    """
    for child_id in child_ids:
        for parent_id in parent_ids:
            if child_id == parent_id:
                continue
            conn.execute(
                'INSERT OR IGNORE INTO relationships(person_id, rel, other_id, claim_id, date_start, date_end) VALUES (?,?,?,?,?,?)',
                (child_id, 'parent', parent_id, cid, dmin, dmax),
            )
            conn.execute(
                'INSERT OR IGNORE INTO relationships(person_id, rel, other_id, claim_id, date_start, date_end) VALUES (?,?,?,?,?,?)',
                (parent_id, 'child', child_id, cid, dmin, dmax),
            )


# The claims `_derive_relationships` builds the family graph from; it reads
# nothing else but their claim_persons rows.
_KIN_CLAIM_WHERE = ("status = 'accepted' AND COALESCE(negated, 0) = 0 AND type IN "
                    "('relationship', 'birth', 'marriage', 'divorce', 'death')")


def _in_chunks(conn: sqlite3.Connection, sql: str, values) -> list[tuple]:
    """Every row of `sql`, asked for a few hundred `values` at a time: `{}` in
    it stands for the list after IN. SQLite limits how many values one
    question may carry."""
    values = sorted(values)
    rows: list[tuple] = []
    for start in range(0, len(values), 500):
        chunk = values[start:start + 500]
        rows += conn.execute(sql.format(','.join('?' * len(chunk))), chunk)
    return rows


def _kin_people(conn: sqlite3.Connection, rels) -> set[str]:
    """Everyone named on a claim `_derive_relationships` reads, in the source
    files at these paths (forward slashes) as the index holds them now. Nobody
    for a source of residences and occupations: saving one leaves the family
    graph as it was."""
    return {row[0] for row in _in_chunks(
        conn, 'SELECT person_id FROM claim_persons WHERE claim_id IN '
        '(SELECT id FROM claims WHERE ' + _KIN_CLAIM_WHERE + ' AND source_id IN '
        '(SELECT id FROM sources WHERE path IN ({})))', {_native(rel) for rel in rels})}


_KIN_COLUMNS = 'SELECT id, type, subtype, date_edtf, date_min, date_max FROM claims WHERE '


def _kin_claims_of(conn: sqlite3.Connection, people: set[str]) -> list[tuple]:
    """The claims behind these people's ties: every one that can make a tie
    and names one of them, then every one that can end a tie (a divorce, a
    death) and names one of them or anyone on the first ones. The second half
    is wider because a wife's death ends her husband's marriage too."""
    def naming(who: set[str], types: str) -> list[tuple]:
        cids = {row[0] for row in _in_chunks(
            conn, 'SELECT claim_id FROM claim_persons WHERE person_id IN ({})', who)}
        return _in_chunks(conn, _KIN_COLUMNS + _KIN_CLAIM_WHERE
                          + f' AND type IN ({types}) AND id IN ({{}})', cids)

    making = naming(people, "'relationship', 'birth', 'marriage'")
    around = {row[0] for row in _in_chunks(
        conn, 'SELECT person_id FROM claim_persons WHERE claim_id IN ({})',
        {row[0] for row in making})}
    return making + naming(people | around, "'divorce', 'death'")


def _forget_ties(conn: sqlite3.Connection, people: set[str]) -> None:
    """Drop every tie these people have, from both ends. Each tie is written
    as two rows, one per person, so the far ends are found through their own."""
    others = _in_chunks(
        conn, 'SELECT DISTINCT other_id, person_id FROM relationships '
        'WHERE person_id IN ({})', people)
    conn.executemany('DELETE FROM relationships WHERE person_id = ? AND other_id = ?', others)
    conn.executemany('DELETE FROM relationships WHERE person_id = ?',
                     [(pid,) for pid in people])


def _derive_relationships(conn: sqlite3.Connection, people: set[str] | None = None) -> None:
    """
    Materialise relationship edges from accepted claims into the relationships table.

    This is a pre-computed adjacency list: rather than joining claim_persons on
    every query, known parent/child/spouse edges are written here so callers
    can ask "who are this person's parents?" with a simple SELECT.

    Called at the end of both full rebuild and incremental upsert so the table
    is always current.  With `people`, only their ties are dropped and worked
    out again (`_kin_claims_of`): what a quick update passes, everyone named
    before or after on a family claim of a source it read again. Everyone
    else's ties come from claims that did not change.

    Only accepted claims are used: suggested claims (reviewed or not) don't
    become load-bearing graph edges.

    Parent/child and spouse edges are keyed on the claim's `roles:` map (child +
    parent, or spouse), not on `subtype:` - `subtype` now names the *nature* of a
    bond (biological, adoptive, …; SPEC §8.2), and every parent edge is recorded
    regardless of nature.

    `birth` is in the claim types read here for the same reason `death` is: a
    vital record is evidence about the family graph, not only about one person.
    A birth record is in fact the plainest statement of parentage an archive
    ever holds - "born to X and Y" - and until issue #71 it contributed nothing
    to the pedigree even when its `roles:` map said so in as many words. It
    derives on `roles:` alone (`_lib.parentage_parties`); the `persons:` order
    of an unroled birth claim is never read as a parent list.

    Every branch below asks the same question - "which of the people this claim
    NAMES is it actually about?" - and every branch answers it from `roles:`,
    through one of the three shared rules in `_lib`: `parentage_parties`,
    `spouse_parties`, `social_parties` (friend/associate/neighbor, #118) and
    `vital_subjects` (who died, #126). `persons:` is the index of who a claim
    involves, never the list of its parties (SPEC §8.3), and each time a branch
    read it as one it produced an edge nobody can tell from a real one: a man
    married to his father-in-law, a bystander filed as somebody's friend, a
    son's marriage ended on the day his father died.
    """
    # Negated claims record a researched negative - "these two did NOT marry",
    # "no death record found" (SPEC §8.6). They are accepted findings, but they
    # assert the absence of a bond, so they must never mint a relationship edge
    # nor end one: a negated marriage would otherwise create phantom spouse
    # edges, and a negated divorce/death would wrongly close a real spouse edge
    # (`_KIN_CLAIM_WHERE`). Divorces and deaths come last: they end ties that
    # must be there first.
    if people is None:
        conn.execute('DELETE FROM relationships')
        rows = conn.execute(
            _KIN_COLUMNS + _KIN_CLAIM_WHERE
            + " ORDER BY CASE type WHEN 'divorce' THEN 1 WHEN 'death' THEN 1 ELSE 0 END"
        ).fetchall()
    else:
        _forget_ties(conn, people)
        rows = _kin_claims_of(conn, people)

    for (cid, ctype, subtype, date_edtf, dmin, dmax) in rows:
        # One row per persons: ENTRY, and claim_persons has no UNIQUE
        # constraint - `persons: [P-a, "[[Alice Smith]]"]` is one person named
        # two ways and lands twice. Every derivation below asks "who does this
        # claim name", which is a question about people, so fold the duplicates
        # out once here: undeduplicated, a pairing loop pairs a person with
        # themselves (a self-marriage, a self-friendship) and every consumer
        # reads that edge back as fact.
        # `all_persons` is one (pid, role) pair per role a person carries
        # (#266: the informant who is also a parent is both), so `pids` is
        # the deduplicated list of people.
        all_persons = claim_role_pairs(conn.execute(
            'SELECT person_id, role FROM claim_persons WHERE claim_id=? '
            'ORDER BY position', (cid,)))
        pids = list(dict.fromkeys(p for p, r in all_persons))

        if ctype == 'relationship':
            # The edge's kind comes from the roles: map (the part each person
            # plays), not from subtype: - subtype now names the *nature* of a
            # parent/child bond (biological, adoptive, step, …; SPEC §8.2). A
            # claim naming a child and a parent is a parent/child edge whatever
            # its nature.
            # Which ties the claim records, and who is in each, is one rule
            # shared with `fha lint` W159 (_lib.relationship_claim_parties),
            # so lint never calls a tie missing that the tree holds. One
            # claim can record several ("Ann, daughter of Cara, married
            # Bob"), and each one reaches the tree.
            for kind, parties in relationship_claim_parties(all_persons, subtype):
                if kind == 'parentage':
                    child_ids, parent_ids = parties
                    _insert_parent_edges(conn, child_ids, parent_ids, cid, dmin, dmax)
                elif kind == 'spouse':
                    # A relationship claim naming spouses yields reciprocal spouse
                    # edges, like a marriage claim, and obeys the same scoping
                    # rule (_lib.spouse_parties), for the same reason. The
                    # two-person fallback inside that rule is reached here by a
                    # claim whose roles: map resolves to fewer than two spouses (a
                    # map holding one typo'd id), and pairing off three or more
                    # people in that state would invent marriages exactly as the
                    # marriage branch used to.
                    spouse_pids = parties
                    for i, p1 in enumerate(spouse_pids):
                        for p2 in spouse_pids[i+1:]:
                            if p1 == p2:
                                continue   # nobody is married to themselves
                            conn.execute(
                                'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                                (p1, 'spouse', p2, cid, dmin, None),
                            )
                            conn.execute(
                                'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                                (p2, 'spouse', p1, cid, dmin, None),
                            )
                elif kind == 'social':
                    # Only the people the claim calls friends were friends. Same
                    # scoping rule as the couple branches above, same reason
                    # (_lib.social_parties, issue #118): a friend claim can name a
                    # third person the anecdote merely runs through, and pairing
                    # every name mutually made that person a friend of both. Since
                    # they are separately (and correctly) somebody's parent, the
                    # page then showed one pair as parent AND friend at once, with
                    # nothing to tell the reader which edge the archive has
                    # evidence for. A claim with no roles: entry for its subtype
                    # still pairs everyone named, so legacy claims are untouched.
                    social_pids = parties
                    for i, p1 in enumerate(social_pids):
                        for p2 in social_pids[i+1:]:
                            if p1 == p2:
                                continue   # nobody is their own friend
                            rel = subtype or 'associate'
                            conn.execute(
                                'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                                (p1, rel, p2, cid, dmin, dmax),
                            )
                            conn.execute(
                                'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                                (p2, rel, p1, cid, dmin, dmax),
                            )
                else:
                    # Directional power-tie roles: enslaved/enslaver, employer/employee.
                    # Each directed pair gets an asymmetric edge so callers can
                    # distinguish victim from perpetrator (SPEC §8.2).
                    for pa, edge_a, pb, edge_b in parties:
                        conn.execute(
                            'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                            (pa, edge_a, pb, cid, dmin, dmax),
                        )
                        conn.execute(
                            'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                            (pb, edge_b, pa, cid, dmin, dmax),
                        )
        elif ctype == 'birth':
            # "Born to X and Y" - the plainest parentage evidence an archive
            # ever holds, and the natural place to write it down. It reaches
            # the pedigree exactly when the claim's roles: map says who was
            # born and to whom, through the same rule and the same writer the
            # relationship branch uses, so one fact written two ways cannot
            # arrive as two different shapes.
            #
            # Roles only, deliberately (_lib.parentage_parties). There is no
            # two-person fallback here as there is for marriage: parentage is
            # directed, `persons: [P-a, P-b]` does not say which of them was
            # born, and the second person on a birth register is as often an
            # informant or the attending physician as a parent. An unroled
            # birth claim therefore derives NOTHING - `fha lint` W126 reports
            # every one of them, so the silence is never the end of the story.
            child_ids, parent_ids = parentage_parties(all_persons)
            _insert_parent_edges(conn, child_ids, parent_ids, cid, dmin, dmax)
        elif ctype == 'marriage':
            # Only the people the claim calls spouses married each other. A
            # marriage certificate ordinarily names the couple AND both sets of
            # parents (six people), and listing all six in persons: is correct -
            # persons: is "who the claim is about" (SPEC §8.3). Pairing them off
            # blindly would make a man's father-in-law his spouse.
            # The p1 == p2 guard on this loop and its two siblings is belt and
            # braces: spouse_parties already returns each person once, and
            # all_persons is deduplicated above, so a self-marriage is
            # unreachable twice over. It stays because the insert is what
            # actually writes the tree - a future caller handing this loop a
            # repeated id must not be able to marry somebody to themselves.
            spouse_pids = spouse_parties(all_persons)
            for i, p1 in enumerate(spouse_pids):
                for p2 in spouse_pids[i+1:]:
                    if p1 == p2:
                        continue   # nobody is married to themselves
                    conn.execute(
                        'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                        (p1, 'spouse', p2, cid, dmin, None),
                    )
                    conn.execute(
                        'INSERT OR IGNORE INTO relationships VALUES (?,?,?,?,?,?)',
                        (p2, 'spouse', p1, cid, dmin, None),
                    )
        elif ctype == 'divorce':
            # Same scoping rule, opposite failure. A divorce ENDS an edge
            # instead of minting one, so an unscoped pair loop does not invent
            # marriages - it closes real ones belonging to other people. A
            # decree naming the couple plus both sets of parents pairs each set
            # of parents with itself, and those two ARE married, so the UPDATE
            # lands and the parents' marriage is recorded as ending on their
            # child's divorce date. TOOLING §197 is explicit that date_end is
            # backfilled from a divorce claim *between the pair*.
            spouse_pids = spouse_parties(all_persons)
            for i, p1 in enumerate(spouse_pids):
                for p2 in spouse_pids[i+1:]:
                    if p1 == p2:
                        continue   # nobody is married to themselves
                    conn.execute(
                        '''UPDATE relationships SET date_end = ?
                           WHERE person_id = ? AND rel = 'spouse' AND other_id = ?
                             AND (date_end IS NULL OR date_end > ?)''',
                        (dmin, p1, p2, dmin),
                    )
                    conn.execute(
                        '''UPDATE relationships SET date_end = ?
                           WHERE person_id = ? AND rel = 'spouse' AND other_id = ?
                             AND (date_end IS NULL OR date_end > ?)''',
                        (dmin, p2, p1, dmin),
                    )
        elif ctype == 'death':
            # Only the person who DIED loses their marriage. A death
            # certificate names more than the deceased - the surviving spouse,
            # the parents, and the married son who reported the death - and
            # closing a spouse edge for each of them recorded that son's own
            # marriage as ending on his father's death date. Same failure the
            # divorce branch guards against, reached through a different
            # question: nothing here mints an edge, so an unscoped loop cannot
            # invent a marriage, only end real ones belonging to other people.
            #
            # `roles: deceased:` (SPEC §8.3, #173 follow-up) is how a claim
            # names its own subject explicitly - including two people who
            # died in the same event, both losing their marriage here. A
            # claim naming nobody `deceased:` falls back to `_lib.vital_
            # subjects`'s older convention: whoever the roles: map did NOT
            # cast as somebody else. A claim naming exactly one person has
            # not said anything, but there is nobody else to disambiguate
            # FROM, so `vital_subjects` answers None and the one person named
            # (pids' only entry) is still read as deceased. A claim naming
            # several people with no roles: map at all (not even `deceased:`)
            # has genuinely not said which of them died - closing every one
            # of their marriages used to be exactly the "son's own marriage
            # ended on his father's death date" bug this branch's own
            # docstring describes, just reached through the unroled case
            # instead of a miscast one (#126, reopened). `vital_subjects`
            # answers [] rather than None for that multi-person, no-roles
            # shape, so this loop closes nothing for it - a missing date_end
            # an archive can recover by adding roles:, unlike a false one
            # closing a living relative's marriage.
            subjects = vital_subjects('death', all_persons)
            for deceased_id in (pids if subjects is None else subjects):
                # Both rows of each marriage, found through the deceased's
                # own: the table is looked up by person_id only.
                spouses = conn.execute(
                    "SELECT DISTINCT other_id FROM relationships "
                    "WHERE person_id = ? AND rel = 'spouse'", (deceased_id,)).fetchall()
                for (spouse_id,) in spouses:
                    for pair in ((deceased_id, spouse_id), (spouse_id, deceased_id)):
                        conn.execute(
                            '''UPDATE relationships SET date_end = ?
                               WHERE person_id = ? AND rel = 'spouse' AND other_id = ?
                                 AND (date_end IS NULL OR date_end > ?)''',
                            (dmin, *pair, dmin),
                        )


# ── Full build ────────────────────────────────────────────────────────────────

def _source_files_named(db_path: Path) -> set[str]:
    """The source files the index at `db_path` keeps rows of, by stored path;
    none when it cannot be read."""
    if db_path.is_file():
        with contextlib.suppress(sqlite3.Error):
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                return {row[0] for row in conn.execute('SELECT path FROM sources')}
    return set()


def build_index(archive_root: Path, fha_config: dict, verbose: bool = False,
                *, cache_dir: Path | None = None, in_place: bool = False) -> Result:
    """Rebuild the index from scratch; return a Result summarizing the build.

    The `verbose` progress lines stay inline (they narrate each build step as it
    runs); the Result reports the build as data instead of only logs - per-table
    row counts and the schema version in `data`, the rebuilt cache file in
    `changed`, and `data['mode'] = 'full'` to distinguish this drop-and-rebuild
    from the incremental `upsert_source` path.  An in-process caller (e.g.
    `fha report`'s refresh) can read what was built without parsing the logs.

    The new index is made in a file beside the old one and put in its place at
    the end. `in_place` fills the old file again instead, when it could not be
    replaced. On a disk without room for either, the Result has EXIT_FAILURE
    and one message saying how much is needed, and the old index stays as it
    was.
    """
    db_path = (archive_root / '.cache' if cache_dir is None else Path(cache_dir)) / 'index.sqlite'
    problem = _room_problem(db_path)
    if problem is None:
        try:
            return _build_index(archive_root, fha_config, verbose, cache_dir, in_place)
        except sqlite3.OperationalError as e:
            if getattr(e, 'sqlite_errorcode', None) != sqlite3.SQLITE_FULL:
                raise
            problem = _room_problem(db_path, was_full=True)
    return Result(ok=False, exit_code=EXIT_FAILURE,
                  data={'mode': 'full', 'db_path': str(db_path), 'no_room': True},
                  messages=[Message(level='error', text=problem, next_step='fha index')])


def _build_index(archive_root: Path, fha_config: dict, verbose: bool,
                 cache_dir: Path | None, in_place: bool) -> Result:
    """`build_index`, on a disk that seems to have room."""
    # `cache_dir` builds somewhere else: a dry run's preview of a full
    # rebuild, which writes nothing under the archive (no manifest, no
    # roots stamp) and is thrown away by its caller.
    preview = cache_dir is not None
    cache_dir = Path(cache_dir) if preview else archive_root / '.cache'
    db_path = cache_dir / 'index.sqlite'

    status, _detail = sqlite_cache_schema_status(
        db_path, INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'),
    )
    if status == 'unreadable':
        try:
            db_path.unlink()
        except FileNotFoundError:
            pass

    if verbose:
        print('Building index...')

    # Every walk below shares one recorder, so the build reports "these
    # folders would not open" once, whichever tree they were in.
    unreadable_dirs: list[Path] = []
    on_error = unreadable_dir_recorder(unreadable_dirs)

    # The same idea one level down: a folder that would not open loses every
    # record in it, and a record whose YAML will not parse loses whatever that
    # YAML held. Both are "the index holds less than your files do", so both
    # ride one collector to one warning list.
    parse_warnings: list[tuple[str, str, str]] = []
    on_parse_error = _parse_error_recorder(parse_warnings, archive_root)
    # Files whose BYTES would not decode as UTF-8 - a different failure from a
    # record that decoded and then would not parse, and it needs its own list:
    # `_parse_error_recorder`'s message promises "`fha lint` reports the same
    # problem", and for these it says it its own way: lint reports the same
    # files as W128 (#68) rather than crashing on them as it once did. The
    # separate list stays because the REMEDY differs - a parse error is a fix
    # inside the record, this is a re-save of the whole file - and because the
    # message below has to name what the index lost, which lint's cannot.
    undecodable_files: list[Path] = []
    # The shared recorder, not a bare `list.append`: since the record walks
    # feed this too (#68), a file can now be reached by more than one pass in
    # one build, and the human should read its name once.
    on_decode_error = undecodable_file_recorder(undecodable_files)

    began = time.time()
    # The file list and times are taken BEFORE any record is read, as a
    # targeted update takes them (`_apply_targeted`): a record written while
    # this build runs (another session's `fha claim`, a hand edit) then reads
    # as changed afterwards, so the index counts as stale and `fha index
    # --changed` picks it up. Taken after the read, its new time would be
    # stamped in beside the old content and the index would look fresh.
    manifest_before_read = None if preview else record_path_manifest(archive_root)
    # Warnings printed straight to stderr (a places.yaml that will not
    # parse, a transcript not saved as UTF-8): they count as warnings too.
    printed_warnings: list[str] = []
    # Each transcript's time and size, taken as it is read.
    text_stats: dict = {}
    # Sources whose transcript would not decode (`_WARN_FILES_KEY`).
    warned_files: set[str] = set()
    # Each record's text as it was read, for the citation scan at the end.
    record_texts: dict[Path, str] = _KeptTexts()
    # The files outside the record folders, taken before the read for the
    # same reason (`refresh_index` compares against them).
    outside_before_read = None if preview else _outside_md_snapshot(archive_root)

    reach = _Reach(archive_root, fha_config)
    filed = _FiledFiles.of_index(db_path, reach)      # before the tables are emptied
    named_before = _source_files_named(db_path)
    # Ids that two files hold (`_SHARED_IDS_KEY`).
    taken: list[tuple[int, str, str]] = []

    cache_dir.mkdir(parents=True, exist_ok=True)
    # A link keeps pointing where he made it point, so that file is filled again.
    in_place = in_place or preview or db_path.is_symlink()
    old: sqlite3.Connection | None = None
    finished = False
    if in_place:
        conn = _get_db(cache_dir, start_over=True)
    else:
        old, conn = _start_new_index(db_path)
    try:
        with conn:
            # Places. Coord-shape warnings are collected (not printed) so they
            # ride the Result to whichever front door ran the build.
            printed_before = len(printed_warnings)
            place_warnings = _index_places(conn, archive_root, printed_warnings)
            if place_warnings or len(printed_warnings) > printed_before:
                warned_files.add('places/places.yaml')
            if verbose:
                print('  indexed places')

            # People
            #
            # `walk_files` with a recorder, not rglob: this build starts
            # from empty tables, so a folder that will not list does not merely go
            # unread - the persons, claims and citations that live under it
            # disappear from the index while the build reports success. The
            # rows themselves are rebuildable from the records (the index is a
            # cache), but nothing would tell the human that half his tree had
            # gone quiet, and `photo_people` is derived from these very rows.
            # Collecting the folders lets the build say so and exit 1.
            people_root = archive_root / 'people'
            person_count = 0
            if people_root.exists():
                for path in read_ahead(
                        walk_files(people_root, suffix='.md', on_error=on_error)):
                    _index_person(conn, path, archive_root, on_parse_error,
                                  on_decode_error, texts=record_texts, taken=taken)
                    person_count += 1
            if verbose:
                print(f'  indexed {person_count} person files')

            # Resolve map for name-first frontmatter links - persons and places
            # are fully indexed (their names registered as aliases) before any
            # source's `people:`/`places:` is read. The explicit ('P', 'L')
            # filter is a no-op at this moment (nothing else is in the table
            # yet) but states the equivalence contract with upsert_source's
            # map, which reads a fully-populated table and NEEDS the filter to
            # build this same map (see _resolve_map_from_aliases).
            link_alias_map = _resolve_map_from_aliases(conn, record_types=('P', 'L'))
            survivors = _merge_survivors(conn)

            # Sources
            sources_root = archive_root / 'sources'
            source_count = 0
            if sources_root.exists():
                # Of two files with one id the last one read is kept. So a file
                # the index did not name before, such as a copy made by hand,
                # goes first, and the record his decisions went into stays.
                files = sorted(
                    walk_files(sources_root, suffix='.md', on_error=on_error),
                    key=lambda p: str(p.relative_to(archive_root)) in named_before)
                for path in read_ahead(files):
                    def text_warning(text: str, path: Path = path) -> None:
                        printed_warnings.append(text)
                        warned_files.add(_archive_relative(path, archive_root))
                    _index_source(conn, path, archive_root, fha_config,
                                  link_alias_map, on_parse_error, on_decode_error,
                                  survivors=survivors, text_stats=text_stats,
                                  on_text_warning=text_warning, texts=record_texts,
                                  taken=taken, filed=filed)
                    source_count += 1
            if verbose:
                print(f'  indexed {source_count} source files')

            # Events (SPEC §15a), after sources: their member claims and the
            # full alias map must already be in the index.
            event_count = _index_events(conn, archive_root, on_error,
                                        on_parse_error, on_decode_error)
            if verbose:
                print(f'  indexed {event_count} event files')

            # Notes FTS
            _index_notes(conn, archive_root, on_error, on_decode_error)

            # Place pages' prose (SPEC §15), never their lists
            _index_place_pages(conn, archive_root, on_decode_error)

            # Old capture logs (read-only; new captures are in research-log.md)
            _index_capture_log(conn, archive_root, on_decode_error)

            # Citation scan - the full alias map now includes source stems, so a
            # `[[grandmas-album]]` prose link resolves to its S-id and a cited
            # `[[C-…]]` registers its on-demand source alias.
            _index_citations(
                conn, archive_root, _resolve_map_from_aliases(conn), on_error,
                texts=record_texts)

            # Relationship derivation
            _derive_relationships(conn)

            # Which tools built these rows, so a targeted update after
            # `fha update-tools` knows to rebuild everything instead.
            conn.execute('INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)',
                         (_TOOLS_FINGERPRINT_KEY, tools_fingerprint()))
            # The `roots:` the attached files were looked for under, so a
            # targeted update after an fha.yaml edit re-reads just the
            # sources whose files moved (`_roots_stamp`).
            _set_meta(conn, _ROOTS_KEY, _roots_stamp(fha_config))
            _set_meta(conn, _SHARED_IDS_KEY, json.dumps(sorted({rid for *_, rid in taken})))
            _set_meta(conn, INDEX_REBUILT_KEY, repr(began))
        if not in_place:
            conn.execute('PRAGMA journal_mode=WAL')     # as every index is
        finished = True
    finally:
        # Without this, every build_index call leaks one open sqlite3.Connection
        # (the `with conn:` context manager only commits/rolls back - it never
        # closes). On Windows that held-open file handle blocks anything trying
        # to delete or replace the .sqlite file afterward, e.g. a tempdir-based
        # test's cleanup, or `fha photoindex tag-person` writing right after a
        # `fha report` refresh in the same process.
        conn.close()
        if old is not None and not finished:
            _drop_half_made(db_path)
            old.close()
    why = _put_in_place(old, db_path) if old is not None else None
    if why:
        print(f'{why}, so it is being rebuilt in the old file. This takes longer.',
              file=sys.stderr, flush=True)
        return build_index(archive_root, fha_config, verbose, in_place=True)

    if verbose:
        size_kb = db_path.stat().st_size // 1024
        print(f'Done. Index at {db_path} ({size_kb} KB)')

    # #48: snapshot the path manifest this build actually saw, so a later
    # DELETION (of a source/person/notes record) is detectable even though
    # nothing else's mtime moves when a file disappears - see _lib.py's
    # "Freshness manifests" section. A full write, not an incremental patch:
    # the listing taken before the read (above) covers the same
    # sources/people/notes tree the build walked, so there is nothing from
    # the old manifest worth preserving.
    # An unreadable folder during THIS build already holds the index stale
    # via newest_record_mtime's own 'now' fail-closed rule regardless of what
    # the manifest records, so no special-casing is needed here for that case
    # - it self-heals the same way the watermark does, on the next full
    # rebuild that can see the folder.
    if not preview:
        write_path_manifest(index_manifest_path(archive_root), manifest_before_read)
        _write_refresh_inputs(archive_root, outside_before_read[0], text_stats)
        _note_loose_files(archive_root, fha_config)
        # So the next new person or accepted birth opens no other record.
        keep_person_names(archive_root)

    # `fha index` is the one command every workflow runs right after editing
    # fha.yaml, so it is the earliest place a roots: change that orphaned
    # filed assets can be caught (#36) - before the next lint's wall of E011.
    roots_warnings = [
        format_roots_orphan_warning(item, archive_root)
        for item in roots_change_orphans(archive_root, fha_config, record=not preview)
    ]

    # A folder that would not list is the one warning here that means the
    # index is INCOMPLETE rather than merely imperfect, so it is worded that
    # way: name the folders, say what is missing from search until they open,
    # and give the command to run afterwards. The paths are archive-relative -
    # this text rides a Result that `fha report` writes into a committed
    # markdown file, and a local absolute path has no business in one.
    unreadable_warnings = []
    if unreadable_dirs:
        unreadable_warnings.append(_unreadable_folders_warning(unreadable_dirs, archive_root))
    if undecodable_files:
        unreadable_warnings.append(_undecodable_files_warning(undecodable_files, archive_root))

    # One row per record that would not parse, in walk order, without repeating
    # a file that produced two errors (a broken frontmatter AND a broken claims
    # block is one file to go and fix).
    unreadable_records: list[str] = []
    for rel, _code, _text in parse_warnings:
        if rel not in unreadable_records:
            unreadable_records.append(rel)

    # Warnings (today: malformed place coords, an orphaning roots: change, a
    # folder that would not open, a record whose YAML would not parse) put the
    # build on the documented warnings exit path (§1: 1 = warnings only)
    # without failing it - the human must SEE that a hand-edited line was
    # skipped, a folder went unread, or a claims block was dropped.
    warned = bool(place_warnings or roots_warnings or unreadable_warnings
                  or parse_warnings or printed_warnings)
    # Kept in the index, so `fha report` reads these files again on every
    # refresh and repeats what this rebuild said (`refresh_index`). A failed
    # write leaves no answer, which reads as "rebuild".
    warned_files |= {rel for rel, _code, _text in parse_warnings}
    warned_files |= {_archive_relative(p, archive_root) for p in undecodable_files}
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            with conn:
                _set_meta(conn, _WARN_FILES_KEY, json.dumps(sorted(warned_files)))
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    if not preview:
        # A full rebuild settles everything a quick update left for it.
        pending_rebuild_clear(archive_root, INDEX_PENDING_TARGET)
    with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
        reach.look_at_roots(conn)
    if not preview and (reach.names or unreadable_dirs):
        # Built without some of the documents: the next report looks for them.
        _forget_documents_seen(archive_root)
    return Result(
        exit_code=EXIT_WARNINGS if warned else EXIT_CLEAN,
        data={
            'mode': 'full',
            'schema_version': INDEX_SCHEMA_VERSION,
            'persons': person_count,
            'sources': source_count,
            'events': event_count,
            'unreadable_dirs': [
                _archive_relative(p, archive_root) for p in unreadable_dirs],
            # Records whose YAML the build could not read, so the index holds
            # less than the files do until they are fixed (#62).
            'unreadable_records': unreadable_records,
            # The folders of `roots:` that could not be reached (`_Reach`).
            'away': reach.names,
            'away_unused': reach.unused,
            'db_path': str(db_path),
        },
        messages=[
            Message(level='warning', text=w, path='places/places.yaml')
            for w in place_warnings
        ] + [
            Message(level='warning', text=w, path='fha.yaml')
            for w in roots_warnings
        ] + [
            Message(level='warning', text=w) for w in unreadable_warnings
        ] + [
            Message(level='warning', text=text, code=code, path=rel)
            for rel, code, text in parse_warnings
        ],
        changed=[str(db_path)],
    )


def _archive_relative(path: Path, archive_root: Path) -> str:
    """A folder's name as the human filed it - 'people/003 Hartley', not /Users/….

    Index output can end up in a committed report, so it never carries a local
    absolute path. A folder somehow outside the archive keeps its own spelling
    (forward-slashed): naming it wrongly is worse than naming it long.
    """
    try:
        return Path(path).relative_to(archive_root).as_posix()
    except ValueError:
        return str(path).replace('\\', '/')


def _find_source_file(archive_root: Path, sid: str) -> Path | None:
    """Locate the source record file for canonical source id `sid` by EXACT
    identity - its filename id (`{slug}_{S-id}.md`), or failing that its
    frontmatter `id`.  Returns None when no source matches.

    Exact matching (not the old `sid in path.stem` substring test) means a typo
    or a partial ID can never silently bind to the wrong file.
    """
    sources_root = archive_root / 'sources'
    if not sources_root.exists():
        return None
    # Primary: match the id embedded in the canonical filename (cheap, no parse).
    for path in sources_root.rglob('*.md'):
        parsed = parse_filename(path)
        if parsed and normalize_id(parsed.get('id_str', '')) == sid:
            return path
    # Fallback: match by frontmatter id (handles non-canonical filenames).
    for path in sources_root.rglob('*.md'):
        try:
            rec = read_record(path)
        except Exception:
            continue
        if normalize_id(str(rec.get('meta', {}).get('id', ''))) == sid:
            return path
    return None


def _require_existing_index(cache_dir: Path) -> bool:
    """
    Return True if a full index exists with the required core tables.

    Called by upsert_source() before any mutation: --source must never
    create the DB from scratch (that would produce a partial index with
    only one source's rows, missing persons/places/notes_fts).
    """
    db_path = cache_dir / 'index.sqlite'
    status, _detail = sqlite_cache_schema_status(
        db_path,
        INDEX_SCHEMA_VERSION,
        ('persons', 'sources', 'claims'),
    )
    if status != 'fresh':
        return False
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            # The newest columns too: an index without them needs a rebuild.
            conn.execute('SELECT draft_waiting FROM persons LIMIT 1')
            conn.execute('SELECT files FROM sources LIMIT 1')
            conn.execute('SELECT 1 FROM claims LIMIT 1')
        finally:
            conn.close()
        return True
    except Exception:
        return False


def upsert_source(
    archive_root: Path, fha_config: dict, source_id: str, on_parse_error=None,
    on_rebuild=None,
) -> str:
    """
    Incremental re-index of one source and its claims.

    Validates `source_id` and locates the matching source file by EXACT identity
    *before* mutating anything, so a typo or a stale ID never deletes rows or
    reports false success.  Returns one of:
      'indexed'       - the source was found and re-indexed.
      'not_found'     - no source under sources/ matches that exact ID.
      'invalid_id'    - source_id is not a syntactically valid S- ID.
      'index_absent'  - no full index exists; run `fha index` first.
      'undecodable'   - the file was found but its bytes are not UTF-8, so
                        nothing could be read from it (#68).

    The rows are written by `update_index`, handed this one file, so whatever
    follows from the change (a note using a name the source just gained, the
    family ties, the link of a fact it cites) is as after a full rebuild. Like
    every targeted update it rebuilds everything when the index cannot be
    trusted at all. `on_rebuild` is then called with the rebuild's Result: what
    it has to say (a record it could not read) is not said here.

    `on_parse_error` is the same recorder the full rebuild uses (see
    `_parse_error_recorder`), and it is here because the two paths have to
    answer identically: an upsert of a source whose claims block will not parse
    DELETES that source's claim rows and re-inserts nothing, so the incremental
    path can lose a claims block just as silently as the full rebuild did
    (#62).  The return value stays the documented status string - callers
    branch on `'indexed'` - so the report travels through the recorder rather
    than through a widened return type.

    `'undecodable'` is the one failure that DOES widen the return type,
    because it has to be answered before the deletes rather than reported
    after them: a source saved in another codepage (#68) reads as nothing at
    all, so letting it reach the mutation below would delete the source, its
    claims, its citations and its FTS rows and re-insert none of them - the
    exact silent loss `on_parse_error` exists to prevent, one step earlier and
    with no record left to report against. It is checked immediately after the
    file is located, alongside the other three before-any-mutation guards.
    """
    sid = normalize_id(source_id)
    if not is_valid_id(sid) or id_type_of(sid) != 'S':
        return 'invalid_id'

    found = _find_source_file(archive_root, sid)
    if found is None:
        return 'not_found'

    # Before anything is forgotten: a file whose bytes will not decode is a
    # file with nothing to put back.
    try:
        found.read_bytes().decode('utf-8')
    except UnicodeDecodeError:
        return 'undecodable'
    except OSError:
        pass   # the update's own read meets it

    cache_dir = archive_root / '.cache'
    if not _require_existing_index(cache_dir):
        return 'index_absent'
    conn = sqlite3.connect(str(cache_dir / 'index.sqlite'))
    try:
        stored = [path for (path,) in
                  conn.execute('SELECT path FROM sources WHERE id=?', (sid,))]
    finally:
        conn.close()
    # Where the index read it from last, too: the file may have moved.
    result = update_index(archive_root, fha_config,
                          paths=[found.relative_to(archive_root), *stored],
                          on_parse_error=on_parse_error)
    if on_rebuild is not None and result.data.get('fallback'):
        on_rebuild(result)
    return 'indexed'


# ── Targeted updates (#658) ───────────────────────────────────────────────────
#
# After filing a few records, `fha index <id>` and `fha index --changed` bring
# the index up to date in seconds instead of a full rebuild that takes many
# minutes on a large archive.
#
# What keeps it equal to a full rebuild: a record's rows come from its own file
# plus two shared maps, the name map (`aliases`: which record a name, alias or
# id means) and the merge map (which person a merged record now counts as). So
# the update re-reads the changed files, compares their names (and the merge
# map) before and after, and re-reads every other source that uses a name or id
# whose meaning changed (and re-checks the links of any other file that does).
# The index knows which files those are (`names_in_sources`, `names_in_links`).
# Re-reading a referring source leaves both maps as they were, so the ripple
# stops after one step. Events are then read again whole, once, and the
# relationships of the people concerned are worked out again.
#
# Places (places.yaml and place pages) and fha.yaml are read by the targeted
# update too: the place list is read again whole (it is one small file), and
# the alias comparison below then finds every record that names a place whose
# names changed; a `roots:` change re-reads the sources with files under the
# roots that moved (`_roots_stamp`), the only thing fha.yaml decides in here.
#
# A full rebuild runs at once only when the index cannot be trusted at all: no
# index, another schema, other tools, or no record of which files it read.
# What a targeted update cannot settle (two files with one id, a folder that
# will not open, the old capture log) it notes in the pending-rebuild log
# (`.cache/pending-rebuild-index.txt`, `_lib.pending_rebuild_*`) for the next
# full `fha index`, which clears it, and carries on (#699); lint W205 says how
# much is waiting. Any other difference from a full rebuild is a bug here; the
# equivalence check in tests/index_equivalence.py compares every table row by
# row.

_TOOLS_FINGERPRINT_KEY = TOOLS_FINGERPRINT_KEY   # `_lib.tools_fingerprint`

# The files a full rebuild would warn about (a record whose YAML will not
# parse, a file not saved as UTF-8, a transcript that will not decode, a
# malformed places.yaml), as a JSON list of archive paths. A rebuild repeats
# its warnings every time until the file is fixed, while a targeted update
# only meets the files it reads, so `fha report` (`refresh_index`) reads
# these again on every refresh and its notes stay the rebuild's. Kept up to
# date by every update: a file read again leaves the list unless it warned.
_WARN_FILES_KEY = 'rebuild_warn_files'

# The `roots:` mapping the index's attached-file rows were read with
# (`_roots_stamp`). A targeted update compares it with fha.yaml's and
# re-reads the sources whose files sit under a root that changed.
_ROOTS_KEY = 'roots'

# The ids that two files held when the index was built whole, as a JSON list.
# The rows of both are in the index then, some of them doubled, and once one
# file is deleted or renumbered nothing in the tables says which were its own.
# So a quick update looks at these ids first, and reads the files that remain
# again when no two of them share an id any more (`_settled_ids`).
_SHARED_IDS_KEY = 'shared_ids'

# Reasons the index's pending-rebuild log gives (one word each).
PENDING_DUPLICATE = 'duplicate'     # two files hold one id: the index keeps one
PENDING_UNREADABLE = 'unreadable'   # a folder would not open
PENDING_CAPTURE = 'capture'         # the old capture log changed
PENDING_UNKNOWN = 'unknown'         # an id of a kind the update cannot place


def _roots_stamp(fha_config: dict) -> str:
    """fha.yaml's `roots:` as `resolve_path` reads it, in one comparable string."""
    roots = get_roots(fha_config) if isinstance(fha_config, dict) else {}
    if not isinstance(roots, dict):
        roots = {}
    return json.dumps({str(k): str(v) for k, v in roots.items()}, sort_keys=True)


def _meta_value(conn: sqlite3.Connection, key: str) -> str | None:
    try:
        row = conn.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute('INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)', (key, value))


def _index_warn_files(db_path: Path) -> list[str] | None:
    """The files a full rebuild of this index would warn about
    (`_WARN_FILES_KEY`), or None when the index has no answer (older tools,
    unreadable): then only a rebuild can say."""
    if not db_path.is_file():
        return None
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return None
    try:
        raw = _meta_value(conn, _WARN_FILES_KEY)
    finally:
        conn.close()
    if raw is None:
        return None
    try:
        files = json.loads(raw)
    except ValueError:
        return None
    return [str(f) for f in files] if isinstance(files, list) else None


def _update_warn_files(conn: sqlite3.Connection, read, warned) -> None:
    """In the caller's transaction: the files just `read` leave the list of
    files a rebuild would warn about unless they are among `warned`."""
    raw = _meta_value(conn, _WARN_FILES_KEY)
    try:
        old = set(json.loads(raw)) if raw else set()
    except ValueError:
        old = set()
    new = (old - {_posix(r) for r in read}) | {_posix(w) for w in warned}
    _set_meta(conn, _WARN_FILES_KEY, json.dumps(sorted(new)))


def _undecodable_files_warning(files, archive_root: Path) -> str:
    """The rebuild's warning for files not saved as UTF-8 (`build_index`),
    which a targeted update and `fha report` give word for word."""
    files = list(files)
    shown = ', '.join(_archive_relative(p, archive_root) for p in files[:5])
    if len(files) > 5:
        shown += f' and {len(files) - 5} more'
    return (
        f'{len(files)} file(s) are not saved as UTF-8 text, so '
        f'nothing in them was indexed: {shown}. A note will not be found by '
        '`fha find --text`; a research log or capture log that will not '
        'decode loses the searches recorded in it; and a person or source '
        'record that will not decode is absent from the index entirely - '
        'off timelines, out of searches and exports, and not counted in any '
        'report - until it can be read. The file itself is fine and nothing '
        'was changed - it was written in an older encoding (a Windows editor '
        'defaults to one, commonly cp1252). Re-save it as UTF-8, then run '
        '`fha index` again.'
    )


def _unreadable_folders_warning(folders, archive_root: Path) -> str:
    """The rebuild's warning for folders that would not open (`build_index`)."""
    folders = list(folders)
    shown = ', '.join(_archive_relative(p, archive_root) for p in folders[:5])
    if len(folders) > 5:
        shown += f' and {len(folders) - 5} more'
    return (
        f'{len(folders)} folder(s) could not be opened, so nothing '
        f'inside them was indexed: {shown}. Anything filed there will not '
        'appear in searches, on timelines, or in exports until it can be '
        'read. This is usually a folder whose permissions changed, or a '
        'drive or network share that is not connected - reconnect it (or '
        'restore your access), then run `fha index` again.'
    )


def refresh_index(archive_root: Path, fha_config: dict, *, look: bool = False) -> Result:
    """Bring the index up to date for `fha report`, ending where a full
    rebuild would (the same rows, the same warnings), re-reading only what
    changed.

    A full rebuild repeats every warning on every run (a malformed place
    coordinate, a `roots:` change that orphans files, a folder that will not
    open, a file not saved as UTF-8, a record whose YAML will not parse), and
    the report prints them at the top. So the files the last rebuild or
    update found a warning in (`_index_warn_files`) are read again every
    time, and the `roots:` and folder checks run here, so the report's notes
    are the rebuild's without the rebuild (#699).

    A rebuild also reads more than the record files `update_index` watches:
    the links in every other `.md` file of the archive (an inbox note,
    START_HERE.md, a generated timeline), whether each attached file is on
    disk, and each transcript's text. Those are compared with what the last
    rebuild or refresh saw (`_read_refresh_inputs`); a changed one is read
    again. Then `update_index(changed=True)` reads the records added, edited
    or deleted since the index last read them; what it cannot settle waits
    in the pending-rebuild log, as everywhere else.

    Looking for changed documents lists one folder per source, half an hour
    on a big archive's hard disk. So the document folders are left alone while
    the nightly job (`_catch_up`) has looked through them in the last two days
    (`_documents_seen`), unless `look` asks for it. `data['documents_seen']`
    is then when that was, and None when they were looked through here. What
    the index has from a folder nobody can look into now stays, and
    `data['away']` names the folder (`_Reach`).

    A full rebuild runs only when the index cannot be trusted at all: the
    `update_index` cases, no stored record of these other files or of which
    files warn, or the working-copy marker came or went (every attached
    file's answer changes with it)."""
    archive_root = Path(archive_root)
    db_path = archive_root / '.cache' / 'index.sqlite'
    stored = _read_refresh_inputs(archive_root)
    warn_files = _index_warn_files(db_path)
    if stored is None or warn_files is None:
        return build_index(archive_root, fha_config)
    seen = None if look else _documents_seen(archive_root)
    reach = _Reach(archive_root, fha_config)
    outside, unreadable = _outside_now(archive_root, fha_config, stored, look=seen is None,
                                       reach=reach)
    # The `roots:` stamp a rebuild keeps (seeded, or moved on when no filed
    # asset is orphaned); a change that orphans files warns, every time.
    orphaned = roots_change_orphans(archive_root, fha_config, record=True)
    plan = _refresh_plan(archive_root, fha_config, db_path, stored, outside, look=seen is None,
                         reach=reach)
    if plan is None:
        return build_index(archive_root, fha_config)
    paths, citation_paths, texts = plan
    capture = _posix(capture_log_path(archive_root).relative_to(archive_root))
    again = [f for f in warn_files if f != capture]
    reread_texts: dict = {}
    result = update_index(archive_root, fha_config, changed=True,
                          paths=sorted(set(paths) | set(again)),
                          citation_paths=citation_paths, text_stats=reread_texts)
    if result.data.get('mode') == 'full':
        return result
    result.data['documents_seen'] = seen
    if seen is None:
        # A folder that would not open is named in the rebuild's words below.
        said = {_archive_relative(folder, archive_root) for folder in unreadable}
        result.data['away'] = [name for name in dict.fromkeys(
            [*reach.names, *result.data.get('away', ())]) if name not in said]
        if result.data['away'] or unreadable or result.exit_code == EXIT_FAILURE:
            _forget_documents_seen(archive_root)
    if result.exit_code != EXIT_FAILURE:
        # Every time and size here was taken before its file was read, so a
        # change saved meanwhile shows next time.
        texts.update(reread_texts)
        _write_refresh_inputs(archive_root, outside, texts)
        if seen is None:
            _note_loose_files(archive_root, fha_config)

    # The notes in the order a rebuild gives them: places, roots:, folders,
    # files not saved as UTF-8, records that would not read.
    folders = list(dict.fromkeys(
        [archive_root / f for f in result.data.get('unreadable_dirs', [])] + unreadable))
    folder_text = (_unreadable_folders_warning(folders, archive_root) if folders else None)
    places = [m for m in result.messages if m.path == 'places/places.yaml' and not m.code]
    parse = [m for m in result.messages if m.code]
    other = [m for m in result.messages if m not in places and m not in parse
             and 'folder(s) could not be opened' not in m.text
             and 'are not saved as UTF-8 text' not in m.text]
    # Files not saved as UTF-8: one note in the rebuild's words, the old
    # capture log (which the update does not read) included.
    undecodable = [archive_root / f for f in result.data.get('undecodable', [])]
    if capture in warn_files:
        read_capture_log_lines(archive_root, undecodable_file_recorder(undecodable))
    undecodable = list(dict.fromkeys(undecodable))
    if undecodable:
        other.append(Message(level='warning',
                             text=_undecodable_files_warning(undecodable, archive_root)))
    result.messages = (
        places
        + [Message(level='warning', text=format_roots_orphan_warning(item, archive_root),
                   path='fha.yaml') for item in orphaned]
        + ([Message(level='warning', text=folder_text)] if folder_text else [])
        + other + parse)
    if result.messages and result.exit_code == EXIT_CLEAN:
        result.exit_code = EXIT_WARNINGS
    return result


# What a full rebuild read outside the record files, for `refresh_index`.
_REFRESH_INPUTS_NAME = 'index_refresh_inputs.json'
_REFRESH_INPUTS_VERSION = 1


def _refresh_inputs_path(archive_root: Path) -> Path:
    return Path(archive_root) / '.cache' / _REFRESH_INPUTS_NAME


# How long the report trusts the nightly look through the document folders.
# Two days, so that one night with the computer off changes nothing.
_DOCUMENTS_SEEN_SECONDS = 2 * 86400


def _documents_seen(archive_root: Path) -> float | None:
    """When the nightly job last looked through the document folders, or None
    when that is two days ago or more, never, or in the future (a clock that
    was set back): then `fha report` has to look itself."""
    seen = index_rounds(archive_root).get('documents')
    if seen is None or not 0 <= time.time() - seen < _DOCUMENTS_SEEN_SECONDS:
        return None
    return seen


def _forget_documents_seen(archive_root: Path) -> None:
    """The last look through the document folders counts no more: a later one
    failed, or something could not be reached. The next `fha report` looks
    itself. When it was is still known, to be told (`last_finished_look`)."""
    seen = index_rounds(archive_root).get('documents')
    if seen is not None:
        note_index_rounds(archive_root, documents=None, documents_before=seen)


def last_finished_look(archive_root: Path) -> float | None:
    """When the nightly job last finished its look, when that look no longer
    counts (`_documents_seen`); None when it does, or there never was one."""
    notes = index_rounds(archive_root)
    seen = notes.get('documents', notes.get('documents_before'))
    if seen is None or seen > time.time() or _documents_seen(archive_root) is not None:
        return None
    return seen


def _documents_folder(archive_root: Path, fha_config: dict) -> str:
    """The documents folder as 'documents/' when it is inside the archive, else ''."""
    try:
        rel = os.path.relpath(resolve_path('documents', fha_config, archive_root), archive_root)
    except ValueError:
        return ''     # on another drive
    rel = _posix(rel)
    return '' if rel.split('/')[0] in ('.', '..') else rel + '/'


def _outside_now(archive_root: Path, fha_config: dict, stored: dict, *,
                 look: bool, reach: _Reach) -> tuple[dict[str, list[int]], list[Path]]:
    """`_outside_md_snapshot`; without `look`, the `.md` files in the documents
    folder are given as they were last seen, and none of its folders is listed.
    So are the files in a folder that is out of reach or will not open."""
    documents = '' if look else _documents_folder(archive_root, fha_config)
    outside, unreadable = _outside_md_snapshot(archive_root, documents)
    if look:
        conn = sqlite3.connect(str(archive_root / '.cache' / 'index.sqlite'))
        try:
            reach.look_at_roots(conn)
        except sqlite3.Error:
            pass       # an index of other tools: `_refresh_plan` asks for a rebuild
        finally:
            conn.close()
    left = [documents] if documents else []
    left += [_archive_relative(folder, archive_root).rstrip('/') + '/'
             for folder in (*unreadable, *reach.away.values())]
    if left:
        inside = tuple(os.path.normcase(folder) for folder in left)
        outside.update((rel, then) for rel, then in stored['md'].items()
                       if rel not in outside and os.path.normcase(rel).startswith(inside))
    return outside, unreadable


def _outside_md_snapshot(archive_root: Path,
                         leave_out: str = '') -> tuple[dict[str, list[int]], list[Path]]:
    """The `.md` files the citation scan reads (`_index_citations`) that the
    record manifest does not watch, as {archive-relative path: [mtime_ns,
    size]}, and the folders that would not open anywhere in that walk.

    The walk is `_index_citations`' own (`_scan_md_entries` follows
    `walk_files`), so a folder the rebuild would warn about is found here
    too, wherever it is. A record file the manifest watches is left out:
    `update_index(changed=True)` already reads it when it changes. The folder
    `leave_out` ('documents/') is not entered."""
    archive_root = Path(archive_root)
    unreadable: list[Path] = []
    out: dict[str, list[int]] = {}
    kinds = FileScanCache(archive_root, FILE_KINDS_CACHE)
    for rel, entry in _scan_md_entries(archive_root,
                                       on_error=unreadable_dir_recorder(unreadable),
                                       leave_out=leave_out):
        folders = rel.split('/')[:-1] if rel else []
        if '.cache' in folders or (folders and folders[0] == 'out'):
            continue   # the citation scan skips these
        top = folders[0] if folders else ''
        if top in ('sources', 'notes', 'events'):
            continue   # watched by the record manifest
        key = f'{rel}{entry.name}'
        if top == 'people' and not _is_generated_companion_parts(
                (*folders, entry.name), entry.path,
                lambda _p: kinds.judge(key, entry, 'utf-8-sig', is_generated_text)):
            continue
        if top == 'places' and len(folders) == 1:
            path = Path(entry.path)
            if is_place_note_path(path, archive_root) and kinds.judge(
                    key, entry, 'utf-8', lambda text: is_place_page(path, text)):
                continue
        try:
            st = entry.stat()
        except OSError:
            continue
        out[key] = [st.st_mtime_ns, st.st_size]
    kinds.save()
    return out, unreadable


def _is_text_companion(file_path: str, role: object) -> bool:
    """Whether a rebuild reads this attached file's text (`_index_source`:
    a text role and a text suffix)."""
    suffix = os.path.splitext(str(file_path).replace('\\', '/').rsplit('/', 1)[-1])[1]
    return (str(role or '').strip().lower() in TEXT_COMPANION_ROLES
            and suffix.lower() in TRANSCRIPT_TEXT_SUFFIXES)


class _AttachedFiles:
    """Whether each attached file is on disk, and each transcript's time and
    size, answered from one listing per folder.

    A rebuild asks `Path.exists()` of every attached file, and asking it
    again of tens of thousands of files would cost seconds. What the listing
    cannot say for sure (`_lib.FolderListings`) is asked of `os.path.exists`
    / `os.stat`, so each answer is the one the rebuild would get. Paths are
    worked out as `resolve_path` does, with each root resolved once."""

    def __init__(self, archive_root: Path, fha_config: dict) -> None:
        self._root = archive_root
        self._config = fha_config
        self._bases: dict[str, str] = {}
        self._listings = FolderListings()

    def path(self, file_path: str) -> str:
        """`os.fspath(resolve_path(file_path, ...))`, by the same rule."""
        record_path = str(file_path).replace('\\', '/')
        alias, _, rest = record_path.partition('/')
        base = self._bases.get(alias)
        if base is None:
            base = self._bases[alias] = os.fspath(
                resolve_path(alias, self._config, self._root))
        if not rest:
            return base
        if rest.startswith('/'):
            return os.fspath(Path(base, rest))
        return base + os.sep + rest.replace('/', os.sep)

    def exists(self, file_path: str) -> bool:
        text = self.path(file_path)
        entry, sure = self._listings.entry(text)
        if sure:
            return entry is not None
        return os.path.exists(text)

    def stat_key(self, file_path: str) -> list[int] | None:
        text = self.path(file_path)
        state = self._listings.state(text)
        return state and [state.mtime_ns, state.size]


def _stat_key(path) -> list[int] | None:
    """[mtime_ns, size] of a file, or None when it cannot be read."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def _write_refresh_inputs(archive_root: Path, outside: dict[str, list[int]],
                          texts: dict) -> None:
    """Store what the index read outside the record files: the other `.md`
    files (`_outside_md_snapshot`) and each transcript's time and size, both
    taken before the files were read, and whether the archive is a working
    copy. A failed write leaves no file, which `refresh_index` reads as
    "rebuild"."""
    try:
        payload = {'version': _REFRESH_INPUTS_VERSION,
                   'working_copy': is_working_copy(archive_root),
                   'md': outside, 'texts': texts}
        path = _refresh_inputs_path(archive_root)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(payload), encoding='utf-8')
        os.replace(tmp, path)
    except (OSError, ValueError):
        try:
            _refresh_inputs_path(archive_root).unlink()
        except OSError:
            pass


def _read_refresh_inputs(archive_root: Path) -> dict | None:
    # Waits out a read refused while `fha index` swaps the file in, which
    # would otherwise cost `fha report` a whole rebuild.
    try:
        data = json.loads(read_text_waiting(_refresh_inputs_path(archive_root)))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get('version') != _REFRESH_INPUTS_VERSION
            or not isinstance(data.get('md'), dict)
            or not isinstance(data.get('texts'), dict)):
        return None
    return data


def _refresh_plan(archive_root: Path, fha_config: dict, db_path: Path, stored: dict,
                  outside: dict[str, list[int]], *, reach: _Reach, look: bool = True,
                  ) -> tuple[list[str], set[str], dict] | None:
    """What `update_index` must read besides the changed records, so the
    index ends as a rebuild would: (record paths to re-read, other `.md`
    files whose links to re-read, each transcript's time and size now,
    taken before anything is read). None when only a rebuild will do. Without
    `look` no attached file is looked for, and the transcripts keep the time
    and size they were last seen with. Neither is a file in a folder that is
    out of `reach`: its source is not read again on that account."""
    if stored.get('working_copy') != is_working_copy(archive_root):
        return None
    paths: set[str] = set()
    citation_paths: set[str] = set()
    old = stored['md']
    for rel in old.keys() | outside.keys():
        if old.get(rel) != outside.get(rel):
            # A generated companion under people/ is a person file to the
            # rebuild (its search text and person_files row); the rest are
            # read for their links only.
            (paths if rel.startswith('people/') else citation_paths).add(rel)
    if not look:
        return sorted(paths), citation_paths, dict(stored['texts'])
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return None
    files = _AttachedFiles(archive_root, fha_config)
    texts = stored['texts']
    texts_now: dict = {}
    check_disk = not stored['working_copy']
    changed_sids: set[str] = set()
    try:
        source_paths = dict(conn.execute('SELECT id, path FROM sources'))
        for sid, file_path, role, on_disk, size, mtime_ns in conn.execute(
                'SELECT source_id, path, role, exists_on_disk, size, mtime_ns FROM source_files'):
            key = f'{sid}\n{file_path}'
            text = _is_text_companion(file_path, role)
            away = str(file_path).replace('\\', '/').partition('/')[0] in reach.away
            if not away and text:
                texts_now[key] = files.stat_key(file_path)
                if key not in texts or texts[key] != texts_now[key]:
                    away = texts_now[key] is None and reach.hides(file_path)
                    if not away:
                        changed_sids.add(sid)
            if (not away and check_disk and sid not in changed_sids
                    and ((1 if files.exists(file_path) else 0) != on_disk
                         or (size is not None and files.stat_key(file_path) != [mtime_ns, size]))):
                away = not files.exists(file_path) and reach.hides(file_path)
                if not away:
                    changed_sids.add(sid)
            if away and text:
                texts_now.pop(key, None)
                if key in texts:
                    texts_now[key] = texts[key]
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    for sid in changed_sids:
        if sid in source_paths:
            paths.add(_posix(source_paths[sid]))
    return sorted(paths), citation_paths, texts_now


def _catch_up(archive_root: Path, fha_config: dict, *, dry_run: bool = False) -> Result:
    """The nightly job's quick update: the records that changed, and a look
    through every document folder for transcripts and attached files that
    changed, came or went, so that `fha report` need not look
    (`refresh_index`). When it looked is noted last, once all it found is in
    the index, and the note of an earlier look is taken away first: a run that
    failed or was stopped half way leaves none, and the report looks itself.
    The time noted is from before the look began.

    A folder that cannot be reached is passed over, the index keeps what it had
    from there, and `data['away']` names it. The look is then not complete, so
    it is not noted either. `data['looked']` says whether it was."""
    began = time.time()
    if not dry_run:
        _forget_documents_seen(archive_root)
    db_path = archive_root / '.cache' / 'index.sqlite'
    stored = _read_refresh_inputs(archive_root)
    reach = _Reach(archive_root, fha_config)
    unreadable: list[Path] = []
    plan = None
    if stored is not None and db_path.is_file():
        with scan_caches_read_only() if dry_run else contextlib.nullcontext():
            outside, unreadable = _outside_now(archive_root, fha_config, stored, look=True,
                                               reach=reach)
        plan = _refresh_plan(archive_root, fha_config, db_path, stored, outside, reach=reach)
    if plan is None:
        # No index, or no note of what it read besides the records: this
        # update rebuilds the index or leaves that to the next report.
        result = update_index(archive_root, fha_config, changed=True, dry_run=dry_run)
    else:
        paths, citation_paths, texts = plan
        reread_texts: dict = {}
        result = update_index(
            archive_root, fha_config, changed=True, dry_run=dry_run,
            paths={rel: 'it, or a file attached to it, changed since the last look'
                   for rel in paths},
            citation_paths=citation_paths, text_stats=reread_texts)
    record_folders = result.data.get('unreadable_dirs') or []
    away = result.data['away'] = list(dict.fromkeys(
        [*reach.names, *result.data.get('away', ()),
         *(name for name in (_archive_relative(p, archive_root) for p in unreadable)
           if name not in record_folders)]))
    if away and result.exit_code == EXIT_CLEAN:
        result.exit_code = EXIT_WARNINGS
    if dry_run or result.exit_code == EXIT_FAILURE:
        return result
    if result.data.get('mode') != 'full':
        if plan is None:
            return result
        texts.update(reread_texts)
        _write_refresh_inputs(archive_root, outside, texts)
        _note_loose_files(archive_root, fha_config)
    noted = _note_documents_seen(archive_root, fha_config, began, away or record_folders,
                                 {*reach.unused, *result.data.get('away_unused', ())})
    if result.data.get('mode') != 'full':
        result.data['looked'] = noted
    return result


def _note_documents_seen(archive_root: Path, fha_config: dict, began: float,
                         unreadable, unused) -> bool:
    """Note that the document folders were looked through. Not when a folder
    would not open, or when a drive that `roots:` names is not there, unless
    it is one of the `unused` (`_Reach`): then the note of an earlier look
    goes too, and the next report looks itself. Returns whether it was noted."""
    if unreadable or not all(os.path.isdir(resolve_path(alias, fha_config, archive_root))
                             for alias in get_roots(fha_config) if alias not in unused):
        _forget_documents_seen(archive_root)
        return False
    note_index_rounds(archive_root, documents=began, documents_before=None)
    return True


def _rebuild_would_lose(archive_root: Path, fha_config: dict) -> list[str]:
    """The folders out of reach that the index has something from, which a full
    rebuild now would leave out: the nightly job waits with one until they are
    back. Asked of each root, and of each record folder that did not open."""
    reach = _Reach(archive_root, fha_config)
    db_path = archive_root / '.cache' / 'index.sqlite'
    if not db_path.is_file():
        return []        # no index to lose anything from
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            reach.look_at_roots(conn)
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    names = reach.held
    _header, waiting = pending_rebuild_read(
        pending_rebuild_path(archive_root, INDEX_PENDING_TARGET))
    for entry, why in waiting:
        if why == PENDING_UNREADABLE:
            try:
                with os.scandir(archive_root / entry):
                    pass
            except FileNotFoundError:
                pass
            except OSError:
                names = [*names, entry.rstrip('/')]
    return names


def folders_away(archive_root: Path, fha_config: dict) -> list[str]:
    """The folders of `roots:` that cannot be reached now and hold files of the
    archive: those that records list (`_Reach`), and the photo library when
    the photo catalog has photos of it. The helper asks before its long work.
    A folder that nothing is known of, as in a new archive, is not named."""
    if is_working_copy(archive_root):
        return []
    reach = _Reach(archive_root, fha_config)
    with contextlib.suppress(sqlite3.Error):
        catalog = open_photo_catalog(archive_root)
        if catalog is not None:
            with contextlib.closing(catalog):
                if catalog.execute("SELECT 1 FROM photos WHERE path NOT LIKE 'MISSING:%' LIMIT 1").fetchone():
                    reach._root_away('photos', listed=True)
    db_path = archive_root / '.cache' / 'index.sqlite'
    if db_path.is_file():
        with (contextlib.suppress(sqlite3.Error),
              contextlib.closing(sqlite3.connect(str(db_path))) as conn):
            reach.look_at_roots(conn)
    return reach.names


# ── The rows proven a part at a time ──────────────────────────────────────────
#
# A quick update reads what it can tell has changed. For what it cannot tell,
# and for a fault in the tools themselves, the nightly job reads a thirtieth of
# the record files again each night and looks whether their rows change.

_PARTS = 30

# The tables that hold more of a person, a source and a claim, by its id.
_PERSON_TABLES = ('person_variants', 'person_face_tags', 'person_external', 'person_other_pages')
_SOURCE_TABLES = ('source_files', 'source_people', 'source_places', 'source_copies',
                  'source_named_as', 'names_in_sources', 'open_names')
_CLAIM_TABLES = ('claim_persons', 'claim_role_people', 'claim_links')

# The rows a record file puts in the index: by its path, and by the id of the
# record it holds.
_ROWS_BY_PATH = (
    'SELECT * FROM person_files WHERE path=?',
    f'SELECT * FROM {RECORD_PRIVACY_TABLE} WHERE path=?',
    'SELECT * FROM search_log WHERE path=?',
    'SELECT * FROM hypotheses WHERE path=?',
    'SELECT * FROM hypothesis_persons WHERE hypothesis_id IN '
    '(SELECT id FROM hypotheses WHERE path=?)',
    'SELECT * FROM citations WHERE path=?',
    'SELECT * FROM names_in_links WHERE path=?',
    'SELECT c0, c1 FROM notes_fts_content WHERE c0=?',
)
_ROWS_BY_ID = {
    'persons': tuple(f'SELECT * FROM {table} WHERE person_id=?' for table in _PERSON_TABLES),
    'sources': (
        *(f'SELECT * FROM {table} WHERE source_id=?' for table in ('claims', *_SOURCE_TABLES)
          if table != 'source_files'),
        # Without the fingerprint, which is filled in later (`fill_fingerprints`).
        'SELECT path, role, copy, derived, original_filename, date_edtf, exists_on_disk, '
        'in_inventory, is_primary, size, mtime_ns FROM source_files WHERE source_id=?',
        *(f'SELECT * FROM {table} WHERE claim_id IN (SELECT id FROM claims WHERE source_id=?)'
          for table in _CLAIM_TABLES),
        'SELECT c0, c1, c2 FROM transcripts_fts_content WHERE c0=?'),
    'events': tuple(f'SELECT * FROM {table} WHERE event_id=?' for table in
                    ('event_people', 'event_sources', 'event_claims')),
}
_ROWS_OF_PLACES = ('SELECT * FROM places', 'SELECT * FROM place_names',
                   'SELECT * FROM place_history',
                   'SELECT * FROM aliases WHERE canonical_id IN (SELECT id FROM places)')

# Rows whose person, source or claim is not in the index. A right index has
# none. Reading a file again finds what to take out by the record's own row, so
# without that row these would stay and stand twice.
_LEFT_OVER = (
    *(f'DELETE FROM {table} WHERE person_id NOT IN (SELECT id FROM persons)'
      for table in _PERSON_TABLES),
    *(f'DELETE FROM {table} WHERE source_id NOT IN (SELECT id FROM sources)'
      for table in ('claims', *_SOURCE_TABLES)),
    *(f'DELETE FROM {table} WHERE claim_id NOT IN (SELECT id FROM claims)'
      for table in _CLAIM_TABLES),
    'DELETE FROM transcripts_fts WHERE rowid IN (SELECT id FROM transcripts_fts_content '
    'WHERE c0 NOT IN (SELECT id FROM sources))',
    'DELETE FROM aliases WHERE canonical_id NOT IN (SELECT id FROM persons UNION ALL '
    'SELECT id FROM sources UNION ALL SELECT id FROM places UNION ALL SELECT id FROM events)',
)


def _rows_of_files(db_path: Path, rels) -> dict[str, bytes]:
    """{file: a short digest of all its rows}, a small version of what
    `tests/index_equivalence.py` compares. The order of the rows does not
    count, and a row that is there twice counts twice."""
    digests: dict[str, bytes] = {}
    conn = sqlite3.connect(str(db_path))
    try:
        # The family ties of a source's claims: read once for all the files,
        # since no lookup finds a tie by its claim.
        paths = {_native(rel) for rel in rels}
        ties: dict[str, list[tuple]] = {
            sid: [] for sid, path in conn.execute('SELECT id, path FROM sources') if path in paths}
        for sid, *row in conn.execute('SELECT c.source_id, r.* FROM relationships r '
                                      'JOIN claims c ON c.id = r.claim_id'):
            if sid in ties:
                ties[sid].append(tuple(row))
        for rel in rels:
            # places.yaml's notes are kept under this spelling on Windows too.
            path = rel if rel == 'places/places.yaml' else _native(rel)
            found = [(sql, row) for sql in _ROWS_BY_PATH for row in conn.execute(sql, (path,))]
            for table, queries in _ROWS_BY_ID.items():
                for record in conn.execute(f'SELECT * FROM {table} WHERE path=?', (path,)).fetchall():
                    rid = record[0]
                    found.append((table, record))
                    found += [(sql, row) for sql in
                              (*queries, 'SELECT * FROM aliases WHERE canonical_id=?')
                              for row in conn.execute(sql, (rid,))]
                    found += [('relationships', row) for row in ties.get(rid, ())]
            if rel == 'places/places.yaml':
                found += [(sql, row) for sql in _ROWS_OF_PLACES for row in conn.execute(sql)]
            text = '\n'.join(sorted(map(repr, found)))
            digests[rel] = hashlib.sha256(text.encode('utf-8', 'backslashreplace')).digest()
    finally:
        conn.close()
    return digests


def _part_of(rel: str) -> int:
    """Which of the thirty parts a file is in. It goes by the file's name
    alone, so a file stays in its part whatever is added or taken away
    meanwhile, and thirty rounds in a row reach every file."""
    return zlib.crc32(rel.encode('utf-8', 'backslashreplace')) % _PARTS


def _next_part(archive_root: Path) -> int:
    return int(index_rounds(archive_root).get('part', 0)) % _PARTS


def _tonights_part(archive_root: Path, part: int) -> tuple[dict, dict]:
    """The record files whose turn it is, and those that every update reads
    whole (the events, the questions and the research log), each as {file: its
    time and size}. Left out are a file that changed since the index read it (the next quick update
    reads it), one that will not open now, and one whose id another file holds
    too: only a full rebuild settles those rows, and lint names both files."""
    listed = read_path_manifest(index_manifest_path(archive_root)) or {}
    conn = sqlite3.connect(str(archive_root / '.cache' / 'index.sqlite'))
    try:
        shared = json.loads(_meta_value(conn, _SHARED_IDS_KEY) or '[]')
    finally:
        conn.close()
    doubled = {_posix(path.relative_to(archive_root))
               for top, kinds in (('people', 'P'), ('sources', 'SC'))
               for path in _files_declaring(
                   archive_root, top, [rid for rid in shared if id_type_of(rid) in kinds])}
    always = {rel: stamp for rel, stamp in listed.items() if rel.startswith('events/')
              or rel in ('notes/questions.md', 'notes/research-log.md')}
    return {rel: stamp for rel, stamp in sorted(listed.items())
            if _part_of(rel) == part and rel not in doubled
            and _targeted_kind(rel)[0] not in (None, 'links', 'settings', 'capture')
            and file_stamp(archive_root / rel) == stamp
            and _opens(archive_root / rel, archive_root, [])}, always


def _prove_part(archive_root: Path, fha_config: dict) -> int:
    """Read tonight's part of the record files again, as a quick update reads
    changed ones, and return how many had other rows in the index than that
    gives. The update has then put them right, with whatever follows from
    them. How far the rounds have come is noted last: a round stopped half way
    changes nothing, and the next night does the same part.

    A file saved while this runs is not counted: its rows were right until
    then, and the list of read files says whether they are now."""
    began = time.time()
    part = _next_part(archive_root)
    db_path = archive_root / '.cache' / 'index.sqlite'
    files, always = _tonights_part(archive_root, part)
    compared = files | always
    before = _rows_of_files(db_path, compared)
    try:
        with contextlib.closing(sqlite3.connect(str(db_path))) as conn, conn:
            for sql in _LEFT_OVER:
                conn.execute(sql)
        result = update_index(archive_root, fha_config, paths=list(files))
    except (OSError, sqlite3.OperationalError):
        return 0      # another program holds a file, or the index: tomorrow again
    if result.exit_code == EXIT_FAILURE:
        return 0
    wrong = 0
    if result.data.get('mode') != 'full':
        after = _rows_of_files(db_path, compared)
        wrong = sum(before[rel] != after[rel] and file_stamp(archive_root / rel) == stamp
                    for rel, stamp in compared.items())
    done = index_rounds(archive_root) | {f'read_{part}': began}
    read = [done.get(f'read_{n}') for n in range(_PARTS)]
    note_index_rounds(archive_root, **{
        'part': (part + 1) % _PARTS, f'read_{part}': began,
        'put_right': done.get('put_right', 0) + wrong,
        # Every record has been read again since the oldest of the thirty.
        'proven': None if None in read else min(read)})
    return wrong


# Top-level record folders a targeted update re-reads, and what each holds.
_TARGETED_KINDS = {'people': 'person', 'sources': 'source', 'notes': 'note',
                   'events': 'event'}


class _FullRebuildNeeded(Exception):
    """Raised inside a targeted update when its result could differ from a
    full rebuild's. `reason` finishes the sentence "a full rebuild is needed
    because …". `paths` are the files (forward slashes) that caused it: two
    files holding one id, where the index keeps one row per id and only a
    full rebuild settles which copy wins. The update then leaves those files
    as the index had them, notes them for the next full rebuild, and reads
    the rest (`_update_index`)."""

    def __init__(self, reason: str, paths=()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.paths = [_posix(p) for p in paths]


def _posix(rel: str | Path) -> str:
    """An index path (stored with this platform's slashes) as a manifest key."""
    return str(rel).replace('\\', '/')


def _native(rel_posix: str) -> str:
    """A manifest key as the index stores the path (`str(Path.relative_to)`)."""
    return str(Path(rel_posix))


# What else a targeted update reads, beside the record kinds above.
_OTHER_KINDS = ('places', 'place_page', 'settings', 'capture', 'links')


def _targeted_kind(rel: str) -> tuple[str | None, str]:
    """(kind, '') for a file a targeted update reads, else (None, why it is
    left alone). `rel` is archive-relative with forward slashes.

    Kinds: the record kinds of `_TARGETED_KINDS`; 'places' (places.yaml, read
    again whole); 'place_page' (a page in places/, its prose and links);
    'settings' (fha.yaml: its `roots:`); 'capture' (the old capture log,
    noted for a full rebuild); 'links' (any other `.md` file, whose links a
    rebuild reads). Anything else a rebuild never reads, so there is nothing
    to update."""
    parts = rel.split('/')
    if rel == 'fha.yaml':
        return 'settings', ''
    if rel == 'places/places.yaml':
        return 'places', ''
    if rel == 'notes/capture-log.jsonl':
        return 'capture', ''
    if not rel.lower().endswith('.md'):
        return None, f'{rel} is not a file the index reads'
    if parts[0] == 'places' and len(parts) == 2:
        return 'place_page', ''
    if len(parts) > 1 and parts[0] in _TARGETED_KINDS:
        return _TARGETED_KINDS[parts[0]], ''
    if parts[0] in ('.cache', 'out') or '.cache' in parts:
        return None, f'{rel} is not a file the index reads'
    return 'links', ''


def _record_ids(conn: sqlite3.Connection, table: str, rels) -> set[str]:
    """The ids of the persons or sources the index reads from these files
    (forward-slash paths) now."""
    return {row[0] for row in _in_chunks(
        conn, f'SELECT id FROM {table} WHERE path IN ({{}})', {_native(rel) for rel in rels})}


def _names_of(conn: sqlite3.Connection, ids) -> dict[str, set[str]]:
    """{record: every name and id that leads to it}, for these records, as the
    index holds them now. Claim aliases are left out, as in `AliasLookup`."""
    names: dict[str, set[str]] = {rid: set() for rid in ids}
    for rid, alias in _in_chunks(
            conn, "SELECT canonical_id, alias FROM aliases "
            "WHERE kind != 'claim' AND canonical_id IN ({})", names):
        names[rid].add(alias)
    return names


def _changed_meanings(conn: sqlite3.Connection, before: dict[str, set[str]],
                      after: dict[str, set[str]],
                      record_types: tuple[str, ...] | None = None) -> set[str]:
    """Names and ids that mean another record than they did, or one where they
    meant none or several, or the other way round.

    `before` and `after` are `_names_of` for every record this update read
    again, taken before the first was forgotten and now. No other record's
    names moved, so who else holds a name now also held it then, and the old
    meaning is known without keeping a copy of every name in the archive."""
    def holders(names: dict[str, set[str]]) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for rid, aliases in names.items():
            if record_types is None or id_type_of(rid) in record_types:
                for alias in aliases:
                    out.setdefault(alias, set()).add(rid)
        return out

    was, now = holders(before), holders(after)
    moved = {alias for alias in was.keys() | now.keys() if was.get(alias) != now.get(alias)}
    others: dict[str, set[str]] = {}
    for alias, rid in _in_chunks(
            conn, "SELECT alias, canonical_id FROM aliases "
            "WHERE kind != 'claim' AND alias IN ({})", moved):
        if rid not in before and rid not in after and (
                record_types is None or id_type_of(rid) in record_types):
            others.setdefault(alias, set()).add(rid)

    def meaning(held: dict[str, set[str]], alias: str) -> str | None:
        ids = held.get(alias, set()) | others.get(alias, set())
        return next(iter(ids)) if len(ids) == 1 else None

    return {alias for alias in moved if meaning(was, alias) != meaning(now, alias)}


def _files_using(conn: sqlite3.Connection, root: Path, names, table: str,
                 unreadable: list[Path]) -> dict[str, str]:
    """{file (forward slashes): the first of `names` it uses}, in path order,
    from `names_in_sources` or `names_in_links`.

    A file that will not open now is left out, and so keeps the rows it has:
    one that is gone is for `--changed` to find, and a folder that will not
    open is added to `unreadable`, for the caller to note."""
    sql = ('SELECT s.path, n.name FROM names_in_sources n JOIN sources s ON s.id = n.source_id '
           'WHERE n.name IN ({})' if table == 'names_in_sources'
           else 'SELECT path, name FROM names_in_links WHERE name IN ({})')
    found: dict[Path, str] = {}
    for native, name in _in_chunks(conn, sql, names):
        path = root / native
        found[path] = min(name, found.get(path, name))
    return {_posix(path.relative_to(root)): found[path] for path in sorted(found)
            if _opens(path, root, unreadable)}


def _opens(path: Path, root: Path, unreadable: list[Path]) -> bool:
    """Whether a file in the archive opens. When it does not because a folder
    above it will not list, the topmost such folder is added to `unreadable`."""
    try:
        with open(path, 'rb'):
            return True
    except OSError:
        pass
    for folder in reversed(path.relative_to(root).parents):
        try:
            with os.scandir(root / folder):
                pass
        except FileNotFoundError:
            break
        except OSError:
            unreadable.append(root / folder)
            break
    return False


class _FilesById:
    """Record files under one top folder, by the id in their file name. Listed
    once per folder per run (names only, nothing is opened)."""

    def __init__(self, archive_root: Path) -> None:
        self.root = archive_root
        self._by_top: dict[str, dict[str, list[Path]]] = {}

    def named(self, top: str, rid: str) -> list[Path]:
        if top not in self._by_top:
            table: dict[str, list[Path]] = {}
            for path in walk_files(self.root / top, suffix='.md'):
                parsed = parse_filename(path)
                if parsed and parsed.get('id_str'):
                    table.setdefault(normalize_id(parsed['id_str']), []).append(path)
            self._by_top[top] = table
        return self._by_top[top].get(rid, [])


# An id the noted `id:` values can answer for: lowercase letters, digits,
# `_` and `-`, starting and ending with a letter or digit (every s-, p-, c-
# and h- id). `_files_declaring` matches an id followed by a word boundary,
# so `id: s-abc-x` declares s-abc but `id: s-abcx` does not; a noted value
# answers that by its prefixes ending just before a `-`.
_CACHEABLE_ID = re.compile(r'[0-9a-z_](?:[0-9a-z_-]*[0-9a-z_])?')

# Every value written after an `id` key, in the forms `_files_declaring`
# matches. The value is read ahead without being consumed, so a value that
# itself begins `id:` is looked at as a key too, as the old search did.
_ID_VALUE = re.compile(rb'(?<![\w-])["\']?id["\']?[ \t]*:[ \t]*["\']?(?=([\w-]+))')

_ID_LINE_CACHE_VERSION = 1

# A file saved this recently (nanoseconds) is read again next time rather
# than trusted by its time and size: some file systems keep times only to a
# few milliseconds, so a second save that soon, of the same size, would look
# unchanged.
_ID_LINE_SETTLE_NS = 2_000_000_000


class _IdLineCache:
    """The `id:` values each record file holds, noted with the file's time
    and size in `.cache/index-id-lines.sqlite`, so `_files_declaring` reads
    only the files saved since it last looked. The cache only saves time:
    a file whose time or size differs, one too new to trust, or a cache
    that will not open, is read from disk as before."""

    def __init__(self, archive_root: Path) -> None:
        self.root = Path(archive_root)
        self.conn: sqlite3.Connection | None = None
        cache_dir = self.root / '.cache'
        if not cache_dir.is_dir():
            return   # no index here: nothing worth keeping
        path = cache_dir / 'index-id-lines.sqlite'
        self.read_only = not scan_caches_writable()
        if self.read_only:
            # A dry run reads an existing cache but creates and saves nothing.
            if not path.is_file():
                return
            try:
                # Percent-encoded: a '#' in the archive's folder name would
                # otherwise cut the URI before `mode=ro`, and sqlite would
                # create an empty file at the cut-off path.
                self.conn = sqlite3.connect(sqlite_readonly_uri(path), uri=True,
                                            timeout=5)
                if self.conn.execute('PRAGMA user_version').fetchone()[0] != _ID_LINE_CACHE_VERSION:
                    self.conn.close()
                    self.conn = None
            except sqlite3.Error:
                self.conn = None
            return
        for _attempt in range(2):
            conn = None
            try:
                conn = sqlite3.connect(str(path), timeout=5)
                if conn.execute('PRAGMA user_version').fetchone()[0] != _ID_LINE_CACHE_VERSION:
                    conn.execute('DROP TABLE IF EXISTS id_lines')
                    conn.execute(f'PRAGMA user_version = {_ID_LINE_CACHE_VERSION}')
                conn.execute('CREATE TABLE IF NOT EXISTS id_lines (path TEXT PRIMARY KEY, '
                             'top TEXT, mtime_ns INTEGER, size INTEGER, name_id TEXT, '
                             'ids TEXT)')
                self.conn = conn
                return
            except sqlite3.OperationalError:
                if conn is not None:
                    conn.close()
                return   # locked or read-only: read the files instead
            except sqlite3.DatabaseError:
                if conn is not None:
                    conn.close()
                try:   # damaged: it is disposable, so start afresh, once
                    path.unlink(missing_ok=True)
                except OSError:
                    return

    def _noted(self, top: str) -> dict[str, tuple]:
        if self.conn is None:
            return {}
        try:
            return {row[0]: row[1:] for row in self.conn.execute(
                'SELECT path, mtime_ns, size, name_id, ids FROM id_lines WHERE top = ?',
                (top,))}
        except sqlite3.Error:
            return {}

    def files_declaring(self, top: str, wanted: set[str], skip,
                        listed: list | None = None) -> dict[Path, set[str]]:
        """`_files_declaring` for ids that all match `_CACHEABLE_ID`."""
        noted = self._noted(top)
        fresh: list[tuple] = []
        seen: set[str] = set()
        unreadable: list[Path] = []
        settled_before = time.time_ns() - _ID_LINE_SETTLE_NS
        found: dict[Path, set[str]] = {}
        entries = listed if listed is not None else _scan_md_entries(
            self.root / top, on_error=unreadable_dir_recorder(unreadable))
        for folder, entry in entries:
            rel = f'{top}/{folder}{entry.name}'
            seen.add(rel)
            try:
                st = entry.stat()   # before reading: a save in between reads as changed
                key = (st.st_mtime_ns, st.st_size)
            except OSError:
                key = None
            row = noted.get(rel)
            if key is not None and row is not None and (row[0], row[1]) == key:
                name_id, values = row[2], row[3]
            else:
                parsed = parse_filename(entry.name)
                name_id = normalize_id(parsed.get('id_str') or '') if parsed else ''
                read_ok = True
                try:
                    with open(entry.path, 'rb') as fh:
                        blob = fh.read().lower()
                except OSError:
                    # A sync tool or virus scanner holding the file: no ids
                    # this time, but never remembered as "none", or a twin
                    # id in it would stay hidden once the file opens again
                    # with the same size and time.
                    blob = b''
                    read_ok = False
                values = ' '.join(sorted({m.group(1).decode('ascii')
                                          for m in _ID_VALUE.finditer(blob)}))
                if read_ok and key is not None and key[0] < settled_before:
                    fresh.append((rel, top, key[0], key[1], name_id, values))
            if rel in skip:
                continue
            if name_id not in wanted and plainly_without(values, wanted):
                continue
            hits = {name_id} & wanted
            for value in values.split():
                if value in wanted:
                    hits.add(value)
                cut = value.find('-')
                while cut != -1:
                    if value[:cut] in wanted:
                        hits.add(value[:cut])
                    cut = value.find('-', cut + 1)
            if hits:
                found[Path(entry.path)] = hits
        self._save(top, fresh, None if unreadable else set(noted) - seen)
        return found

    def _save(self, top: str, fresh: list[tuple], gone: set[str] | None) -> None:
        if self.conn is None:
            return
        if getattr(self, 'read_only', False):
            self.conn.close()
            self.conn = None
            return
        try:
            with self.conn:
                self.conn.executemany(
                    'INSERT OR REPLACE INTO id_lines VALUES (?,?,?,?,?,?)', fresh)
                if gone:
                    self.conn.executemany('DELETE FROM id_lines WHERE path = ?',
                                          [(rel,) for rel in gone])
        except sqlite3.Error:
            pass   # read-only or busy: the answer stands, the next call reads again
        finally:
            self.conn.close()
            self.conn = None


def _files_declaring(archive_root: Path, top: str, ids, skip=frozenset(),
                     listed: list | None = None) -> dict[Path, set[str]]:
    """{file: the ids it may declare} for the `.md` files under `top` whose
    text has an `id` key naming one of `ids` (a record's own id, or a claim
    or working-answer id in a list), or whose file name carries one. Callers
    confirm each hit by reading the file; a link to an id elsewhere in the
    text is not a hit. `skip` holds forward-slash paths to leave out. `listed`
    is a listing of all of `top` made a moment ago (`_scan_md_entries`), which
    saves making another.

    The key is matched in every way YAML writes it, not only at the start of
    a line: `id : …`, `"id": …` and a claim pasted as a flow mapping
    (`- {id: c-…, value: …}`) all count. A wider net only costs a parse.

    Every file is looked at, but a file unchanged since an earlier call (the
    same time and size) is answered from the ids noted then
    (`_IdLineCache`), so saving one claim no longer reads every source in
    the archive. The answer is the one reading every file gives: an id of
    another shape than the cache can answer for is looked for the old way."""
    wanted = sorted({normalize_id(str(i)) for i in ids if i})
    found: dict[Path, set[str]] = {}
    if not wanted:
        return found
    if all(_CACHEABLE_ID.fullmatch(w) for w in wanted):
        return _IdLineCache(archive_root).files_declaring(top, set(wanted), skip, listed)
    pattern = re.compile(
        rb'(?<![\w-])["\']?id["\']?[ \t]*:[ \t]*["\']?('
        + b'|'.join(re.escape(w.encode('ascii', 'ignore')) for w in wanted)
        + rb')\b')
    for path in walk_files(archive_root / top, suffix='.md'):
        rel = _posix(path.relative_to(archive_root))
        if rel in skip:
            continue
        hits: set[str] = set()
        parsed = parse_filename(path)
        if parsed and normalize_id(parsed.get('id_str') or '') in wanted:
            hits.add(normalize_id(parsed['id_str']))
        try:
            blob = path.read_bytes().lower()
        except OSError:
            blob = b''
        hits |= {m.group(1).decode('ascii') for m in pattern.finditer(blob)}
        if hits:
            found[path] = hits
    return found


def _person_file_identity(path: Path, rec: dict | None = None) -> tuple[str, str] | None:
    """(person id, file kind) for a person file, read the way `_index_person`
    reads it, or None when it names nobody."""
    if rec is None:
        rec = read_record(path)
    parsed = parse_filename(path)
    if rec.get('undecodable'):
        if parsed and parsed['id_type'] == 'P' and not parsed.get('is_companion'):
            return normalize_id(parsed['id_str']), 'profile'
        return None
    meta = rec['meta']
    pid = normalize_id(str(meta.get('id', '')))
    if not is_valid_id(pid) or id_type_of(pid) != 'P':
        pid = parsed['id_str'] if parsed and parsed['id_type'] == 'P' else ''
    if not pid:
        return None
    return normalize_id(pid), person_file_kind(path, meta)


def _record_declares(path: Path, top: str, rid: str) -> bool:
    """Whether a file `_files_declaring` found is really record `rid`."""
    try:
        rec = read_record(path)
    except Exception:
        return False
    if top == 'people':
        ident = _person_file_identity(path, rec)
        return bool(ident and ident[0] == rid
                    and ident[1] not in GENERATED_COMPANION_KINDS)
    return normalize_id(str(rec['meta'].get('id', ''))) == rid


def _work_for_ids(
    conn: sqlite3.Connection, archive_root: Path, ids,
) -> tuple[dict[str, str], str | None, list[str]]:
    """The files to re-read for the ids named: ({path: why}, full-rebuild
    reason or None, ids that name no record). A path the index knows but the
    disk no longer has is in the result too: re-reading it forgets it. When
    no file carries the id in its name, the record folder is searched for a
    file whose `id:` line names it (a hand-named or renamed file). Every id
    is looked at, so an unknown one is reported even beside a place id."""
    work: dict[str, str] = {}
    unknown: list[str] = []
    reason: str | None = None
    files = _FilesById(archive_root)

    def rel_of(path: Path) -> str:
        return _posix(path.relative_to(archive_root))

    def gather(top: str, rid: str, stored: list[str], why: str,
               keep=lambda p: True) -> bool:
        on_disk = [rel_of(p) for p in files.named(top, rid) if keep(p)]
        if not on_disk:
            on_disk = [rel_of(p) for p, hits in
                       _files_declaring(archive_root, top, [rid]).items()
                       if rid in hits and _record_declares(p, top, rid)]
        for rel in on_disk:
            work.setdefault(rel, why)
        for rel in stored:
            if (archive_root / rel).exists():
                work.setdefault(rel, why)
            elif on_disk:
                work.setdefault(rel, f'{why}; the file moved from here')
            else:
                work.setdefault(rel, f'{why}; no file has that id any more, '
                                     'so it comes out of the index')
        return bool(on_disk or stored)

    def stored_paths(sql: str, rid: str) -> list[str]:
        return list(dict.fromkeys(_posix(r[0]) for r in conn.execute(sql, (rid,))))

    for raw in ids:
        rid = normalize_id(str(raw))
        kind = id_type_of(rid) if is_valid_id(rid) else None
        if kind is None:
            unknown.append(str(raw))
            continue
        why = f'you named {rid}'
        if kind == 'L':
            # Places are one file, read again whole.
            work.setdefault('places/places.yaml', why)
            continue
        if kind == 'P':
            stored = stored_paths(
                'SELECT path FROM person_files WHERE person_id=? AND generated=0', rid)
            stored += [r for r in stored_paths('SELECT path FROM persons WHERE id=?', rid)
                       if r not in stored]
            found = gather('people', rid, stored, why,
                           keep=lambda p: not _is_generated_companion(p, archive_root))
        elif kind == 'S':
            found = gather('sources', rid,
                           stored_paths('SELECT path FROM sources WHERE id=?', rid), why)
        elif kind == 'C':
            holds = f'it holds {rid}, which you named'
            found = False
            for (sid,) in conn.execute(
                    'SELECT DISTINCT source_id FROM claims WHERE id=?', (rid,)).fetchall():
                sid = normalize_id(str(sid))
                found = gather('sources', sid, stored_paths(
                    'SELECT path FROM sources WHERE id=?', sid), holds) or found
            if not found:
                located = locate_claim_records(archive_root, [rid])
                if rid in located:
                    work.setdefault(rel_of(located[rid][0]), holds)
                    found = True
        elif kind == 'E':
            found = gather('events', rid,
                           stored_paths('SELECT path FROM events WHERE id=?', rid), why)
        elif kind == 'H':
            # A working answer: the file the index read it from.
            found = False
            for rel in stored_paths('SELECT path FROM hypotheses WHERE id=?', rid):
                work.setdefault(rel, f'it holds {rid}, which you named')
                found = True
        else:
            unknown.append(str(raw))
            continue
        if not found:
            unknown.append(str(raw))
    return work, reason, unknown


def _ids_without_files(archive_root: Path, ids) -> list[str]:
    """The ids no record file on disk holds (or that are not ids at all),
    for when there is no usable index to look them up in. A place id, or an
    id of a kind the targeted update does not read, is never reported: a
    full rebuild reads those anyway."""
    files = _FilesById(archive_root)
    unknown: list[str] = []
    for raw in ids:
        rid = normalize_id(str(raw))
        kind = id_type_of(rid) if is_valid_id(rid) else None
        if kind is None:
            unknown.append(str(raw))
            continue
        top = {'P': 'people', 'S': 'sources', 'E': 'events'}.get(kind)
        if top is not None:
            found = bool(files.named(top, rid)) or any(
                rid in hits and _record_declares(path, top, rid)
                for path, hits in _files_declaring(archive_root, top, [rid]).items())
        elif kind == 'C':
            found = rid in locate_claim_records(archive_root, [rid])
        else:
            found = True
        if not found:
            unknown.append(str(raw))
    return unknown


def _work_for_changes(
    archive_root: Path, stored: dict | None,
    unreadable: list[Path] | None = None, sources: list | None = None, *, dry_run: bool = False,
) -> tuple[dict[str, str], str | None]:
    """Every record file added, edited or deleted since the index last read
    it, from the path manifest: ({path: why}, full-rebuild reason or None).

    The files inside a folder that will not open are not listed, so they
    would read as deleted. They are left as the index has them instead (the
    folder goes into `unreadable`, and the caller notes it for the next full
    rebuild): a drive that is briefly away must not empty the index.
    `sources` receives the listing of sources/ (`record_freshness_snapshot`).

    A list from earlier tools holds times and no sizes. It is compared by time
    this once, and the files that still have theirs get their size noted, so
    the next look compares both."""
    if stored is None:
        return {}, 'there is no record of which files the index last read'
    # One walk gives both the folders that would not open and the files.
    snapshot = record_freshness_snapshot(archive_root, sources)
    blocked = tuple(_archive_relative(p, archive_root).rstrip('/') + '/'
                    for p in snapshot.unreadable)
    if unreadable is not None:
        unreadable.extend(snapshot.unreadable)
    diff = manifest_diff(stored, snapshot.manifest)
    work: dict[str, str] = {}
    for rel in diff['added']:
        work[rel] = 'added since the last update'
    for rel in diff['modified']:
        work[rel] = 'edited since the last update'
    for rel in diff['removed']:
        if not rel.startswith(blocked):
            work[rel] = 'deleted since the last update'
    unsized = {rel: snapshot.manifest[rel] for rel, then in stored.items()
               if not isinstance(then, tuple) and rel in snapshot.manifest and rel not in work}
    if unsized and not dry_run:
        update_path_manifest(index_manifest_path(archive_root), unsized)
    return work, None


def _forget_working_answers(conn: sqlite3.Connection, rel_paths) -> None:
    """Drop the hypotheses and search-log rows read from these files."""
    for rel in rel_paths:
        hids = [r[0] for r in conn.execute('SELECT id FROM hypotheses WHERE path=?', (rel,))]
        for hid in hids:
            conn.execute('DELETE FROM hypothesis_persons WHERE hypothesis_id=?', (hid,))
        conn.execute('DELETE FROM hypotheses WHERE path=?', (rel,))
        conn.execute('DELETE FROM search_log WHERE path=?', (rel,))


def _forget_person_file(conn: sqlite3.Connection, rel: str) -> None:
    """Drop every row a person file put in the index (`_index_person`), by
    its stored path. Its citations go with the citation re-scan."""
    row = conn.execute('SELECT id FROM persons WHERE path=?', (rel,)).fetchone()
    if row:
        pid = row[0]
        for table in _PERSON_TABLES:
            conn.execute(f'DELETE FROM {table} WHERE person_id=?', (pid,))
        conn.execute('DELETE FROM aliases WHERE canonical_id=?', (pid,))
        conn.execute('DELETE FROM persons WHERE id=?', (pid,))
    conn.execute('DELETE FROM person_files WHERE path=?', (rel,))
    conn.execute(f'DELETE FROM {RECORD_PRIVACY_TABLE} WHERE path=?', (rel,))
    delete_fts_rows(conn, 'notes_fts', rel)
    _forget_working_answers(conn, (rel,))


def _forget_source_file(conn: sqlite3.Connection, rel: str) -> None:
    """Drop every row a source file put in the index (`_index_source`), by
    its stored path. Its citations go with the citation re-scan."""
    row = conn.execute('SELECT id FROM sources WHERE path=?', (rel,)).fetchone()
    if row:
        sid = row[0]
        for table in _CLAIM_TABLES:
            conn.execute(f'DELETE FROM {table} WHERE claim_id IN '
                         '(SELECT id FROM claims WHERE source_id=?)', (sid,))
        conn.execute('DELETE FROM claims WHERE source_id=?', (sid,))
        conn.execute('DELETE FROM sources WHERE id=?', (sid,))
        for table in _SOURCE_TABLES:
            conn.execute(f'DELETE FROM {table} WHERE source_id=?', (sid,))
        conn.execute('DELETE FROM aliases WHERE canonical_id=?', (sid,))
        delete_fts_rows(conn, 'transcripts_fts', sid)
    conn.execute(f'DELETE FROM {RECORD_PRIVACY_TABLE} WHERE path=?', (rel,))
    delete_fts_rows(conn, 'notes_fts', rel)


def _index_note_file(conn: sqlite3.Connection, path: Path, archive_root: Path,
                     on_decode_error=None) -> None:
    """One notes file's search text, as `_index_notes` reads it."""
    try:
        content = path.read_text(encoding='utf-8')
    except OSError:
        return
    except UnicodeDecodeError:
        if on_decode_error is not None:
            on_decode_error(path)
        return
    conn.execute('INSERT INTO notes_fts(path, content) VALUES (?,?)',
                 (str(path.relative_to(archive_root)), content))


def _rescan_citations(conn: sqlite3.Connection, archive_root: Path,
                      rels: set[str], alias_map: dict[str, str]) -> None:
    """Re-read the citations of these files (forward-slash paths) with
    `alias_map`, skipping the files the full scan skips (`_index_citations`).
    A file no longer on disk just loses its rows."""
    natives = sorted({_native(r) for r in rels})
    for start in range(0, len(natives), 500):
        chunk = natives[start:start + 500]
        conn.execute(f'DELETE FROM citations WHERE path IN ({",".join("?" * len(chunk))})',
                     chunk)
        conn.execute(f'DELETE FROM names_in_links WHERE path IN ({",".join("?" * len(chunk))})',
                     chunk)
    # Only the pages among these files count. To list every page opens every
    # place note there is, each time somebody saves one fact.
    pages = {path for path in (archive_root / rel for rel in rels)
             if is_place_note_path(path, archive_root) and is_place_page_file(path)}
    packet_out_root = archive_root / 'out'
    for rel in sorted(rels):
        path = archive_root / rel
        if not path.is_file():
            continue
        if '.cache' in path.parts or path.is_relative_to(packet_out_root):
            continue
        if is_place_note_path(path, archive_root) and path not in pages:
            continue
        _index_citations_for_file(conn, path, archive_root, alias_map,
                                  place_page=path in pages)


def _cited_claims(conn: sqlite3.Connection, rels) -> set[str]:
    """The claims these files (forward-slash paths) cite, in the index now."""
    return {row[0] for row in _in_chunks(
        conn, "SELECT DISTINCT token FROM citations WHERE kind = 'C' AND path IN ({})",
        {_native(rel) for rel in rels})}


def _read_or_none(path: Path) -> dict | None:
    try:
        return read_record(path)
    except Exception:
        return None


def _check_shared_person_ids(conn: sqlite3.Connection, root: Path, rels) -> None:
    """Raise `_FullRebuildNeeded` when a person file about to be re-read
    shares its id (and kind) with a file it was not handed. The index keeps
    one row per id, so forgetting one copy would take the other's rows too;
    only a full rebuild settles which copy the index keeps."""
    pairs: dict[tuple[str, str], list[str]] = {}
    for rel in rels:
        for pid, kind in conn.execute(
                'SELECT person_id, kind FROM person_files WHERE path=?', (_native(rel),)):
            pairs.setdefault((normalize_id(pid), kind), []).append(rel)
        path = root / rel
        rec = _read_or_none(path) if path.is_file() else None
        ident = _person_file_identity(path, rec) if rec is not None else None
        if ident:
            pairs.setdefault(ident, []).append(rel)
    if not pairs:
        return
    for path in _files_declaring(root, 'people', {pid for pid, _k in pairs}, set(rels)):
        rec = _read_or_none(path)
        ident = _person_file_identity(path, rec) if rec is not None else None
        if ident in pairs:
            pid, kind = ident
            raise _FullRebuildNeeded(
                f'two person records share the id {pid}' if kind == 'profile'
                else f'two {kind} files share the id {pid}', paths=pairs[ident])


def _source_file_ids(path: Path) -> tuple[str, set[str]]:
    """(source id, claim ids) a source file declares on disk now, ('', set())
    when it declares none (no file, unreadable, no s- id)."""
    rec = _read_or_none(path) if path.is_file() else None
    if rec is None or rec.get('undecodable'):
        return '', set()
    sid = normalize_id(str(rec['meta'].get('id', '')))
    if not sid.startswith('s-'):
        return '', set()   # no id: its claims are never indexed
    cids = {normalize_id(str(c.get('id', ''))) for c in rec['claims'] if isinstance(c, dict)}
    return sid, {c for c in cids if c.startswith('c-')}


def _check_shared_source_ids(conn: sqlite3.Connection, root: Path, rels,
                             listed: list | None = None) -> dict[str, str]:
    """Check the source files about to be re-read against every other source
    file, before anything is forgotten. Returns {other file: why} for the
    files that now hold an id the index still files under one of `rels`
    (a claim moved from one source to another): they are re-read too.

    Raises `_FullRebuildNeeded` when one of `rels` still declares an id that
    another file also declares (a record copied as the start of a new one, a
    claim pasted into a second source): the index keeps one row per id, so
    forgetting one copy would take the other's rows. Only what a file
    declares on disk now can be shared; an id the index records for it that
    it no longer declares has moved, and its new holder is re-read."""
    rels = list(rels)
    extra: dict[str, str] = {}
    while True:
        now_sids: dict[str, list[str]] = {}
        now_cids: dict[str, list[str]] = {}
        old_sids: set[str] = set()
        old_cids: set[str] = set()
        for rel in rels:
            for (sid,) in conn.execute('SELECT id FROM sources WHERE path=?', (_native(rel),)):
                old_sids.add(sid)
                old_cids |= {r[0] for r in conn.execute(
                    'SELECT id FROM claims WHERE source_id=?', (sid,))}
            sid, cids = _source_file_ids(root / rel)
            if sid:
                now_sids.setdefault(sid, []).append(rel)
                for cid in cids:
                    now_cids.setdefault(cid, []).append(rel)
        gone_sids, gone_cids = old_sids - set(now_sids), old_cids - set(now_cids)
        wanted = set(now_sids) | set(now_cids) | gone_sids | gone_cids
        if not wanted:
            return extra
        added = False
        for path in sorted(_files_declaring(root, 'sources', wanted, set(rels), listed)):
            sid, cids = _source_file_ids(path)
            if not sid:
                continue
            if sid in now_sids:
                raise _FullRebuildNeeded(f'two source records share the id {sid}',
                                         paths=now_sids[sid])
            shared = sorted(cids & set(now_cids))
            if shared:
                raise _FullRebuildNeeded(
                    f'two source records hold the claim id {shared[0]}',
                    paths=now_cids[shared[0]])
            moved = sorted(({sid} & gone_sids) | (cids & gone_cids))
            if moved:
                rel = _posix(path.relative_to(root))
                extra[rel] = f'it now holds {moved[0]}, which moved here'
                rels.append(rel)
                added = True
        if not added:
            return extra


def _working_answer_ids(path: Path, whole_file: bool) -> set[str]:
    """The h- ids of the working answers in a research file or the
    questions file, read as the index reads them."""
    if whole_file:
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return set()
    else:
        rec = _read_or_none(path)
        if rec is None or rec.get('undecodable'):
            return set()
        ident = _person_file_identity(path, rec)
        if not ident or ident[1] != 'research':
            return set()
        text = rec['body']
    return {normalize_id(info.get('id') or '')
            for info in parse_question_blocks(text).values() if info.get('id')}


def _check_shared_working_answer_ids(conn: sqlite3.Connection, root: Path,
                                     person_rels, notes_touched: bool) -> dict[str, str]:
    """Check the working answers about to be re-read against every other
    file that holds questions, before anything is forgotten. Returns {other
    file: why} for files that now hold an h- id the index still files under
    one of these (a question moved from a research file into
    notes/questions.md, or back): they are re-read too.

    Raises `_FullRebuildNeeded` when an h- id one of these files declares
    now is also declared by another file (a question copied rather than
    moved): the index keeps one row per id."""
    questions = 'notes/questions.md'
    holders = list(person_rels) + ([questions] if notes_touched else [])
    extra: dict[str, str] = {}
    while True:
        now: dict[str, set[str]] = {}
        old: set[str] = set()
        for rel in holders:
            old |= {r[0] for r in conn.execute('SELECT id FROM hypotheses WHERE path IN (?,?)',
                                               (_native(rel), rel))}
            path = root / rel
            if path.is_file():
                for hid in _working_answer_ids(path, whole_file=(rel == questions)):
                    now.setdefault(hid, set()).add(rel)
        for hid, rels in now.items():
            if len(rels) > 1:
                raise _FullRebuildNeeded(f'two questions share the working-answer id {hid}',
                                         paths=sorted(rels))
        gone = old - set(now)
        wanted = set(now) | gone
        if not wanted:
            return extra
        others = [_posix(r[0]) for r in conn.execute(
            "SELECT path FROM person_files WHERE kind = 'research'")]
        others = [r for r in dict.fromkeys(others + [questions]) if r not in holders]
        added = False
        for rel in others:
            path = root / rel
            try:
                blob = path.read_bytes().lower()
            except OSError:
                continue
            if not any(hid.encode('ascii', 'ignore') in blob for hid in wanted):
                continue
            ids = _working_answer_ids(path, whole_file=(rel == questions))
            shared = sorted(set(now) & ids)
            if shared:
                raise _FullRebuildNeeded(
                    f'two questions share the working-answer id {shared[0]}',
                    paths=sorted(now[shared[0]]))
            moved = sorted(gone & ids)
            if moved:
                extra[rel] = f'it now holds {moved[0]}, which moved here'
                holders.append(rel)
                added = True
        if not added:
            return extra


def _apply_targeted(
    conn: sqlite3.Connection, archive_root: Path, fha_config: dict,
    work: dict[str, str], stored_manifest: dict | None,
    on_parse_error=None, on_decode_error=None, citation_only=(),
    text_stats: dict | None = None, on_text_warning=None,
    skip=frozenset(), unreadable: list[Path] | None = None,
    seconds_left: list[float] | None = None, listed: list | None = None,
) -> dict:
    """Bring the index up to date for the files in `work` inside the caller's
    open transaction. Returns what was read and why, and the path-manifest
    entries to write once the transaction commits. Raises `_FullRebuildNeeded`
    when the result could differ from a full rebuild's; with `paths` set, the
    caller can leave those files out (`skip`) and try again.

    `skip` holds files (forward slashes) left as the index has them; they
    still count as read in the manifest, since the caller notes them for the
    next full rebuild. A folder that would not open is added to `unreadable`
    rather than stopping the update. `seconds_left` is the time there is for
    reading pictures (`_FiledFiles`). `listed` is the listing of sources/ this
    update has made already, if any."""
    root = archive_root
    if unreadable is None:
        unreadable = []
    by_kind: dict[str, list[str]] = {k: [] for k in (*_TARGETED_KINDS.values(), *_OTHER_KINDS)}
    reread: dict[str, str] = {}
    for rel, why in work.items():
        kind, _why_not = _targeted_kind(rel)
        if kind is None or rel in skip:
            continue   # a file left waiting is not read, so not counted as read
        reread[rel] = why
        by_kind[kind].append(rel)
    for rels in by_kind.values():
        rels.sort()
    # Each file's time and size are taken BEFORE it is read: an edit landing
    # mid-run then differs from what the manifest says, so it reads stale.
    # Only the files the manifest watches: a links-only file is not one. A
    # file left waiting counts as read too: the pending log carries it.
    manifest: dict[str, tuple[float, int] | None] = {
        rel: file_stamp(root / rel) for rel in work
        if _targeted_kind(rel)[0] not in (None, 'links')}
    citation_paths: set[str] = set(by_kind['links'])
    deferred: dict[str, str] = {rel: PENDING_DUPLICATE for rel in sorted(skip)}
    read: set[str] = set(reread) - set(skip)
    warned: set[str] = set()
    printed: list[str] = []

    def text_warning_for(rel: str):
        def warn(text: str) -> None:
            printed.append(text)
            warned.add(rel)
            if on_text_warning is not None:
                on_text_warning(text)
        return warn

    # A file sharing an id with one it was not handed would lose rows to
    # the forget below; only a full rebuild can settle which copy wins.
    # A file that now holds an id moved out of one of these is re-read too.
    try:
        moved_in = _check_shared_working_answer_ids(
            conn, root, by_kind['person'], bool(by_kind['note']))
    except _FullRebuildNeeded as need:
        # The questions file is read again whenever any note is: leaving it
        # as it was means leaving this update's notes as they were too.
        if 'notes/questions.md' in need.paths:
            need.paths = sorted((set(need.paths) - {'notes/questions.md'})
                                | set(by_kind['note']))
        raise
    for rel, why in moved_in.items():
        if rel in skip:
            continue
        by_kind[_targeted_kind(rel)[0]].append(rel)
        reread[rel] = why
        read.add(rel)
        manifest[rel] = file_stamp(root / rel)
    _check_shared_person_ids(conn, root, by_kind['person'])

    # fha.yaml reaches the index through `roots:` alone, which decides where
    # each attached file is looked for (`resolve_path`): the sources with a
    # file under a root that changed are read again.
    roots_now = _roots_stamp(fha_config)
    roots_then = _meta_value(conn, _ROOTS_KEY)
    moved_roots: set[str] = set()      # what came from their old place is not kept
    if roots_then != roots_now:
        try:
            old_roots = json.loads(roots_then) if roots_then else None
        except ValueError:
            old_roots = None
        new_roots = json.loads(roots_now)
        moved_sids: set[str] = set()
        for sid, file_path in conn.execute('SELECT source_id, path FROM source_files'):
            alias = str(file_path).replace('\\', '/').split('/', 1)[0]
            if old_roots is None or old_roots.get(alias) != new_roots.get(alias):
                moved_sids.add(sid)
                moved_roots.add(alias)
        for sid in sorted(moved_sids):
            row = conn.execute('SELECT path FROM sources WHERE id=?', (sid,)).fetchone()
            if not row:
                continue
            rel = _posix(row[0])
            if rel in reread or rel in skip:
                continue
            by_kind['source'].append(rel)
            reread[rel] = 'its files are found through roots: in fha.yaml, which changed'
            read.add(rel)
            manifest[rel] = file_stamp(root / rel)
        _set_meta(conn, _ROOTS_KEY, roots_now)

    def people_and_places() -> set[str]:
        ids = _record_ids(conn, 'persons', by_kind['person'])
        if by_kind['places']:
            ids |= {row[0] for row in conn.execute('SELECT id FROM places')}
        return ids

    # Every name of the records read again below, as it stands before each is
    # forgotten (`_changed_meanings`).
    names_before = _names_of(conn, people_and_places())
    old_survivors = _merge_survivors(conn)

    # 0. Places: the whole list, read again as a rebuild reads it. A name or
    # alternate name that changed then shows in the alias maps below, so the
    # records naming it are read again like those naming a renamed person.
    place_warnings: list[str] = []
    if by_kind['places']:
        conn.execute("DELETE FROM aliases WHERE kind != 'claim' AND canonical_id IN "
                     '(SELECT id FROM places)')
        for table in ('places', 'place_names', 'place_history'):
            conn.execute(f'DELETE FROM {table}')
        # `_index_places` files its notes under this literal path.
        delete_fts_rows(conn, 'notes_fts', 'places/places.yaml')
        places_printed: list[str] = []
        place_warnings = _index_places(conn, root, places_printed)
        printed.extend(places_printed)
        if place_warnings or places_printed:
            warned.add('places/places.yaml')

    # 0b. Place pages: their prose, as `_index_place_pages` reads it.
    if by_kind['place_page']:
        pages = {path for path in (root / rel for rel in by_kind['place_page'])
                 if is_place_note_path(path, root) and is_place_page_file(path)}
        for rel in by_kind['place_page']:
            delete_fts_rows(conn, 'notes_fts', _native(rel))
            citation_paths.add(rel)
            path = root / rel
            if path not in pages:
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                if on_decode_error is not None:
                    on_decode_error(path)
                continue
            except OSError:
                continue
            if not is_place_page(path, text):
                continue
            search = place_page_search_text(text)
            if search:
                conn.execute('INSERT INTO notes_fts(path, content) VALUES (?,?)',
                             (str(path.relative_to(root)), search))

    # 0c. The old capture log: nothing writes it any more, and its rows in
    # search_log cannot be told from the research log's, so a change waits
    # for a full rebuild. A log that will not decode is named now, as a
    # rebuild names it.
    if by_kind['capture']:
        for rel in by_kind['capture']:
            deferred[rel] = PENDING_CAPTURE
        read_capture_log_lines(root, on_decode_error)

    # 1. People: forget each file's rows, then read the file again.
    for rel in by_kind['person']:
        _forget_person_file(conn, _native(rel))
        citation_paths.add(rel)
    for rel in by_kind['person']:
        path = root / rel
        if not path.is_file():
            continue
        taken: list[tuple[int, str, str]] = []
        _index_person(conn, path, root, on_parse_error, on_decode_error, taken=taken)
        if taken:
            raise _FullRebuildNeeded(min(taken)[1], paths=[rel])

    # 2. Sources: the changed ones, plus every source that mentions a name or
    # id whose meaning the people and places above changed (a rename, a new
    # namesake, an alias, a merge, a deletion).
    new_survivors = _merge_survivors(conn)
    moved = {p for p in old_survivors.keys() | new_survivors.keys()
             if old_survivors.get(p) != new_survivors.get(p)}
    changed = _changed_meanings(
        conn, names_before, _names_of(conn, names_before.keys() | people_and_places()),
        ('P', 'L'))
    referrers: list[str] = []
    for rel, name in _files_using(conn, root, changed | moved, 'names_in_sources',
                                  unreadable).items():
        if rel in reread or rel in skip:
            continue
        reread[rel] = f'it mentions "{name}", which now means a different record (or none)'
        read.add(rel)
        manifest[rel] = file_stamp(root / rel)
        referrers.append(rel)
    for rel, why in _check_shared_source_ids(conn, root, by_kind['source'] + referrers,
                                             listed).items():
        if rel in skip:
            continue
        reread[rel] = why
        read.add(rel)
        manifest[rel] = file_stamp(root / rel)
        referrers.append(rel)
    kin_people = _kin_people(conn, by_kind['source'] + referrers)
    source_ids = _record_ids(conn, 'sources', by_kind['source'] + referrers)
    names_before.update(_names_of(conn, source_ids))
    reach = _Reach(root, fha_config)
    filed = _FiledFiles(conn, source_ids, seconds_left=seconds_left, reach=reach,
                        moved_roots=moved_roots)
    for rel in by_kind['source'] + referrers:
        _forget_source_file(conn, _native(rel))
        citation_paths.add(rel)
    links = AliasLookup(conn, ('P', 'L'))
    for rel in by_kind['source'] + referrers:
        path = root / rel
        if not path.is_file():
            continue
        taken = []
        _index_source(conn, path, root, fha_config, links, on_parse_error,
                      on_decode_error, survivors=new_survivors,
                      text_stats=text_stats, on_text_warning=text_warning_for(rel),
                      taken=taken, filed=filed)
        if taken:
            raise _FullRebuildNeeded(min(taken)[1], paths=[rel])
    kin_people |= _kin_people(conn, by_kind['source'] + referrers)

    # 3. Notes: each changed note's search text; the questions file and the
    # research log are re-read whole, as `_index_notes` reads them.
    if by_kind['note']:
        for rel in by_kind['note']:
            delete_fts_rows(conn, 'notes_fts', _native(rel))
            citation_paths.add(rel)
        _forget_working_answers(conn, ('notes/questions.md',
                                       _native('notes/research-log.md')))
        for rel in by_kind['note']:
            path = root / rel
            if path.is_file():
                _index_note_file(conn, path, root, on_decode_error)
        _index_notes_questions_and_log(conn, root, on_decode_error)
        read |= {'notes/questions.md', 'notes/research-log.md'}

    # 4. Events: every one, after the claims they gather are final. All are
    # re-read, so all count as up to date afterwards. A folder that will not
    # open loses its events here as it does in a full rebuild.
    events_unreadable: list[Path] = []
    event_rels = [_posix(p.relative_to(root)) for p in event_files(root)]
    gone = {_posix(r[0]) for r in conn.execute('SELECT path FROM events')}
    gone |= {k for k in (stored_manifest or {}) if k.startswith('events/')}
    gone = {rel for rel in gone - set(event_rels) if not (root / rel).exists()}
    for rel in event_rels:
        manifest.setdefault(rel, file_stamp(root / rel))
    for rel in gone:
        manifest[rel] = None
    citation_paths |= set(event_rels) | gone
    read |= set(event_rels) | gone
    names_before.update(_names_of(
        conn, {row[0] for row in conn.execute('SELECT id FROM events')}))
    _clear_event_rows(conn)
    _index_events(conn, root, unreadable_dir_recorder(events_unreadable),
                  on_parse_error, on_decode_error)
    unreadable.extend(events_unreadable)

    # 5. Links: every file whose `[[…]]` links may now resolve differently.
    reread_now = (people_and_places()
                  | _record_ids(conn, 'sources', by_kind['source'] + referrers)
                  | {row[0] for row in conn.execute('SELECT id FROM events')})
    changed = _changed_meanings(
        conn, names_before, _names_of(conn, names_before.keys() | reread_now))
    links_only = [rel for rel in _files_using(conn, root, changed, 'names_in_links', unreadable)
                  if rel not in citation_paths and rel not in skip]
    citation_paths.update(links_only)
    citation_paths |= set(citation_only)
    # A claim's on-demand alias can change when a file here cites it, before or
    # after, or when a source read again holds it.
    claims = _cited_claims(conn, citation_paths)
    _rescan_citations(conn, root, citation_paths, AliasLookup(conn))
    claims |= _cited_claims(conn, citation_paths)
    claims |= {row[0] for row in _in_chunks(
        conn, 'SELECT id FROM claims WHERE source_id IN '
        '(SELECT id FROM sources WHERE path IN ({}))',
        {_native(rel) for rel in by_kind['source'] + referrers})}
    conn.executemany("DELETE FROM aliases WHERE alias = ? AND kind = 'claim'",
                     [(cid,) for cid in claims])
    _register_cited_claim_aliases(conn, {row[0] for row in _in_chunks(
        conn, "SELECT DISTINCT token FROM citations WHERE kind = 'C' AND token IN ({})",
        claims)})

    # 6. Relationships, once, for the people named on a family claim of a
    # re-read source, before or after. Everyone else's come from claims and
    # claim_persons rows that are as they were.
    if kin_people:
        _derive_relationships(conn, kin_people)

    for folder in unreadable:
        deferred.setdefault(_archive_relative(folder, root).rstrip('/') + '/',
                            PENDING_UNREADABLE)
    return {'reread': reread, 'links_rechecked': links_only,
            'events': len(event_rels), 'manifest': manifest,
            'place_warnings': place_warnings, 'printed': printed,
            'warned': warned, 'read': read, 'deferred': deferred,
            'away': reach.names, 'unsure': filed.unsure}


def _still_shared(archive_root: Path, rel: str) -> bool:
    """Whether a file noted earlier for sharing an id with another file
    still does: a person file whose (id, kind) another person file declares,
    or a source whose id or one of whose claim ids another source declares.
    Found from the noted id lines (`_files_declaring`), so it costs about a
    folder listing. A file that is gone, or of another kind, answers False:
    it is read again (forgotten, if gone), as before."""
    path = archive_root / rel
    if not path.is_file():
        return False
    kind = _targeted_kind(rel)[0]
    if kind == 'person':
        rec = _read_or_none(path)
        ident = _person_file_identity(path, rec) if rec is not None else None
        if not ident:
            return False
        for other in _files_declaring(archive_root, 'people', {ident[0]}, {rel}):
            orec = _read_or_none(other)
            if orec is not None and _person_file_identity(other, orec) == ident:
                return True
        return False
    if kind == 'source':
        sid, cids = _source_file_ids(path)
        if not sid:
            return False
        for other in _files_declaring(archive_root, 'sources', {sid} | cids, {rel}):
            osid, ocids = _source_file_ids(other)
            if osid and (osid == sid or ocids & cids):
                return True
        return False
    return False


def _settled_ids(conn: sqlite3.Connection, archive_root: Path) -> tuple[list[str], set[str]]:
    """(the ids two files still share, the files to read again because an id
    of `_SHARED_IDS_KEY` is one file's alone now). Those are the file that
    holds the id and the one the index read its row from: forgetting that one
    drops every row of the id, the other file's included."""
    raw = _meta_value(conn, _SHARED_IDS_KEY)
    waiting: list[str] = []
    files: set[str] = set()
    for rid in json.loads(raw) if raw else []:
        if not is_valid_id(rid):
            continue   # an unfinished id, `c-todo` say: `fha lint` asks for a real one
        top, sql = {
            'P': ('people', 'SELECT path FROM person_files WHERE person_id = ?'),
            'S': ('sources', 'SELECT path FROM sources WHERE id = ?'),
            'C': ('sources', 'SELECT path FROM sources WHERE id IN '
                             '(SELECT source_id FROM claims WHERE id = ?)'),
        }[id_type_of(rid)]
        holders = {_posix(path.relative_to(archive_root))
                   for path in _files_declaring(archive_root, top, [rid])}
        stored = {_posix(row[0]) for row in conn.execute(sql, (rid,))}
        # A file held by another program, or in a folder that will not open,
        # is not a file that is gone: its rows stay until it can be read.
        closed: list[Path] = []
        held = any(not _opens(archive_root / rel, archive_root, closed)
                   and (archive_root / rel).exists() for rel in sorted(stored)) or closed
        if held or any(_still_shared(archive_root, rel) for rel in holders):
            waiting.append(rid)
        else:
            files |= holders | stored
    return waiting, files


def _keep_waiting_people_private(conn: sqlite3.Connection, archive_root: Path,
                                 waiting) -> None:
    """FAIL CLOSED for a person file left waiting because another file holds
    its id: the index keeps the other copy's row, so when the waiting copy
    says the person is living (or unknown), or marks the record restricted,
    the index's row says living too (`unknown` for a restriction) until the
    full rebuild settles which copy counts. Never the other way: a row is
    only ever made more private here."""
    for rel in sorted(waiting):
        if _targeted_kind(rel)[0] != 'person':
            continue
        path = archive_root / rel
        rec = _read_or_none(path) if path.is_file() else None
        if rec is None or rec.get('undecodable'):
            continue
        ident = _person_file_identity(path, rec)
        if not ident or ident[1] != 'profile':
            continue
        meta = rec['meta']
        living = str(meta.get('living', '') or 'unknown').strip().lower()
        restricted = meta.get('restricted') not in (None, False, '', 'false')
        if restricted:
            living = 'unknown'
        if living != 'false':
            conn.execute("UPDATE persons SET living=? WHERE id=? AND living='false'",
                         (living if living in ('true', 'unknown') else 'unknown', ident[0]))


def update_index(
    archive_root: Path, fha_config: dict, ids=(), *, changed: bool = False,
    paths=(), dry_run: bool = False, allow_full_rebuild: bool = True,
    citation_paths=(), text_stats: dict | None = None, on_parse_error=None,
) -> Result:
    """`_update_index`; a `dry_run` saves no cache file in `.cache/` either
    (AGENTS_TOOLING: a dry run writes, moves and deletes nothing)."""
    kwargs = dict(changed=changed, paths=paths, dry_run=dry_run,
                  allow_full_rebuild=allow_full_rebuild,
                  citation_paths=citation_paths, text_stats=text_stats,
                  on_parse_error=on_parse_error)
    if not dry_run:
        return _update_index(archive_root, fha_config, ids, **kwargs)
    with scan_caches_read_only():
        return _update_index(archive_root, fha_config, ids, **kwargs)


def _update_index(
    archive_root: Path, fha_config: dict, ids=(), *, changed: bool = False,
    paths=(), dry_run: bool = False, allow_full_rebuild: bool = True,
    citation_paths=(), text_stats: dict | None = None, on_parse_error=None,
) -> Result:
    """Bring the index up to date for some records instead of rebuilding it.

    `ids` are person, source, claim (its source) or event ids; `paths` are
    record files a command just wrote (absolute or archive-relative), or a
    mapping of such files to why each is read;
    `changed` adds every record file added, edited or deleted since the
    index last read it (the path manifest, so hand edits count too). The
    records that refer to a changed name, alias, id or merge are re-read as
    well, then events (and relationships, when a re-read source holds a claim
    they are made from) are recalculated once.

    Places and fha.yaml are read too (`_targeted_kind`). A full rebuild runs
    only when the index cannot be trusted at all (no index, another schema,
    other tools, no record of which files it read), unless
    `allow_full_rebuild` is False; `data['fallback']` says why either way.
    What the update cannot settle (two files holding one id, a folder that
    will not open, the old capture log) is left as the index had it, noted
    in the pending-rebuild log for the next full `fha index` (#699), and
    listed in `data['deferred']` ({record path or folder: one-word reason});
    `data['pending']` is how many entries the log then holds. A record's files
    in a folder that is out of reach keep the rows they had, and `data['away']`
    names the folder (`_Reach`).
    `dry_run` works everything out and changes nothing: `data['reread']`
    lists each file with the reason. Ids that name no record end the call
    with EXIT_FAILURE and `data['unknown_ids']`, before anything changes.

    `citation_paths` are other `.md` files (archive-relative, outside the
    record folders) whose links are read again, as the rebuild's citation
    scan reads them (`refresh_index`); `text_stats` collects the time and
    size of each transcript re-read, taken before the read.

    Afterwards the index counts as fresh for what was read, and stays stale
    for any other file edited meanwhile (its manifest entry is not touched).
    """
    archive_root = Path(archive_root)
    db_path = archive_root / '.cache' / 'index.sqlite'
    data: dict = {'mode': 'targeted', 'dry_run': dry_run, 'fallback': None,
                  'reread': {}, 'links_rechecked': [], 'db_path': str(db_path)}

    def full(reason: str) -> Result:
        data['fallback'] = reason
        if not allow_full_rebuild:
            data['mode'] = 'none'
            return Result(exit_code=EXIT_CLEAN, data=data)
        if dry_run:
            # A preview answers with the exit the live run would give, so
            # the rebuild runs into a folder that is thrown away afterwards.
            data['mode'] = 'full'
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                preview = build_index(archive_root, fha_config, cache_dir=Path(tmp))
            return Result(exit_code=preview.exit_code, data=data,
                          messages=preview.messages)
        result = build_index(archive_root, fha_config)
        result.data['fallback'] = reason
        result.data['dry_run'] = False
        return result

    def unknown_ids(unknown: list[str]) -> Result:
        data['mode'] = 'none'
        data['unknown_ids'] = unknown
        return Result(exit_code=EXIT_FAILURE, data=data, messages=[Message(
            level='error',
            text=(f'No record has the id {", ".join(unknown)}, so nothing was '
                  'updated. Check the id (a person is p- and ten letters or '
                  'digits, a source s-, a claim c-), or run `fha index '
                  '--changed` to pick up every file you edited.'))])

    status, _detail = sqlite_cache_schema_status(
        db_path, INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'))
    if status != 'fresh':
        # With no usable index to look in, the ids are checked against the
        # files before the rebuild, so a mistyped id still builds nothing.
        unknown = _ids_without_files(archive_root, ids)
        if unknown:
            return unknown_ids(unknown)
        return full('there is no index yet' if status == 'absent'
                    else 'the index was built by another version of the tools')
    # Work out what to read with a plain read connection, closed again before
    # any full rebuild starts.
    unknown: list[str] = []
    reason: str | None = None
    work: dict[str, str] = {}
    unreadable_records: list[Path] = []
    listed: list | None = None
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute('SELECT value FROM meta WHERE key=?',
                           (_TOOLS_FINGERPRINT_KEY,)).fetchone()
        stored = read_path_manifest(index_manifest_path(archive_root))
        if not row or row[0] != tools_fingerprint():
            reason = 'the tools have changed since the index was last rebuilt'
        elif stored is None:
            reason = 'there is no record of which files the index last read'
        elif 'fha.yaml' not in stored and (archive_root / 'fha.yaml').exists():
            # Only a full rebuild writes the whole list; one patched together
            # by single-record updates would call every other file new.
            reason = 'the record of which files the index last read is incomplete'
        if ids:
            # Every id is checked, so a mistyped one is reported even when
            # something else means a full rebuild.
            found, id_reason, unknown = _work_for_ids(conn, archive_root, ids)
            reason = reason or id_reason
            for rel, why in found.items():
                work.setdefault(rel, why)
        if reason is None and changed:
            listing: list = []
            found, reason = _work_for_changes(archive_root, stored, unreadable_records, listing,
                                              dry_run=dry_run)
            # Listed whole, it serves the look for shared ids too.
            listed = None if unreadable_records else listing
            for rel, why in found.items():
                work.setdefault(rel, why)
    finally:
        conn.close()
    if unknown:
        return unknown_ids(unknown)
    if reason:
        return full(reason)
    for raw in paths:
        p = Path(raw)
        try:
            rel = _posix(p.relative_to(archive_root) if p.is_absolute() else p)
        except ValueError:
            continue   # outside the archive: no rebuild reads it either
        if _targeted_kind(rel)[0] is not None:
            work.setdefault(rel, paths[raw] if isinstance(paths, dict)
                            else 'written by this command')
    if not work and not citation_paths and not unreadable_records:
        data['nothing'] = True
        return Result(exit_code=EXIT_CLEAN, data=data)
    skip: set[str] = set()
    still_shared: list[str] = []
    if work:
        conn = sqlite3.connect(str(db_path))
        try:
            still_shared, settled = _settled_ids(conn, archive_root)
        finally:
            conn.close()
        for rel in sorted(settled):
            work.setdefault(rel, 'it shared an id with another file when last read')
        # Files left out earlier for sharing an id are looked at again
        # whenever something changed: the other copy may be gone or
        # renumbered now, and then this file must be read or its record goes
        # missing. One that still shares its id is left out from the start
        # (`_still_shared`, a look at the noted id lines), so waiting copies
        # never cost the update a second pass, however many there are.
        _header, waiting = pending_rebuild_read(
            pending_rebuild_path(archive_root, INDEX_PENDING_TARGET))
        for entry, why in waiting:
            if why == PENDING_DUPLICATE and _targeted_kind(entry)[0] in _TARGETED_KINDS.values():
                if _still_shared(archive_root, entry):
                    skip.add(entry)
                work.setdefault(entry, 'it shared an id with another file when last read')

    parse_warnings: list[tuple[str, str, str]] = []
    unparsed: list[tuple] = []   # for the caller's own `on_parse_error`
    undecodable: list[Path] = []
    printed: list[str] = []

    def note_parse_error(*args) -> None:
        unparsed.append(args)
        _parse_error_recorder(parse_warnings, archive_root)(*args)

    unreadable: list[Path] = list(unreadable_records)
    duplicates: list[str] = []
    seconds_left = [_UPDATE_READ_SECONDS]       # for pictures, all turns together
    while True:
        del parse_warnings[:], unparsed[:], undecodable[:], printed[:]
        unreadable[:] = list(unreadable_records)
        # A preview opens the file as it is: `_get_db` would first run the
        # schema script, a write the rollback below cannot undo.
        conn = sqlite3.connect(str(db_path)) if dry_run else _get_db(archive_root / '.cache')
        try:
            conn.execute('BEGIN IMMEDIATE')
            if not dry_run:
                _drop_half_made(db_path)
            try:
                plan = _apply_targeted(
                    conn, archive_root, fha_config, work, stored,
                    note_parse_error,
                    undecodable_file_recorder(undecodable),
                    citation_only={_posix(r) for r in citation_paths},
                    text_stats=text_stats, on_text_warning=printed.append,
                    skip=frozenset(skip), unreadable=unreadable, seconds_left=seconds_left,
                    listed=listed)
            except _FullRebuildNeeded as need:
                conn.rollback()
                fresh = [p for p in need.paths if p not in skip]
                if not fresh:
                    conn.close()
                    return full(need.reason)
                # Two files hold one id: leave them as the index has them,
                # note them for a full rebuild, and read the rest (#699).
                skip.update(fresh)
                duplicates.append(need.reason)
                conn.close()
                continue
            _keep_waiting_people_private(conn, archive_root, skip)
            warned = set(plan['warned'])
            warned |= {rel for rel, _code, _text in parse_warnings}
            warned |= {_archive_relative(p, archive_root) for p in undecodable}
            _update_warn_files(conn, plan['read'], warned)
            if work:
                _set_meta(conn, _SHARED_IDS_KEY, json.dumps(still_shared))
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
        except BaseException:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()
        break

    if on_parse_error is not None:
        for args in unparsed:
            on_parse_error(*args)
    data['reread'] = plan['reread']
    data['links_rechecked'] = plan['links_rechecked']
    data['links_reread'] = sorted(_posix(r) for r in citation_paths)
    data['events'] = plan['events']
    data['deferred'] = dict(plan['deferred'])
    data['duplicates'] = duplicates
    data['away'] = plan['away']
    data['pending'] = 0
    if not dry_run:
        if plan['unsure']:
            _forget_documents_seen(archive_root)
        # Only files the manifest watches: a generated companion handed in
        # by a command would otherwise read as a deleted file next time.
        # places.yaml, fha.yaml and the old capture log are watched too.
        update_path_manifest(index_manifest_path(archive_root), {
            rel: stamp for rel, stamp in plan['manifest'].items()
            if stamp is None or _targeted_kind(rel)[0] in ('places', 'settings', 'capture')
            or _indexed_record_file(archive_root / rel, archive_root)})
        # The index file must read newer than every file just read, whether
        # or not SQLite has folded its write-ahead log into it yet.
        try:
            os.utime(db_path, None)
        except OSError:
            pass
        if plan['deferred']:
            data['pending'] = pending_rebuild_add(
                archive_root, INDEX_PENDING_TARGET, sorted(plan['deferred'].items()))
        else:
            _header, waiting = pending_rebuild_read(
                pending_rebuild_path(archive_root, INDEX_PENDING_TARGET))
            data['pending'] = len({entry for entry, _why in waiting})

    messages = [Message(level='warning', text=text, path='places/places.yaml')
                for text in plan['place_warnings']]
    messages += [Message(level='warning', text=text, code=code, path=rel)
                 for rel, code, text in parse_warnings]
    data['undecodable'] = [_archive_relative(p, archive_root) for p in undecodable]
    if undecodable:
        messages.append(Message(level='warning',
                                text=_undecodable_files_warning(undecodable, archive_root)))
    folders = list(dict.fromkeys(unreadable))
    data['unreadable_dirs'] = [_archive_relative(p, archive_root) for p in folders]
    if folders:
        messages.append(Message(level='warning',
                                text=_unreadable_folders_warning(folders, archive_root)))
    return Result(
        exit_code=EXIT_WARNINGS if messages or plan['printed'] else EXIT_CLEAN,
        data=data, messages=messages,
        changed=[] if dry_run else [str(db_path)],
    )


def upsert_person(archive_root: Path, fha_config: dict, person_id: str) -> str:
    """Re-read one person's files and everything that refers to them, the
    person twin of `upsert_source`. Returns 'indexed', 'rebuilt' (a full
    rebuild was needed and ran), 'invalid_id' or 'not_found'."""
    pid = normalize_id(person_id)
    if not is_valid_id(pid) or id_type_of(pid) != 'P':
        return 'invalid_id'
    result = update_index(archive_root, fha_config, ids=[pid])
    if result.data.get('unknown_ids'):
        return 'not_found'
    return 'rebuilt' if result.data.get('fallback') else 'indexed'


# ── CLI ───────────────────────────────────────────────────────────────────────

# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Rebuild the search index so timelines, find, and reports see your latest edits.

  fha index                  Full rebuild of everything
  fha index p-xxxx s-xxxx    Update just these records, and the records that
                             name them (fast); a claim id updates its source
  fha index --changed        Update every record file added, edited or
                             deleted since the last update (hand edits too)
  fha index --changed --dry-run
                             List what would be re-read, and why
  fha index --source S-xxxx  Update just one source (older form)
  fha index --catch-up       --changed, and a look through the document folders
                             for changed transcripts and files; or a full
                             rebuild when a quick update left something waiting
                             for one. Then a thirtieth of the records is read
                             again and compared with the index, so in thirty
                             nights all are (the helper runs this)
  fha index --schedule-help  Say how to have this done by itself every day
                             (`fha helper on`)

A quick update reads places and fha.yaml too. What it cannot settle (two
files with one id, a folder that will not open) it notes for the next full
rebuild and says so; `fha lint` counts what is waiting. Only an index from
other tools, or none, is rebuilt whole at once.

The commands that edit records (fha claim, person, confirm, source, event,
process, stubs) update the index themselves as they write. Run
`fha index --changed` after editing a record by hand.

The index is a disposable cache, always rebuildable from your files."""


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'index',
        help='Rebuild the SQLite index from the archive tree',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_index_arguments(p)
    p.set_defaults(func=_run_index_or_schedule_help)


def _add_index_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('ids', nargs='*', metavar='id',
                   help='Update just these records (person, source, claim or event '
                        'ids) and the records that name them')
    p.add_argument('--root', metavar='PATH', help='Archive root')
    p.add_argument('--changed', action='store_true',
                   help='Update every record file added, edited or deleted since '
                        'the last update')
    p.add_argument('--catch-up', action='store_true',
                   help='Like --changed, and look through the document folders for changed '
                        'transcripts and files too; rebuild everything when an earlier '
                        'quick update left something waiting for a full rebuild (`fha helper` '
                        'runs this once a day)')
    p.add_argument('--dry-run', action='store_true',
                   help='With ids or --changed: list what would be re-read and why, '
                        'and change nothing')
    p.add_argument(
        '--source', metavar='s-id',
        help='Upsert only this source (incremental mode)',
    )
    p.add_argument('-v', '--verbose', action='store_true',
                   help='Show progress, or with ids or --changed, each file re-read')
    p.add_argument('--schedule-help', action='store_true',
                   help='Say how to have this done by itself every day: `fha helper on`. '
                        'Sets nothing up itself')
    add_no_wait_argument(p)


def schedule_help_text() -> str:
    """What `--schedule-help` prints: the helper does this now, in one step."""
    return '\n'.join([
        'Run `fha helper on` in your archive folder. It sets up one task on this computer that',
        'does this and more: it takes up the records you changed by hand every 15 minutes, and',
        'once a day it checks the whole archive, while you are not using the computer.',
        'See how it is going with `fha helper`, and turn it off with `fha helper off`.',
        'A nightly task you set up yourself earlier still works. Delete it once the helper is on:',
        'it does the same work a second time.',
    ])


def _run_index_or_schedule_help(args: argparse.Namespace) -> int:
    """The two parts of `fha index` that need no heavy-run lock: `--schedule-help`,
    which only prints, and reading pictures once the index is done, so that no
    other command waits for that (`_run_index` says when, in `pictures_of`)."""
    if not getattr(args, 'schedule_help', False):
        code = _run_index(args)
        if getattr(args, 'pictures_of', None):
            fill_fingerprints(*args.pictures_of, on_start=_say_reading_pictures)
        return code
    archive_root = resolve_root_arg(args, command='fha index')
    if archive_root is None:
        return EXIT_FAILURE
    print(schedule_help_text())
    return EXIT_CLEAN


def _document_files_of(archive_root: Path, fha_config: dict, wanted) -> list[Path]:
    """The files under the documents folder that some sources list, from the
    index just updated. `wanted(id, record path)` picks the sources."""
    conn = sqlite3.connect(str(archive_root / '.cache' / 'index.sqlite'))
    try:
        sids = [sid for sid, path in conn.execute('SELECT id, path FROM sources')
                if wanted(sid, path)]
        listed = [str(file_path).replace('\\', '/') for sid in sids for (file_path,) in
                  conn.execute('SELECT path FROM source_files WHERE source_id=?', (sid,))]
    finally:
        conn.close()
    return [resolve_path(f, fha_config, archive_root) for f in dict.fromkeys(listed)
            if f.startswith('documents/')]


def _say_reading_pages(count: int) -> None:
    """One line before a long read of new saved pages, so it is not taken for a hang."""
    print(f'Reading {count} new saved web pages so searches of them are fast; '
          'this takes a moment once.', flush=True)


def _ready_searches(archive_root: Path, fha_config: dict) -> None:
    """After a full rebuild, read what is new or changed for the searches, so
    that the first one is as fast as the next: the words of saved pages, which
    of them stand in for a record image that was not saved, and the list of
    which words are in which file."""
    warm_page_text_cache(archive_root, fha_config, on_many=_say_reading_pages)
    note_unsaved_images(archive_root, fha_config)
    fill_word_list(archive_root, fha_config)


def _say_reading_pictures(count: int) -> None:
    """One line before the pictures are read, so he knows the index is done."""
    print(f'The index is done. {count} filed picture{"s are" if count != 1 else " is"} still to be read, so that '
          'a second copy of one is noticed quickly. This stops by itself within about a minute, and the next '
          '`fha index` goes on from there. You can go on working in another window, and pressing Ctrl+C here '
          'does no harm.', flush=True)


def _said_no_room(result: Result) -> bool:
    """Whether a full rebuild stopped because the disk is too full, after
    printing what to do about it."""
    if not result.data.get('no_room'):
        return False
    for m in result.messages:
        print(f'ERROR: {m.text}', file=sys.stderr)
    return True


@heavy_command('fha index')
def _run_index(args: argparse.Namespace) -> int:
    """argparse → build_index / upsert_source bridge; returns the exit code.

    Root resolution (including the refusal of a typo'd --root that doesn't
    carry fha.yaml - which once minted an empty .cache/index.sqlite inside
    ANY folder and printed "Index rebuilt" with exit 0) lives in
    `_lib.resolve_root_arg`, the shared chokepoint every tool resolves
    through. The refusal happens before any .cache creation.
    """
    archive_root = resolve_root_arg(args, command='fha index')
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    if getattr(args, 'catch_up', False):
        waiting, damaged = index_pending_count(archive_root)
        away = _rebuild_would_lose(archive_root, fha_config) if waiting or damaged else []
        if away:
            print('A full rebuild of the index is waiting until this can be reached: '
                  f'{", ".join(away)}.')
        elif waiting or damaged:
            plural = 's' if waiting != 1 else ''
            if getattr(args, 'dry_run', False):
                what = ('the list of what is waiting is damaged' if damaged else
                        f'{waiting} record{plural} or file{plural} '
                        f'wait{"s" if waiting == 1 else ""} for one')
                print(f'Would rebuild the whole index, because {what}. Nothing was changed.')
                return EXIT_CLEAN
            began = time.time()
            result = build_index(archive_root, fha_config,
                                 verbose=getattr(args, 'verbose', False))
            if _said_no_room(result):
                return result.exit_code
            _note_documents_seen(archive_root, fha_config, began,
                                 result.data['unreadable_dirs'] or result.data['away'],
                                 result.data['away_unused'])
            _ready_searches(archive_root, fha_config)
            for m in result.messages:
                print(f'WARNING: {m.text}', file=sys.stderr)
            what = ('the list of what was waiting was damaged' if damaged else
                    f'{waiting} record{plural} or file{plural} waited for one')
            print(f'Rebuilt the whole index, because {what}.')
            args.pictures_of = archive_root, fha_config
            return _warn_away(archive_root, fha_config, result)
        args.changed = True
        if not getattr(args, 'dry_run', False):
            args.pictures_of = archive_root, fha_config
        code = _run_targeted(args, archive_root, fha_config)
        if not getattr(args, 'dry_run', False):
            # What the update left for a full rebuild gets one tomorrow, and
            # that reads every file.
            if code != EXIT_FAILURE and not any(index_pending_count(archive_root)):
                wrong = _prove_part(archive_root, fha_config)
                if wrong:
                    print(index_put_right_text(wrong))
        elif code != EXIT_FAILURE and (archive_root / '.cache' / 'index.sqlite').is_file():
            with scan_caches_read_only():
                files, _always = _tonights_part(archive_root, _next_part(archive_root))
            print(f'Would also read {len(files)} record file(s) that have not changed again, '
                  'and compare them with the index.')
        return code
    if (getattr(args, 'ids', None) or getattr(args, 'changed', False)
            or (getattr(args, 'source', None) and getattr(args, 'dry_run', False))):
        return _run_targeted(args, archive_root, fha_config)
    if getattr(args, 'dry_run', False):
        print('A plain `fha index` rebuilds everything, so there is nothing to '
              'list. Add record ids or --changed to see what a targeted update '
              'would re-read.')
        return EXIT_CLEAN

    if getattr(args, 'source', None):
        # Same seam as the full rebuild: collect, then render at this layer.
        parse_warnings: list[tuple[str, str, str]] = []
        rebuilds: list[Result] = []
        status = upsert_source(
            archive_root, fha_config, args.source,
            _parse_error_recorder(parse_warnings, archive_root), rebuilds.append,
        )
        if status == 'invalid_id':
            print(
                f'ERROR: {args.source!r} is not a valid source ID. s-ids look like s-2b3c4d5e6f.',
                file=sys.stderr,
            )
            return EXIT_FAILURE
        if status == 'not_found':
            print(
                f'ERROR: source {args.source} not found under sources/ - nothing indexed.',
                file=sys.stderr,
            )
            return EXIT_FAILURE
        if status == 'index_absent':
            print(
                'ERROR: --source updates an index that is already complete, and this archive has '
                'none these tools can use. Run `fha index` first.',
                file=sys.stderr,
            )
            return EXIT_FAILURE
        if status == 'undecodable':
            print(
                f'ERROR: source {args.source} is not saved as UTF-8 text, so nothing '
                'could be read from it and the index was left exactly as it was. '
                'The file itself is fine and nothing about it was changed - it is '
                'only saved in an older encoding (a Windows editor defaults to one, '
                'commonly cp1252). Open it and save it again choosing UTF-8 (in '
                'Notepad: Save As, then pick UTF-8 from the Encoding menu), then run '
                'this command again.',
                file=sys.stderr,
            )
            return EXIT_FAILURE
        for rebuilt in rebuilds:   # the whole index, so everything it met is said
            if _said_no_room(rebuilt):
                return rebuilt.exit_code
            for m in rebuilt.messages:
                print(f'WARNING: {m.text}', file=sys.stderr)
            print(f'Rebuilt the whole index, because {rebuilt.data["fallback"]}.')
            warm_page_text_cache(archive_root, fha_config, on_many=_say_reading_pages)
            return _warn_away(archive_root, fha_config, rebuilt)
        print(f'Upserted source {args.source}')
        note = index_pending_note(archive_root)
        if note:   # it shares an id with another file, say
            print(note)
        warm_page_text_cache(
            archive_root, fha_config, on_many=_say_reading_pages,
            only=_document_files_of(archive_root, fha_config,
                                    lambda sid, _path: sid == normalize_id(args.source)))
        if parse_warnings:
            for _rel, _code, text in parse_warnings:
                print(f'WARNING: {text}', file=sys.stderr)
            return EXIT_WARNINGS
    else:
        db_path = archive_root / '.cache' / 'index.sqlite'
        status, detail = sqlite_cache_schema_status(
            db_path, INDEX_SCHEMA_VERSION, ('persons', 'sources', 'claims'),
        )
        if status in {'old-schema', 'unreadable'}:
            suffix = f' ({detail})' if detail else ''
            print(
                f'Index cache is out of date or unreadable{suffix}; rebuilding from archive files.'
            )
        result = build_index(archive_root, fha_config, verbose=getattr(args, 'verbose', False))
        if _said_no_room(result):
            return result.exit_code
        _ready_searches(archive_root, fha_config)
        # Render the Result's warnings (the _cmd layer's job): each already
        # names the record and the fix, per the next-step rule.
        for m in result.messages:
            print(f'WARNING: {m.text}', file=sys.stderr)
        if not getattr(args, 'verbose', False):
            print(f'Index rebuilt: {archive_root / ".cache" / "index.sqlite"}', flush=True)
        args.pictures_of = archive_root, fha_config
        return _warn_away(archive_root, fha_config, result)

    return EXIT_CLEAN


def _run_targeted(args: argparse.Namespace, archive_root: Path, fha_config: dict) -> int:
    """`fha index <id>…` / `--changed` / `--dry-run` → update_index, in words."""
    dry_run = getattr(args, 'dry_run', False)
    verbose = getattr(args, 'verbose', False)
    ids = list(args.ids or ()) + ([args.source] if getattr(args, 'source', None) else [])
    if getattr(args, 'catch_up', False) and not ids:
        result = _catch_up(archive_root, fha_config, dry_run=dry_run)
    else:
        result = update_index(archive_root, fha_config, ids=ids,
                              changed=bool(getattr(args, 'changed', False)),
                              dry_run=dry_run)
    if _said_no_room(result):
        return result.exit_code
    data = result.data
    for m in result.messages:
        prefix = 'ERROR' if m.level == 'error' else 'WARNING'
        print(f'{prefix}: {m.text}', file=sys.stderr)
    nightly = bool(getattr(args, 'catch_up', False))
    if nightly or data.get('mode') == 'full':
        result.exit_code = _warn_away(archive_root, fha_config, result)
    if data.get('unknown_ids'):
        return result.exit_code
    reason = data.get('fallback')
    if reason:
        if dry_run:
            print(f'This needs a full rebuild, because {reason}. Nothing was '
                  'changed; run `fha index` to rebuild everything.')
            return result.exit_code
        print(f'Rebuilt the whole index, because {reason}.')
        _ready_searches(archive_root, fha_config)
        return result.exit_code
    if data.get('nothing') and 'looked' in data:
        print('Nothing has changed since the last update, in the records or in the '
              'document folders.' if data['looked'] else
              'Nothing has changed since the last update in what could be reached.')
        note = index_pending_note(archive_root)
        if note:
            print(note)
        return result.exit_code
    if data.get('nothing'):
        print('No record file has changed since the last update. Files outside the '
              'record folders are not watched: after correcting a transcript or adding '
              'or removing a document file, run `fha index s-<id>` for its source; '
              'for anything else, run a full `fha index`.')
        note = index_pending_note(archive_root)
        if note:
            print(note)
        return result.exit_code
    reread = data['reread']
    links = data['links_rechecked']
    other = data['links_reread']    # files outside the record folders, by the nightly look
    if dry_run:
        print('Would re-read:')
        for rel, why in reread.items():
            print(f'  {rel}: {why}')
        for rel in other:
            print(f'  {rel}: added, edited or deleted since the last look')
        if links:
            print('Would re-check the links in:')
            for rel in links:
                print(f'  {rel}')
        deferred = data.get('deferred') or {}
        if deferred:
            print('Would leave for a full rebuild:')
            for entry, why in deferred.items():
                print(f'  {entry}: {_DEFERRED_WHY.get(why, why)}')
        print('Events are recalculated once at the end, and family relationships too '
              'when a file read holds a parent, birth, marriage, divorce or death claim. '
              'Nothing was changed.')
        return result.exit_code
    deferred = data.get('deferred') or {}
    named = sum(1 for why in reread.values() if not why.startswith('it mentions')) + len(other)
    ripple = len(reread) + len(other) - named
    line = f'Index updated: re-read {named} file(s)'
    if ripple:
        line += f' and {ripple} that mention a name or id that changed'
    if links:
        line += f', and re-checked the links in {len(links)} more'
    print(line + '.')
    if verbose:
        for rel, why in reread.items():
            print(f'  {rel}: {why}')
        for rel in other:
            print(f'  {rel}: added, edited or deleted since the last look')
        for rel in links:
            print(f'  {rel}: links re-checked')
    if deferred:
        print(_deferred_line(deferred, data.get('pending', 0)))
        if verbose:
            for entry, why in deferred.items():
                print(f'  {entry}: {_DEFERRED_WHY.get(why, why)}')
    warm_page_text_cache(
        archive_root, fha_config, on_many=_say_reading_pages,
        only=_document_files_of(archive_root, fha_config,
                                lambda _sid, path: _posix(path) in reread))
    return result.exit_code


# What each reason in the index's pending-rebuild log means, in words.
_DEFERRED_WHY = {
    PENDING_DUPLICATE: 'shares an id with another file; the index kept what it had',
    PENDING_UNREADABLE: 'a folder that would not open; the index kept what it had',
    PENDING_CAPTURE: 'the old capture log changed',
    PENDING_UNKNOWN: 'not something a quick update can read',
}


def _deferred_line(deferred: dict, pending: int) -> str:
    """One line for what a quick update left for the next full rebuild."""
    n = len(deferred)
    reasons = sorted({_DEFERRED_WHY.get(r, r).split(';')[0] for r in deferred.values()})
    line = (f'{n} file{"s" if n != 1 else ""} or folder{"s" if n != 1 else ""} '
            f'({"; ".join(reasons)}) wait{"s" if n == 1 else ""} for a full rebuild')
    if pending > n:
        line += f', {pending} in all'
    return line + ': run `fha index` when convenient (`fha lint` keeps count).'



# ── Standalone ────────────────────────────────────────────────────────────────

def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha index',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_index_arguments(parser)
    args = parser.parse_args(argv)
    return _run_index_or_schedule_help(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
