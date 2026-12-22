#!/usr/bin/env python3
"""
photoindex.py - fha photoindex: photo metadata catalog.

  fha photoindex [--full]

Scrapes embedded metadata (exiftool) for every file under the photos root
into a disposable SQLite catalog, `.cache/photos.sqlite`, so the photo
library is searchable without opening Lightroom (or any other catalog tool).
TOOLING §9.

ARCHITECTURE OVERVIEW
----------------------
Photos are never renamed (Lightroom catalog integrity - SPEC §13) and most
are never "processed" into a source record at all, so the filename and the
embedded metadata are the only durable identity a photo carries. This tool
reads that metadata in one batched `exiftool -j` pass per scan and writes it
into a queryable cache, then derives two things on top of the raw rows:

  1. Variation grouping - fronts/backs/copies/negatives/crops of one
     physical photo are one logical photo. Group key is (in priority order)
     a shared `SOURCE:` S-id keyword, then same-directory + same filename
     base_id (`_lib.parse_media_filename`). Conservative by design: never
     groups across directories, never on caption similarity alone.
  2. Person resolution - bare `P-id` keywords (authoritative) → cached face
     region strings matched against `person_face_tags` → name/name_variant
     matches (weakest). The latter two require a fresh `.cache/index.sqlite`;
     absent, stale, or unreadable indexes degrade to pid-keyword-only
     resolution.

Scanning is incremental by (path, mtime, size): unchanged files are not
re-scraped via exiftool (the slow step). Face-region metadata is cached in
SQLite alongside keywords, so grouping, person resolution, and the FTS table
can be recomputed in full after every scan from already-scraped rows.

`fha photoindex reconcile` and `fha photoindex
tag-person` (and its inverse `untag-person`) are the sub-commands that touch on-disk state or embedded
metadata. `reconcile` heals drift between the catalog's
stored paths and what is actually on disk (a file moved outside `fha` is
re-matched when exactly one untracked file has its exact filename and
carries its `SOURCE:` keyword and no other, the rule `fha reconcile`'s
record pass uses (#297); or by the content fingerprint each scan stores for
it (#49); never by trusting the old path, and never by a keyword alone); `tag-person` writes a bare `P-id` keyword into specific photos -
either explicit `--paths` or every photo carrying an ambiguous `--from-face-
tag` name - making a human identification durable in the file itself.
`fha photoindex set-summary` is, the second embedded-
metadata write path: it rewrites a photo's AI summary (`UserComment`,
SPEC §20 rule 5) while preserving any human-written comment text verbatim,
addressed by one catalog path or a whole variation group so fronts/backs/
copies stay consistent.

CODE MAP
--------
  Schema
    _DDL                      - CREATE TABLE statements for photos.sqlite
    _photo_fingerprint        - content identity for one photo: a hash of ALL its JPEG/PNG
                                 picture data, no metadata (#49), or the none:v1 sentinel
    _jpeg_picture_hash / _png_picture_hash - that hash, per format (in _lib, shared with fha process)
    _is_real_fingerprint      - comparable fingerprint (current scheme tag only)
    _FingerprintBudget        - per-run time allowance for fingerprint reads

  Cached-path vocabulary
    _MISSING_PREFIX           - reconcile's synthetic key for a vanished photo
    _live_alias               - the real alias under a MISSING: key (where the photo WAS)
    _is_missing_key           - is this key a vanished photo? (can the file be opened?)
    _alias_is_ignored         - does a cached alias sit under photos_ignore:? (the
                                 stored-path half of the scan walk's pruning)
    _unreadable_dir_recorder  - os.walk onerror collector: (alias, path) per folder
                                 the walk could not list
    _under_unreadable_dir     - is this cached row inside one of those folders?
                                 (unverified, not absent - never swept)
    _unreadable_dir_hold_mtimes - times to backdate the cache behind so an
                                 incomplete walk cannot read 'fresh'

  exiftool integration
    is_catalogued_photo_name  - which files the catalog keeps (imported from _lib, #202)
    _run_exiftool             - batched `exiftool -j -struct` invocation (test seam)
    _SOURCE_KEYWORD_RE, _PID_KEYWORD_RE, _DATE_KEYWORD_RE - keyword patterns
    _extract_keywords         - every keyword: the three keyword fields unioned (_lib)
    (the DATE: keyword vocabulary itself - the SPEC §20 letter grammar, its
     pairing with EXIF DateTimeOriginal, and the non-spec-form test - lives in
     _lib so `fha process` folder triage reads a photo's date by the same rule:
     _keyword_to_edtf / _placeholder_to_edtf / _resolve_photo_edtf /
     _is_nonspec_date_keyword are imported aliases, not local definitions)
    _extract_face_regions     - XMP-mwg-rs:RegionInfo -> list of (name, type, area)
    _row_to_photo             - one exiftool JSON row -> photos table column dict

  Person resolution
    _index_is_fresh           - schema-valid + not-older-than-newest-record check on index.sqlite
    _load_face_tag_index      - person_face_tags + persons name/variants from index.sqlite
    _load_source_people       - source_id -> [P-id] from source record people: lists (source-people tier)
    _resolve_photo_people     - pid-keyword / face-tag / name-match, in confidence order
    _rebuild_photo_people     - recompute photo_people from keywords + face regions + source-people

  Variation grouping
    (_edtf_confidence, the sortable SPEC §20 confidence score, is an imported
     _lib alias - `fha process` triage scores the confident-date signal with it)
    _parsed_of_cached_path    - parse a cached key's filename, MISSING: prefix aside
    _select_group_primary     - the group's primary file (shared: full rebuild + reconcile)
    _group_date_fields        - the group's (edtf_resolved, date_conflict), primary-first
                                 tie-break (shared: full rebuild + reconcile)
    _group_photos             - assign group_id/is_primary/variant_role; build photo_groups

  Query (fha photoindex find)
    _paths_by_person/_keyword/_edtf/_text - one matching-path set per filter
    _group_keys_for           - map each path to its group key (group_id or singleton)
    _primary_path_for         - the primary_path of a group_id
    _matched_filter_groups    - filters -> matched group keys (shared by find + gallery)
    run_find                  - AND the requested filters at the group level;
                                 group-dedupe unless --files

  Gallery (fha photoindex gallery)
    _slugify / _person_display_name - filename slug + display name from a fresh index.sqlite
    _file_uri                 - alias path -> absolute file:// URI (through roots)
    (_humanize_edtf is an imported _lib alias, not a local definition -
     `fha site` needed the same EDTF -> reading-date formatter, #123 follow-up)
    _decade_of                - decade (from the EDTF literal, not _humanize_edtf) for sections
    _chip_label               - variant_role/variant_copy -> a variant chip label
    _disambiguated_slug       - a filter value's filename token, collision-free
    _edtf_slug / _filter_slug_parts - qualifier-preserving EDTF slug + filter filename tokens
    _subtree_token_value      - --under/--not-under in the catalog's own alias form
    _gallery_out_path         - default landing spot or --out override
    _filter_phrase            - "matching keyword ... and text ..." for the filter-only count strip
    _gallery_group_dict       - pre-fetched rows -> one rendered row's data (no SQL)
    _chunk                    - slice a key list into bounded IN () clauses
    _best_via / _verify_label - group's person `via` + the Verify-tail 'why matched' label
    _build_gallery_rows       - batch-fetch all rows in constant queries; split main vs verify
    run_gallery               - build the single-file page; WRITES the .html (via _lib write guard)
    _render_gallery_html      - assemble decade sections + verify tail into the shell
    _today_iso                - today's date (YYYY-MM-DD) for the GENERATED marker
    (page-shell infra - css, template, marker-guarded write, archive title - is
     shared with views via _lib: load_view_css / render_template /
     write_generated_file / archive_title)

  Triage (fha photoindex triage)
    _candidate_groups         - groups with no source_id on any member (unprocessed)
    _score_group              - TOOLING §15b evidence-signal score for one group
    run_triage                - rank candidates, return top N

  Report (fha photoindex report)
    run_report                - list photo_groups with date_conflict=1, all variants' dates/captions

  Reconcile (fha photoindex reconcile)
    _hold_cache_stale         - backdate photos.sqlite so it keeps reading 'stale'
                                 (shared with run_scan; False when the hold failed)
    _move_cached_path         - rename one cached path across every path-keyed table
    _recompute_group_fields   - re-derive one group's primary + resolved date after a
                                 move (same rules as the full rebuild)
    _on_disk_aliases          - alias path -> absolute Path for every file under the photos root
                                 (+ optional collector for folders it could not read)
    _scrape_source_ids        - exiftool read of every SOURCE: keyword on untracked candidates
    _aliases_by_name          - filename -> aliases, for the exact-filename re-tie rule
    _rows_per_source_name     - (S-id, filename) -> catalog rows, the re-tie's sibling check
    _catalog_proposals        - plain report for a sourced row that was not re-tied (#297)
    _content_rematches        - pair vanished rows with untracked files by fingerprint:
                                 one holder catalog-wide, one untracked file (#49, #220 audit)
    run_reconcile             - re-match moved files by exact name + source_id, then by
                                 content fingerprint; flag the rest as MISSING, with a
                                 proposal where a candidate exists

  Tag-person (fha photoindex tag-person)
    run_tag_person_plan       - resolve candidate paths (read-only; CLI previews this before writing)
    BACKUP_MESSAGE_CODE       - the Message code carrying safety-copy notices (§13f)
    _add_backup_messages      - fold the run's safety-copy notices into a Result
    _print_backup_messages    - render them (warnings to stderr, the size line to stdout)
    _run_exiftool_write       - per-file keyword write through _lib.write_embedded_keywords
                                 (IPTC + XMP, #252); reports per-path success/failure rather
                                 than batching all candidates into one call
    _refresh_photo_fts_keywords - resync photo_fts.keywords for just-tagged paths
    apply_tag_person          - write the P-id keyword + update photo_keywords/photo_people/photo_fts
  Untag-person (fha photoindex untag-person; the inverse, same safeguards)
    run_untag_person_plan     - which named photos carry the person's keyword (read-only; CLI previews it)
    apply_untag_person        - take the keyword out of the file + update photo_keywords/photo_people/photo_fts

  Set-summary (fha photoindex set-summary)
    _trailing_ai_block_start  - locate a mixed comment's clearly-delimited trailing AI block
    _compose_user_comment     - pure compose rule: AI text replaces AI text; human text
                                 is preserved verbatim (a mixed comment's trailing AI
                                 block is replaced, its human prefix kept)
    _run_exiftool_read_comments - per-file `exiftool -j -UserComment` read (test seam)
    _run_exiftool_write_comment - per-file `exiftool -UserComment=` write (test seam;
                                 the second original-file write path after _run_exiftool_write)
    _resolve_group_id         - forgiving --group lookup (exact, bare-S-id shorthand,
                                 unambiguous case-insensitive fallback)
    run_set_summary_plan      - resolve targets + read current comments (read-only preview)
    run_set_summary           - WC refusal; per-file read-compose-write; photos/photo_fts mirror

  Scan orchestration
    _migrate_v1_catalog       - upgrade a schema-1 / half-upgraded catalog in ONE transaction
    _repairable_catalog       - upgradable in place (any 1/2 stamps) vs genuinely rebuild
                                 (called by the scan's _get_db and by run_reconcile)
    _unusable_status          - 'old-schema' vs 'unreadable' for a refused catalog
    _get_db                   - open (or create) .cache/photos.sqlite, apply DDL
    run_scan                  - top-level: walk photos root, scrape, group, report

  CLI
    register                  - attach 'photoindex' to the main fha parser; wires 'find',
                                 'gallery', 'triage', 'report', 'reconcile', 'tag-person', 'untag-person',
                                 'set-summary'
    _resolve_root_and_config  - shared --root/fha.yaml preamble for every _cmd_* handler
    _print_photoindex_status  - shared absent/unreadable/stale message + exit-code mapping
    _cmd_scan                 - argparse -> run_scan bridge
    _cmd_find                 - argparse -> run_find bridge
    _cmd_gallery              - argparse -> run_gallery bridge (prints path + file:// URL)
    _cmd_triage               - argparse -> run_triage bridge
    _cmd_report               - argparse -> run_report bridge
    _cmd_reconcile            - argparse -> run_reconcile bridge
    _cmd_tag_person           - argparse -> run_tag_person_plan -> preview/confirm -> apply_tag_person
    _cmd_untag_person         - argparse -> run_untag_person_plan -> preview/confirm -> apply_untag_person
    _cmd_set_summary          - argparse -> run_set_summary_plan -> preview/confirm -> run_set_summary
    _standalone_main          - for `python tools/photoindex.py` direct invocation
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    strip_link_wrapper,
    PNG_SIGNATURE as _PNG_SIGNATURE,
    jpeg_picture_hash as _jpeg_picture_hash,
    png_picture_hash as _png_picture_hash,
    JPEG_PICTURE_SCHEME,
    PNG_PICTURE_SCHEME,
    CACHE_SCHEMA_KEY,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FhaConfigError,
    GeneratedFileParentMissing,
    GeneratedFileRefused,
    INDEX_SCHEMA_VERSION,
    PHOTOINDEX_CONFIG_KEY,
    PHOTOINDEX_SCAN_DUE_KEY,
    PHOTOINDEX_SCHEMA_VERSION,
    BackupRefused,
    OriginalBackup,
    ParsedName,
    Result,
    archive_title,
    configure_utf8_stdout,
    db_mtime,
    edtf_bounds,
    edtf_confidence as _edtf_confidence,
    find_source_records,
    fmt_id_display,
    format_edtf_error,
    format_exiftool_error,
    format_exiftool_webp_error,
    keyword_values_from_row,
    bundle_role,
    grouping_stem as _grouping_stem,
    humanize_edtf as _humanize_edtf,
    id_type_of,
    index_manifest_path,
    is_catalogued_photo_name,
    write_embedded_keywords,
    fha_launcher,
    keyword_fields_from_row,
    read_keyword_row,
    shell_quote,
    PUBLISH_KEYWORD, RELATED_KEYWORD_PREFIX, ALBUM_KEYWORD_PREFIX,
    is_publish_keyword, related_keyword_target, album_keyword_name, album_name_key,
    is_related_keyword,
    site_photo_settings, read_events, read_places_registry,
    is_nonspec_photo_date_keyword as _is_nonspec_date_keyword,
    is_valid_edtf,
    is_valid_id,
    is_working_copy,
    load_fha_yaml,
    load_view_css,
    manifest_diff,
    manifest_has_changed,
    newest_person_record_mtime,
    normalize_date,
    normalize_id,
    read_set_aside,
    is_attached_role,
    parse_media_filename,
    path_to_alias,
    path_to_alias_mapper,
    person_profile_manifest_keys,
    person_profile_path_manifest,
    photo_date_markers_to_edtf as _keyword_to_edtf,
    photo_date_pattern_to_edtf as _placeholder_to_edtf,
    photoindex_config_drift,
    photoindex_config_fingerprint,
    photo_retie_candidates,
    photo_retie_same_named,
    photo_retie_target,
    photoindex_manifest_path,
    photoindex_record_manifest,
    photoindex_status,
    photos_ignore_matcher,
    photos_ignore_patterns as _photos_ignore_patterns,
    probe_sqlite,
    read_path_manifest,
    render_template,
    pip_command,
    requirements_hint,
    resolve_path,
    resolve_photo_edtf as _resolve_photo_edtf,
    resolve_root_arg,
    scan_person_record_ids,
    select_variation_primary,
    sqlite_cache_schema_status,
    sqlite_readonly_uri,
    unreadable_dir_hold_mtimes,
    update_path_manifest,
    variant_role as _variant_role,
    write_cache_meta,
    write_generated_file,
    write_path_manifest,
)
from _lib import add_no_wait_argument, heavy_command  # one long run at a time

configure_utf8_stdout()

# ── Schema (TOOLING §9 plus cached face regions) ─────────────────────────────

_DDL = f"""
PRAGMA user_version={PHOTOINDEX_SCHEMA_VERSION};

-- meta: cache identity and schema version; disposable, rebuilt by `fha photoindex`.
CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,       -- setting name, currently schema_version
  value TEXT NOT NULL         -- setting value, stored as text for readability
);
INSERT OR REPLACE INTO meta(key, value)
  VALUES ('{CACHE_SCHEMA_KEY}', '{PHOTOINDEX_SCHEMA_VERSION}');

-- photos: one cached metadata row per photo file alias.
CREATE TABLE IF NOT EXISTS photos(
  path TEXT PRIMARY KEY, mtime REAL, size INTEGER,
  title TEXT, caption TEXT, user_comment TEXT,
  exif_date TEXT, date_pattern TEXT, edtf TEXT,
  sublocation TEXT, city TEXT, state TEXT, country TEXT,
  gps_lat REAL, gps_lon REAL,
  source_id TEXT,
  group_id TEXT, is_primary INTEGER DEFAULT 0,
  variant_copy TEXT, variant_role TEXT,
  fingerprint TEXT            -- _photo_fingerprint: content identity (#49), NULL if none
);
-- photo_groups: variation groups and the selected primary photo.
CREATE TABLE IF NOT EXISTS photo_groups(
  group_id TEXT PRIMARY KEY, primary_path TEXT,
  edtf_resolved TEXT, date_conflict INTEGER DEFAULT 0, file_count INTEGER
);
-- photo_keywords: flattened Keywords/Subject values for filtering.
CREATE TABLE IF NOT EXISTS photo_keywords(path TEXT, keyword TEXT);
-- photo_face_regions: cached face-region labels and geometry.
CREATE TABLE IF NOT EXISTS photo_face_regions(
  path TEXT, name TEXT, region_type TEXT, area_json TEXT
);
-- photo_people: resolved person references for photo search.
CREATE TABLE IF NOT EXISTS photo_people(path TEXT, person_ref TEXT, via TEXT);
-- photo_fts: full-text search over captions, comments, and keywords.
CREATE VIRTUAL TABLE IF NOT EXISTS photo_fts USING fts5(
  path, title, caption, user_comment, keywords
);

-- Without an index on photos.group_id, _candidate_groups()'s correlated
-- NOT EXISTS degrades to a full scan of `photos` per row of `photo_groups` -
-- O(groups x photos). Measured on 86,480 photos / 84,484 groups (#41): the
-- query extrapolated to ~85 minutes and `fha photoindex triage` was
-- indistinguishable from a hang; with the index it runs in 0.17s. The
-- path-keyed child tables are joined per photo and want the same treatment.
-- IF NOT EXISTS + executescript-on-every-open means existing caches pick
-- these up on the next command, no schema version bump or rescan needed.
CREATE INDEX IF NOT EXISTS idx_photos_group_id        ON photos(group_id);
CREATE INDEX IF NOT EXISTS idx_photo_keywords_path    ON photo_keywords(path);
CREATE INDEX IF NOT EXISTS idx_photo_people_path      ON photo_people(path);
-- A person page asks which photos name this person: by person, not by path.
CREATE INDEX IF NOT EXISTS idx_photo_people_person_ref ON photo_people(person_ref);
CREATE INDEX IF NOT EXISTS idx_photo_face_regions_path ON photo_face_regions(path);
CREATE INDEX IF NOT EXISTS idx_photos_fingerprint     ON photos(fingerprint);
"""

_REQUIRED_SCHEMA = {
    'photos': {
        'path', 'mtime', 'size', 'title', 'caption', 'user_comment', 'exif_date',
        'date_pattern', 'edtf', 'sublocation', 'city', 'state', 'country',
        'gps_lat', 'gps_lon', 'source_id', 'group_id', 'is_primary',
        'variant_copy', 'variant_role', 'fingerprint',
    },
    'photo_groups': {'group_id', 'primary_path', 'edtf_resolved', 'date_conflict', 'file_count'},
    'photo_keywords': {'path', 'keyword'},
    'photo_face_regions': {'path', 'name', 'region_type', 'area_json'},
    'photo_people': {'path', 'person_ref', 'via'},
    'photo_fts': {'path', 'title', 'caption', 'user_comment', 'keywords'},
}

# ── Content fingerprint (#49) ─────────────────────────────────────────────

# The photo library, not the archive, decides where a photo lives: Lightroom
# or a cleanup pass may move or rename it (SPEC §12.1), so a path is not an
# identity. A photo filed as a source carries one in its SOURCE: keyword; the
# rest of the library had nothing, and a moved photo read as one row vanishing
# and an unrelated one appearing. This fingerprint is that missing identity:
# a hash of ALL of the photo's picture data and none of its metadata, so two
# files share it only when their picture data is byte-identical.

# Stored for a file that can never have a fingerprint - a format this does
# not read, or one whose structure does not parse - so the scan does not
# reopen it every run (#220 audit F10). NULL stays "not known yet" (never
# tried, the read failed, or the scan's hashing budget ran out), and only NULL
# is retried. Never compared by reconcile.
_NO_FINGERPRINT = 'none:v1'
# Stored on a MISSING: row whose fingerprint was never known: its file is
# gone, so it can never be read. It does NOT hold reconcile's content gate
# shut and does not count as a holder (owner decision, #220): the
# whole-picture hash already rules out a DIFFERENT picture, so the only risk
# such a row leaves is that it was another copy of the SAME picture - a
# caption landing on an identical picture, rated P3. Set when a row goes
# MISSING: with an unknown fingerprint, and for every such row the upgrade
# (or any writer) finds, so the rule is visible in the data.
_FINGERPRINT_GONE = 'gone:v1'
# meta key: a catalog that gained `photo_face_regions` still needs every photo
# rescraped once to fill it (see `_open_and_apply_schema`).
_FACE_BACKFILL_KEY = 'face_backfill_due'
# Stored when a JPEG/PNG could not be read (locked, vanished mid-scan, too
# large for memory). It is "not known" exactly like NULL - retried by later
# scans, and it holds reconcile's content gate shut until it is read - but it
# records that a read was tried and failed, rather than never attempted.
_FINGERPRINT_RETRY = 'retry:v1'
_JPEG_SUFFIXES = frozenset({'.jpg', '.jpeg', '.jpe', '.jfif'})
_PNG_SUFFIXES = frozenset({'.png'})
# Versioned: a value stored under an older rule (the v1/v2 64 KiB windows,
# #220 rounds 1-4) is never compared with one made by this rule.
# The names live in _lib, because `fha capture --ingest` looks these up too.
_JPEG_SCHEME = JPEG_PICTURE_SCHEME
_PNG_SCHEME = PNG_PICTURE_SCHEME
# Each scan's BACKFILL - fingerprinting rows the catalog already holds without
# one, chiefly after the schema-2 upgrade - spends at most this long inside
# `_photo_fingerprint`; past it, the rest stay unknown and the next scan
# carries on. New and changed files are not rationed (the scan reads them
# anyway), and neither is reconcile (see `_content_rematches`). See TOOLING
# §9 for the measured rate and what it means for a large library.
_FINGERPRINT_BUDGET_SECONDS = 30.0


def _photo_fingerprint(path: Path) -> str | None:
    """A content identity for one photo, `_NO_FINGERPRINT` when it can have
    none, or None when the file could not be read (retry later).

    A hash of ALL of the photo's picture data and none of its metadata
    (`_jpeg_picture_hash`, `_png_picture_hash`), so two files share it only
    when their picture data is byte-identical. A whole-file hash changes the
    moment anything writes metadata (the archive's own `tag-person` and
    `set-summary`, or Lightroom), so the metadata is what it leaves out.
    Earlier versions hashed only the last 64 KiB; three rounds of review
    (#220) built different pictures that agreed on that window - a trailing
    metadata block, a palette, then identical compressed suffixes under
    different upper pixels - so the identity now covers every picture byte.

    Only JPEG and PNG, checked by their own signature bytes, not only by
    name. Every other format gets `_NO_FINGERPRINT`, so it gets no help but
    is never matched wrong: a compressed TIFF's tail is its directory and
    embedded colour profile (two different pictures were measured with
    identical tails, #220 audit F1), and HEIC, DNG and the rest are not
    parsed here at all.

    Cost: one read of the whole file, hashed at C speed - see TOOLING §9 for
    the measured rate - so callers ration it (`_FINGERPRINT_BUDGET_SECONDS`).
    """
    suffix = path.suffix.lower()
    if suffix in _JPEG_SUFFIXES:
        parse, scheme = _jpeg_picture_hash, _JPEG_SCHEME
    elif suffix in _PNG_SUFFIXES:
        parse, scheme = _png_picture_hash, _PNG_SCHEME
    else:
        return _NO_FINGERPRINT
    try:
        data = path.read_bytes()
        digest = parse(data)
    except (OSError, MemoryError):
        # Locked, vanished, or too large to hold in memory here: unknown, not
        # "can never have one" - a later run may read it (#220 audit F3).
        return None
    return f'{scheme}:{digest}' if digest else _NO_FINGERPRINT


def _fingerprint_unknown(value: object) -> bool:
    """True for a stored value that says nothing YET: NULL, `_FINGERPRINT_RETRY`,
    or a tag an older rule wrote (#220 audit F8) - each is recomputed by the
    backfill. `_NO_FINGERPRINT` and `_FINGERPRINT_GONE` are settled answers,
    not unknowns."""
    return value not in (_NO_FINGERPRINT, _FINGERPRINT_GONE) and not _is_real_fingerprint(value)


def _is_real_fingerprint(value: object) -> bool:
    """True for a fingerprint reconcile may compare: one made by the CURRENT
    rule. NULL, the sentinel, and a value stored under an older scheme tag
    are never compared - an old-rule value cannot vouch for this rule's
    identity."""
    return isinstance(value, str) and value.split(':', 1)[0] in (_JPEG_SCHEME, _PNG_SCHEME)


class _FingerprintBudget:
    """An allowance of fingerprint-reading time for one scan's BACKFILL.

    Only rows the catalog already holds without a known fingerprint (the
    schema-2 upgrade's rows, a failed earlier read, a value an older rule
    wrote) are rationed; a file the scan scrapes - new, or changed since the
    last scan - is always fingerprinted, because that read costs less than
    the exiftool pass already running on it (#220 audit F1/F5). The clock
    counts only the time spent inside `_photo_fingerprint`, never the
    scan's own exiftool time.
    """

    def __init__(self, seconds: float | None = None) -> None:
        self.allowance = _FINGERPRINT_BUDGET_SECONDS if seconds is None else seconds
        self.spent = 0.0

    @property
    def exhausted(self) -> bool:
        return self.spent >= self.allowance

    def take(self, path: Path) -> str | None:
        """The fingerprint, `_NO_FINGERPRINT` (answered from the name, free),
        or None when the read failed. Callers check `exhausted` first."""
        suffix = path.suffix.lower()
        if suffix not in _JPEG_SUFFIXES and suffix not in _PNG_SUFFIXES:
            return _NO_FINGERPRINT
        started = time.perf_counter()
        try:
            return _photo_fingerprint(path)
        finally:
            self.spent += time.perf_counter() - started


# ── exiftool integration ──────────────────────────────────────────────────

# Which files count as photos lives in _lib (`is_catalogued_photo_name`, over
# PHOTO_EXTENSIONS), shared with `fha process` and the freshness check.

_EXIFTOOL_FIELDS = [
    '-Title', '-Caption-Abstract', '-XMP-dc:Description', '-UserComment', '-DateTimeOriginal',
    '-Location', '-City', '-State', '-Country', '-GPSLatitude', '-GPSLongitude',
    '-Keywords', '-Subject', '-HierarchicalSubject', '-XMP-mwg-rs:RegionInfo',
]

# Reconcile's bookkeeping prefix for a photo that vanished from disk: the
# cached row is kept (its caption, keywords and dates stay searchable) under
# 'MISSING:' + its last known alias, a key that can never collide with a real
# on-disk path. Defined up here, not down in the reconcile section, because
# every layer that reads cached paths has to know about it - grouping, the
# subtree filters, the gallery, tag-person, set-summary. See run_reconcile.
_MISSING_PREFIX = 'MISSING:'


def _live_alias(path: str) -> str:
    """The real alias path a cached key refers to, with any 'MISSING:' prefix off.

    A missing row's key is a decoration on the path it had, not a different
    path: anything that reasons about WHERE a photo lives (which folder, which
    variation group) must look underneath the prefix, or a vanished front scan
    stops matching the subtree it came from and stops belonging to its own
    physical photo. Anything that reasons about whether a file can be OPENED
    must test the prefix instead and refuse - that is the other half of the
    rule, and `_is_missing_key` is its name.
    """
    return path[len(_MISSING_PREFIX):] if path.startswith(_MISSING_PREFIX) else path


def _is_missing_key(path: str) -> bool:
    """True when a cached path is reconcile's synthetic missing-file key.

    The readable name for `path.startswith(_MISSING_PREFIX)`, used wherever a
    code path is about to touch the file itself (open it, write a keyword,
    link to it from a gallery) and must refuse instead.
    """
    return path.startswith(_MISSING_PREFIX)


_SOURCE_KEYWORD_RE = re.compile(r'^SOURCE:\s*(S-[0-9a-hjkmnp-tv-z]{10})$', re.I)
_PID_KEYWORD_RE = re.compile(r'^P-[0-9a-hjkmnp-tv-z]{10}$', re.I)
_DATE_KEYWORD_RE = re.compile(r'^DATE:\s*(.+)$')

# Bounds how much JSON a single exiftool invocation returns - every batched
# call to _run_exiftool (full scan or reconcile rematch) uses this same chunk
# size. It does NOT bound the command line: file paths travel via an argfile
# (see _run_exiftool), so no OS command-line limit applies at any batch size.
_EXIFTOOL_BATCH_SIZE = 500


def _iter_photo_files(photos_root: Path, ignore: list[str] | None = None, on_error=None):
    """
    Yield catalogable photo files under photos_root, or nothing if it is absent.

    `ignore` patterns (photos_ignore in fha.yaml, #35) are matched by the
    shared `_lib.photos_ignore_matcher` rule, which the freshness check
    (`photoindex_status`) uses too - a file this walk skips must not be a file
    that later marks the catalog stale. A pattern matching a directory prunes
    its whole subtree without walking it - excluding a 63,000-file export
    costs nothing - and a pattern matching a file skips that file.
    fnmatch's '*' crosses folder boundaries ('Flickr*' also matches
    'a/Flickr Export'), and '[' opens a character class - a folder whose name
    contains brackets is matched by escaping them ('Scans [[]2019]').

    `on_error` is os.walk's `onerror` callback, and passing one is not
    optional bookkeeping for any caller that DELETES rows for files it did not
    see. Without it os.walk swallows the OSError from a directory it cannot
    list and simply moves on, so a folder that lost its read permission, or an
    external drive whose subtree unmounted mid-scan, is indistinguishable from
    an empty folder - and the scan's stale-row sweep would then erase the
    catalog rows (keywords, face regions, person matches) for photos still
    sitting on disk, while reporting a clean run. Callers hand in a collector
    and treat every path under a reported directory as unverified rather than
    absent. Callers that only READ the listing (a preview, a count) may pass
    None and simply see fewer files.
    """
    if not photos_root.is_dir():
        return
    patterns = list(ignore or [])
    _ignored = photos_ignore_matcher(patterns)

    for dirpath, dirnames, filenames in os.walk(photos_root, onerror=on_error):
        rel_dir = Path(dirpath).relative_to(photos_root).as_posix()
        prefix = '' if rel_dir == '.' else f'{rel_dir}/'
        if patterns:
            dirnames[:] = [d for d in dirnames if not _ignored(f'{prefix}{d}')]
        for name in filenames:
            p = Path(dirpath) / name
            if not is_catalogued_photo_name(name) or _ignored(f'{prefix}{name}'):
                continue
            # os.walk lists a dangling symlink among the files; the old
            # rglob walker's is_file() dropped it silently, and without this
            # the scan's stat() pass would abort on it.
            if not p.is_file():
                continue
            yield p


def _alias_is_ignored(alias: str, is_ignored) -> bool:
    """True when a catalogued alias path falls under `photos_ignore:` - itself,
    or any folder above it.

    The walk above prunes a matching directory before descending, so a pattern
    naming a folder ('Bulk Export') never has to match the files inside it. A
    cached row is read the other way round: the stored path is all there is,
    with no walk to prune, so every ancestor is tested here. Without that a
    folder pattern would sweep nothing, since no stored key ever equals the
    folder name on its own.

    Takes the alias form the catalog stores ('photos/Bulk Export/a.jpg'), not a
    root-relative path, because that is what the sweep holds. A key that is not
    under the photos alias at all (path_to_alias's absolute-path fallback for a
    file outside the configured root) has no root-relative path for the
    patterns to match, so it is never ignored - the safe answer, since the
    ignore list is written in terms of that root.
    """
    if not alias.startswith('photos/'):
        return False
    parts = alias[len('photos/'):].split('/')
    return any(is_ignored('/'.join(parts[:i])) for i in range(1, len(parts) + 1))


def _unreadable_dir_recorder(fha_config: dict, archive_root: Path, into: list):
    """Build the `on_error` callback that records directories the walk failed on.

    Appends `(alias, absolute Path)` for each one, de-duplicated. The alias is
    what the catalog's own keys are written in, so the sweep can ask "is this
    stored row underneath a folder I could not read?" with `_under_subtree` -
    the same containment rule `--under` uses - instead of inventing a second
    one. The absolute Path is kept because the stale-hold needs a real mtime
    off the filesystem.

    A directory whose name will not convert to an alias (an unreadable path
    outside the configured photos root) is still recorded, under its
    forward-slash spelling: forgetting it entirely would be the one outcome
    that lets the sweep delete rows the scan could not verify.
    """
    def note(err: OSError) -> None:
        name = getattr(err, 'filename', None)
        if not name:
            return
        path = Path(name)
        try:
            alias = path_to_alias(path, 'photos', fha_config, archive_root)
        except OSError:
            alias = str(name).replace('\\', '/')
        if not any(existing == alias for existing, _p in into):
            into.append((alias, path))
    return note


def _under_unreadable_dir(alias: str, unreadable: list) -> bool:
    """True when a catalogued alias sits inside a directory the walk could not read.

    'Inside' includes the directory itself, and the comparison runs on the live
    alias underneath any 'MISSING:' prefix - `_under_subtree` handles both, and
    reusing it is what keeps this from becoming a third spelling of "is this
    path under that folder".
    """
    return any(_under_subtree(alias, d) for d, _p in unreadable)


def _unreadable_dir_hold_mtimes(unreadable: list) -> list[float]:
    """File times the cache must sit behind so an incomplete walk reads 'stale'.

    A directory the scan could not list has no readable file inside it to
    watermark against, so the times taken are the directory's own and its
    parent's. The parent matters: `photoindex_status` never yields an
    unreadable directory from its own walk (os.walk drops it), so the
    directory's mtime may not be in the watermark at all - but the parent's
    is, because reaching the child means the parent listed fine. Sitting
    behind both is what makes the catalog keep reporting itself out of date
    until a scan can actually see the subtree.

    The times themselves come from the shared `_lib.unreadable_dir_hold_mtimes`
    (the same rule now applies to the record tree, not just the photos root);
    this wrapper only unwraps the (alias, path) pairs the photo scan keeps for
    its own reporting.
    """
    return unreadable_dir_hold_mtimes(path for _alias, path in unreadable)


def _record_dir_label(path: Path, archive_root: Path) -> str:
    """A record folder's name as the human filed it - 'sources/photos', not /Users/….

    Report output can be committed or attached to a record, so it carries the
    archive-relative spelling and never a local absolute path. A folder that
    somehow sits outside the archive keeps its own spelling with backslashes
    normalised, because naming it wrongly is worse than naming it long.
    """
    try:
        return Path(path).relative_to(archive_root).as_posix()
    except ValueError:
        return str(path).replace('\\', '/')


def _run_exiftool(paths: list[Path], fields: list[str] | None = None) -> list[dict]:
    """
    Run one batched `exiftool -j -struct` call over `paths` and return the
    parsed JSON rows. `fields` narrows the tags read (default: the catalog's
    full `_EXIFTOOL_FIELDS`); reconcile's record pass asks for keywords only.

    This is the seam a test harness replaces to inject pre-cooked JSON
    without requiring exiftool on PATH (tests/fixtures/photo-fixture/) -
    keep its signature (list of paths in, list of JSON-row dicts out)
    stable. `-n` forces numeric GPS output (default exiftool formats GPS as
    a DMS string); `-struct` is required for RegionInfo to come back as a
    nested object instead of a flattened/skipped field.
    """
    if not paths:
        return []
    # The file list travels to exiftool on STDIN (`-@ -`), never on the
    # command line, for two reasons (#34):
    #   * no OS command-line limit applies - 500 paths averaging ~110 chars
    #     overflow Windows' 32,767-char cap, and CreateProcess's WinError 206
    #     reaches Python as FileNotFoundError, which used to be misreported as
    #     "exiftool is not installed" while doctor said it was healthy;
    #   * decomposed-Unicode filenames (NFD, typical of files that came via
    #     macOS) resolve only this way - measured: a name carrying a combining
    #     grave accent (U+0300) failed as "File not found" both bare and with
    #     `-charset filename=utf8` on the command line, and read cleanly as a
    #     UTF-8 argfile line under that charset flag.
    # Stdin rather than a temp argfile because `-charset filename=utf8` also
    # governs how exiftool decodes the argfile's own PATH, and a %TEMP% under
    # a non-ASCII Windows profile ('C:\Users\José\...') then fails to open
    # on every batch. surrogateescape round-trips a POSIX filename that is not
    # valid UTF-8 as its raw bytes, the way subprocess argv would have.
    # `-Error` asks for exiftool's per-file error as a JSON field, so a file
    # it could open but not read (empty, truncated) is identifiable per row.
    stdin_bytes = b''.join(
        str(p).encode('utf-8', 'surrogateescape') + b'\n' for p in paths)
    cmd = [
        'exiftool', '-charset', 'filename=utf8', '-@', '-',
        '-j', '-struct', '-n', '-Error',
    ] + list(fields or _EXIFTOOL_FIELDS)
    try:
        proc = subprocess.run(
            cmd, check=False, capture_output=True, input=stdin_bytes)
    except FileNotFoundError as e:
        # Defensive: with the paths on stdin a too-long command line should be
        # impossible, but if one ever reappears, do not blame a binary that
        # is present.
        if getattr(e, 'winerror', None) == 206:
            raise RuntimeError(
                'exiftool could not be started: the command line was too '
                'long. This is a bug in fha, not a problem with your '
                'photos - please report it.'
            ) from e
        raise RuntimeError(format_exiftool_error('fha photoindex')) from e
    # Decode leniently: exiftool writes stderr in the console codepage on
    # Windows, and a stray undecodable byte there must not become a
    # UnicodeDecodeError that hides the real message.
    stdout = proc.stdout.decode('utf-8', 'replace')
    stderr = proc.stderr.decode('utf-8', 'replace').strip()
    # exiftool exits non-zero when ANY file in the batch fails while still
    # emitting valid JSON for the ones that succeeded. Take the partial result
    # and let the caller decide what a missing row means (#34) - raising here
    # threw away a whole batch of good reads over one unreadable file.
    rows: list[dict] = []
    if stdout.strip():
        try:
            rows = json.loads(stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(f'exiftool returned invalid JSON: {e}') from e
    if proc.returncode != 0 and not rows:
        # No JSON at all. Either every file in the batch was unreadable (the
        # common shape: an incremental scan whose one changed file is locked,
        # or a one-file tail batch) - exiftool then reports the per-file
        # errors and a 'N files could not be read' tally - or exiftool itself
        # failed (bad option, broken install). Only the latter is fatal; the
        # former is exactly the skip-and-warn case the caller handles.
        if re.search(r'files? could not be read|^Error: .+ - ', stderr, re.M):
            return []
        raise RuntimeError(f'exiftool failed while scanning photos: {stderr}')
    return rows


def _as_list(value: object) -> list[str]:
    """Normalize an exiftool scalar/list field value into a list of strings."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def _extract_keywords(row: dict) -> list[str]:
    """Every keyword on one photo: IPTC Keywords, XMP dc:subject and Lightroom's
    lr:hierarchicalSubject unioned, de-duplicated, in order.

    The union itself is `_lib.keyword_values_from_row`, the one reader every
    tool shares (#252), so the catalog sees a `SOURCE:`/P-id keyword in
    whichever field it sits - the same answer `fha process` and `fha lint`
    get for the same file.
    """
    return keyword_values_from_row(row)


def _best_group_date(edtfs: list[str]) -> tuple[str | None, int | None]:
    """
    Resolve a group's (edtf_resolved, date_conflict) from its dated variants.

    `edtfs` is in the caller's deterministic tie-break order (max() keeps the
    first of equals); the best-confidence variant wins (SPEC §20 scoring via
    _edtf_confidence). date_conflict is three-state (#40): None when fewer
    than two variants carry a date ("nothing to compare" - previously
    reported as 0, which read as "no conflict" and was indistinguishable
    from it), else 0/1 from a bounds-overlap check.
    """
    if not edtfs:
        return None, None
    best = max(edtfs, key=_edtf_confidence)
    if len(edtfs) < 2:
        return best, None
    conflict = 0
    bounds = [edtf_bounds(e) for e in edtfs]
    for i in range(len(bounds)):
        for j in range(i + 1, len(bounds)):
            if bounds[i][1] < bounds[j][0] or bounds[j][1] < bounds[i][0]:
                conflict = 1
    return best, conflict


def _parsed_of_cached_path(path: str) -> ParsedName:
    """Parse the filename a cached key names, ignoring any 'MISSING:' prefix.

    A vanished row's key is a decoration on the path it had (`_live_alias`),
    so the variation grammar is read off the real filename underneath - or a
    missing front scan would parse as a file literally named
    'MISSING:photos/x-front.jpg' and stop looking like a front scan at all.
    """
    return parse_media_filename(Path(_live_alias(path)).stem)


def _select_group_primary(paths: list[str], parsed_of=_parsed_of_cached_path) -> str:
    """The primary member of a variation group, from its cached path keys.

    Primary = a file with no variant/role/crop suffix at all (the plain scan),
    then a front scan, then the lexicographically-first path - the rule
    `_lib.select_variation_primary` owns, shared with `fha process` so both
    tools flag the same file. A vanished member is passed over while any live
    one remains: the primary is the file a human opens, and naming a MISSING:
    path for a photo still on disk under another name would be a lie about the
    group. An all-missing group keeps its own path, which is what tells
    reconcile and the reader what it is.

    One function because two callers need the answer: the full rebuild
    (`_group_photos`) and reconcile's narrower patch
    (`_recompute_group_fields`) both write `photo_groups.primary_path` and
    both break equal-confidence date ties by it. When they decided it
    separately they disagreed, and a group's primary and resolved date
    depended on which maintenance command ran last.

    `parsed_of` lets a caller that has already parsed every path hand those
    answers in, rather than have each path parsed again for every comparison.
    """
    live = [p for p in paths if not _is_missing_key(p)]
    return select_variation_primary(live or paths, parsed_of)


def _group_date_fields(
    members: list[tuple[str, str | None]], primary: str,
) -> tuple[str | None, int | None]:
    """A group's (edtf_resolved, date_conflict) from its members' cached dates.

    `members` is [(cached path, edtf or None), ...] for the whole group,
    vanished members included - they are dropped here, in one place: a group
    must not keep reporting a resolved date, or a conflict badge, that only a
    file no longer on disk carried.

    Candidates are ordered with the primary file first, then lexicographically,
    so a confidence tie (two variants both 'year only, no marker') resolves to
    the primary's date rather than to whichever path happens to sort first -
    `_best_group_date` keeps the first of equals. That ordering is the whole
    reason this is a shared function: the full rebuild applied it and
    reconcile's patch did not, so flagging an unrelated third variant missing
    changed a group's date to the lexicographically-first variant and the next
    full scan changed it back, leaving date filters and galleries dependent on
    which command ran last.
    """
    dated = sorted(
        ((edtf, path) for path, edtf in members if edtf and not _is_missing_key(path)),
        key=lambda pair: (pair[1] != primary, pair[1]),
    )
    return _best_group_date([e for e, _p in dated])


def _extract_face_regions(row: dict) -> list[tuple[str, str, str | None]]:
    """
    Return [(name, type, area_json), ...] from XMP-mwg-rs:RegionInfo.

    Region area is cached as compact JSON text because exiftool's structure is
    metadata-provider dependent. Keeping it as JSON preserves the durable
    rectangle/shape details for later query/report work without freezing a
    premature column set into this first photoindex pass.
    """
    region_info = row.get('RegionInfo')
    if not isinstance(region_info, dict):
        return []
    regions = region_info.get('RegionList')
    if not isinstance(regions, list):
        return []
    out = []
    for r in regions:
        if isinstance(r, dict) and r.get('Name'):
            area = r.get('Area')
            area_json = (
                json.dumps(area, sort_keys=True, separators=(',', ':'), default=str)
                if area is not None else None
            )
            out.append((str(r['Name']), str(r.get('Type', '')), area_json))
    return out


def _row_to_photo(row: dict, mtime: float, size: int) -> dict:
    """Map one exiftool JSON row to the `photos` table's scraped (non-grouping) columns."""
    keywords = _extract_keywords(row)

    source_id = None
    for kw in keywords:
        m = _SOURCE_KEYWORD_RE.match(kw.strip())
        if m:
            source_id = normalize_id(m.group(1))
            break

    date_pattern = None
    for kw in keywords:
        m = _DATE_KEYWORD_RE.match(kw.strip())
        if m:
            date_pattern = m.group(1).strip()
            break

    lat = row.get('GPSLatitude')
    lon = row.get('GPSLongitude')

    return {
        'mtime': mtime,
        'size': size,
        'title': row.get('Title'),
        'caption': row.get('Caption-Abstract') or row.get('Description'),
        'user_comment': row.get('UserComment'),
        'exif_date': row.get('DateTimeOriginal'),
        'date_pattern': date_pattern,
        'edtf': _resolve_photo_edtf(date_pattern, row.get('DateTimeOriginal')),
        'sublocation': row.get('Location'),
        'city': row.get('City'),
        'state': row.get('State'),
        'country': row.get('Country'),
        'gps_lat': float(lat) if isinstance(lat, (int, float)) else None,
        'gps_lon': float(lon) if isinstance(lon, (int, float)) else None,
        'source_id': source_id,
        '_keywords': keywords,
        '_face_regions': _extract_face_regions(row),
    }


# ── Person resolution ────────────────────────────────────────────────────

def _index_is_fresh(archive_root: Path) -> bool:
    """
    Return True only when .cache/index.sqlite is schema-valid and current.

    Bare P-id photo keywords do not need the archive index, but face-tag and
    name matching are weaker inferred matches. Using a stale index would write
    plausible-looking `photo_people` rows from old names/tags after a person
    record changed, so photoindex treats stale, absent, corrupt, and old-schema
    indexes the same way: skip weak resolution and keep scanning photos.

    #48: ORs a path-manifest check onto the mtime watermark below - a DELETED
    person profile never raises any remaining file's mtime, so the watermark
    alone would keep trusting person_face_tags/person_variants rows for a
    person who no longer has a record. Scoped to just the person PROFILE
    portion of the shared index manifest (`_lib.person_profile_manifest_keys`),
    matching `newest_person_record_mtime`'s own narrower scope: a deleted
    SOURCE or NOTES file has nothing to do with face-tag resolution and must
    not make this read stale when the person data itself is untouched. A bare
    'people/' prefix filter is NOT this scope - a person's `research`
    companion is human-authored, not generated, so it is also tracked under
    'people/' in the shared manifest; filtering by prefix alone would leave
    it in the stored side with no counterpart in a profile-only current
    listing, reading as a permanent phantom deletion on any archive that
    uses the research-file feature at all.
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    mtime = db_mtime(db_path)
    if mtime is None:
        return False
    status, _detail = sqlite_cache_schema_status(
        db_path,
        INDEX_SCHEMA_VERSION,
        ('persons', 'person_face_tags', 'person_variants'),
    )
    if status != 'fresh':
        return False
    for probe in (
        'SELECT 1 FROM persons LIMIT 1',
        'SELECT 1 FROM person_face_tags LIMIT 1',
        'SELECT 1 FROM person_variants LIMIT 1',
    ):
        if not probe_sqlite(db_path, probe):
            return False
    record_mtime = newest_person_record_mtime(archive_root)
    if record_mtime != 0.0 and mtime < record_mtime:
        return False
    stored = read_path_manifest(index_manifest_path(archive_root))
    stored_people = (
        person_profile_manifest_keys(stored) if stored is not None else None
    )
    current_people = person_profile_path_manifest(archive_root)
    return not manifest_has_changed(manifest_diff(stored_people, current_people))


def _load_face_tag_index(
    archive_root: Path, index_fresh: bool | None = None,
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """
    Load (face_tag -> {person_id}) and (name/variant -> {person_id}) maps from
    a fresh .cache/index.sqlite, for resolving the weaker two confidence tiers.

    Returns ({}, {}) if the index is absent, stale, unreadable, or old-schema:
    pid-keyword resolution (the strongest tier, regex-only, no index needed)
    still works without it. Degrading the other two tiers to "find nothing"
    rather than crashing matches the rest of the suite's cache handling, and
    avoids writing weak matches from stale person metadata.

    `index_fresh` is `_index_is_fresh`'s answer when the caller already has
    it, so one rebuild asks once (each asking reads every person record).
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    if index_fresh is None:
        index_fresh = _index_is_fresh(archive_root)
    if not index_fresh:
        return {}, {}
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path))
        face_tags: dict[str, set[str]] = {}
        for tag, pid in conn.execute('SELECT tag, person_id FROM person_face_tags'):
            face_tags.setdefault(tag, set()).add(pid)

        names: dict[str, set[str]] = {}
        for name, pid in conn.execute('SELECT name, id FROM persons'):
            if name:
                names.setdefault(name, set()).add(pid)
        for variant, pid in conn.execute('SELECT variant, person_id FROM person_variants'):
            if variant:
                names.setdefault(variant, set()).add(pid)
        return face_tags, names
    except sqlite3.Error:
        return {}, {}
    finally:
        if conn is not None:
            conn.close()


def _resolve_photo_people(
    keywords: list[str],
    face_regions: list[tuple[str, str]],
    face_tags: dict[str, set[str]],
    names: dict[str, set[str]],
) -> list[tuple[str, str]]:
    """
    Resolve a photo's person references in confidence order (SPEC §20 / TOOLING §9):
    bare P-id keyword (authoritative) -> face-region name matched exactly against
    person_face_tags (skip if ambiguous) -> name/name_variant match (weakest).

    A tag matching more than one person is never guessed at this layer - it's
    surfaced (by being absent here) for `fha photoindex tag-person` to settle
    by hand in a later PR.
    """
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(pid: str, via: str) -> None:
        if pid not in seen:
            out.append((pid, via))
            seen.add(pid)

    for kw in keywords:
        kw = kw.strip()
        if _PID_KEYWORD_RE.match(kw):
            add(normalize_id(kw), 'pid-keyword')

    matched_names = {n for n, _ in face_regions}
    resolved_via_face_tags: set[str] = set()
    for region_name, _region_type in face_regions:
        pids = face_tags.get(region_name)
        if pids:
            resolved_via_face_tags.add(region_name)
            if len(pids) == 1:
                add(next(iter(pids)), 'face-tag')

    for region_name in matched_names - resolved_via_face_tags:
        pids = names.get(region_name)
        if pids and len(pids) == 1:
            add(next(iter(pids)), 'name-match')

    return out


def _load_keywords_by_path(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Bulk-load photo_keywords into one path -> [keyword, ...] map (one query, not one per path)."""
    by_path: dict[str, list[str]] = {}
    for path, kw in conn.execute('SELECT path, keyword FROM photo_keywords ORDER BY path, rowid'):
        by_path.setdefault(path, []).append(kw)
    return by_path


def _load_face_regions_by_path(conn: sqlite3.Connection) -> dict[str, list[tuple[str, str]]]:
    """Bulk-load photo_face_regions into one path -> [(name, region_type), ...] map."""
    by_path: dict[str, list[tuple[str, str]]] = {}
    for path, name, region_type in conn.execute(
        'SELECT path, name, region_type FROM photo_face_regions ORDER BY path, rowid'
    ):
        by_path.setdefault(path, []).append((name, region_type))
    return by_path


# Priority 0 = authoritative (pid-keyword embeds the P-id directly in the file;
# source-people means the source record's `people:` field names the person).
# Higher numbers are weaker inferences; face-tag and name-match both require
# face regions (XMP-mwg-rs) and a fresh .cache/index.sqlite.
_VIA_PRIORITY = {'pid-keyword': 0, 'source-people': 0, 'face-tag': 1, 'name-match': 2}


def _load_alias_resolver(archive_root: Path, index_fresh: bool | None = None) -> dict[str, str]:
    """Clash-aware {alias_lower -> canonical_id} map from a fresh .cache/index.sqlite.

    Mirrors `fha index`'s name resolution (`_resolve_map_from_aliases`): an alias
    that names >=2 distinct records is OMITTED, so an ambiguous `[[Name]]` resolves
    to nothing rather than silently picking one record (SPEC §7). The `aliases`
    table lives in index.sqlite, NOT the photos.sqlite connection the caller holds,
    so it is opened here. Returns {} when the index is absent/stale/unreadable -
    callers then resolve only bare P-id `people:` entries (no index needed).
    `index_fresh` passes on an answer the caller already has, as in
    `_load_face_tag_index`.
    """
    if index_fresh is None:
        index_fresh = _index_is_fresh(archive_root)
    if not index_fresh:
        return {}
    db_path = archive_root / '.cache' / 'index.sqlite'
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path))
        idx: dict[str, set[str]] = {}
        for alias, cid in conn.execute('SELECT alias, canonical_id FROM aliases'):
            idx.setdefault(alias, set()).add(cid)
        return {a: next(iter(ids)) for a, ids in idx.items() if len(ids) == 1}
    except sqlite3.Error:
        return {}
    finally:
        if conn is not None:
            conn.close()


def _load_source_people(
    conn: sqlite3.Connection, archive_root: Path, index_fresh: bool | None = None,
) -> tuple[dict[str, list[str]], list[Path]]:
    """
    Return ({source_id -> [person_id, ...]}, unreadable source folders).

    Reads the `people:` list from every source record whose S-id appears in the
    catalog's `photos.source_id` column. This is the `source-people` resolution
    tier: a person named in the source record's `people:` field is authoritative
    evidence that the person appears in the source, equivalent in confidence to a
    bare `pid-keyword` written to the image file. It works even when exiftool was
    never run after `fha process --people`, or when the user manually edited the
    source record after initial processing.

    Bare-P-id entries resolve without an index; name-style `[[Name]]` entries are
    resolved through the clash-aware alias map from index.sqlite (an ambiguous or
    unresolvable name draws no edge, matching `fha index`).

    Returns an empty map when no photos carry source_ids, or when source records
    are absent or unparseable - callers fall back gracefully to keyword-only resolution.

    The second element is the list of folders under `sources/` that would not
    open. It is not bookkeeping: `_rebuild_photo_people` DELETES every
    `photo_people` row before recomputing, so a source record hidden behind an
    unreadable folder used to erase that photo's people - silently, in a run
    that reported itself clean. A non-empty list means "this map is
    incomplete", and the caller holds the old rows instead of trusting it.
    """
    source_ids = {
        row[0]
        for row in conn.execute('SELECT DISTINCT source_id FROM photos WHERE source_id IS NOT NULL')
    }
    if not source_ids:
        return {}, []
    alias_map = _load_alias_resolver(archive_root, index_fresh)
    unreadable: list[Path] = []
    result: dict[str, list[str]] = {}
    # One walk of sources/ for every source, not one walk per source: on an
    # archive with hundreds of photo sources that was most of a scan's time.
    records = find_source_records(archive_root, source_ids, unreadable=unreadable)
    for sid in source_ids:
        rec = records[sid]
        if rec is None:
            continue
        pids = []
        for p in (rec.get('meta') or {}).get('people') or []:
            if not p:
                continue
            # Bare P-ids and the [[P-id]] / [[Person Name]] / file-stem
            # wikilink forms all reduce to their target.
            raw = strip_link_wrapper(str(p))
            if id_type_of(raw) == 'P':
                pids.append(normalize_id(raw))
            else:
                # Name-style target: resolve through the clash-aware alias map
                # (the aliases table is in index.sqlite, not this connection).
                cid = alias_map.get(raw.lower())
                if cid and id_type_of(cid) == 'P':
                    pids.append(normalize_id(cid))
        if pids:
            result[normalize_id(sid)] = pids
    return result, unreadable


def _rebuild_photo_people(
    conn: sqlite3.Connection, archive_root: Path,
) -> list[Path]:
    """
    Recompute photo_people for every cached photo from SQLite metadata.

    Keywords and face regions both come from the photo files, while face-tag
    and name matching come from the archive index. Rebuilding this derived
    table in one pass keeps incremental scans equivalent to full scans: a
    changed person record can alter weak matches without forcing exiftool to
    re-read unchanged image files.

    Person matches are aggregated at the group level (TOOLING §9): grouped
    photos are one logical photo, so a match found on any variant (e.g. a
    P-id keyword on the back of a print) is recorded for every variant in
    the group, not just the path that carries it. When variants disagree on
    `via` for the same person, the most confident one wins.

    Resolution tiers in confidence order (all authoritative - priority 0):
      pid-keyword   - bare P-id keyword embedded directly in the image file
      source-people - person listed in the source record's `people:` field

    Weaker inferred tiers (require face regions + a fresh index.sqlite):
      face-tag    - face region name matched against person_face_tags
      name-match  - face region name matched against person name/variants

    Bulk pid-keyword tagging is incremental work (TOOLING §9): most of the
    archive starts out resolved only via the weaker `face-tag`/`name-match`
    tiers, and stays that way until someone works through it by hand. A
    stale `.cache/index.sqlite` already means new weak matches can't be
    trusted (`_load_face_tag_index` returns nothing for that case), but the
    weak matches an earlier, fresher rebuild already recorded are not
    re-derived here at all - wiping them out on every rebuild until the
    index catches up would erase real, already-screened identifications
    just because some *other* photo's tagging triggered this rebuild. So a
    stale index keeps every existing non-`pid-keyword`/`source-people` row
    as-is and only refreshes the authoritative tiers.

    A folder under `sources/` that would not open gets the same treatment one
    tier up. The `source-people` map is then incomplete through no fault of
    the records, and since this function DELETES the whole table before
    recomputing, trusting it would erase the people of every photo whose
    source record sits behind that folder. So the existing `source-people`
    rows are preserved exactly as the weak tiers are under a stale index, and
    the folder list is returned so the caller can say so and hold the catalog
    stale. Returns [] on a scan that saw everything.
    """
    index_fresh = _index_is_fresh(archive_root)
    face_tags, names = _load_face_tag_index(archive_root, index_fresh)
    keywords_by_path = _load_keywords_by_path(conn)
    face_regions_by_path = _load_face_regions_by_path(conn)
    source_people, unreadable_source_dirs = _load_source_people(
        conn, archive_root, index_fresh)
    # A person the owner set aside (SPEC §9) is in no photo: the `p-`
    # keyword stays in the file (photos are never changed for it), but it
    # ties the photo to nobody, so no gallery or page counts them.
    set_aside = {rid for rid in read_set_aside(archive_root) if rid.startswith('p-')}

    # source_id stored in the photos table uses normalize_id (lowercase).
    source_id_by_path: dict[str, str | None] = {
        row[0]: row[1]
        for row in conn.execute('SELECT path, source_id FROM photos')
    }

    preserved_by_path: dict[str, list[tuple[str, str]]] = {}
    if not index_fresh:
        for path, pid, via in conn.execute(
            "SELECT path, person_ref, via FROM photo_people "
            "WHERE via != 'pid-keyword' AND via != 'source-people'"
        ):
            preserved_by_path.setdefault(path, []).append((pid, via))
    if unreadable_source_dirs:
        # The map this run built cannot say a source names nobody - only that
        # it could not read every source. Carry the existing source-people
        # rows across the DELETE below; the ones this run DID re-derive
        # overwrite them anyway, since a preserved entry is only added for a
        # person the recompute did not already find.
        for path, pid, via in conn.execute(
            "SELECT path, person_ref, via FROM photo_people WHERE via = 'source-people'"
        ):
            preserved_by_path.setdefault(path, []).append((pid, via))

    conn.execute('DELETE FROM photo_people')

    matches_by_path: dict[str, list[tuple[str, str]]] = {}
    paths_by_group: dict[str, list[str]] = {}
    for path, group_id in conn.execute('SELECT path, group_id FROM photos ORDER BY path'):
        keywords = keywords_by_path.get(path, [])
        face_regions = face_regions_by_path.get(path, [])
        resolved = [(pid, via) for pid, via
                    in _resolve_photo_people(keywords, face_regions, face_tags, names)
                    if pid not in set_aside]
        # source-people tier: people listed in the source record are authoritative
        # even when no P-id keyword has been embedded in the file yet - the source
        # record is the human's canonical "who is in this photo" statement.
        source_id = source_id_by_path.get(path)
        if source_id and source_id in source_people:
            resolved_pids = {pid for pid, _via in resolved}
            for pid in source_people[source_id]:
                if pid not in resolved_pids:
                    resolved.append((pid, 'source-people'))
                    resolved_pids.add(pid)
        if path in preserved_by_path:
            resolved_pids = {pid for pid, _via in resolved}
            resolved = resolved + [
                (pid, via) for pid, via in preserved_by_path[path]
                if pid not in resolved_pids and pid not in set_aside
            ]
        # Every tier at once (keyword, face, a staying source's `people:`
        # list, carried-over rows): a set-aside person is in no photo.
        matches_by_path[path] = [(pid, via) for pid, via in resolved
                                 if pid not in set_aside]
        key = group_id if group_id is not None else path
        paths_by_group.setdefault(key, []).append(path)

    for paths in paths_by_group.values():
        best: dict[str, str] = {}
        for path in paths:
            for pid, via in matches_by_path[path]:
                current = best.get(pid)
                if current is None or _VIA_PRIORITY[via] < _VIA_PRIORITY[current]:
                    best[pid] = via
        for path in paths:
            for pid, via in best.items():
                conn.execute(
                    'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                    (path, pid, via),
                )
    return unreadable_source_dirs


# ── Variation grouping ───────────────────────────────────────────────────

def _group_photos(conn: sqlite3.Connection) -> None:
    """
    Recompute group_id/is_primary/variant_copy/variant_role for every photo,
    and rebuild photo_groups, from the current `photos` rows.

    Grouping key, in priority order (TOOLING §9): (1) a shared SOURCE: S-id -
    files already processed into one source are one logical photo regardless
    of name; (2) same directory + same filename base_id after stripping the
    *recognized* suffix grammar (_lib.parse_media_filename; no other word of
    the name is ever split off, and case is folded - see _grouping_stem, #200)
    - the pipeline's own variation convention. Always run over every row (not just changed ones): grouping
    is cheap pure-SQL/Python and a partial re-group after an incremental scan
    would silently miss a newly-added sibling joining an existing group.
    """
    rows = conn.execute('SELECT path, source_id, edtf FROM photos').fetchall()
    parsed_by_path: dict[str, ParsedName] = {}
    edtf_by_path: dict[str, str | None] = {}
    stem_key_by_path: dict[str, str] = {}
    source_id_by_path: dict[str, str | None] = {}

    for path, source_id, edtf in rows:
        # A reconcile-flagged row is keyed 'MISSING:photos/…'; its folder and
        # filename are the ones underneath that prefix. Parsing the raw key
        # instead would file the vanished front scan under a folder named
        # 'MISSING:photos/1950' and split it out of its own physical photo's
        # group - the group would lose the file_count and the caption history
        # reconcile deliberately kept (see run_reconcile).
        p = Path(_live_alias(path))
        parsed = _parsed_of_cached_path(path)
        parsed_by_path[path] = parsed
        edtf_by_path[path] = edtf
        source_id_by_path[path] = source_id
        stem_key_by_path[path] = f'{p.parent.as_posix()}:{_grouping_stem(parsed)}'

    # A SOURCE: S-id keyword wins for every file sharing a stem group, not
    # just the file(s) that carry the keyword themselves - a front/back/crop
    # set is one logical photo even when only one member has been processed
    # into a source record.
    source_id_by_stem_key: dict[str, str] = {}
    for path, source_id in source_id_by_path.items():
        if source_id:
            source_id_by_stem_key.setdefault(stem_key_by_path[path], source_id)

    groups: dict[str, list[str]] = {}
    for path in parsed_by_path:
        stem_key = stem_key_by_path[path]
        resolved_source_id = source_id_by_path[path] or source_id_by_stem_key.get(stem_key)
        key = f'SOURCE:{resolved_source_id}' if resolved_source_id else f'STEM:{stem_key}'
        groups.setdefault(key, []).append(path)

    conn.execute('DELETE FROM photo_groups')

    for group_id, paths in groups.items():
        # Primary choice and date resolution both live in shared helpers, and
        # both are shared with reconcile's `_recompute_group_fields` on purpose:
        # two implementations of one rule is what let a full scan and a
        # reconcile disagree about a group's date.
        primary = _select_group_primary(paths, parsed_by_path.__getitem__)
        best_edtf, date_conflict = _group_date_fields(
            [(p, edtf_by_path[p]) for p in paths], primary)

        conn.execute(
            'INSERT INTO photo_groups(group_id, primary_path, edtf_resolved, '
            'date_conflict, file_count) VALUES (?,?,?,?,?)',
            (group_id, primary, best_edtf, date_conflict, len(paths)),
        )

        for path in paths:
            parsed = parsed_by_path[path]
            # Negatives are stored at the stem level regardless of any variant
            # letter in their filename (TOOLING §9) - a negative is source
            # material for the root image, not an A/B variant of the print.
            variant_copy = None if parsed.part_kind == 'negative' else parsed.variant_id
            # A processed source's files were put together on purpose (a
            # bundle, a --more attachment), so a member's last word is the
            # label its maker gave it: 'portrait-envelope.jpg' is the
            # envelope, not an unnamed copy (#209 audit; `bundle_role`).
            # A name-derived group keeps the suffix grammar only.
            role = (bundle_role(parsed)
                    if group_id.startswith('SOURCE:') and path != primary
                    else _variant_role(parsed))
            conn.execute(
                'UPDATE photos SET group_id=?, is_primary=?, variant_copy=?, variant_role=? '
                'WHERE path=?',
                (group_id, 1 if path == primary else 0, variant_copy, role, path),
            )


# ── Query (fha photoindex find) ────────────────────────────────────

def _paths_by_person(conn: sqlite3.Connection, person_id: str) -> set[str]:
    return {
        row[0] for row in conn.execute(
            'SELECT path FROM photo_people WHERE person_ref = ?', (person_id,)
        )
    }


def _paths_by_keyword(conn: sqlite3.Connection, term: str) -> set[str]:
    """Case-insensitive substring match against cached keywords."""
    # instr, not LIKE: a `_` or `%` in the term is a character to find, not a
    # wildcard that widens the search.
    return {
        row[0] for row in conn.execute(
            'SELECT path FROM photo_keywords WHERE instr(LOWER(keyword), ?) > 0',
            (term.lower(),)
        )
    }


def _normalize_subtree_arg(
    value: str,
    fha_config: dict | None = None,
    archive_root: Path | None = None,
) -> str:
    """
    Normalize an --under/--not-under argument to the catalog's alias form.

    Catalog paths are stored as 'photos/<relative posix path>', so both the
    natural relative form ('Easton/1950s') and the alias form
    ('photos/Easton/1950s') must mean the same subtree; backslashes are
    accepted because the person typing them is often on Windows - and so is
    an absolute path pasted from Explorer, which resolves through the
    configured photos root (`path_to_alias`) when the caller supplies the
    config. An absolute path outside the photos root, or an empty result, is
    a refusal - never a silent no-match, and a bare '--under /' would
    otherwise match everything.
    """
    text = value.replace('\\', '/').strip()
    if os.path.isabs(text) or re.match(r'^[A-Za-z]:/', text):
        if fha_config is None or archive_root is None:
            raise ValueError(
                f'--under/--not-under takes a folder relative to the photos root, '
                f'not an absolute path: {value!r}.')
        alias = path_to_alias(text, 'photos', fha_config, archive_root)
        if not (alias == 'photos' or alias.startswith('photos/')):
            raise ValueError(
                f'{value!r} is not inside the photos root '
                f'({resolve_path("photos", fha_config, archive_root)}); '
                '--under/--not-under only scope within it.')
        return alias.rstrip('/')
    rel = text.strip('/')
    while rel.startswith('./'):
        rel = rel[2:]
    if not rel:
        raise ValueError('--under/--not-under needs a folder path relative to the photos root.')
    if rel != 'photos' and not rel.startswith('photos/'):
        rel = f'photos/{rel}'
    return rel


def _under_subtree(path: str, subtree: str) -> bool:
    """Case-insensitive 'is this alias path inside that subtree' - one rule
    for find/gallery/triage so the three can never disagree (Python casefold
    rather than SQLite LIKE, which folds ASCII only).

    Reconcile keeps a vanished photo queryable under a synthetic
    'MISSING:photos/...' key (see run_reconcile), which is bookkeeping rather
    than a different location: the row still describes a photo that was in
    that subtree. Compare on the real alias underneath the prefix so --under
    can include a missing variant of the folder it asks about and --not-under
    can exclude its group - the same rule that keeps missing rows findable at
    all. `_paths_under` is the only caller that sees these keys today; putting
    the strip here keeps find, gallery and triage from drifting apart on it.
    """
    p = _live_alias(path).casefold()
    t = subtree.casefold()
    return p == t or p.startswith(t + '/')


def _paths_under(conn: sqlite3.Connection, subtree: str) -> set[str]:
    """Every catalogued path inside `subtree` (already normalized to alias form)."""
    return {
        row[0] for row in conn.execute('SELECT path FROM photos')
        if _under_subtree(row[0], subtree)
    }


def _paths_by_edtf(conn: sqlite3.Connection, query: str) -> set[str]:
    """Bounds-overlap filter (TOOLING §1 edtf_bounds) against each photo's own edtf.

    The query string must itself be valid EDTF. edtf_bounds() silently widens an
    unparseable string to the open range 0001..9999, which would turn a typo like
    --edtf banana into a match-every-dated-photo query; reject it up front instead.
    """
    query = normalize_date(query) or query
    if not is_valid_edtf(query):
        raise ValueError(format_edtf_error(query, field='--edtf'))
    q_min, q_max = edtf_bounds(query)
    out: set[str] = set()
    for path, edtf in conn.execute('SELECT path, edtf FROM photos WHERE edtf IS NOT NULL'):
        r_min, r_max = edtf_bounds(edtf)
        if r_min <= q_max and r_max >= q_min:
            out.add(path)
    return out


def _paths_by_text(conn: sqlite3.Connection, query: str) -> set[str]:
    """Full-text search over the metadata columns --text documents.

    photo_fts also indexes `path` so the table can be rebuilt from one row per
    file, but `--text` is documented as searching title/caption/comment/keywords
    only; an unscoped MATCH would let a descriptive filename or folder produce a
    hit whose metadata never mentions the term. Restrict the match to the four
    metadata columns with an FTS5 column filter.

    --text is a metadata search, not an FTS expression: the CLI does not ask the
    user to know FTS5 syntax. Each whitespace-separated token is therefore quoted
    as a literal phrase (doubling embedded quotes) so punctuation like `-`, `:`,
    `"`, `*` or bare AND/OR/NOT is matched literally instead of parsed as an
    operator - `--text Smith-Jones` and `--text P-de957bcda1` find those strings
    rather than raising. Tokens are space-joined, preserving implicit-AND across
    words; a whitespace-only query matches nothing.
    """
    tokens = query.split()
    if not tokens:
        return set()
    quoted = ' '.join('"' + token.replace('"', '""') + '"' for token in tokens)
    scoped = f'{{title caption user_comment keywords}} : ({quoted})'
    try:
        return {
            row[0] for row in conn.execute(
                'SELECT path FROM photo_fts WHERE photo_fts MATCH ?', (scoped,)
            )
        }
    except sqlite3.OperationalError as e:
        raise RuntimeError(f'--text query is not valid FTS syntax: {e}') from e


def _group_keys_for(conn: sqlite3.Connection, paths: set[str]) -> dict[str, object]:
    """Map each path to its group key for group-level set operations.

    A grouped photo's key is its `group_id` (a string); an ungrouped photo is its
    own singleton, keyed by the tuple ('path', path) so it can never collide with
    a real group_id. Used to AND filters at the logical-photo level - see run_find.
    """
    keys: dict[str, object] = {}
    if not paths:
        return keys
    # One point query per path is fine for a filter's handful of hits; a
    # subtree filter over a 60,000-file export is not (#35). Past a small
    # set, read the whole map once instead.
    if len(paths) > 64:
        by_path = {
            row[0]: row[1] for row in conn.execute('SELECT path, group_id FROM photos')
        }
        for path in paths:
            group_id = by_path.get(path)
            keys[path] = group_id if group_id else ('path', path)
        return keys
    for path in paths:
        row = conn.execute('SELECT group_id FROM photos WHERE path=?', (path,)).fetchone()
        group_id = row['group_id'] if row and row['group_id'] else None
        keys[path] = group_id if group_id else ('path', path)
    return keys


def _primary_path_for(conn: sqlite3.Connection, group_id: str) -> str | None:
    row = conn.execute(
        'SELECT primary_path FROM photo_groups WHERE group_id=?', (group_id,)
    ).fetchone()
    return row['primary_path'] if row else None


def _query_photoindex(
    archive_root: Path,
    fha_config: dict,
    empty_payload: dict,
    query,
) -> Result:
    """
    Run a read-only query against an existing photos.sqlite with shared cache handling.

    `photoindex_status` owns the documented absent/unreadable/stale classification,
    while `_schema_is_usable` catches older compatible-looking caches that are
    missing columns a specific command needs. The callback may still raise
    ValueError/RuntimeError for user-facing validation failures; only sqlite
    errors are folded into the standard unreadable-cache result.

    Returns a `Result` whose `data` is {'status': ..., **payload}; Result exposes
    dict-style access (_lib.py), so callers keep reading `result['status']` /
    `result['candidates']` unchanged.  The `_cmd_*` layer derives the process exit
    code from the status, so this read helper leaves exit_code at its clean default.
    """
    status, _lag = photoindex_status(archive_root, fha_config)
    # An absent/unreadable index is a failure the CLI maps to EXIT_FAILURE; set
    # the same code here so headless callers returning Result.exit_code don't
    # read a missing/corrupt photos.sqlite as success.
    if status in ('absent', 'unreadable'):
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': status, **empty_payload})

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': _unusable_status(status), **empty_payload})
        try:
            return Result(data={'status': status, **query(conn)})
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': 'unreadable', **empty_payload})
    finally:
        conn.close()


def _matched_filter_groups(
    conn: sqlite3.Connection,
    person: str | None,
    keyword: str | None,
    edtf: str | None,
    text: str | None,
    under: str | None = None,
    not_under: str | None = None,
    fha_config: dict | None = None,
    archive_root: Path | None = None,
) -> tuple[set, dict, set[str]]:
    """Resolve the requested filters to the set of matched group keys.

    This is the one place the "filters -> matched groups" logic lives, shared by
    both `run_find` and `run_gallery` so the two surfaces can never disagree
    about what a given filter set matches. Each filter yields a set of raw paths;
    those paths are widened to their group keys (`_group_keys_for`) and the group
    key sets are intersected, so filters AND at the GROUP level - a date on the
    front scan and caption text on the back count as one logical hit (see
    run_find's docstring for why raw-path intersection would be wrong).

    Returns (matched_groups, group_key, all_paths):
      - matched_groups: the group keys satisfying every filter (may be empty)
      - group_key:      {path: group_key} for every path any filter matched
      - all_paths:      the union of every filter's raw paths
    `under` scopes to a subtree and `not_under` excludes one (#35), both at
    the same group level: a group with any variant inside --under qualifies,
    and a group with any variant inside --not-under is dropped (a SOURCE-keyed
    group can span directories, and half-excluding a logical photo would
    reintroduce exactly the raw-path splitting the group widening prevents).

    Raises ValueError when no filter is supplied, or when --edtf is not valid
    EDTF (mirroring run_find's contract - bad input is a refusal, never a silent
    match-all). Callers pass an already-typechecked P-id; person normalization
    (case) happens here so both front doors normalize identically.
    """
    filters: list[set[str]] = []
    if person:
        filters.append(_paths_by_person(conn, normalize_id(person)))
    if keyword:
        filters.append(_paths_by_keyword(conn, keyword))
    if edtf:
        filters.append(_paths_by_edtf(conn, edtf))
    if text:
        filters.append(_paths_by_text(conn, text))
    if under:
        filters.append(_paths_under(
            conn, _normalize_subtree_arg(under, fha_config, archive_root)))
    if not filters and not_under:
        # A bare exclusion needs a base to exclude from: everything catalogued.
        filters.append({row[0] for row in conn.execute('SELECT path FROM photos')})
    if not filters:
        raise ValueError(
            'at least one of --person/--keyword/--edtf/--text/--under/--not-under is required')

    all_paths: set[str] = set().union(*filters)
    group_key = _group_keys_for(conn, all_paths)

    group_sets = [{group_key[p] for p in f} for f in filters]
    matched_groups = group_sets[0]
    for gs in group_sets[1:]:
        matched_groups &= gs

    if not_under:
        excluded = _paths_under(
            conn, _normalize_subtree_arg(not_under, fha_config, archive_root))
        matched_groups -= set(_group_keys_for(conn, excluded).values())
    return matched_groups, group_key, all_paths


def run_find(
    archive_root: Path,
    fha_config: dict,
    person: str | None = None,
    keyword: str | None = None,
    edtf: str | None = None,
    text: str | None = None,
    files: bool = False,
    under: str | None = None,
    not_under: str | None = None,
) -> Result:
    """
    Apply the requested filters (AND'd together when more than one is given)
    and return a Result whose data is {'status': photoindex_status, 'rows': [...]}.

    Filters are AND'd at the GROUP level, not the raw-path level: two filters may
    each match a different variant of one physical photo (e.g. --edtf hits the
    front scan's DATE keyword while --text hits the back scan's caption), and those
    variants are a single logical hit. Intersecting raw paths would wrongly drop
    such a group, so each filter's hits are widened to their groups before the AND.

    Default output is one row per group (the group's primary_path) - search
    results and packet-style gathering always treat variants of one physical
    photo as a single hit (TOOLING §9). `--files` instead returns every raw row
    of each matched group, including sibling variants that did not themselves
    match a filter (the matched group, not the matched path, is the unit).

    photoindex_status only probes that the cache's tables exist, not that every
    selected column does; an older or partially written schema can therefore pass
    the freshness gate. _schema_is_usable is checked up front so an incompatible
    cache is reported as 'unreadable' even when the query would short-circuit to
    an empty result before touching the missing columns; any residual sqlite error
    inside the query is mapped to the same status as a final backstop, so the
    caller reports the documented rebuild message instead of leaking a traceback.
    """
    status, _lag = photoindex_status(archive_root, fha_config)
    if status in ('absent', 'unreadable'):
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': status, 'rows': []})

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': _unusable_status(status), 'rows': []})
        try:
            matched_groups, group_key, all_paths = _matched_filter_groups(
                conn, person, keyword, edtf, text, under=under, not_under=not_under,
                fha_config=fha_config, archive_root=archive_root,
            )
            if not matched_groups:
                return Result(data={'status': status, 'rows': []})

            if files:
                # --files lists every raw row of each matched group, including
                # variants that did not themselves match a filter: the group is
                # the unit of matching and all its files are one physical photo.
                matched: set[str] = set()
                for key in matched_groups:
                    if isinstance(key, str):     # real group - pull all members
                        matched.update(
                            row[0] for row in conn.execute(
                                'SELECT path FROM photos WHERE group_id=?', (key,)
                            )
                        )
                    else:                        # singleton - the path itself
                        matched.add(key[1])
                paths = sorted(matched)
            else:
                qualifying = {p for p in all_paths if group_key[p] in matched_groups}
                primaries: set[str] = set()
                for path in qualifying:
                    key = group_key[path]
                    if isinstance(key, str):     # grouped - collapse to the group primary
                        primaries.add(_primary_path_for(conn, key) or path)
                    else:                        # singleton - the path is its own primary
                        primaries.add(path)
                paths = sorted(primaries)

            rows = []
            for path in paths:
                row = conn.execute(
                    'SELECT path, title, caption, edtf, source_id, group_id, is_primary, '
                    'variant_role FROM photos WHERE path=?', (path,)
                ).fetchone()
                if row:
                    rows.append(dict(row))
            return Result(data={'status': status, 'rows': rows})
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': 'unreadable', 'rows': []})
    finally:
        conn.close()


# ── Gallery (fha photoindex gallery) ─────────────────────────────────────
#
# One command turns "every photo of Grandma" into a single, throwaway HTML page
# you open with a double-click - no server, no internet, nothing installed. It
# reuses `find`'s exact filter-to-groups logic (`_matched_filter_groups`), so
# what the gallery shows and what `find` prints can never disagree. The page is
# a private research artifact under the plan-13 single-file conventions: the
# GENERATED marker is line 1 (before the doctype), the CSS is inlined, and the
# only outbound references are file:// links / <img> sources pointing at the
# real photo files (resolved through fha.yaml roots, emitted with Path.as_uri()).
# Nothing is copied, converted, or resized; no original file is ever written.

# The disposable-artifact ownership marker. Line 1 of every gallery file starts
# with this prefix; the shared _lib.write_generated_file guard refuses to
# overwrite a file at the target that does not carry it (never clobber a human's
# file - AGENTS.md), and overwrites its own output silently. Mirrors
# views._GEN_MARKER's contract with a photoindex-specific prefix so a views file
# and a gallery file never claim each other's ownership.
_GALLERY_GEN_PREFIX = '<!-- GENERATED by fha photoindex gallery'

# Extensions a browser renders inline as an <img>; anything else gets a styled
# placeholder tile that still opens the real file on click. Owner's list -
# deliberately excludes .bmp and every raw/TIFF/HEIC format (those are the
# v2 --thumbs case). TODO(v2): a --thumbs flag can reuse site._make_derivative
# to render TIFF/HEIC tiles into generated/gallery/.thumbs/; that trades the
# single-file property for Pillow + a thumbs folder, so it is a separate change.
_RENDERABLE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}

def _slugify(text: str) -> str:
    """Collapse text to a lowercase-hyphenated slug for a gallery filename.

    Lifted from capture.py's `_slugify` (which follows process.py / SPEC §13)
    rather than imported - tools never import tools, so the small helper is
    duplicated. Used to turn a person's display name or a filter value into a
    safe, stable file stem under generated/gallery/.
    """
    text = (text or '').strip().lower()
    slug = re.sub(r'[^a-z0-9]+', '-', text).strip('-')
    return slug or 'gallery'


def _person_display_name(archive_root: Path, person_id: str) -> str | None:
    """Return a person's display name from a FRESH .cache/index.sqlite, or None.

    The gallery names a person-filtered page after the person; the display name
    lives in the main index, not the photo cache. This read is best-effort and
    silent: an absent, stale, unreadable, or schema-incompatible index yields
    None (the caller falls back to the bare P-id), matching photoindex's posture
    of never letting a stale/missing main index block a photo operation.

    Gated on `_index_is_fresh` exactly like every other index reader in this
    file (_load_face_tag_index, _load_alias_resolver): a stale index still on
    disk carries the person's OLD name, so after a rename it would title and
    NAME the gallery file from a name the archive no longer uses. Skipping a
    stale index degrades to the bare P-id rather than a wrong-but-plausible name.
    """
    if not _index_is_fresh(archive_root):
        return None
    index_db = archive_root / '.cache' / 'index.sqlite'
    try:
        conn = sqlite3.connect(str(index_db))
        try:
            row = conn.execute(
                'SELECT name FROM persons WHERE id = ?', (normalize_id(person_id),)
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if row and row[0] and str(row[0]).strip():
        return str(row[0]).strip()
    return None


def _file_uri(alias_path: str, fha_config: dict, archive_root: Path) -> str:
    """Resolve a stored alias path to an absolute file:// URI.

    Alias-form paths ('photos/1880/foo.jpg') resolve through fha.yaml `roots:`
    (so an external `photos:` root points the href at the real location, not
    archive_root/photos), then Path.as_uri() handles Windows drive letters and
    percent-encodes spaces/non-ASCII. A non-absolute resolution (only possible
    with an unusual relative archive root) is anchored to the current directory
    with plain `.resolve()` before as_uri(): resolve_path has already joined any
    relative root, so its result is CWD-relative and `.resolve()` is the correct
    anchor - re-joining archive_root would double a relative root. A malformed
    drive-relative config root has no sane anchor and is left to doctor/lint's
    config validation rather than guessed at here.
    """
    p = resolve_path(alias_path, fha_config, archive_root)
    if not p.is_absolute():
        p = p.resolve()
    return p.as_uri()


# `_humanize_edtf` (EDTF -> plain-reading date, e.g. '26 February 1916',
# '1916 (unconfirmed)') now lives in _lib as `humanize_edtf` - `fha site`
# needed the same formatter for a per-file `date:` note (#123 follow-up), and
# reaching it by importing the whole photoindex module crossed the "tools
# never import tools" boundary (see the import block above). Imported as an
# alias so nothing in this file changed shape.


def _decade_of(edtf: str | None) -> int | None:
    """Decade (e.g. 1920) for a group's resolved date, read from the EDTF string.

    Sections group by decade. The decade is taken from the EDTF literal
    itself, NOT from edtf_bounds' widened midpoint (edtf_bounds' own
    docstring warns against using them for display), so a `~`/`?` marker or
    an open range would drift the section. '1920-01~' -> 1920, '192X' -> 1920.
    views._decade_from_edtf takes the same literal-not-midpoint approach for
    a plain date, but is not this function's twin for the open/set forms
    below - it has no matching guard for them yet, a separate gap.

    Open-ended and set forms - '[..1900]' (before 1900), '[1900..]' (1900
    onward), '1870/..'/'../1875' (open slash interval), and EDTF sets - name a
    boundary or a choice, not one confident year, so they return None and land
    in the Undated tail rather than inventing a decade from the boundary
    digits (an unbounded "after 1870" would otherwise look as precise as a
    real 1870s photo). None/undecodable dates return None too.
    """
    if not edtf:
        return None
    raw = str(edtf).strip()
    if '/' in raw:
        start, end = (part.strip() for part in raw.split('/', 1))
        if not start or start == '..' or not end or end == '..':
            return None
        s = start
    else:
        s = raw
    # Bracket/brace-wrapped and bare comma-separated set forms ('1912,1913' -
    # see _edtf_slug's identical set/choice handling) carry no single
    # confident year - route to Undated rather than reading only the first
    # choice's digits.
    if s.startswith('[') or s.startswith('{') or ',' in s:
        return None
    s = s.rstrip('~?')
    # EDTF decade form '192X': century+decade digits explicit, units 'X' literal.
    if len(s) >= 4 and s[:3].isdigit() and s[3] in ('X', 'x'):
        return int(s[:3]) * 10
    m = re.match(r'^(\d{4})', s)
    if not m:
        return None
    return (int(m.group(1)) // 10) * 10


def _chip_label(variant_role: str | None, variant_copy: str | None) -> str:
    """Human label for one non-primary variation member's chip.

    `variant_role` is the compound role from the filename grammar ('back',
    'negative', 'back-crop', 'page-3'); when a member differs from the primary
    only by a copy letter it carries no role, so it reads as "copy b". Falls
    back to a bare "copy" when neither is set.
    """
    if variant_role:
        return variant_role
    if variant_copy:
        return f'copy {variant_copy}'
    return 'copy'


# The gallery's CSS (design/view.css), its Jinja2 template, and its marker-
# guarded write all come from the shared single-file HTML infra in _lib
# (load_view_css / render_template / write_generated_file), the one home views and
# the gallery share so the page-shell rules cannot drift between them. The
# gallery's own tile rules live inline in tools/templates/gallery.html, so
# view.css stays a lean views subset.


# The shape a disambiguated slug ends in: '-h' plus six hex characters. A
# filter value that is ALREADY its own slug is used as-is, so the two branches
# of `_disambiguated_slug` would overlap if a real value happened to end this
# way; treating that shape as lossy too keeps them disjoint, at the cost of a
# suffix on the rare folder actually named like 'scans-h1a2b3c'.
_SLUG_DIGEST_RE = re.compile(r'-h[0-9a-f]{6}$')


def _disambiguated_slug(value: str) -> str:
    """A filename token for `value` that no OTHER value can also produce.

    `_slugify` is lossy on purpose - it folds every run of punctuation and
    whitespace into one hyphen - which is right for readability and wrong for a
    landing spot. Two real subtrees, 'A/B' and 'A-B', both slug to 'a-b', so
    the second gallery overwrote the first without a word (the page it landed
    on carried the generated marker, which makes overwriting legal). The same
    goes for '--keyword "farm work"' against '--keyword farm-work': different
    queries, different photos, one file.

    So: when the slug is not simply the value itself, append a short stable
    digest of the value. The readable stem survives - a human scanning
    generated/gallery/ still recognises 'under-a-b-h3f9c02' - which is why this
    was chosen over encoding the value losslessly (percent-escaping, base32):
    those give names nobody can read, and a browsable folder of galleries is
    the whole point of the default landing spot.

    Case and surrounding space are folded before comparing and before hashing,
    because every filter this serves matches case-insensitively (`_under_subtree`
    casefolds, keyword is a LOWER() match, FTS is case-insensitive): 'Easton'
    and 'easton' select the same photos and must share one page.
    """
    slug = _slugify(value)
    canonical = (value or '').strip().lower()
    if slug == canonical and not _SLUG_DIGEST_RE.search(slug):
        return slug
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:6]
    return f'{slug}-h{digest}'


def _edtf_half_slug(s: str) -> str:
    """Slug one EDTF value that is not itself an interval - see `_edtf_slug`."""
    before = re.match(r'^\[\.\.(.+)\]$', s)
    after = re.match(r'^\[(.+)\.\.\]$', s)
    if before:
        s = f'before {before.group(1)}'
    elif after:
        s = f'{after.group(1)} onward'
    return (s.replace('~', ' approx')
             .replace('?', ' uncertain')
             .replace(',', ' or '))


def _edtf_slug(edtf: str) -> str:
    """Slug-encode an EDTF value so distinct EDTF forms stay distinct filenames.

    `_slugify` strips the very characters EDTF uses as qualifiers (~ ? [ ] / . ,),
    so '1912' and '1912~' would collapse to the same stem and two different
    galleries would overwrite each other (F6). Map each qualifier to a readable
    word BEFORE slugifying, then let `_slugify` hyphenate:
      ~        -> ' approx'      (about)      1912~      -> edtf-1912-approx
      ?        -> ' uncertain'   (uncertain)  1912?      -> edtf-1912-uncertain
      /        -> ' to '         (interval)   1912/1915  -> edtf-1912-to-1915
      [..X]    -> 'before X'     (open start) [..1900]   -> edtf-before-1900
      [X..]    -> 'X onward'     (open end)   [1900..]   -> edtf-1900-onward
      ,        -> ' or '         (set/choice) 1912,1913  -> edtf-1912-or-1913
    A plain year keeps its digits ('1912' -> edtf-1912), so an exact date and its
    approximate/uncertain twin never share a landing spot.

    An interval is split on '/' and each half mapped on its own, because the
    bracket forms are anchored patterns: matching them against the whole value
    let '[..1900]/1910' drop its bracket and land on 'edtf-1900-to-1910', the
    same file as the plain '1900/1910' - two different, both-valid filters
    (`is_valid_edtf` validates each half of an interval separately) overwriting
    one page. No hash suffix is needed here: the mapping is injective over the
    grammar `is_valid_edtf` accepts, and `--edtf` is rejected before a filename
    is ever built (`_paths_by_edtf`).
    """
    s = (edtf or '').strip()
    if '/' in s:
        return _slugify(' to '.join(_edtf_half_slug(half) for half in s.split('/')))
    return _slugify(_edtf_half_slug(s))


def _subtree_token_value(
    value: str | None, fha_config: dict | None, archive_root: Path,
) -> str | None:
    """The subtree string a filename token is built from: the catalog's alias form.

    '--under Easton', '--under photos/Easton' and an absolute path into
    that same folder all select the same photos, so they belong on the same
    gallery page; `_normalize_subtree_arg` is the one function that knows that
    mapping, and it is re-run here (the filename is computed after the match,
    and a second pass over one short string costs nothing). The constant
    'photos/' prefix is dropped again afterwards so the common case keeps its
    short, readable token.

    A value `_normalize_subtree_arg` refuses cannot reach this point - the
    match step already raised on it - but if one ever did, falling back to the
    raw text keeps the gallery landing on some stable name rather than failing
    over a filename.
    """
    if not value:
        return value
    try:
        alias = _normalize_subtree_arg(value, fha_config, archive_root)
    except ValueError:
        return value
    return alias[len('photos/'):] if alias.startswith('photos/') else alias


def _filter_slug_parts(
    keyword: str | None, edtf: str | None, text: str | None,
    under: str | None = None, not_under: str | None = None,
) -> list[str]:
    """The filename tokens for the non-person filters, e.g. ['keyword-farm'].

    One shared builder so the filter-only landing spot and the person-plus-filter
    suffix stay identical (F4). EDTF goes through `_edtf_slug` so its qualifiers
    survive as distinct tokens (F6). The subtree filters participate too, so
    `--under Easton` and `--under Cole` galleries never overwrite each
    other (#35). Every free-text value goes through `_disambiguated_slug`, so
    two values `_slugify` would flatten together keep separate pages.
    """
    parts: list[str] = []
    if keyword:
        parts.append(f'keyword-{_disambiguated_slug(keyword)}')
    if edtf:
        parts.append(f'edtf-{_edtf_slug(edtf)}')
    if text:
        parts.append(f'text-{_disambiguated_slug(text)}')
    if under:
        parts.append(f'under-{_disambiguated_slug(under)}')
    if not_under:
        parts.append(f'not-under-{_disambiguated_slug(not_under)}')
    return parts


def _gallery_out_path(
    archive_root: Path,
    person: str | None,
    person_name: str | None,
    keyword: str | None,
    edtf: str | None,
    text: str | None,
    out: str | None,
    under: str | None = None,
    not_under: str | None = None,
    fha_config: dict | None = None,
) -> Path:
    """Compute the gallery's output path (default landing or --out override).

    Default landing is under generated/gallery/ (a sibling of generated/site/
    the site never reads or clears, and gitignored - disposable by construction):
      - bare --person:  {slug}_{P-id}.html, slug from the display name, or the
        bare P-id when the name is unknown (index absent/stale);
      - --person plus other filters: the same stem with the filter tokens
        appended, e.g. margaret-hartley_P-de957bcda1_keyword-farm.html, so
        `--person X --keyword farm` and `--person X --keyword school` no longer
        overwrite each other (F4);
      - no person: gallery_{filter tokens}.html (e.g. gallery_edtf-1912-approx.html).
    A relative --out is taken relative to the archive root (matching the doc
    example `--out generated/gallery/farm.html`); an absolute --out is honored
    as-is so the page can land anywhere the human names.

    The person half needs no disambiguation: the P-id rides along, so two
    people whose names slug alike still get two files. The filter half does,
    and gets it in `_filter_slug_parts`. `fha_config` lets the subtree filters
    resolve to the catalog's alias form first, so the several ways of naming
    one folder share one page; without it the raw argument is used.
    """
    if out:
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = archive_root / out_path
        return out_path

    gallery_dir = archive_root / 'generated' / 'gallery'
    parts = _filter_slug_parts(
        keyword, edtf, text,
        _subtree_token_value(under, fha_config, archive_root),
        _subtree_token_value(not_under, fha_config, archive_root),
    )
    if person:
        pid_display = fmt_id_display(person)
        stem = f'{_slugify(person_name)}_{pid_display}' if person_name else pid_display
        if parts:
            stem = f'{stem}_' + '_'.join(parts)
        return gallery_dir / f'{stem}.html'

    return gallery_dir / f'gallery_{"_".join(parts) or "all"}.html'


def _filter_phrase(
    keyword: str | None, edtf: str | None, text: str | None,
    under: str | None = None, not_under: str | None = None,
) -> str:
    """A plain 'matching ...' phrase for the non-person count strip.

    Person galleries read "N photos of {name}"; a filter-only gallery has no
    subject, so the strip says what it filtered on instead ("matching keyword
    'farm' and text 'Suwalki'"). Empty when no non-person filter is set.
    """
    bits: list[str] = []
    if keyword:
        bits.append(f'keyword "{keyword}"')
    if edtf:
        # Humanized the same way each row's own date_label is (F1's fix) - a
        # decade/range/bracket filter reads "dated 1920s" here too, not the
        # raw EDTF syntax the per-row label no longer shows.
        bits.append(f'dated {_humanize_edtf(edtf)}')
    if text:
        bits.append(f'text "{text}"')
    if under:
        bits.append(f'under "{under}"')
    if not_under:
        bits.append(f'not under "{not_under}"')
    if not bits:
        return ''
    return 'matching ' + ' and '.join(bits)


def _gallery_group_dict(
    key,
    group_meta,
    members: list,
    singleton_row,
    fha_config: dict,
    archive_root: Path,
) -> dict | None:
    """Assemble one gallery row from PRE-FETCHED rows (no SQL of its own).

    `key` is either a group_id string (a real variation group) or the
    ('path', path) singleton tuple `_group_keys_for` uses for an ungrouped
    photo. For a real group, `group_meta` is its photo_groups row (or None when
    the cache is torn) and `members` is its photos rows in primary-first order,
    each carrying title/caption/edtf so no per-group SELECT is needed; for a
    singleton, `singleton_row` is its one photos row. Returns the primary tile
    plus its non-primary variants as chips, the resolved date and conflict flag,
    and the sort/section keys. Every href is a resolved file:// URI.

    Torn-cache fallback (F2): when the photo_groups row is missing or blank the
    photo still renders from a member path (mirroring run_find's `or path`
    fallback) rather than being silently dropped - a matched group always has at
    least one member row even when its photo_groups row is gone. Returns None
    only when there is genuinely no row to render.

    Reconcile keeps a vanished file's row queryable but prefixes its path
    'MISSING:' (a synthetic, never-on-disk key - see run_reconcile) so its
    caption/date history stays searchable. A gallery page exists to be
    clicked, so a MISSING: member can never be its primary tile or a chip
    here: `members` is filtered to on-disk paths before a primary is chosen,
    and a MISSING: group_meta primary_path is treated as absent, same as a
    torn photo_groups row. A group left with no on-disk member (every variant
    vanished) falls through to "no row to render", exactly like a torn cache
    with no members at all - it is dropped, never shown as a broken link.
    """
    if isinstance(key, str):
        members = [m for m in members if not _is_missing_key(m['path'])]
        meta_primary = group_meta['primary_path'] if group_meta is not None else None
        if meta_primary and not _is_missing_key(meta_primary):
            primary_path = meta_primary
            edtf_resolved = group_meta['edtf_resolved']
            date_conflict = bool(group_meta['date_conflict'])
        elif members:
            fallback = members[0]   # members are ordered is_primary DESC, path
            primary_path = fallback['path']
            edtf_resolved = fallback['edtf']
            date_conflict = False
        else:
            return None
        primary_row = next((m for m in members if m['path'] == primary_path), None)
        member_rows = members
    else:
        if singleton_row is None or _is_missing_key(key[1]):
            return None
        primary_path = key[1]
        edtf_resolved = singleton_row['edtf']
        date_conflict = False
        primary_row = singleton_row
        member_rows = []

    title = primary_row['title'] if primary_row is not None else None
    caption_val = primary_row['caption'] if primary_row is not None else None
    caption = (caption_val or title or '').strip()

    chips: list[dict] = []
    # The photo's own scans first, then what was kept with it (the folder,
    # the envelope, a note): a reader sees the back before the envelope.
    ordered = sorted(member_rows, key=lambda m: is_attached_role(m['variant_role']))
    for member in ordered:
        if member['path'] == primary_path:
            continue
        chips.append({
            'label': _chip_label(member['variant_role'], member['variant_copy']),
            'href': _file_uri(member['path'], fha_config, archive_root),
            'alias': member['path'],
        })

    ext = Path(primary_path).suffix.lower()
    lo, _hi = edtf_bounds(edtf_resolved) if edtf_resolved else ('', '')
    return {
        'primary_path': primary_path,
        'name': Path(primary_path).name,
        'alias_path': primary_path,
        'href': _file_uri(primary_path, fha_config, archive_root),
        'renderable': ext in _RENDERABLE_EXTENSIONS,
        'ext_badge': ext.lstrip('.').upper() or 'FILE',
        'date_label': _humanize_edtf(edtf_resolved) if edtf_resolved else '',
        'date_conflict': date_conflict,
        'caption': caption,
        'chips': chips,
        'summary_text': ', '.join(c['label'] for c in chips),
        'has_variants': bool(chips),
        'edtf_resolved': edtf_resolved,
        'decade': _decade_of(edtf_resolved),
        'sort_key': (lo, primary_path),
    }


# Stay under SQLite's default 999-bound-variable limit, with room for a leading
# person_ref parameter, when widening a match set into one IN () clause.
_SQL_VAR_CHUNK = 900


def _chunk(seq, size: int = _SQL_VAR_CHUNK):
    """Yield successive size-length slices of seq for bounded IN () clauses."""
    seq = list(seq)
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def _best_via(member_paths: list[str], via_by_path: dict[str, str]) -> str | None:
    """The `via` linking the galleried person to this group, or None.

    `_rebuild_photo_people` writes the SAME best `via` to every path in a group
    for a given person (it aggregates at the group level, most-confident-wins),
    so the first member path that carries a `via` is authoritative for the whole
    group - no per-group min() re-derivation is needed (F13). None when the
    person does not resolve to any member (should not happen for a --person
    match, but handled).
    """
    for path in member_paths:
        via = via_by_path.get(path)
        if via is not None:
            return via
    return None


def _verify_label(
    via: str,
    member_paths: list[str],
    regions_by_path: dict[str, list[str]],
    person_tags: set[str],
) -> str:
    """The 'why this matched' label for a weak (Verify-these) row.

    A name-match reads 'name match'. A face-tag lists the region names on the
    group's photos that map to THIS person via person_face_tags (F3) - never an
    unrelated face tagged on the same photo. When the index is stale or absent
    there is no tag->person mapping (`person_tags` is empty), so it degrades to
    a generic 'face region match' rather than naming faces it cannot attribute.
    """
    if via != 'face-tag':
        return 'name match'
    named: list[str] = []
    seen: set[str] = set()
    for path in member_paths:
        for name in regions_by_path.get(path, []):
            if name in person_tags and name not in seen:
                seen.add(name)
                named.append(name)
    if named:
        return "face region '" + "', '".join(named) + "'"
    return 'face region match'


def _build_gallery_rows(
    conn: sqlite3.Connection,
    matched_groups,
    fha_config: dict,
    archive_root: Path,
    person_id: str | None,
    face_tags: dict[str, set[str]],
) -> tuple[list[dict], list[dict], dict]:
    """Assemble every gallery row from the matched group keys in a constant
    number of queries, and split confirmed matches from weak ones.

    The render loop used to be N+1: per group it re-queried photo_groups, member
    rows, the primary's title/caption, the person's `via`, and the group's face
    regions. This batches all of that up front (F11): one photo_groups fetch, one
    member fetch (carrying title/caption/edtf so the duplicate primary SELECT is
    gone), one singleton fetch, and - for a --person build - one photo_people
    `via` fetch and one face-region fetch, each widened over the whole match set
    with a bounded IN () clause. Rows are then assembled in Python.

    Returns (main_groups, verify_groups, counts). Confidence split (F5): only
    authoritative groups (`pid-keyword`/`source-people`) count toward the
    headline tallies in `counts`; weak `face-tag`/`name-match` groups collect in
    verify_groups and are tallied separately under counts['verify'], so the
    count strip never folds unconfirmed matches into "N photos of {person}".
    """
    group_ids = [k for k in matched_groups if isinstance(k, str)]
    singleton_paths = [k[1] for k in matched_groups if not isinstance(k, str)]

    # photo_groups metadata per real group (a torn cache leaves a row absent).
    groups_meta: dict[str, sqlite3.Row] = {}
    for chunk in _chunk(group_ids):
        placeholders = ','.join('?' * len(chunk))
        for row in conn.execute(
            f'SELECT group_id, primary_path, edtf_resolved, date_conflict, file_count '
            f'FROM photo_groups WHERE group_id IN ({placeholders})', chunk
        ):
            groups_meta[row['group_id']] = row

    # Every member row, primary-first, carrying the tile's title/caption/edtf.
    members_by_group: dict[str, list[sqlite3.Row]] = {}
    for chunk in _chunk(group_ids):
        placeholders = ','.join('?' * len(chunk))
        for row in conn.execute(
            f'SELECT group_id, path, is_primary, variant_role, variant_copy, '
            f'edtf, title, caption FROM photos WHERE group_id IN ({placeholders}) '
            f'ORDER BY group_id, is_primary DESC, path', chunk
        ):
            members_by_group.setdefault(row['group_id'], []).append(row)

    # Ungrouped (singleton) photo rows, one query.
    singleton_rows: dict[str, sqlite3.Row] = {}
    for chunk in _chunk(singleton_paths):
        placeholders = ','.join('?' * len(chunk))
        for row in conn.execute(
            f'SELECT path, edtf, title, caption FROM photos WHERE path IN ({placeholders})',
            chunk
        ):
            singleton_rows[row['path']] = row

    # Person `via` and face-region names matter only for a --person build.
    via_by_path: dict[str, str] = {}
    regions_by_path: dict[str, list[str]] = {}
    person_tags: set[str] = set()
    if person_id:
        all_paths: set[str] = set(singleton_paths)
        for members in members_by_group.values():
            all_paths.update(m['path'] for m in members)
        for chunk in _chunk(sorted(all_paths)):
            placeholders = ','.join('?' * len(chunk))
            for path, via in conn.execute(
                f'SELECT path, via FROM photo_people WHERE person_ref = ? '
                f'AND path IN ({placeholders})', [person_id, *chunk]
            ):
                via_by_path[path] = via
            for path, name in conn.execute(
                f'SELECT DISTINCT path, name FROM photo_face_regions '
                f'WHERE path IN ({placeholders})', chunk
            ):
                if name:
                    regions_by_path.setdefault(path, []).append(name)
        # Region names that resolve to THIS person via person_face_tags (F3).
        person_tags = {tag for tag, pids in face_tags.items() if person_id in pids}

    main_groups: list[dict] = []
    verify_groups: list[dict] = []
    counts = {'total': 0, 'dated': 0, 'undated': 0, 'with_variants': 0, 'verify': 0}

    for key in matched_groups:
        if isinstance(key, str):
            members = members_by_group.get(key, [])
            row = _gallery_group_dict(
                key, groups_meta.get(key), members, None, fha_config, archive_root
            )
            member_paths = [m['path'] for m in members]
        else:
            row = _gallery_group_dict(
                key, None, [], singleton_rows.get(key[1]), fha_config, archive_root
            )
            member_paths = [key[1]]
        if row is None:
            continue

        if person_id:
            via = _best_via(member_paths, via_by_path)
            if via in ('face-tag', 'name-match'):
                row['via_label'] = _verify_label(
                    via, member_paths, regions_by_path, person_tags
                )
                verify_groups.append(row)
                counts['verify'] += 1
                continue

        counts['total'] += 1
        if row['edtf_resolved']:
            counts['dated'] += 1
        else:
            counts['undated'] += 1
        if row['has_variants']:
            counts['with_variants'] += 1
        main_groups.append(row)

    return main_groups, verify_groups, counts


def run_gallery(
    archive_root: Path,
    fha_config: dict,
    person: str | None = None,
    keyword: str | None = None,
    edtf: str | None = None,
    text: str | None = None,
    out: str | None = None,
    under: str | None = None,
    not_under: str | None = None,
) -> Result:
    """Build a single-file HTML photo gallery from the requested filters.

    Same filters as `photoindex find` (shared `_matched_filter_groups`), so the
    two surfaces never disagree about what matches. On a real build this WRITES
    one HTML file (the side effect) and returns a Result naming it; the _cmd
    layer prints the path + file:// URL. Result.data shapes, by outcome:
      - working-copy mode      -> {'status': 'working-copy'} , ok, exit clean
                                  (refuse before writing: the file:// links would
                                   all point at photos on the main machine)
      - absent/unreadable/old  -> {'status': ...} , exit 3 (nothing written)
      - zero matches           -> {'status', 'matched': 0, 'written': None} , clean
      - marker-less collision  -> {'status', 'refused': path} , exit 3
      - built                  -> {'status', 'matched': N, 'written': path,
                                   'counts': {...}, 'css_warning': str|None}
    'matched' counts every rendered group (confirmed plus the name-only Verify
    tail); 'counts' breaks the confirmed flow down and carries the verify tally
    separately (F5). 'css_warning' carries the styling-missing warning for the
    _cmd layer to print (F9), never printed from this engine layer.
    Raises ValueError (no filter / invalid EDTF) and RuntimeError (invalid FTS /
    Jinja2 missing) for the CLI to translate; the caller validates the P-id's
    type before calling, exactly as _cmd_find does.
    """
    # Working-copy: the whole artifact is file:// links to local photo files
    # that live on the main machine here, so every link and thumbnail would be
    # broken. Refuse before writing anything (TOOLING §13d), as a warning-level
    # Result: ok, exit clean, status the machine discriminator.
    if is_working_copy(archive_root):
        return Result(ok=True, exit_code=EXIT_CLEAN, data={'status': 'working-copy'})

    status, _lag = photoindex_status(archive_root, fha_config)
    if status in ('absent', 'unreadable', 'old-schema'):
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': status})

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': _unusable_status(status)})

        # ValueError (no filter / bad EDTF) and RuntimeError (bad FTS) propagate
        # out of the shared helper to the CLI; only a genuine sqlite fault below
        # is folded into the unreadable-cache result.
        matched_groups, group_key, _all_paths = _matched_filter_groups(
            conn, person, keyword, edtf, text, under=under, not_under=not_under,
            fha_config=fha_config, archive_root=archive_root,
        )

        if not matched_groups:
            return Result(ok=True, exit_code=EXIT_CLEAN,
                          data={'status': status, 'matched': 0, 'written': None})

        person_id = normalize_id(person) if person else None
        person_name = _person_display_name(archive_root, person) if person else None
        # Face-tag -> person mapping for the Verify-tail labels (F3); empty when
        # no person filter, or when the index is stale/absent (degrades to a
        # generic label rather than naming unrelated faces).
        face_tags = _load_face_tag_index(archive_root)[0] if person_id else {}

        main_groups, verify_groups, counts = _build_gallery_rows(
            conn, matched_groups, fha_config, archive_root, person_id, face_tags,
        )

        # matched_groups can be non-empty at the SQL level (a MISSING:-flagged
        # row still carries its caption/keyword metadata) while every one of
        # those groups renders to nothing once _gallery_group_dict drops its
        # vanished variants - the same zero-match contract as `not
        # matched_groups` above applies here too: no write, clean exit.
        if counts['total'] + counts['verify'] == 0:
            return Result(ok=True, exit_code=EXIT_CLEAN,
                          data={'status': status, 'matched': 0, 'written': None})

        css, css_warning = load_view_css('the gallery')
        try:
            html = _render_gallery_html(
                archive_root, person, person_name,
                keyword, edtf, text, main_groups, verify_groups, counts, css,
                under, not_under,
            )
        except ImportError:
            raise RuntimeError(
                f'building a gallery needs the Jinja2 library, which is not '
                f'installed. Install it with `{pip_command("jinja2")}` (or '
                f'`{pip_command("-r " + requirements_hint())}`), then re-run.'
            )

        out_path = _gallery_out_path(
            archive_root, person_id, person_name, keyword, edtf, text, out,
            under, not_under, fha_config,
        )
        try:
            # The default landing folder (generated/gallery/) is disposable
            # and may not exist yet on a fresh archive, so it's fine to
            # create - but an explicit --out is human-typed input; a typo
            # there should be caught, not silently turned into a new folder
            # tree anywhere under the archive root. Only the default landing
            # spot opts in to create_parents.
            write_generated_file(
                out_path, html, _GALLERY_GEN_PREFIX, create_parents=(out is None),
            )
        except GeneratedFileRefused as refused:
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': status, 'refused': str(refused)})
        except GeneratedFileParentMissing as missing_parent:
            raise RuntimeError(
                f'the folder for --out ({missing_parent}) does not exist. '
                f'Create it first, or pass a path under a folder that already '
                f'exists, then re-run.'
            ) from missing_parent
        except OSError as e:
            raise RuntimeError(
                f'could not write the gallery to {out_path} ({e.strerror or e}). '
                f'Check that the folder exists and is writable (or that the disk '
                f'has room), or pass --out to write it somewhere else, then re-run.'
            ) from e

        return Result(ok=True, exit_code=EXIT_CLEAN, data={
            'status': status,
            'matched': counts['total'] + counts['verify'],
            'written': str(out_path), 'counts': counts,
            'css_warning': css_warning,
        })
    except sqlite3.Error:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'status': 'unreadable'})
    finally:
        conn.close()


def _render_gallery_html(
    archive_root: Path,
    person: str | None,
    person_name: str | None,
    keyword: str | None,
    edtf: str | None,
    text: str | None,
    main_groups: list[dict],
    verify_groups: list[dict],
    counts: dict,
    css: str,
    under: str | None = None,
    not_under: str | None = None,
) -> str:
    """Assemble the standalone gallery page from the grouped rows.

    Sections are decades, newest first, with an Undated tail; rows inside a
    section sort by resolved date then path. The GENERATED marker is line 1
    (before the doctype) so the shared write guard / is_generated_text judge
    ownership exactly as for a .md view. The masthead title comes from fha.yaml
    `site: archive_name:` (with the legacy top-level fallback) via the shared
    archive_title() helper. `css` is passed in (already read once by run_gallery)
    so this pure-assembly function stays free of file I/O and its warning.
    """
    subject = person_name or (fmt_id_display(person) if person else None)

    # Decade buckets for the main flow, newest first; the Undated tail last.
    by_decade: dict[int, list[dict]] = {}
    undated: list[dict] = []
    for row in main_groups:
        if row['decade'] is None:
            undated.append(row)
        else:
            by_decade.setdefault(row['decade'], []).append(row)

    sections: list[dict] = []
    for decade in sorted(by_decade, reverse=True):
        rows = sorted(by_decade[decade], key=lambda r: r['sort_key'])
        sections.append({'heading': f'{decade}s', 'rows': rows})
    if undated:
        sections.append({
            'heading': 'Undated',
            'rows': sorted(undated, key=lambda r: r['sort_key']),
        })

    # Count strip headline counts only the confirmed main flow (F5); the weak
    # name-only matches are named in a trailing clause, never folded into the
    # "N photos of {person}" tally.
    n = counts['total']
    lead = f'{n} photo{"s" if n != 1 else ""}'
    if subject:
        lead += f' of {subject}'
    else:
        phrase = _filter_phrase(keyword, edtf, text, under, not_under)
        if phrase:
            lead += f' {phrase}'
    count_strip = f'{lead} - {counts["dated"]} dated, {counts["undated"]} undated'
    if counts['with_variants']:
        count_strip += f' - {counts["with_variants"]} with backs or copies'
    if counts.get('verify'):
        m = counts['verify']
        count_strip += (
            f' - plus {m} matched by name only, listed under Verify these'
        )

    verify = None
    if verify_groups:
        # Sort once and take the example from the SAME sorted list the rows
        # render from, so the printed command's --paths is always the first
        # row a reader actually sees in this section (not an arbitrary,
        # run-to-run-unstable member of the unsorted group-key set).
        sorted_verify = sorted(verify_groups, key=lambda r: r['sort_key'])
        example = sorted_verify[0]['alias_path']
        verify = {
            'heading': 'Verify these - matched by name, not yet tagged',
            'tag_cmd': (
                f'fha photoindex tag-person {fmt_id_display(person)} '
                f'--paths {shlex.quote(example)}'
            ),
            'rows': sorted_verify,
        }

    title = f'Photos of {subject}' if subject else 'Photos'
    marker = f'{_GALLERY_GEN_PREFIX} on {_today_iso()} - disposable; regenerate anytime -->'

    return render_template(
        'gallery.html',
        marker=marker,
        title=title,
        archive_title=archive_title(load_fha_yaml(archive_root)),
        date=_today_iso(),
        css=css,
        count_strip=count_strip,
        sections=sections,
        verify=verify,
    ) + '\n'


def _today_iso() -> str:
    """Today's date as YYYY-MM-DD for the GENERATED marker line."""
    return time.strftime('%Y-%m-%d', time.localtime())


# ── Triage (fha photoindex triage) ─────────────────────────────────

_AI_COMMENT_RE = re.compile(r'^\s*(AI|Model):', re.I)


def _candidate_groups(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """
    Groups with no `source_id` on any member - TOOLING §15b's 'unprocessed' set.

    Deliberately `NOT EXISTS`, not `NOT IN (SELECT group_id FROM photos ...)`:
    a `NOT IN` against a subquery that returns even one NULL makes the whole
    comparison UNKNOWN for every row, silently emptying the candidate list.
    `_group_photos` never writes a NULL `group_id` after a real scan (every
    group key is a non-empty f-string), but this guards a malformed/external
    cache row regardless.

    A group made up entirely of 'MISSING:'-prefixed rows (reconcile's
    bookkeeping for a vanished file, kept around so a later --with-exif
    retry can rematch it) is excluded: it has no on-disk asset a human could
    process, so surfacing it would send `fha process` after a synthetic path.
    """
    return conn.execute(
        '''
        SELECT pg.group_id, pg.primary_path, pg.file_count
        FROM photo_groups pg
        WHERE NOT EXISTS (
          SELECT 1 FROM photos p
          WHERE p.group_id = pg.group_id AND p.source_id IS NOT NULL
        )
        AND EXISTS (
          SELECT 1 FROM photos p2
          WHERE p2.group_id = pg.group_id AND p2.path NOT LIKE ?
        )
        ''',
        (f'{_MISSING_PREFIX}%',),
    ).fetchall()


def _members_by_group(conn: sqlite3.Connection) -> dict[str, list[sqlite3.Row]]:
    """Bulk-load every photo, grouped by group_id - one query, not one per group."""
    by_group: dict[str, list[sqlite3.Row]] = {}
    for row in conn.execute(
        'SELECT group_id, path, caption, user_comment, edtf, variant_role FROM photos'
    ):
        by_group.setdefault(row['group_id'], []).append(row)
    return by_group


def _pid_keyword_paths(conn: sqlite3.Connection) -> set[str]:
    """Every path with an authoritative pid-keyword person match - one query, not one per group."""
    return {
        row[0] for row in conn.execute(
            "SELECT path FROM photo_people WHERE via='pid-keyword'"
        )
    }


def _score_group(
    members: list[sqlite3.Row], pid_keyword_paths: set[str]
) -> tuple[int, list[str]]:
    """
    Score one candidate group per TOOLING §15b's evidence signals and return
    (score, [signal, ...]) for display.

    All signals are evaluated across every variant in the group (TOOLING §9:
    grouped photos are one logical photo) - a caption transcribed onto the
    back of a print scores the whole group, not just that file. `members` and
    `pid_keyword_paths` are bulk-loaded once by the caller (see
    `_members_by_group`/`_pid_keyword_paths`) so scoring N groups costs no
    extra SQL round-trips.
    """
    score = 0
    signals: list[str] = []

    has_caption = any(m['caption'] for m in members)
    if has_caption:
        score += 3
        signals.append('caption')

    has_pid_keyword = any(m['path'] in pid_keyword_paths for m in members)
    if has_pid_keyword:
        score += 2
        signals.append('pid-keyword')

    confident_date = any(
        m['edtf'] and _edtf_confidence(m['edtf'])[1] == 0 for m in members
    )
    if confident_date:
        score += 1
        signals.append('date:Y!+')

    # The two spellings of "this group has a back scan" in the TOOLING §6
    # compound role: the part-kind alone, and the part-kind of a crop taken
    # from it. A prefix test read a freeform role verbatim from the filename
    # ('portrait-backdrop' -> 'backdrop') as writing on the reverse, which is
    # what `fha process` folder triage - scoring this same signal off the
    # parsed part_kind - has never done.
    has_back = any(m['variant_role'] in ('back', 'back-crop') for m in members)
    if has_back:
        score += 1
        signals.append('back-variant')

    ai_only = (not has_caption) and any(
        m['user_comment'] and _AI_COMMENT_RE.match(m['user_comment']) for m in members
    )
    if ai_only:
        score -= 2
        signals.append('ai-only')

    return score, signals


def run_triage(
    archive_root: Path,
    fha_config: dict,
    top: int = 10,
    under: str | None = None,
    not_under: str | None = None,
) -> Result:
    """
    Rank unprocessed photo groups (no `source_id`) by evidence signals
    (TOOLING §15b) and return a Result whose data is {'status': ..., 'candidates': [...]}.

    Each candidate is {'path': primary_path, 'score': int, 'signals': [...]}.
    Consumed almost entirely through the report's triage section (TOOLING
    §15b); this command is the standalone, directly-callable form.

    `under`/`not_under` (#35) scope the ranking to (or away from) a subtree,
    with the same any-variant group semantics and the same matcher
    (`_under_subtree`) as `find`: a mixed library's bulk-export folders would
    otherwise drown the few scanned ancestor photos that are triage's actual
    subject.
    """
    if top < 1:
        raise ValueError('--top must be a positive integer')
    under_norm = (
        _normalize_subtree_arg(under, fha_config, archive_root) if under else None)
    not_under_norm = (
        _normalize_subtree_arg(not_under, fha_config, archive_root) if not_under else None)

    def _member_under(members: list[sqlite3.Row], subtree: str) -> bool:
        return any(_under_subtree(m['path'], subtree) for m in members)

    def query(conn: sqlite3.Connection) -> dict:
        members_by_group = _members_by_group(conn)
        pid_keyword_paths = _pid_keyword_paths(conn)
        scored = []
        for group in _candidate_groups(conn):
            members = members_by_group.get(group['group_id'], [])
            if under_norm and not _member_under(members, under_norm):
                continue
            if not_under_norm and _member_under(members, not_under_norm):
                continue
            score, signals = _score_group(members, pid_keyword_paths)
            scored.append({
                'path': group['primary_path'],
                'score': score,
                'signals': signals,
            })
        scored.sort(key=lambda c: (-c['score'], c['path']))
        return {'candidates': scored[:top]}

    return _query_photoindex(archive_root, fha_config, {'candidates': []}, query)


# ── Report (fha photoindex report) ──────────────────────────────────

def run_report(archive_root: Path, fha_config: dict) -> Result:
    """
    List every photo_groups row with `date_conflict=1` - a date disagreement
    between variants of one physical photo (e.g. front vs. back) is a research
    finding worth a question, not a value to silently average (TOOLING §9).

    Returns a Result whose data is {'status': ..., 'conflicts': [{'group_id',
    'primary_path', 'photos': [{'path', 'edtf', 'caption'}, ...]}, ...]}.
    """
    def query(conn: sqlite3.Connection) -> dict:
        # One join, not one photos query per conflicted group.
        rows = conn.execute(
            '''
            SELECT pg.group_id, pg.primary_path, p.path, p.edtf, p.caption
            FROM photo_groups pg JOIN photos p ON p.group_id = pg.group_id
            WHERE pg.date_conflict = 1
            ORDER BY pg.group_id, p.path
            '''
        ).fetchall()
        conflicts: dict[str, dict] = {}
        for row in rows:
            group = conflicts.setdefault(row['group_id'], {
                'group_id': row['group_id'],
                'primary_path': row['primary_path'],
                'photos': [],
            })
            group['photos'].append({
                'path': row['path'], 'edtf': row['edtf'], 'caption': row['caption'],
            })
        return {'conflicts': list(conflicts.values())}

    return _query_photoindex(archive_root, fha_config, {'conflicts': []}, query)


# ── Reconcile (fha photoindex reconcile) ───────────────────────────

def _hold_cache_stale(db_path: Path, behind_mtimes: list[float]) -> bool:
    """Pull photos.sqlite's mtime back behind those file times; True if it took.

    Both the scan and reconcile can finish holding files whose real content the
    catalog does not have - a photo exiftool could not read, a file on disk
    nobody has scraped yet. Committing stamps photos.sqlite with "now", which
    is newer than those files, so `photoindex_status()` would call the catalog
    fresh and nothing would ever ask for another pass. Backdating the cache
    behind the oldest of them IS the signal: it is what keeps the status
    reading 'stale' until a later run reads them.

    Which means a FAILED backdate is not a cosmetic miss. The catalog then
    looks current while `fha find --text`, `fha packet` and `fha site` read
    rows that do not match the photos, and nothing downstream can tell - so
    this returns False rather than swallowing the error, and the caller
    reports it and exits non-zero. The failure itself is ordinary enough (a
    read-only .cache, a mount that refuses utime, a photo root on removable
    storage unplugged since the commit) that it must never be a traceback.

    An empty list is the same missed signal, not a no-op: it means the caller
    could not read a single one of those files' times, so there is no mtime to
    sit behind. Callers with nothing to hold back simply do not call.
    """
    if not behind_mtimes:
        return False
    try:
        os.utime(db_path, (time.time(), min(behind_mtimes) - 1))
        return True
    except OSError:
        return False


_RECONCILE_TABLES = (
    'photos', 'photo_keywords', 'photo_face_regions', 'photo_people', 'photo_fts',
)


def _move_cached_path(conn: sqlite3.Connection, old_path: str, new_path: str) -> None:
    """
    Rename one cached photo path across every path-keyed table, including
    `photo_fts` (an `UPDATE` against an FTS5 table re-indexes the row in
    place, same as for an ordinary table) - otherwise `fha find --text`
    would keep matching the photo's pre-reconcile path indefinitely.

    Reconcile moves path text as cache maintenance, not source-truth editing.
    Keeping the table list in one helper makes rematch and mark-missing use the
    same mutation, including the `photo_groups.primary_path` mirror.
    """
    for table in _RECONCILE_TABLES:
        conn.execute(f'UPDATE {table} SET path=? WHERE path=?', (new_path, old_path))
    if not _is_missing_key(new_path):
        # Back on a live file: `gone:v1` meant "its file is gone", which is no
        # longer true. Unknown again, so the backfill reads it and it counts
        # in reconcile's gate (stand-in review D2).
        conn.execute('UPDATE photos SET fingerprint=NULL WHERE path=? AND fingerprint=?',
                     (new_path, _FINGERPRINT_GONE))
    conn.execute(
        'UPDATE photo_groups SET primary_path=? WHERE primary_path=?',
        (new_path, old_path),
    )


def _recompute_group_fields(conn: sqlite3.Connection, group_ids: set[str]) -> None:
    """Re-derive primary_path, is_primary, edtf_resolved and date_conflict for
    the given groups, from their rows as they now stand.

    _move_cached_path renames path text as cache maintenance; it does not
    re-decide anything derived FROM those paths. So a group whose primary, or
    whose most-confident date, or whose conflicting date lived on a variant
    reconcile just flagged MISSING: would otherwise keep naming a file that is
    not on disk and keep reporting a date only that file carried. Called for
    every group a rematch or a mark-missing touched, right before commit.

    Everything here is computed by the same `_select_group_primary` /
    `_group_date_fields` pair the full rebuild uses. Narrower in what it
    writes than `_group_photos` - group membership and file_count stay
    reconcile's usual bookkeeping, and `_group_photos` remains the only writer
    of those - but identical in how it decides, which is the point. Two
    implementations of one rule is what produced both divergences this
    replaced: the date ordering (filename-only here, primary-first there, so
    flagging an unrelated third variant missing flipped `edtf_resolved` and
    the next full scan flipped it back) and the primary itself (left pointing
    at 'MISSING:photos/...' until a scan re-picked a live member, so
    `fha photoindex find` showed a whole group as missing while a readable
    variant of it sat on disk).
    """
    for group_id in group_ids:
        members = [
            (path, edtf) for path, edtf in conn.execute(
                'SELECT path, edtf FROM photos WHERE group_id = ?', (group_id,))
        ]
        if not members:
            # A photo_groups row whose members have all gone has nothing to
            # derive. Nothing reconcile does empties a group today, but
            # _select_group_primary has no answer for an empty list and a
            # crash here would land mid-reconcile, after rows had moved.
            conn.execute(
                'UPDATE photo_groups SET edtf_resolved=NULL, date_conflict=NULL '
                'WHERE group_id=?', (group_id,))
            continue
        primary = _select_group_primary([path for path, _edtf in members])
        best_edtf, date_conflict = _group_date_fields(members, primary)
        conn.execute(
            'UPDATE photo_groups SET primary_path=?, edtf_resolved=?, date_conflict=? '
            'WHERE group_id=?',
            (primary, best_edtf, date_conflict, group_id),
        )
        for path, _edtf in members:
            conn.execute(
                'UPDATE photos SET is_primary=? WHERE path=?',
                (1 if path == primary else 0, path),
            )


def _group_id_of(conn: sqlite3.Connection, path: str) -> str | None:
    """The group_id of the photos row currently at `path`, or None."""
    row = conn.execute('SELECT group_id FROM photos WHERE path=?', (path,)).fetchone()
    return row[0] if row and row[0] else None


def _on_disk_aliases(
    photos_root: Path, fha_config: dict, archive_root: Path,
    unreadable_dirs: list | None = None,
) -> dict[str, Path]:
    """Map alias-form path -> absolute Path for every photo file currently on disk.

    Respects photos_ignore (#35): reconcile must not offer an ignored file as
    a rematch candidate or count it as 'new' when the scan never catalogs it.
    The cached side of run_reconcile applies the same rule to the rows it
    reads (`_alias_is_ignored`), or every row for a just-excluded subtree
    would read as a photo that vanished off the disk.

    Pass a list as `unreadable_dirs` to collect the (alias, path) of every
    directory the walk could not read. Reconcile decides what is missing by
    subtracting this listing from the catalog, so a folder that refused to be
    listed reads as "every photo in it vanished" unless the caller is told -
    which would flag a whole shelf MISSING:, blank out its groups' dates, and
    report the loss to the human as fact.
    """
    on_error = (
        _unreadable_dir_recorder(fha_config, archive_root, unreadable_dirs)
        if unreadable_dirs is not None else None
    )
    out: dict[str, Path] = {}
    alias_of = path_to_alias_mapper('photos', fha_config, archive_root)
    for p in _iter_photo_files(
        photos_root, _photos_ignore_patterns(fha_config), on_error=on_error,
    ):
        try:
            out[alias_of(p)] = p
        except OSError:
            continue
    return out


def _scrape_source_ids(paths: list[Path]) -> dict[Path, tuple[str, ...]]:
    """
    Read every SOURCE: keyword off each candidate file via exiftool: the
    S-ids it carries, in keyword order, keyed by the candidate's Path.

    Used only by reconcile: the re-tie rule (`_lib.photo_retie_target`)
    needs every S-id a file carries, because a file carrying a second
    source's keyword is not re-tied. A file exiftool returned no row for,
    or a row with its own `Error`, is left out (not read), never "carries
    no keyword"; a file read with no SOURCE: keyword maps to ().
    """
    out: dict[Path, tuple[str, ...]] = {}
    for start in range(0, len(paths), _EXIFTOOL_BATCH_SIZE):
        batch = paths[start:start + _EXIFTOOL_BATCH_SIZE]
        rows_by_file = {
            Path(row['SourceFile']).resolve(): row
            for row in _run_exiftool(batch) if row.get('SourceFile')
        }
        for p in batch:
            row = rows_by_file.get(p.resolve())
            if not row or row.get('Error'):
                continue
            sids: list[str] = []
            for kw in _extract_keywords(row):
                m = _SOURCE_KEYWORD_RE.match(kw.strip())
                if m and normalize_id(m.group(1)) not in sids:
                    sids.append(normalize_id(m.group(1)))
            out[p] = tuple(sids)
    return out


def _same_source(a: str | None, b: str | None) -> bool:
    """Whether two rows carry the same source identity: the same S-id, or
    no S-id on either. Every place that folds one photo's row onto another
    file asks this first (#220, Codex), so a different source's copy of the
    same picture never inherits - or erases - this source's history."""
    if not a and not b:
        return True
    return bool(a and b) and normalize_id(a) == normalize_id(b)


def _tag_gone_fingerprints(conn: sqlite3.Connection, keys: list[str]) -> None:
    """Mark MISSING: rows whose fingerprint was never known as `_FINGERPRINT_GONE`.

    Their file is gone, so no later run can read it; tagging makes the rule
    visible in the data - such a row does not hold reconcile's content gate
    and is not a holder - instead of leaving it to be inferred.
    """
    for key in keys:
        row = conn.execute('SELECT fingerprint FROM photos WHERE path=?', (key,)).fetchone()
        if row is not None and _fingerprint_unknown(row[0]):
            conn.execute('UPDATE photos SET fingerprint=? WHERE path=?', (_FINGERPRINT_GONE, key))


def _content_rematches(
    conn: sqlite3.Connection, missing: dict[str, str | None], untracked: dict[str, Path],
    untracked_source_ids: dict[Path, str] | None = None,
) -> tuple[list[tuple[str, str]], list[str], int, int]:
    """Vanished rows whose photo is back under a new name, matched by content
    fingerprint (#49): (pairs, unread untracked aliases, unknown live rows,
    unknown missing rows). Any non-empty refusal means no pair was taken.

    **The gate.** No content pair is taken at all while any LIVE JPEG/PNG row
    has an unknown fingerprint (NULL, `retry:v1`, or a tag an older rule
    wrote). "The only holder" cannot be decided while some copies are
    unread: an unread row may hold the same picture, whatever its size or
    metadata (#220, Codex round 7 - this replaces the same-size heuristics).
    The count comes back so the caller can say how far the backfill has to
    go. A vanished or MISSING: row whose fingerprint was never known can
    never be read (its file is gone); it is `_FINGERPRINT_GONE`, and it
    neither holds the gate nor counts as a holder (owner decision: the
    whole-picture hash rules out a different picture, so its only risk is a
    copy of the same one). The SOURCE: keyword pass is unaffected.

    Then one holder on each side, or no match: the fingerprint is held by
    exactly ONE row in the whole catalog - the vanished one - and found on
    exactly one untracked file (#220 audit F1). Every untracked JPEG/PNG is
    read, with no budget; one that could not be read might be a second copy,
    so then no pair is taken that run (F2, Codex). And the two must have the
    same source identity (`_same_source`); a vanished row filed as a source is
    never re-tied by content without the `--with-exif` keyword read
    (`untracked_source_ids` None), because nothing then says whose file the
    new one is.
    """
    holders: dict[str, int] = {}
    old_by_fp: dict[str, str] = {}
    unknown_live = 0
    for path, fingerprint in conn.execute('SELECT path, fingerprint FROM photos'):
        if _is_real_fingerprint(fingerprint):
            holders[fingerprint] = holders.get(fingerprint, 0) + 1
            if path in missing:
                old_by_fp[fingerprint] = path
        elif (_fingerprint_unknown(fingerprint)
              and not (_is_missing_key(path) or path in missing)
              and Path(path).suffix.lower() in _JPEG_SUFFIXES | _PNG_SUFFIXES):
            # Only a LIVE row can still be read, so only a live unknown holds
            # the gate. A vanished or MISSING: row whose fingerprint was never
            # known can never become known (`_FINGERPRINT_GONE`): it neither
            # holds the gate nor counts as a holder.
            unknown_live += 1
    if unknown_live:
        return [], [], unknown_live, 0
    candidates = {fp: old for fp, old in old_by_fp.items() if holders.get(fp) == 1}
    if not candidates or not untracked:
        return [], [], 0, 0
    new_by_fp: dict[str, list[str]] = {}
    unread: list[str] = []
    for alias, abs_path in untracked.items():
        if abs_path.suffix.lower() not in _JPEG_SUFFIXES | _PNG_SUFFIXES:
            continue
        fingerprint = _photo_fingerprint(abs_path)
        if fingerprint is None:
            unread.append(alias)
        elif fingerprint in candidates:
            new_by_fp.setdefault(fingerprint, []).append(alias)
    if unread:
        return [], sorted(unread), 0, 0
    source_of = untracked_source_ids or {}
    pairs = []
    for fingerprint, old in candidates.items():
        news = new_by_fp.get(fingerprint, [])
        if len(news) != 1:
            continue
        old_source = missing.get(old)
        if old_source and untracked_source_ids is None:
            continue
        if not _same_source(old_source, source_of.get(untracked[news[0]])):
            continue
        pairs.append((old, news[0]))
    return sorted(pairs), [], 0, 0


def _aliases_by_name(aliases) -> dict[str, list[str]]:
    """filename -> [alias, ...] for a set of photo aliases, sorted."""
    out: dict[str, list[str]] = {}
    for alias in sorted(aliases):
        out.setdefault(PurePosixPath(alias).name, []).append(alias)
    return out


def _rows_per_source_name(cached: dict[str, str | None]) -> dict[tuple[str, str], int]:
    """(S-id, filename) -> how many catalog rows of that source have that
    filename, live or `MISSING:`. A re-tie needs it to be 1 (`run_reconcile`)."""
    out: dict[tuple[str, str], int] = {}
    for path, source_id in cached.items():
        if source_id:
            key = (normalize_id(source_id), PurePosixPath(_live_alias(path)).name)
            out[key] = out.get(key, 0) + 1
    return out


def _catalog_sids(conn: sqlite3.Connection, aliases) -> dict[str, frozenset]:
    """alias -> every S-id its catalog row carries, for the catalogued ones
    among `aliases`: every `SOURCE:` keyword in photo_keywords, else the
    row's source_id. The re-tie rule reads a same-named catalogued photo's
    keywords from here (#297)."""
    wanted = set(aliases)
    found: dict[str, set[str]] = {}
    for path, kw in conn.execute('SELECT path, keyword FROM photo_keywords'):
        if path in wanted:
            m = _SOURCE_KEYWORD_RE.match(str(kw).strip())
            found.setdefault(path, set())
            if m:
                found[path].add(normalize_id(m.group(1)))
    for path, source_id in conn.execute('SELECT path, source_id FROM photos'):
        if path in wanted:
            sids = found.setdefault(path, set())
            if not sids and source_id:
                sids.add(normalize_id(source_id))
    return {path: frozenset(sids) for path, sids in found.items()}


def _catalog_proposals(
    missing: dict[str, str | None], by_name: dict[str, list[str]],
    sids_of: dict[str, frozenset],
) -> list[dict]:
    """One proposal per sourced catalog row that was not re-tied while some
    file has its filename or carries its `SOURCE:` keyword: {'alias',
    'text', 'same', 'carriers', 'sids'}. The text words the candidates with
    `_lib.photo_retie_candidates`, as the record pass words them; `fha
    reconcile` folds `carriers` and `sids` into the record's own report for
    a filed photo, so it says one thing about one photo. A row with no
    candidate at all is only reported missing."""
    out: list[dict] = []
    for old_path, source_id in sorted(missing.items()):
        if not source_id:
            continue
        own = normalize_id(source_id)
        alias = _live_alias(old_path)
        same = by_name.get(PurePosixPath(alias).name, [])
        carriers = sorted(a for a, sids in sids_of.items() if own in sids)
        if not same and not carriers:
            continue
        found = photo_retie_candidates(own, same, sids_of, carriers)
        out.append({
            'alias': alias,
            'text': (f'{alias!r} is missing from disk, and its photo catalog entry was '
                     f'not re-tied. {found}Nothing was moved: the catalog keeps the '
                     'entry, marked missing, so its caption and keywords stay searchable.'),
            'same': list(same),
            'carriers': carriers,
            'sids': {a: sorted(sids_of[a]) for a in {*same, *carriers} if a in sids_of},
        })
    return out


def run_reconcile(
    archive_root: Path, fha_config: dict, with_exif: bool = False, dry_run: bool = False,
) -> Result:
    """
    Heal drift between the catalog's stored paths and what is actually on disk
    (TOOLING §9 reconciliation). A photo's stored path is a refreshable cache,
    never its identity - identity rides in the embedded SOURCE: keyword (or,
    failing that, nothing photoindex can verify), so a row whose path no
    longer exists on disk is handled three ways:

      - re-matched (only with --with-exif): by the one rule `fha
        reconcile`'s record pass uses (`_lib.photo_retie_target`, #297):
        exactly one file under the photos root, catalogued or not, has the
        missing row's exact filename, it is untracked, it carries the row's
        SOURCE: keyword and no other source's, and no other catalog row of
        that source has the same filename -> the row's
        path (and its photo_keywords/photo_face_regions/photo_people rows)
        move to the new path. A keyword under another name is not enough:
        a back scan, an -Edit copy or an export carries it too. Without
        --with-exif there is no way to read a candidate's embedded keyword,
        so no keyword re-match is attempted.
      - re-tied by content (#49, with or without --with-exif): a row still
        unmatched whose stored fingerprint (`_photo_fingerprint`) is held by
        no other row in the catalog and found on exactly one untracked file
        moves to that file the same way (`_content_rematches` lists every
        refusal). This is what heals a photo that is NOT a
        source - it has no SOURCE: keyword to match on. Listed again in
        `rematched_by_content` so the report can say how it was matched. Rows
        already flagged 'MISSING:' from an earlier run remain eligible here
        too, so re-running with --with-exif after fixing/restoring the photo
        can still heal them.
      - flagged missing: no source_id to verify against, --with-exif was not
        given, or no untracked file matched -> the row is kept (its caption/
        keyword history stays queryable) but its path is prefixed
        'MISSING:' so it can never be mistaken for a still-valid path. A row
        already carrying that prefix is left as-is (not double-prefixed) when
        it fails to rematch again. An ordinary `fha photoindex` scan leaves a
        'MISSING:' key alone (it never matches a real on-disk alias, so a
        naive cache-removal pass would erase it instead of resolving it), so
        the row's source_id/path history survives until a later --with-exif
        retry heals it - the two exceptions being a file back at the alias its
        row remembers, and an alias now excluded by `photos_ignore:`, which no
        retry could ever heal. Under --with-exif, a sourced row flagged this
        way while an untracked file has its filename or carries its keyword
        gets one plain proposal in `proposals`, in the record pass's words
        (`_lib.photo_retie_candidates`): the candidates, and that nothing
        was moved. Either mutation also re-derives that row's
        group's primary and resolved date from its still-live members
        (_recompute_group_fields, the rule a full scan uses), so a group can
        never keep naming a vanished variant as the file to open, nor keep a
        resolved date or conflict badge only that variant carried.
      - left untracked: a file with no claimed missing row is reported as new.
        With --with-exif, its SOURCE: keyword (if any) is read so it can be
        attached to that source's inventory in the report rather than being
        reduced to a bare count (TOOLING §9: "if they carry a SOURCE:/S-id,
        attach to the source's inventory"); a full content rescrape remains
        the ordinary scan's job, not reconcile's.
      - held: the row sits under a directory the walk could not read, so
        whether its photo is still there is not something this run found out.
        Missing is decided by subtracting the on-disk listing from the
        catalog, and an unlistable folder contributes nothing to that
        listing - so without this every row beneath it would be flagged
        MISSING:, its groups' dates recomputed without it, and the human told
        a shelf of photos had been lost. Those rows are left exactly as they
        are, the folders are named in `unreadable_dirs`, and the cache is held
        stale so nothing downstream treats this pass as a complete look at the
        disk. Same reason `run_scan` refuses to sweep them.

    With dry_run=True, the plan (rematched/missing/new) is computed and
    reported exactly as it would be applied, but no cache row is moved and
    nothing is committed - mirroring the repo's "every mutating operation
    ships --dry-run" contract for what is otherwise an unprompted mutation.

    Any untracked file left over (new_count > 0) was never scraped into the
    `photos` table, so the index is still incomplete with respect to disk even
    after a successful rematch/missing pass. Left alone, committing the
    rematch/missing mutations would bump photos.sqlite's mtime past those
    files' own mtimes, and `photoindex_status()` (which watermarks freshness
    by mtime) would then misreport the catalog as 'fresh' to find/doctor while
    it still omits them. The cache's mtime is pulled back behind the oldest
    untracked file's mtime so the next status check still sees 'stale'. When
    that pullback itself fails, `stale_hold_failed` is set and the run exits
    with warnings: the catalog now reads current while it is not, and no later
    command can tell.

    A temporarily missing or unmounted photos root (an external drive that
    isn't plugged in, a bad roots.photos mapping) must not be treated as
    "every cached photo vanished" - `run_scan` already warns and leaves the
    cache untouched for the same case, so reconcile checks `photos_root.is_dir()`
    up front and returns 'root_found': False instead of mass-flagging every
    row 'MISSING:'.

    Returns {'status', 'root_found': bool, 'rematched': [(old, new), ...]
    (by keyword or by content), 'rematched_by_content': [(old, new), ...],
    'missing': [path, ...], 'proposals': [{'alias', 'text', ...}, ...], 'new_count': int,
    'new_sourced': {source_id: [path, ...]}, 'new_unsourced': [path, ...],
    'stale_hold_failed': bool, 'unreadable_dirs': [alias, ...],
    'held_unreadable': int}.
    """
    empty = {
        'rematched': [], 'rematched_by_content': [], 'content_unchecked': [],
        'content_waiting': {'unread': 0},
        'missing': [], 'proposals': [], 'new_count': 0,
        'new_sourced': {}, 'new_unsourced': [], 'stale_hold_failed': False,
        'unreadable_dirs': [], 'held_unreadable': 0,
    }
    if is_working_copy(archive_root):
        return Result(exit_code=EXIT_CLEAN, data={
            'status': 'working-copy', 'working_copy': True, 'root_found': True,
            'photos_root': str(resolve_path('photos', fha_config, archive_root)),
            **empty,
        })

    status, _lag = photoindex_status(archive_root, fha_config)
    if status in ('absent', 'unreadable'):
        return Result(ok=False, exit_code=EXIT_FAILURE,
                      data={'status': status, 'root_found': True, **empty})

    photos_root = resolve_path('photos', fha_config, archive_root)
    if not photos_root.is_dir():
        # A missing photos root is a warning, not a failure (mirrors _cmd_reconcile).
        return Result(ok=False, exit_code=EXIT_WARNINGS, data={
            'status': status, 'root_found': False, 'photos_root': str(photos_root), **empty})
    unreadable_dirs: list[tuple[str, Path]] = []
    on_disk = _on_disk_aliases(photos_root, fha_config, archive_root, unreadable_dirs)

    db_path = archive_root / '.cache' / 'photos.sqlite'
    # A schema-1 catalog (before #49) is upgraded here, in place, exactly as
    # the scan would (#220 audit F3/F9). Reconcile is already a writer, and
    # calling a healthy catalog "unreadable" sent the human to a scan - which
    # deletes every moved photo's row before reconcile could re-tie it. A dry
    # run adds the column inside a transaction it then rolls back, so
    # nothing is written.
    migrate_v1 = status == 'old-schema' and _repairable_catalog(db_path)
    if migrate_v1 and not dry_run:
        try:
            upgraded, _backfill = _open_and_apply_schema(db_path, migrate_v1=True)
            upgraded.commit()
            upgraded.close()
        except sqlite3.DatabaseError as exc:
            raise RuntimeError(_upgrade_failed_message(exc)) from exc
        status = 'stale'   # upgraded, but no scan has filled in fingerprints yet
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        if migrate_v1 and dry_run:
            try:
                _migrate_v1_catalog(conn, commit=False)   # rolled back below
            except sqlite3.DatabaseError as exc:
                raise RuntimeError(_upgrade_failed_message(exc)) from exc
            status = 'stale'
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': _unusable_status(status), 'root_found': True,
                                **empty})
        try:
            cached = {
                row['path']: row['source_id']
                for row in conn.execute('SELECT path, source_id FROM photos')
            }
            # A row under photos_ignore is not a photo that went missing: the
            # walk above prunes those files by the same rule, so every row for
            # a just-excluded subtree would otherwise be flagged MISSING: and
            # reported as a lost photo, when nothing was lost. Their removal is
            # the scan's business (it owns which files the catalog holds);
            # reconcile only has to stop calling them missing.
            is_ignored = photos_ignore_matcher(_photos_ignore_patterns(fha_config))
            # A row under a folder the walk could not list is likewise not a
            # photo that went missing - it is a photo this run did not get to
            # look at. Held back before the missing set is built, so no
            # MISSING: rename, no group-date recompute and no "lost" line in
            # the report can be produced from a folder nobody could read.
            # Tested on the live alias so an already-flagged row under that
            # folder is held too, rather than being re-reported every run.
            held_unreadable = 0
            absent = [path for path in cached if path not in on_disk]
            if unreadable_dirs:
                held = [
                    path for path in absent
                    if _under_unreadable_dir(_live_alias(path), unreadable_dirs)
                ]
                held_unreadable = len(held)
                held_set = set(held)
                absent = [path for path in absent if path not in held_set]
            missing = {
                path: cached[path] for path in absent
                if not _alias_is_ignored(_live_alias(path), is_ignored)
            }
            untracked = {alias: p for alias, p in on_disk.items() if alias not in cached}

            scraped: dict[Path, tuple[str, ...]] = {}
            if with_exif and untracked:
                scraped = _scrape_source_ids(list(untracked.values()))
            # The first S-id each file carries: what the content pass and the
            # new-file report attach it to.
            candidate_source_ids = {p: sids[0] for p, sids in scraped.items() if sids}
            # Every S-id per untracked alias, for the re-tie rule; an alias
            # absent here was not read.
            sids_by_alias = {
                alias: frozenset(scraped[p]) for alias, p in untracked.items() if p in scraped
            }
            # The re-tie looks at every file with the row's name, catalogued
            # or not - the set `fha reconcile`'s record pass decides from -
            # so a same-named photo already in the catalog makes the match
            # uncertain here too, and the row is reported, not moved (#297).
            # A catalogued file's S-ids come from its catalog keywords.
            on_disk_by_name = _aliases_by_name(on_disk)
            sids_on_disk = {**_catalog_sids(conn, on_disk), **sids_by_alias}

            rematched: list[tuple[str, str]] = []
            rematched_paths: list[Path] = []
            # Groups touched by a rematch or a mark-missing below: their
            # primary and resolved date need re-deriving from surviving
            # members before commit (_recompute_group_fields).
            affected_group_ids: set[str] = set()
            if missing and scraped:
                # The one rule `fha reconcile`'s record pass uses (#289, #297,
                # owner decision): exactly one untracked file with the row's
                # exact filename, carrying its source's keyword and no other,
                # and no other row of that source with the same filename (a
                # front and back of one name in two folders could trade
                # places). A keyword alone is not enough: a back scan carries
                # its front's, and photo managers copy it onto edits and
                # exports. Everything else is left for the content pass, then
                # reported as a proposal below.
                rows_per_name = _rows_per_source_name(cached)
                claims: dict[str, list[str]] = {}
                for old_path, source_id in missing.items():
                    if not source_id:
                        continue
                    own = normalize_id(source_id)
                    name = PurePosixPath(_live_alias(old_path)).name
                    target = photo_retie_target(
                        photo_retie_same_named(
                            on_disk_by_name.get(name, []), own, sids_on_disk),
                        own, sids_on_disk)
                    if target in untracked and rows_per_name.get((own, name)) == 1:
                        claims.setdefault(target, []).append(old_path)
                for new_path, olds in sorted(claims.items()):
                    if len(olds) != 1:
                        continue   # two rows want one file: neither gets it
                    old_path = olds[0]
                    if not dry_run:
                        _move_cached_path(conn, old_path, new_path)
                        gid = _group_id_of(conn, new_path)
                        if gid:
                            affected_group_ids.add(gid)
                    rematched.append((old_path, new_path))
                    rematched_paths.append(untracked[new_path])
                claimed = {new for _old, new in rematched}
                rematched_old = {old for old, _new in rematched}
                missing = {p: sid for p, sid in missing.items() if p not in rematched_old}
                untracked = {a: p for a, p in untracked.items() if a not in claimed}

            # Second pass, by content (#49): whatever the SOURCE: keyword
            # could not place. Runs after it, so a keyword match - the
            # source's own identity - always wins over a fingerprint.
            rematched_by_content: list[tuple[str, str]] = []
            content_unchecked: list[str] = []
            content_waiting = {'unread': 0}
            if missing and untracked:
                (content_pairs, content_unchecked,
                 waiting_live, _waiting_missing) = _content_rematches(
                    conn, missing, untracked, candidate_source_ids if with_exif else None)
                content_waiting = {'unread': waiting_live}
                for old_path, new_path in content_pairs:
                    if not dry_run:
                        _move_cached_path(conn, old_path, new_path)
                        gid = _group_id_of(conn, new_path)
                        if gid:
                            affected_group_ids.add(gid)
                    rematched_by_content.append((old_path, new_path))
                    rematched.append((old_path, new_path))
                    rematched_paths.append(untracked[new_path])
                content_old = {old for old, _new in rematched_by_content}
                content_new = {new for _old, new in rematched_by_content}
                missing = {p: sid for p, sid in missing.items() if p not in content_old}
                untracked = {a: p for a, p in untracked.items() if a not in content_new}

            # A sourced row still missing, with a file that has its name or
            # its keyword, is a proposal for the human, in the record pass's
            # words: what was found, and that nothing was moved.
            proposals: list[dict] = []
            if missing and scraped:
                proposals = _catalog_proposals(missing, on_disk_by_name, sids_on_disk)

            if not dry_run:
                # Rows already MISSING: whose fingerprint was never known -
                # chiefly those missing before the schema-2 upgrade - are
                # settled as `_FINGERPRINT_GONE` (see `_tag_gone_fingerprints`).
                _tag_gone_fingerprints(conn, [k for k in missing if _is_missing_key(k)])
            now_missing: list[str] = []
            for old_path in missing:
                if _is_missing_key(old_path):
                    now_missing.append(old_path)
                    continue
                new_key = f'{_MISSING_PREFIX}{old_path}'
                if not dry_run:
                    _move_cached_path(conn, old_path, new_key)
                    _tag_gone_fingerprints(conn, [new_key])
                    gid = _group_id_of(conn, new_key)
                    if gid:
                        affected_group_ids.add(gid)
                now_missing.append(new_key)

            new_sourced: dict[str, list[str]] = {}
            new_unsourced: list[str] = []
            for alias, p in untracked.items():
                source_id = candidate_source_ids.get(p)
                if source_id:
                    new_sourced.setdefault(source_id, []).append(alias)
                else:
                    new_unsourced.append(alias)
            for paths in new_sourced.values():
                paths.sort()
            new_unsourced.sort()

            if dry_run:
                conn.rollback()
            else:
                if affected_group_ids:
                    _recompute_group_fields(conn, affected_group_ids)
                if rematched_by_content:
                    # A content re-tie can cross folders, and a photo's group
                    # (STEM:<folder>:<name>) and variant fields are derived
                    # from its path - unlike a SOURCE: group, which is
                    # folder-independent. Regroup now, with the full scan's
                    # own rule, rather than leave it in its old folder's
                    # group until the next scan (#220 audit F7).
                    _group_photos(conn)
                conn.commit()
            result = {
                'status': status,
                'root_found': True,
                'rematched': rematched,
                'rematched_by_content': rematched_by_content,
                'content_unchecked': content_unchecked,
                'content_waiting': content_waiting,
                'missing': now_missing,
                'proposals': proposals,
                'new_count': len(untracked),
                'new_sourced': new_sourced,
                'new_unsourced': new_unsourced,
                'unreadable_dirs': [alias for alias, _p in unreadable_dirs],
                'held_unreadable': held_unreadable,
            }
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={'status': 'unreadable', 'root_found': True, **empty})
    finally:
        conn.close()

    if not dry_run:
        # #48: patch just the paths this reconcile actually touched, rather
        # than re-stating the whole photos root - reconcile's whole point is
        # avoiding a full rescan, and a second full stat pass here (on top of
        # the walk `_on_disk_aliases` already paid for) would undo that. A
        # rematch drops the stale old alias and records the new one at its
        # real current mtime; a file newly flagged MISSING: drops its old
        # (live) alias outright - the manifest tracks what is genuinely ON
        # DISK, and a MISSING: key is reconcile's own bookkeeping, never a
        # disk path. Untracked files and folders held back as unverified are
        # correctly left untouched here: `_hold_cache_stale` below already
        # keeps the catalog reading stale for exactly those cases regardless
        # of what the manifest says - the additive-OR design (_lib.py's
        # "Freshness manifests" section) means this file does not have to
        # replicate that fail-closed logic to stay correct.
        manifest_updates: dict[str, float | None] = {}
        for (old_path, new_path), abs_path in zip(rematched, rematched_paths):
            manifest_updates[old_path] = None
            try:
                manifest_updates[new_path] = abs_path.stat().st_mtime
            except OSError:
                pass   # vanished between the rematch and here; next scan heals it
        for old_path in missing:
            if not _is_missing_key(old_path):
                manifest_updates[old_path] = None
        if manifest_updates:
            update_path_manifest(photoindex_manifest_path(archive_root), manifest_updates)

    stale_hold_failed = False
    if not dry_run and (untracked or rematched_paths or unreadable_dirs):
        # Cover both still-untracked files (never scraped) and files just
        # rematched by SOURCE: keyword (path renamed in cache, but mtime/size
        # never refreshed) - either can leave photos.sqlite newer than a file
        # whose on-disk content the cache doesn't actually reflect yet, which
        # would make photoindex_status() report 'fresh' regardless. An
        # unreadable folder is the same signal with no file behind it: this
        # pass did not see what is in there, so the catalog must not be left
        # certifying that it has. A photo root on removable/network storage
        # can also vanish mid-stat once the cache write has already committed;
        # that leaves no time to sit behind, which `_hold_cache_stale` reads
        # as the failure it is.
        try:
            behind = [p.stat().st_mtime
                      for p in (*untracked.values(), *rematched_paths)]
        except OSError:
            behind = []
        behind += _unreadable_dir_hold_mtimes(unreadable_dirs)
        stale_hold_failed = not _hold_cache_stale(db_path, behind)
    result['stale_hold_failed'] = stale_hold_failed
    # photos.sqlite is a disposable cache (AGENTS.md), so reconcile's row moves
    # are not archive-content changes; `changed` stays empty. Unresolved missing
    # files are a warning (mirrors _cmd_reconcile) - and so is a catalog left
    # looking current when it is not, because every later reader trusts it, and
    # so is a folder that would not open, because this run's answer about what
    # is on disk is incomplete by exactly that much.
    return Result(
        exit_code=(EXIT_WARNINGS
                   if (result['missing'] or stale_hold_failed or unreadable_dirs
                       or result.get('content_unchecked'))
                   else EXIT_CLEAN),
        data=result,
    )


# ── Tag-person (fha photoindex tag-person) ─────────────────────────

def run_tag_person_plan(
    archive_root: Path,
    fha_config: dict,
    person_id: str,
    from_face_tag: str | None = None,
    paths: list[str] | None = None,
) -> Result:
    """
    Resolve the candidate photo paths for `fha photoindex tag-person` without
    writing anything (TOOLING §9: tag-person settles an ambiguous face-tag
    match or explicitly tags --paths by hand). Raises ValueError for a bad
    selector combination or an invalid P-id; otherwise returns a Result whose
    data is {'status', 'person_id', 'candidates': [path, ...], 'already_tagged':
    [path, ...]}.  Result exposes dict-style access (_lib.py), so callers keep
    reading `result['candidates']` unchanged.

    Splitting the plan from the write (apply_tag_person) lets the CLI preview
    and prompt before any original file is touched, and lets tests exercise
    the resolution logic without invoking exiftool.
    """
    if bool(from_face_tag) == bool(paths):
        raise ValueError('exactly one of --from-face-tag or --paths is required')
    if not is_valid_id(person_id) or id_type_of(person_id) != 'P':
        raise ValueError(f'{person_id!r} is not a valid p-id')
    person_id = normalize_id(person_id)
    if person_id not in scan_person_record_ids(archive_root):
        raise ValueError(f'{person_id} is not a known person in the archive')

    status, _lag = photoindex_status(archive_root, fha_config)
    if status in ('absent', 'unreadable'):
        return Result(ok=False, exit_code=EXIT_FAILURE, data={
            'status': status, 'person_id': person_id, 'candidates': [], 'already_tagged': []})

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE, data={
                'status': _unusable_status(status), 'person_id': person_id,
                'candidates': [], 'already_tagged': []})
        try:
            if from_face_tag:
                # A vanished photo keeps its face regions in the cache
                # (reconcile renames the rows, it does not drop them), but
                # tag-person writes a keyword INTO a file - offering a
                # 'MISSING:' row would send exiftool after a path that is not
                # there. Excluded here rather than at the write, so the
                # preview a human confirms only ever lists real files.
                rows = conn.execute(
                    'SELECT DISTINCT path FROM photo_face_regions '
                    'WHERE name=? AND path NOT LIKE ?',
                    (from_face_tag, f'{_MISSING_PREFIX}%'),
                ).fetchall()
                candidate_paths = sorted(row['path'] for row in rows)
                if not candidate_paths:
                    raise ValueError(f'no photo carries a face region named {from_face_tag!r}')
            else:
                resolved = [_resolve_catalog_path(conn, archive_root, fha_config, raw) for raw in paths]
                seen: set[str] = set()
                candidate_paths = [p for p in resolved if not (p in seen or seen.add(p))]

            # photo_people's pid-keyword rows are group-propagated (TOOLING §9:
            # one tagged sibling marks every variant), so they overstate which
            # *files* actually carry the embedded keyword. tag-person previews
            # a per-file write, so "already tagged" must check the file's own
            # photo_keywords row, not the group-aggregated photo_people view.
            already = {
                row['path'] for row in conn.execute(
                    'SELECT path FROM photo_keywords WHERE LOWER(keyword)=?',
                    (person_id.lower(),),
                )
            }
            return Result(data={
                'status': status, 'person_id': person_id,
                'candidates': [p for p in candidate_paths if p not in already],
                'already_tagged': [p for p in candidate_paths if p in already],
            })
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE, data={
                'status': 'unreadable', 'person_id': person_id, 'candidates': [], 'already_tagged': []})
    finally:
        conn.close()


def _resolve_catalog_path(
    conn: sqlite3.Connection, archive_root: Path, fha_config: dict, raw: str,
) -> str:
    """Match a user-supplied --paths argument to its stored alias-form path.

    Accepts the alias form directly ('photos/x.jpg', the common case since
    that is what `fha photoindex find` prints), or a filesystem path under the
    configured photos root. Raises ValueError if neither resolves to a row
    already in the catalog - tag-person only ever touches cataloged photos.
    """
    direct = raw.replace('\\', '/')
    row = conn.execute('SELECT path FROM photos WHERE path=?', (direct,)).fetchone()
    if row is None:
        try:
            alias = path_to_alias(Path(raw).resolve(), 'photos', fha_config, archive_root)
        except OSError:
            alias = None
        row = conn.execute('SELECT path FROM photos WHERE path=?', (alias,)).fetchone() if alias else None
    if row is None:
        raise ValueError(f'{raw!r} is not a known photo in the catalog')
    if _is_missing_key(row['path']):
        # `fha photoindex find` prints these rows as MISSING, so a human can
        # copy one back in here. The row is real, the file is not - say which
        # it is and where the answer lives, rather than letting exiftool fail
        # on a path that was never on disk.
        raise ValueError(
            f'{_live_alias(row["path"])} is in the catalog but is not on disk - '
            'the photo moved or was deleted. Put it back, then run '
            'fha photoindex reconcile --with-exif to re-link it.'
        )
    return row['path']


BACKUP_MESSAGE_CODE = 'originals-backup'


def _add_backup_messages(result: Result, backup: OriginalBackup) -> Result:
    """Fold the run's safety-copy notices into the Result, and return it.

    The engine reports through `Result.messages` like everything else so a
    headless caller (`fha serve`, a skill) sees the same warning and the same
    "N originals copied, SIZE" line the terminal does; `_print_backup_messages`
    is the only thing that renders them.
    """
    for level, text in backup.drain_messages():
        result.add(level, text, code=BACKUP_MESSAGE_CODE)
    return result


def _print_backup_messages(source) -> None:
    """Render safety-copy notices from a Result or an OriginalBackup.

    Warnings go to stderr (they are about protection the human does not have),
    the size report to stdout with the rest of the command's success output.
    """
    if isinstance(source, Result):
        pairs = [(m.level, m.text) for m in source.messages
                 if m.code == BACKUP_MESSAGE_CODE]
    else:
        pairs = source.drain_messages()
    for level, text in pairs:
        print(text, file=(sys.stderr if level == 'warning' else sys.stdout))


def _run_exiftool_write(
    paths: list[Path], keyword: str, *, backup: OriginalBackup,
) -> dict[Path, str | None]:
    """
    Add `keyword` to each file's embedded keywords and overwrite the original
    in place. The write is `_lib.write_embedded_keywords`, the one keyword
    writer: the P-id lands in IPTC Keywords, XMP dc:subject and Lightroom's
    lr:hierarchicalSubject in one exiftool call, so a Lightroom library sees
    it and its next metadata save keeps it (#252). Existing keywords,
    including SOURCE:/DATE:, are never removed.

    One exiftool process per file, not one batched call across every
    candidate: exiftool reports a single non-zero exit for the whole
    invocation if *any* file in a multi-file call fails (locked, read-only,
    corrupt), which would hide a successful write to every other file behind
    one bare error. Writing one file at a time lets the caller learn exactly
    which paths succeeded so it can update the cache for those and report
    the rest - AGENTS_TOOLING's "partial success must be reported clearly"
    rule, applied to a keyword write instead of a rename.

    This is the one path in this tool that mutates an original photo file
    rather than the disposable cache (AGENTS.md contract: photos are never
    renamed, but spec'd keyword writes through `fha` tools are permitted).
    Callers must preview and obtain human confirmation before calling this -
    see `_cmd_tag_person`.

    `backup` is the run's `_lib.OriginalBackup` (TOOLING §13f): every file gets
    its pristine copy made BEFORE exiftool is invoked on it, and a file whose
    copy could not be made is refused rather than written - the refusal joins
    the same per-file error map as an exiftool failure, so partial success is
    reported exactly as it already was.

    Returns `{path: None}` for each successful write, `{path: stderr text}`
    for each failed one. Raises RuntimeError only when exiftool itself is
    missing - that is an environment problem, not a per-file outcome.
    """
    results: dict[Path, str | None] = {}
    for p in paths:
        results[p] = write_embedded_keywords(
            p, add=[keyword], backup=backup, command='fha photoindex tag-person')
    return results


def _refresh_photo_fts_keywords(conn: sqlite3.Connection, paths: list[str]) -> None:
    """
    Resync `photo_fts.keywords` for `paths` from the current `photo_keywords`
    rows. `photo_fts` is otherwise only rebuilt wholesale by a full
    `fha photoindex` scan; `apply_tag_person` writes `photo_keywords` directly,
    so without this in-place patch a just-tagged P-id keyword would stay
    invisible to `fha find --text` until the next scan.
    """
    for path in paths:
        keywords = ' '.join(
            kw for (kw,) in conn.execute(
                'SELECT keyword FROM photo_keywords WHERE path=? ORDER BY rowid', (path,)
            )
        )
        conn.execute('UPDATE photo_fts SET keywords=? WHERE path=?', (keywords, path))


def apply_tag_person(
    archive_root: Path, fha_config: dict, person_id: str, candidates: list[str],
    backup: OriginalBackup | None = None,
) -> Result:
    """
    Write the bare P-id keyword into each candidate photo's embedded metadata,
    then update the cache so `photo_people` and `photo_fts` reflect the new
    authoritative pid-keyword match immediately (TOOLING §9) - without
    waiting for a full `fha photoindex` rescan to notice the new keyword.

    `person_id` must already be normalized (lowercase) by the caller - see
    `run_tag_person_plan`. The embedded keyword text uses the canonical
    all-lowercase form, prefix included (`p-3kq9v8x2m1`, SPEC §10),
    regardless of the casing the human typed. A scan's `_PID_KEYWORD_RE`
    reads any casing, so a capital-prefix keyword an older tool wrote still
    counts, and `already_tagged` (a LOWER() match) never writes it twice.

    Each candidate is written and cached independently: a failed write on one
    photo never discards the cache update for photos that did succeed.
    Returns a Result whose data is {'tagged': [path, ...], 'failed': [(path,
    error), ...]} with the embedded-keyword writes listed in `changed`.  Result
    exposes dict-style access (_lib.py), so callers keep reading
    `result['tagged']` unchanged.

    Raises RuntimeError (wrapping a `sqlite3.Error`) if the cache update
    itself fails after one or more original files were already written -
    the original-file writes cannot be rolled back, so the caller must learn
    exactly which `tagged` paths now carry the keyword in-file even though
    the cache update did not complete. `tagged` is recorded as soon as each
    file's own exiftool write succeeds, before its cache insert is attempted -
    otherwise a cache failure on the very candidate whose file write just
    succeeded would drop it from the recovery list this error reports.

    `backup` is the run's safety-copy policy (TOOLING §13f). The command layer
    builds it before its confirm prompt so the "no safety copies" warning
    arrives while the human can still act on it; a headless caller that passes
    nothing gets one built here, so no path can write without the guard.
    """
    if is_working_copy(archive_root):
        # Warning-level refusal, not a failure: ok stays True, exit stays clean,
        # data.status='working-copy' is the machine discriminator (TOOLING §13d).
        return Result(
            ok=True,
            exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'tagged': [], 'failed': []},
        ).add(
            'warning',
            'photoindex tag-person is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
        )
    if not candidates:
        return Result(data={'tagged': [], 'failed': []})
    keyword = normalize_id(person_id)
    if backup is None:
        backup = OriginalBackup(archive_root, fha_config)
        backup.announce()
    abs_paths = [resolve_path(p, fha_config, archive_root) for p in candidates]
    write_results = _run_exiftool_write(abs_paths, keyword, backup=backup)

    tagged: list[str] = []
    failed: list[tuple[str, str]] = []
    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    try:
        try:
            for path, abs_path in zip(candidates, abs_paths):
                error = write_results[abs_path]
                if error is not None:
                    failed.append((path, error))
                    continue
                tagged.append(path)
                conn.execute(
                    'INSERT INTO photo_keywords(path, keyword) SELECT ?, ? WHERE NOT EXISTS '
                    '(SELECT 1 FROM photo_keywords WHERE path=? AND keyword=?)',
                    (path, keyword, path, keyword),
                )
            if tagged:
                _refresh_photo_fts_keywords(conn, tagged)
                # Rebuild rather than upsert one row per tagged path: a pid-keyword
                # match propagates to every variant in the photo's group (front/back,
                # copies - TOOLING §9), and only a full recompute keeps those sibling
                # paths' photo_people rows in sync with the new keyword.
                _rebuild_photo_people(conn, archive_root)
            conn.commit()
        except sqlite3.Error as e:
            tagged_list = ', '.join(tagged) if tagged else 'none'
            raise RuntimeError(
                f'photo cache update failed after writing in-file keywords to: {tagged_list} ({e})'
            ) from e
    finally:
        conn.close()

    if tagged:
        # #48: patch the manifest for exactly the photos this call rewrote.
        # exiftool just changed their bytes (and so their real on-disk
        # mtime), but the `photos.mtime` COLUMN in photos.sqlite is NOT
        # updated by this command (only photo_keywords/photo_people are) -
        # deriving the manifest from that column would record the file's OLD
        # mtime and read as a 'modified' path on the very next freshness
        # check, a false stale this command would have caused on its own.
        # Stat the just-written files directly instead; `abs_paths` already
        # holds their resolved paths, in the same order as `candidates`.
        abs_by_candidate = dict(zip(candidates, abs_paths))
        manifest_updates: dict[str, float] = {}
        for path in tagged:
            try:
                manifest_updates[path] = abs_by_candidate[path].stat().st_mtime
            except OSError:
                pass   # vanished right after the write; next scan heals it
        if manifest_updates:
            update_path_manifest(photoindex_manifest_path(archive_root), manifest_updates)

    result = Result(
        ok=(not failed),
        exit_code=(EXIT_FAILURE if failed else EXIT_CLEAN),
        data={'tagged': tagged, 'failed': failed},
        changed=list(tagged),
    )
    return _add_backup_messages(result, backup)


# ── Untag-person (fha photoindex untag-person) ─────────────────────

def run_untag_person_plan(
    archive_root: Path,
    fha_config: dict,
    person_id: str,
    paths: list[str],
) -> Result:
    """
    Resolve which of the named photos carry `person_id`'s bare P-id keyword,
    without writing anything: the inverse of `run_tag_person_plan`, so the
    command can preview and ask before any original file is touched.

    A wrong tag puts a photo on the wrong person's page, so taking one back
    is as much a part of tagging as adding it. Raises ValueError for an
    invalid or unknown P-id or a path the catalog does not know; otherwise
    returns a Result whose data is {'status', 'person_id', 'candidates':
    [path, ...] (files that carry the keyword), 'keywords': {path: [the
    keyword texts as embedded]}, 'not_tagged': [path, ...]}. The keyword
    texts are the rows the catalog read from each file, so a keyword an older
    tool wrote with a capital P comes out as it is spelled.
    """
    if not paths:
        raise ValueError('name the photo to take the tag off')
    if not is_valid_id(person_id) or id_type_of(person_id) != 'P':
        raise ValueError(f'{person_id!r} is not a valid p-id')
    person_id = normalize_id(person_id)
    if person_id not in scan_person_record_ids(archive_root):
        raise ValueError(f'{person_id} is not a known person in the archive')

    def _failed(status: str) -> Result:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={
            'status': status, 'person_id': person_id, 'candidates': [],
            'keywords': {}, 'not_tagged': []})

    status, _lag = photoindex_status(archive_root, fha_config)
    if status in ('absent', 'unreadable'):
        return _failed(status)

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return _failed(_unusable_status(status))
        try:
            resolved = [_resolve_catalog_path(conn, archive_root, fha_config, raw) for raw in paths]
            seen: set[str] = set()
            wanted = [p for p in resolved if not (p in seen or seen.add(p))]
            keywords: dict[str, list[str]] = {}
            for path in wanted:
                rows = conn.execute(
                    'SELECT keyword FROM photo_keywords WHERE path=? AND LOWER(keyword)=?',
                    (path, person_id.lower())).fetchall()
                if rows:
                    keywords[path] = [row['keyword'] for row in rows]
            not_tagged = [p for p in wanted if p not in keywords]
            # A back or a copy shows the person through its group (TOOLING §9)
            # while the keyword sits on another file: name that file.
            carriers: dict[str, list[str]] = {}
            for path in not_tagged:
                row = conn.execute('SELECT group_id FROM photos WHERE path=?', (path,)).fetchone()
                if row is not None and row['group_id']:
                    found = [r[0] for r in conn.execute(
                        'SELECT k.path FROM photos p JOIN photo_keywords k ON k.path=p.path '
                        'WHERE p.group_id=? AND LOWER(k.keyword)=? ORDER BY k.path',
                        (row['group_id'], person_id.lower()))]
                    if found:
                        carriers[path] = found
            return Result(data={
                'status': status, 'person_id': person_id,
                'candidates': [p for p in wanted if p in keywords],
                'keywords': keywords,
                'not_tagged': not_tagged,
                'carriers': carriers,
            })
        except sqlite3.Error:
            return _failed('unreadable')
    finally:
        conn.close()


def _stored_keyword_values(path: Path, words: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """The exact stored values in this file that name the person, and every
    field's values: a flat `p-...` keyword, and a Lightroom hierarchical value
    whose last part is the person (`People|p-...`). Matched without regard to
    capitals. The three fields are read separately, as `fha source
    clear-keyword` does, so a value that lives in only one of them is found."""
    wanted = {w.lower() for w in words}
    fields = keyword_fields_from_row(read_keyword_row(path, command='fha photoindex untag-person'))
    exact: list[str] = []
    for tag, values in fields.items():
        for value in values:
            leaf = value.rsplit('|', 1)[-1] if tag == 'XMP-lr:HierarchicalSubject' else value
            if leaf.strip().lower() in wanted and value not in exact:
                exact.append(value)
    return exact, fields


def _run_exiftool_remove(
    items: list[tuple[Path, list[str]]], *, backup: OriginalBackup,
) -> dict[Path, str | None]:
    """Take the person's keyword out of each file in every keyword field, one
    exiftool run per file (so a failure on one never hides the others), each
    behind its pristine copy: the inverse of `_run_exiftool_write`, through
    the same `_lib.write_embedded_keywords`.

    The stored values are read first, field by field, so Lightroom's
    `People|p-...` hierarchical value goes too; left behind, the next scan
    would read it as the same tag and put the person back. The file is read
    again after the write, and a value still there is a failure in plain
    words. Returns `{path: None}` for a write that worked and `{path: text}`
    for one that did not."""
    out: dict[Path, str | None] = {}
    for path, words in items:
        try:
            exact, _before = _stored_keyword_values(path, words)
            error = write_embedded_keywords(
                path, remove=list(dict.fromkeys(list(words) + exact)), backup=backup,
                command='fha photoindex untag-person')
            if error is None:
                left, _after = _stored_keyword_values(path, words)
                if left:
                    error = (f'{path.name} still carries {", ".join(left)} after the write, so '
                             'a scan would tag the person again. Remove it in your photo '
                             'program, then run `fha photoindex`.')
        except RuntimeError as e:
            error = str(e)
        out[path] = error
    return out


def apply_untag_person(
    archive_root: Path, fha_config: dict, person_id: str, candidates: list[str],
    keywords: dict[str, list[str]], backup: OriginalBackup | None = None,
) -> Result:
    """
    Take the bare P-id keyword out of each candidate photo's embedded
    metadata, then update the cache so `photo_people` and `photo_fts` stop
    listing the person for it without waiting for a rescan. Same guards as
    `apply_tag_person`: a pristine copy of each file first (`backup`, TOOLING
    §13f), one exiftool write per file so a failure on one never hides the
    others, the cache updated per file that succeeded, the path manifest
    patched for the files rewritten, and a RuntimeError naming the files
    already written if the cache update itself fails.

    Only the person's own keyword leaves (`write_embedded_keywords(remove=)`
    takes the exact value out of every keyword field); every other keyword,
    caption and face region stays. A face region that carries the person's
    NAME is not touched, so a photo can still resolve to the person through
    it: `data['still']` lists the paths where the person is still found after
    the rebuild, for the command to say so.

    Returns a Result whose data is {'untagged': [path, ...], 'failed':
    [(path, error), ...], 'still': [path, ...]}, with the rewritten files in
    `changed`.
    """
    if is_working_copy(archive_root):
        return Result(
            ok=True, exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'untagged': [], 'failed': [], 'still': []},
        ).add(
            'warning',
            'photoindex untag-person is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
        )
    if not candidates:
        return Result(data={'untagged': [], 'failed': [], 'still': []})
    pid = normalize_id(person_id)
    if backup is None:
        backup = OriginalBackup(archive_root, fha_config)
        backup.announce()
    abs_paths = [resolve_path(p, fha_config, archive_root) for p in candidates]
    write_results = _run_exiftool_remove(
        [(abs_path, keywords.get(path) or [pid])
         for path, abs_path in zip(candidates, abs_paths)], backup=backup)

    untagged: list[str] = []
    failed: list[tuple[str, str]] = []
    still: list[str] = []
    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    try:
        try:
            for path, abs_path in zip(candidates, abs_paths):
                error = write_results[abs_path]
                if error is not None:
                    failed.append((path, error))
                    continue
                untagged.append(path)
                conn.execute('DELETE FROM photo_keywords WHERE path=? AND LOWER(keyword)=?',
                             (path, pid.lower()))
            if untagged:
                _refresh_photo_fts_keywords(conn, untagged)
                # Rebuilt, not patched: a keyword on one variant had marked every
                # variant of the photo (TOOLING §9), so the sibling rows go too.
                _rebuild_photo_people(conn, archive_root)
                for path in untagged:
                    if conn.execute('SELECT 1 FROM photo_people WHERE path=? AND person_ref=? '
                                    'LIMIT 1', (path, pid)).fetchone():
                        still.append(path)
            conn.commit()
        except sqlite3.Error as e:
            written = ', '.join(untagged) if untagged else 'none'
            raise RuntimeError(
                f'photo cache update failed after taking the in-file keyword off: {written} ({e})'
            ) from e
    finally:
        conn.close()

    if untagged:
        abs_by_candidate = dict(zip(candidates, abs_paths))
        manifest_updates: dict[str, float] = {}
        for path in untagged:
            try:
                manifest_updates[path] = abs_by_candidate[path].stat().st_mtime
            except OSError:
                pass   # vanished right after the write; next scan heals it
        if manifest_updates:
            update_path_manifest(photoindex_manifest_path(archive_root), manifest_updates)

    result = Result(
        ok=(not failed),
        exit_code=(EXIT_FAILURE if failed else EXIT_CLEAN),
        data={'untagged': untagged, 'failed': failed, 'still': still},
        changed=list(untagged),
    )
    return _add_backup_messages(result, backup)


# ── Set-summary (fha photoindex set-summary) ───────────────────────

# A blank line (tolerating \r\n and stray spaces) followed by the AI marker -
# the paragraph boundary _compose_user_comment itself writes between a human
# caption and the AI block. Only this shape delimits a replaceable AI block
# inside a mixed comment; anything looser is treated as human text.
_TRAILING_AI_BLOCK_RE = re.compile(r'(?:\r?\n)[ \t]*(?:\r?\n)\s*(?:AI|Model):', re.I)
_PARAGRAPH_BOUNDARY_RE = re.compile(r'(?:\r?\n)[ \t]*(?:\r?\n)')


def _trailing_ai_block_start(existing: str) -> int | None:
    """
    Offset where a mixed comment's trailing AI block begins, or None.

    A mixed comment is what `set-summary` itself produces when it appends
    below a human caption: `<human text>\\n\\nAI: <summary>`. The trailing
    AI block only counts when it is clearly delimited - a blank line plus an
    `AI:`/`Model:` marker, and no further paragraph after it. A paragraph
    following the last marker could be a human note someone typed under the
    old summary, so in that case nothing is treated as replaceable and the
    whole comment reads as human (ambiguity preserves; SPEC §20 rule 5).

    Returns the offset of the blank line that opens the block, so
    `existing[:offset]` is byte-for-byte the human text as it stood before
    the tool first appended to it.
    """
    matches = list(_TRAILING_AI_BLOCK_RE.finditer(existing))
    if not matches:
        return None
    last = matches[-1]
    tail = existing[last.end():]
    boundary = _PARAGRAPH_BOUNDARY_RE.search(tail)
    if boundary and tail[boundary.end():].strip():
        return None
    return last.start()


def _compose_user_comment(existing: str | None, new_text: str, append: bool) -> tuple[str, bool]:
    """
    Compose the UserComment text `fha photoindex set-summary` will write.

    Returns (composed_text, preserved_human). Pure function with no I/O so
    the compose rule - the part of this command that decides whether a
    human's words survive - is unit-testable in isolation.

    The rule fails toward preservation (SPEC §20 rule 5: "AI output stays
    marked as AI; human captions are preserved"):
      - New text is always written AI-marked (`AI: <text>`, the same
        convention _AI_COMMENT_RE / the triage scorer already recognize).
      - An existing comment that is itself AI-marked is replaced - captions
        are supposed to get smarter over time - unless `append` keeps the
        old block and adds the new one below it.
      - A mixed comment - human text ending in a blank-line-delimited
        `AI:`/`Model:` paragraph, the exact shape this function produces
        when it appends below a human caption - keeps the human prefix
        byte-for-byte and replaces only that trailing AI block (`append`
        keeps the old block and adds the new one below instead). Without
        this, every rerun on a captioned photo would stack one more AI
        block forever: the replace-AI promise above would be permanently
        unreachable once any human caption existed.
      - Any other existing comment is human text: it is preserved
        byte-for-byte and the AI block is appended below, whether or not
        `append` was requested. There is deliberately no flag that can
        replace human text. This covers the ambiguous shapes too - an
        `AI:` mid-paragraph, a single (not blank) line break before the
        marker, or paragraphs after the last marker (they may be human
        notes added under an old summary): anything not clearly delimited
        as the trailing AI block is treated as human.
    """
    new_block = 'AI: ' + new_text
    if existing is None or not existing.strip():
        return new_block, False
    if _AI_COMMENT_RE.match(existing):
        if append:
            return existing + '\n\n' + new_block, False
        return new_block, False
    trailing = _trailing_ai_block_start(existing)
    if trailing is not None and not append:
        return existing[:trailing] + '\n\n' + new_block, True
    return existing + '\n\n' + new_block, True


def _run_exiftool_read_comments(paths: list[Path]) -> dict[Path, tuple[str | None, str | None]]:
    """
    Read each file's current embedded `UserComment` - one `exiftool -j`
    process per file, mirroring _run_exiftool_write's per-file rationale:
    a single locked or corrupt file must report as that file's failure, not
    poison a batched call covering every sibling.

    Returns {path: (comment, error)}: (text_or_None, None) on success -
    None meaning the file has no UserComment - or (None, message) when the
    file could not be read. Raises RuntimeError only when exiftool itself
    is missing (an environment problem, not a per-file outcome).
    """
    results: dict[Path, tuple[str | None, str | None]] = {}
    for p in paths:
        cmd = ['exiftool', '-j', '-UserComment', str(p)]
        try:
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding='utf-8')
        except FileNotFoundError as e:
            raise RuntimeError(format_exiftool_error('fha photoindex set-summary')) from e
        if proc.returncode != 0:
            results[p] = (None, proc.stderr.strip() or 'exiftool could not read this file')
            continue
        try:
            rows = json.loads(proc.stdout)
        except ValueError:
            results[p] = (None, 'exiftool returned unreadable output for this file')
            continue
        comment = rows[0].get('UserComment') if rows else None
        # exiftool -j emits a numeric-looking comment (a caption like '1912')
        # as a JSON number, not a string. Discarding non-str values would
        # read that human caption as 'no comment' - the preview would show
        # 'now: (none)' and the write would destroy it. Coerce any non-null
        # value to text; only a genuine null/missing UserComment means the
        # file has no comment.
        results[p] = (None if comment is None else str(comment), None)
    return results


def _run_exiftool_write_comment(
    items: list[tuple[Path, str]], *, backup: OriginalBackup,
) -> dict[Path, str | None]:
    """
    Write each (path, composed_comment) pair's text into the file's embedded
    `UserComment`, overwriting the original in place.

    One exiftool process per file, not one batched call: exiftool reports a
    single non-zero exit for the whole invocation if *any* file fails, which
    would hide successful sibling writes behind one bare error. Per-file
    processes let the caller cache exactly the paths that wrote and report
    the rest (AGENTS_TOOLING: partial success must be reported clearly).

    Only `-UserComment` is ever written. The human-caption fields
    (`Caption-Abstract`, `XMP-dc:Description`) are never named in the
    command - preserving them is a hard contract (SPEC §20 rule 5), not a
    default. This is an original-photo-file mutation (AGENTS.md: photos are
    never renamed, but spec'd metadata writes through `fha` tools are the
    sanctioned exception); callers must preview and get human confirmation
    first - see `_cmd_set_summary`.

    `backup` is the run's `_lib.OriginalBackup` (TOOLING §13f), applied exactly
    as in `_run_exiftool_write`: the pristine copy is made before exiftool
    touches the file, and a file whose copy failed is refused, not written.

    Returns `{path: None}` per successful write, `{path: stderr}` per
    failure. Raises RuntimeError only when exiftool itself is missing.
    """
    results: dict[Path, str | None] = {}
    for p, comment in items:
        try:
            backup.ensure(p)
        except BackupRefused as e:
            results[p] = str(e)
            continue
        cmd = ['exiftool', f'-UserComment={comment}', '-overwrite_original_in_place', str(p)]
        try:
            proc = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding='utf-8')
        except FileNotFoundError as e:
            raise RuntimeError(format_exiftool_error('fha photoindex set-summary')) from e
        results[p] = (None if proc.returncode == 0
                      else format_exiftool_webp_error(proc.stderr.strip(), p))
    return results


def _resolve_group_id(conn: sqlite3.Connection, raw: str) -> str:
    """
    Match a user-supplied --group argument to a stored photo_groups.group_id.

    Forgiving on purpose (AGENTS.md "forgiving, not fussy"): group ids are
    stored as `SOURCE:<lowercase S-id>` or `STEM:<dir>:<stem>`, but a human
    will type the S-id as it appears in the source record (`S-AB12...`),
    with or without the `SOURCE:` prefix. Tries, in order: the exact string;
    a bare S-id normalized into `SOURCE:` form; a `SOURCE:`-prefixed id with
    the id part normalized; finally a case-insensitive match, accepted only
    when it resolves to exactly one stored group (STEM keys embed filesystem
    paths whose case can be significant, so an ambiguous fold never guesses).

    Raises ValueError with the format example when nothing matches.
    """
    candidates = [raw]
    if is_valid_id(raw) and id_type_of(raw) == 'S':
        candidates.append(f'SOURCE:{normalize_id(raw)}')
    if raw.upper().startswith('SOURCE:'):
        candidates.append(f'SOURCE:{normalize_id(raw.split(":", 1)[1])}')
    for cand in candidates:
        row = conn.execute(
            'SELECT group_id FROM photo_groups WHERE group_id=?', (cand,)
        ).fetchone()
        if row:
            return row['group_id']
    rows = conn.execute(
        'SELECT group_id FROM photo_groups WHERE LOWER(group_id)=LOWER(?)', (raw,)
    ).fetchall()
    distinct = {r['group_id'] for r in rows}
    if len(distinct) == 1:
        return next(iter(distinct))
    raise ValueError(
        f'{raw!r} is not a known photo group. For a processed photo the group id is '
        'SOURCE: plus its S-id (e.g. --group "SOURCE:S-ab12cd34ef"); '
        'or pass the photo\'s path instead to write just that one file.'
    )


def run_set_summary_plan(
    archive_root: Path,
    fha_config: dict,
    text: str,
    path: str | None = None,
    group: str | None = None,
    append: bool = False,
) -> Result:
    """
    Resolve the target files for `fha photoindex set-summary` and read their
    current comments, writing nothing (the plan half of the plan/apply split,
    mirroring run_tag_person_plan). The CLI previews this old -> new plan and
    prompts before any original file is touched; tests exercise target
    resolution and composition without invoking exiftool for real.

    Exactly one of `path` (one catalog file) or `group` (every member of a
    variation group, so fronts/backs/copies stay consistent - TOOLING §9)
    is required; ValueError otherwise, and for an empty --text, an unknown
    path/group, or a group with no on-disk members.

    Unlike tag-person's plan, any non-fresh catalog blocks here (ok=False,
    EXIT_FAILURE, data.status carries the reason) rather than letting the
    CLI decide: building the preview means reading original files resolved
    through cached paths, and a stale cache can point a read - and the write
    that follows it - at the wrong file. There is no useful stale mode for
    a mutating command.

    Returns Result data {'status', 'text', 'append', 'plan': [{'path',
    'old', 'new', 'preserved_human'}, ...], 'failed': [(path, error), ...]}
    where 'failed' lists files whose current comment could not be read -
    they are excluded from 'plan' so an unreadable comment can never be
    silently composed over (fail toward preservation).
    """
    if bool(path) == bool(group):
        raise ValueError(
            'give exactly one target: a photo path (as printed by fha photoindex find) '
            'or --group <group-id>'
        )
    text = (text or '').strip()
    if not text:
        raise ValueError(
            '--text is empty - pass the summary to write, '
            'e.g. --text "Margaret and her father at the farm, about 1912"'
        )

    status, _lag = photoindex_status(archive_root, fha_config)
    empty = {'status': status, 'text': text, 'append': append, 'plan': [], 'failed': []}
    if status != 'fresh':
        return Result(ok=False, exit_code=EXIT_FAILURE, data=empty)

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={**empty, 'status': _unusable_status(status)})
        try:
            if path:
                targets = [_resolve_catalog_path(conn, archive_root, fha_config, path)]
            else:
                group_id = _resolve_group_id(conn, group)
                targets = [
                    row['path'] for row in conn.execute(
                        'SELECT path FROM photos WHERE group_id=? AND path NOT LIKE ? '
                        'ORDER BY path',
                        (group_id, f'{_MISSING_PREFIX}%'),
                    )
                ]
                if not targets:
                    raise ValueError(
                        f'photo group {group_id} has no files on disk to write - '
                        'run fha photoindex reconcile to check for missing files'
                    )
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE, data={**empty, 'status': 'unreadable'})
    finally:
        conn.close()

    abs_by_target = {t: resolve_path(t, fha_config, archive_root) for t in targets}
    reads = _run_exiftool_read_comments(list(abs_by_target.values()))

    plan_rows: list[dict] = []
    failed: list[tuple[str, str]] = []
    for target in targets:
        comment, error = reads[abs_by_target[target]]
        if error is not None:
            failed.append((target, error))
            continue
        composed, preserved = _compose_user_comment(comment, text, append)
        plan_rows.append({
            'path': target, 'old': comment, 'new': composed, 'preserved_human': preserved,
        })
    return Result(data={
        'status': status, 'text': text, 'append': append,
        'plan': plan_rows, 'failed': failed,
    })


def run_set_summary(
    archive_root: Path,
    fha_config: dict,
    text: str,
    candidates: list[str],
    append: bool = False,
    backup: OriginalBackup | None = None,
) -> Result:
    """
    Write the AI summary into each candidate photo's embedded `UserComment`,
    then patch the cache (`photos.user_comment` + `photo_fts.user_comment`)
    for the paths that wrote, so `fha photoindex find --text` and `fha find`
    see the new summary immediately - no rescan needed. The mirror update is
    written-paths-only, the same discipline as _refresh_photo_fts_keywords.

    Each file is read-composed-written independently right here, per file:
    the composition input is the file's own current comment at write time,
    never the cached copy, so the preserve-human rule can never act on a
    stale value the freshness gate happened to miss. A failed read or write
    on one photo never discards the writes and cache updates of siblings
    that succeeded.

    `candidates` are catalog alias paths (from run_set_summary_plan). In
    working-copy mode this refuses up front - warning-level Result, ok=True,
    exit clean, data.status='working-copy' (TOOLING §13d): the photo files
    live on the main machine. Empty/whitespace `text` raises ValueError,
    the same guard run_set_summary_plan applies - the engine must refuse it
    too, or a headless caller skipping the plan would compose a bare 'AI: '
    block over an existing summary.

    Returns Result data {'written': [path...], 'failed': [(path, error)...],
    'preserved_human': [path...]} with `changed` = the files written; exit
    EXIT_FAILURE when any candidate failed, matching apply_tag_person.

    Raises RuntimeError (wrapping sqlite3.Error) if the cache update fails
    after one or more originals were already written - the in-file writes
    cannot be rolled back, so the caller must learn exactly which `written`
    paths now carry the new comment even though the cache did not keep up.
    Each path is recorded in `written` before its own cache update is
    attempted, for the same recovery-list reason as apply_tag_person.

    `backup` is the run's safety-copy policy (TOOLING §13f) - built by the
    command layer ahead of its confirm prompt, or built here for a headless
    caller so no path can write without the guard.
    """
    if is_working_copy(archive_root):
        # Warning-level refusal, not a failure: ok stays True, exit stays clean,
        # data.status='working-copy' is the machine discriminator (TOOLING §13d).
        return Result(
            ok=True,
            exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'written': [], 'failed': [], 'preserved_human': []},
        ).add(
            'warning',
            'photoindex set-summary is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
        )
    text = (text or '').strip()
    if not text:
        # Same guard as run_set_summary_plan: the CLI always goes through the
        # plan, but a headless caller can reach this engine directly, and an
        # empty text would compose a bare 'AI: ' block over an existing AI
        # summary in the file, the cache, and photo_fts.
        raise ValueError(
            '--text is empty - pass the summary to write, '
            'e.g. --text "Margaret and her father at the farm, about 1912"'
        )
    seen: set[str] = set()
    candidates = [c for c in candidates if not (c in seen or seen.add(c))]
    if not candidates:
        return Result(data={'written': [], 'failed': [], 'preserved_human': []})

    if backup is None:
        backup = OriginalBackup(archive_root, fha_config)
        backup.announce()
    abs_by_candidate = {c: resolve_path(c, fha_config, archive_root) for c in candidates}
    reads = _run_exiftool_read_comments(list(abs_by_candidate.values()))

    failed: list[tuple[str, str]] = []
    to_write: list[tuple[str, Path, str, bool]] = []   # (alias, abs, composed, preserved)
    for candidate in candidates:
        abs_path = abs_by_candidate[candidate]
        comment, error = reads[abs_path]
        if error is not None:
            failed.append((candidate, error))
            continue
        composed, preserved = _compose_user_comment(comment, text, append)
        to_write.append((candidate, abs_path, composed, preserved))

    write_results = _run_exiftool_write_comment(
        [(a, c) for _, a, c, _ in to_write], backup=backup)

    written: list[str] = []
    preserved_human: list[str] = []
    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    try:
        try:
            for candidate, abs_path, composed, preserved in to_write:
                error = write_results[abs_path]
                if error is not None:
                    failed.append((candidate, error))
                    continue
                written.append(candidate)
                if preserved:
                    preserved_human.append(candidate)
                conn.execute(
                    'UPDATE photos SET user_comment=? WHERE path=?', (composed, candidate)
                )
                conn.execute(
                    'UPDATE photo_fts SET user_comment=? WHERE path=?', (composed, candidate)
                )
            conn.commit()
        except sqlite3.Error as e:
            written_list = ', '.join(written) if written else 'none'
            raise RuntimeError(
                f'photo cache update failed after writing in-file summaries to: {written_list} ({e})'
            ) from e
    finally:
        conn.close()

    if written:
        # #48: patch the manifest for exactly the photos this call rewrote -
        # see apply_tag_person's matching comment: exiftool just changed
        # their real on-disk mtime, but `photos.mtime` is not one of the
        # columns this command updates, so deriving the manifest from that
        # column would record the OLD mtime and read as a false 'modified'
        # on the very next freshness check. `abs_by_candidate` already holds
        # each candidate's resolved path.
        manifest_updates: dict[str, float] = {}
        for path in written:
            try:
                manifest_updates[path] = abs_by_candidate[path].stat().st_mtime
            except OSError:
                pass   # vanished right after the write; next scan heals it
        if manifest_updates:
            update_path_manifest(photoindex_manifest_path(archive_root), manifest_updates)

    result = Result(
        ok=(not failed),
        exit_code=(EXIT_FAILURE if failed else EXIT_CLEAN),
        data={'written': written, 'failed': failed, 'preserved_human': preserved_human},
        changed=list(written),
    )
    return _add_backup_messages(result, backup)


# ── Scan orchestration ───────────────────────────────────────────────────

def _delete_path_rows(conn: sqlite3.Connection, tables: tuple[str, ...], path_key: str) -> None:
    """Delete path_key's rows from each of `tables` (all keyed by `path`)."""
    for table in tables:
        conn.execute(f'DELETE FROM {table} WHERE path=?', (path_key,))


def _ddl_statements() -> list[str]:
    """`_DDL` as separate statements, comments stripped, for running inside a
    transaction (`executescript` commits first, so it cannot be used there).
    The DDL holds no string literal containing `--` or `;`, so stripping
    trailing comments and splitting on `;` is exact for it."""
    text = '\n'.join(line.split('--', 1)[0] for line in _DDL.splitlines())
    return [stmt.strip() for stmt in text.split(';') if stmt.strip()]


def _migrate_v1_catalog(conn: sqlite3.Connection, *, commit: bool = True) -> None:
    """Bring a schema-1 (or half-upgraded) catalog up to schema 2 in place (#49).

    Schema 2 adds one column, `photos.fingerprint`. Rebuilding instead would
    re-run exiftool over the whole library - the slow step, half an hour or
    more on a large one - and throw away every MISSING: row, the vanished
    photos' kept caption and date history, which no rescan can bring back.
    So the column is added and left NULL; later scans fill it in for every
    photo still on disk (see `run_scan`). A row already MISSING: cannot be
    fingerprinted - its file is gone - so it still relies on its SOURCE:
    keyword to be re-tied (#220 audit F6).

    ONE transaction: the column, both version stamps (`meta.schema_version`
    and `PRAGMA user_version` - both transactional in SQLite) and the
    `scan_due` marker commit together or not at all (#220, Codex: a crash
    between separately committed stamps left a file that looked unupgradable
    and was rebuilt, erasing every MISSING: row). An older, half-stamped
    file is finished the same way (`_repairable_catalog`). `commit=False`
    leaves the transaction open for a dry run to roll back.

    The `scan_due` marker keeps `photoindex_status` reading stale until a
    real scan runs: the upgrade's own commit time must not stand in for one
    (an index.sqlite rebuilt after the last scan would otherwise be hidden).
    """
    if not conn.in_transaction:
        conn.execute('BEGIN')
    try:
        columns = {row[1] for row in conn.execute('PRAGMA table_info(photos)')}
        if 'fingerprint' not in columns:
            conn.execute('ALTER TABLE photos ADD COLUMN fingerprint TEXT')
        # Rows already MISSING: can never be fingerprinted (#220): settled
        # as gone, in the same transaction.
        conn.execute("UPDATE photos SET fingerprint=? WHERE path LIKE 'MISSING:%' "
                     "AND fingerprint IS NULL", (_FINGERPRINT_GONE,))
        # Every table and index the current schema has, created here too -
        # statement by statement, because `executescript` would commit -
        # so the upgrade is whole inside this one transaction, and a dry
        # run previews ALL of it, including a catalog old enough to predate
        # `photo_face_regions` (#220, Codex). Such a catalog also needs
        # every photo rescraped once to fill face regions: recorded here.
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        for statement in _ddl_statements():
            conn.execute(statement)
        if 'photo_face_regions' not in tables:
            write_cache_meta(conn, _FACE_BACKFILL_KEY,
                             'face regions not yet cached; every photo needs one rescrape')
        conn.execute('INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)',
                     (CACHE_SCHEMA_KEY, str(PHOTOINDEX_SCHEMA_VERSION)))
        write_cache_meta(conn, PHOTOINDEX_SCAN_DUE_KEY,
                         'catalog upgraded to schema 2; run `fha photoindex`')
        conn.execute(f'PRAGMA user_version={PHOTOINDEX_SCHEMA_VERSION}')
    except sqlite3.DatabaseError:
        conn.rollback()
        raise
    if commit:
        conn.commit()


def _content_waiting_message(waiting: dict) -> str:
    """Plain words for the gate: why no photo was matched by its picture yet."""
    parts = []
    if waiting.get('unread'):
        parts.append(
            f"Matching moved photos by their picture starts once every photo has been "
            f"read ({waiting['unread']} to go; each scan reads more - run `fha photoindex`).")
    return ' '.join(parts)


def _upgrade_failed_message(exc: Exception) -> str:
    """The plain words for an in-place upgrade that did not go through.

    The upgrade is one transaction, so nothing changed. The next step is to
    retry the SAME command once whatever held the file lets go - never a
    rebuild, which would erase the MISSING: rows (#220 audit F7).
    """
    return (f'the photo catalog could not be upgraded just now ({exc}). Nothing in '
            'it was changed or lost. Close any other fha command or program that '
            'may be using .cache/photos.sqlite, then run the same command again - '
            'do not delete or rebuild the catalog, which would lose the history it '
            'keeps for photos that are no longer on disk.')


def _repairable_catalog(db_path: Path) -> bool:
    """Whether an old-looking catalog can be upgraded in place, not rebuilt.

    True when the file opens, has its `photos` and `meta` tables, and every
    version stamp it carries says schema 1 or 2 - including the two disagreeing,
    or one missing, which only an interrupted upgrade leaves (#220, Codex).
    Anything else - a file SQLite cannot read, a pre-versioning catalog with
    no `meta` table, a stamp from some other version - is not repairable here
    and keeps the clean rebuild. Repairable is the safe default for the
    versions this code wrote, because a rebuild erases MISSING: history.
    """
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            tables = {row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'photos', 'meta'} <= tables:
                return False
            row = conn.execute('SELECT value FROM meta WHERE key=?',
                               (CACHE_SCHEMA_KEY,)).fetchone()
            user_version = int(conn.execute('PRAGMA user_version').fetchone()[0] or 0)
        finally:
            conn.close()
        stamps = {int(row[0])} if row else set()
    except (sqlite3.DatabaseError, TypeError, ValueError):
        return False
    if user_version:
        stamps.add(user_version)
    return bool(stamps) and stamps <= {1, PHOTOINDEX_SCHEMA_VERSION}


def _open_and_apply_schema(
    db_path: Path, *, migrate_v1: bool = False,
) -> tuple[sqlite3.Connection, bool]:
    """Open db_path, apply the DDL, and report whether photo_face_regions pre-existed.

    `migrate_v1` first upgrades a schema-1 or half-upgraded catalog in one
    committed transaction (`_migrate_v1_catalog`); without it, the DDL's
    fingerprint index fails on a schema-1 file and `_get_db` rebuilds it.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        had_face_regions = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='photo_face_regions'"
        ).fetchone() is not None
        had_photos = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='photos'"
        ).fetchone() is not None
        if migrate_v1:
            _migrate_v1_catalog(conn)
        conn.executescript(_DDL)
        conn.execute(f'PRAGMA user_version={PHOTOINDEX_SCHEMA_VERSION}')
        if had_photos and not had_face_regions:
            # An existing catalog that predates cached face regions: every
            # photo must be rescraped once to fill them in. Whoever opens it
            # first - a reconcile, not only the scan - records that, so the
            # requirement survives until a scan has actually done it; a
            # reconcile that created the table and dropped the flag left
            # person searches missing those photos, marked fresh (#220,
            # Codex round 7). Cleared by `run_scan` when it commits.
            write_cache_meta(conn, _FACE_BACKFILL_KEY,
                             'face regions not yet cached; every photo needs one rescrape')
            conn.commit()
        due = conn.execute('SELECT 1 FROM meta WHERE key=?',
                           (_FACE_BACKFILL_KEY,)).fetchone() is not None
        return conn, due or not had_face_regions
    except sqlite3.DatabaseError:
        conn.close()
        raise


def _unusable_status(status: str) -> str:
    """The status to report when `_schema_is_usable` refuses a catalog.

    'old-schema' when `photoindex_status` already saw an older catalog (its
    CLI message says "out of date - run fha photoindex", which upgrades it in
    place), else 'unreadable'. A schema-1 catalog lacks only the #49
    fingerprint column; calling it unreadable was wrong (#220 audit F3).
    """
    return 'old-schema' if status == 'old-schema' else 'unreadable'


def _schema_is_usable(conn: sqlite3.Connection) -> bool:
    """Check every _REQUIRED_SCHEMA table has all its required columns (incl. photo_fts)."""
    for table, required_columns in _REQUIRED_SCHEMA.items():
        try:
            rows = conn.execute(f'PRAGMA table_info({table})').fetchall()
        except sqlite3.DatabaseError:
            return False
        columns = {row[1] for row in rows}
        if not required_columns.issubset(columns):
            return False
    return True


def _get_db(cache_dir: Path) -> tuple[sqlite3.Connection, bool, str | None]:
    """
    Open (or create) .cache/photos.sqlite and apply the schema.

    Raises RuntimeError on a corrupt/unreadable existing file rather than
    letting sqlite3's exception surface as a raw traceback - `_cmd_scan`
    turns this into a clean error message and EXIT_FAILURE, matching how
    other tools in the suite report a broken cache (AGENTS_TOOLING error-path
    inventory: a corrupt cache must degrade with a message, never crash).
    The boolean return value tells the scan whether this database existed
    before cached face regions, so unchanged files need one backfill scrape.
    The optional string tells the caller why a cache had to be recreated.
    """
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise RuntimeError(f'cannot create .cache directory: {e}') from e
    db_path = cache_dir / 'photos.sqlite'
    schema_status, schema_detail = sqlite_cache_schema_status(
        db_path,
        PHOTOINDEX_SCHEMA_VERSION,
        (
            'photos', 'photo_face_regions', 'photo_fts', 'photo_groups',
            'photo_keywords', 'photo_people',
        ),
    )

    # A schema-1 catalog (before #49's fingerprint column), or one an
    # interrupted upgrade left half-stamped, is upgraded in place rather than
    # rebuilt - see `_migrate_v1_catalog` for why. The rebuild below is only
    # for a file that is genuinely unreadable or not one this code wrote.
    migrate_v1 = schema_status == 'old-schema' and _repairable_catalog(db_path)
    try:
        conn, needs_face_backfill = _open_and_apply_schema(db_path, migrate_v1=migrate_v1)
        if (schema_status in {'absent', 'fresh'} or migrate_v1) and _schema_is_usable(conn):
            return conn, needs_face_backfill, None
        conn.close()
    except sqlite3.DatabaseError as exc:
        if migrate_v1:
            # The upgrade is one transaction, so a failure here (a locked
            # file, a full disk) left the catalog exactly as it was. Say so
            # and stop - falling through to the rebuild below would erase
            # every MISSING: row over a problem that a retry fixes (#220).
            raise RuntimeError(_upgrade_failed_message(exc)) from exc

    # photos.sqlite is a disposable cache. Recreate incompatible or corrupt
    # versions instead of letting old schemas crash midway through a scan.
    try:
        if db_path.exists():
            db_path.unlink()
        conn, _needs_face_backfill = _open_and_apply_schema(db_path)
        reason = schema_detail or schema_status or 'schema could not be used'
        return conn, False, reason
    except OSError as e:
        raise RuntimeError(f'cannot replace incompatible photos.sqlite: {e}') from e
    except sqlite3.DatabaseError as e:
        raise RuntimeError(f'photos.sqlite is corrupt or unreadable: {e}') from e


# The scan summary's zero shape, shared by every early return so a new key is
# added in one place (the callers read them unconditionally).
_EMPTY_SCAN_SUMMARY = {
    'root_found': False,
    'total': 0, 'scraped': 0, 'unchanged': 0, 'removed': 0,
    'unreadable': 0, 'unreadable_sample': [], 'unreadable_unindexed': 0,
    'unreadable_dirs': [], 'held_unreadable': 0,
    'unreadable_record_dirs': [],
    'stale_hold_failed': False,
    'ignore_patterns': [],
    'groups': 0, 'dated_groups': 0, 'nonspec_date_keywords': 0,
    'conflicts': 0, 'rebuilt_reason': None,
}


def _scrape_fingerprint(
    path: Path, prior: tuple[float, int] | None, now: tuple[float, int], stored: str | None,
    *, full: bool = False,
) -> str:
    """The fingerprint to store for a file the scan is scraping.

    New or changed since the last scan (by mtime/size): read it now, with no
    budget - the read costs less than the exiftool pass already running on
    it, and a changed file's old value must not survive a pixel edit. A
    failed read is stored as `_FINGERPRINT_RETRY`. Unchanged and rescraped
    only for the face-region backfill: keep what is stored, so that rescrape
    never throws away a known fingerprint (#220 audit F1/F5); an unknown
    stored value is left for the backfill. An explicit `--full` always reads
    again: the human asked for every file to be refreshed, and a picture can
    be replaced without its size or time changing (#220, Codex round 7).
    """
    if not full and prior is not None and prior == now and stored is not None:
        return stored
    return _photo_fingerprint(path) or _FINGERPRINT_RETRY


def run_scan(archive_root: Path, fha_config: dict, full: bool = False) -> Result:
    """
    Scan the photos root, scrape new/changed files via exiftool, regroup, and
    rebuild the FTS index. Returns a Result whose data is the summary dict for the
    CLI to print; Result exposes dict-style access (_lib.py), so callers keep
    reading `summary['scraped']` unchanged.  The only writes are to the disposable
    photos.sqlite cache, so `changed` stays empty.

    Incremental by (path, mtime, size): a file already in `photos` with a
    matching mtime+size is assumed unchanged and is not re-sent to exiftool
    (the slow step, ~50-100 files/sec) - `--full` bypasses this and rescans
    everything. Files that have disappeared from disk since the last scan are
    deleted from the cache so stale entries never linger as phantom search
    hits.

    That deletion is why the walk is not allowed to under-see the tree
    quietly. "Absent" here means "the walk reached its folder and the file was
    not in it" - a folder the walk could not LIST proves nothing about the
    files under it, so every cached row beneath one is kept, counted in
    `held_unreadable`, and the folders are named in `unreadable_dirs`. Two
    reasons to preserve rather than abort. The asymmetry of the mistake: a
    phantom row for a photo genuinely deleted inside an unreadable folder is
    visible, harmless, and swept by the next scan that can see in there, while
    a deleted row takes the photo out of `find`, galleries and packets with no
    trace that anything was dropped - and its confirmed person tags cost the
    human real work to put back. And the cost of aborting: one folder that
    lost its read permission would stop the other 60,000 photos from being
    catalogued at all, for a fault that has nothing to do with them. Preserving
    is not the whole answer though, because a scan that reports success is a
    scan that certifies the catalog: the run also holds the cache stale
    (`_hold_cache_stale`, the same mechanism an unreadable FILE uses) and
    exits with warnings naming the folders, so no later reader treats this
    catalog as a complete picture of the disk.

    The same rule reaches one level past the photos root. `photo_people` is
    deleted and recomputed on every scan, and one of its tiers is read from
    the source records - so a folder under `sources/` that will not list would
    have erased the people of every photo filed under it. Those rows are
    preserved too, the folders are named in `unreadable_record_dirs`, and the
    cache is held stale behind them exactly the same way.

    In working-copy mode this function refuses: the photo files aren't here.
    Use _cmd_scan to surface a friendly refusal message; run_scan itself
    returns a working-copy status so callers can detect the mode.
    """
    if is_working_copy(archive_root):
        return Result(ok=False, exit_code=EXIT_CLEAN, data={
            **_EMPTY_SCAN_SUMMARY,
            'working_copy': True,
            'photos_root': str(resolve_path('photos', fha_config, archive_root)),
        })

    photos_root = resolve_path('photos', fha_config, archive_root)
    if not photos_root.is_dir():
        # A missing photos root is a warning, not a failure (mirrors _cmd_scan).
        return Result(ok=False, exit_code=EXIT_WARNINGS, data={
            **_EMPTY_SCAN_SUMMARY, 'photos_root': str(photos_root),
        })

    ignore = _photos_ignore_patterns(fha_config)
    on_disk: dict[Path, tuple[float, int]] = {}
    alias_by_path: dict[Path, str] = {}
    stat_failures: list[Path] = []
    unreadable_dirs: list[tuple[str, Path]] = []
    alias_of = path_to_alias_mapper('photos', fha_config, archive_root)
    for p in _iter_photo_files(
        photos_root, ignore,
        on_error=_unreadable_dir_recorder(fha_config, archive_root, unreadable_dirs),
    ):
        try:
            st = p.stat()
            on_disk[p] = (st.st_mtime, st.st_size)
            alias_by_path[p] = alias_of(p)
        except OSError:
            stat_failures.append(p)

    if stat_failures:
        sample = ', '.join(str(p) for p in stat_failures[:5])
        more = f' and {len(stat_failures) - 5} more' if len(stat_failures) > 5 else ''
        raise RuntimeError(
            f'could not stat {len(stat_failures)} photo file(s): {sample}{more}'
        )

    db_path = archive_root / '.cache' / 'photos.sqlite'
    conn, needs_face_backfill, rebuilt_reason = _get_db(archive_root / '.cache')
    try:
        existing = {
            path: (mtime, size)
            for path, mtime, size in conn.execute('SELECT path, mtime, size FROM photos')
        }
        existing_fingerprint = {
            path: fingerprint
            for path, fingerprint in conn.execute('SELECT path, fingerprint FROM photos')
        }

        backfill_missed: list[Path] = []   # rows the face backfill could not rescrape
        to_scrape: list[Path] = []
        for p, (mtime, size) in on_disk.items():
            prior = existing.get(alias_by_path[p])
            if full or needs_face_backfill or prior is None or prior[0] != mtime or prior[1] != size:
                to_scrape.append(p)

        scraped = 0
        unreadable: list[Path] = []
        for start in range(0, len(to_scrape), _EXIFTOOL_BATCH_SIZE):
            batch = to_scrape[start:start + _EXIFTOOL_BATCH_SIZE]
            resolved = {p: p.resolve() for p in batch}
            # A file exiftool returned no row for (locked, vanished) or a row
            # carrying exiftool's own `Error` field (empty, truncated, format
            # error - it opened the file but could not read it) is unreadable.
            # An archive of scanned family photos will always hold a few, and
            # one must not make the whole catalog unbuildable (#34) - record
            # it, skip it, carry on. Any prior cache row it has survives
            # untouched: the file still exists on disk, so the stale-row sweep
            # below never removes it, and stale metadata beats none.
            rows_by_file = {
                Path(row['SourceFile']).resolve(): row
                for row in _run_exiftool(batch)
                if row.get('SourceFile') and not row.get('Error')
            }
            missing = [p for p in batch if resolved[p] not in rows_by_file]
            unreadable.extend(missing)
            for p in batch:
                row = rows_by_file.get(resolved[p])
                if row is None:
                    continue
                mtime, size = on_disk[p]
                photo = _row_to_photo(row, mtime, size)
                path_key = alias_by_path[p]

                conn.execute(
                    'INSERT OR REPLACE INTO photos(path, mtime, size, title, caption, '
                    'user_comment, exif_date, date_pattern, edtf, sublocation, city, state, '
                    'country, gps_lat, gps_lon, source_id, group_id, is_primary, variant_copy, '
                    'variant_role, fingerprint) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,0,NULL,NULL,?)',
                    (path_key, photo['mtime'], photo['size'], photo['title'], photo['caption'],
                     photo['user_comment'], photo['exif_date'], photo['date_pattern'],
                     photo['edtf'], photo['sublocation'], photo['city'], photo['state'],
                     photo['country'], photo['gps_lat'], photo['gps_lon'], photo['source_id'],
                     _scrape_fingerprint(p, existing.get(path_key), (mtime, size),
                                         existing_fingerprint.get(path_key), full=full)),
                )

                _delete_path_rows(conn, ('photo_keywords', 'photo_face_regions'), path_key)
                for kw in photo['_keywords']:
                    conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)', (path_key, kw))

                for name, region_type, area_json in photo['_face_regions']:
                    conn.execute(
                        'INSERT INTO photo_face_regions(path, name, region_type, area_json) '
                        'VALUES (?,?,?,?)',
                        (path_key, name, region_type, area_json),
                    )
                scraped += 1

        # Rows the catalog already holds with no known fingerprint - a
        # schema-1 catalog's rows after the upgrade, a read that failed, a
        # value an older rule wrote (F8) - are filled in here, within a
        # budget of fingerprint-reading time (`_FingerprintBudget`, only the
        # time inside `_photo_fingerprint` counts). A large library's first
        # backfill therefore takes several scans (TOOLING §9 has the rate);
        # a row not reached stays unknown and gets no re-match until it is.
        # Any non-JPEG/PNG file is answered from its name for free. Rows
        # already MISSING: cannot be backfilled at all - their file is gone -
        # so they still rely on their SOURCE: keyword. The pass commits with
        # the rest of the scan: an interrupted scan repeats it.
        path_by_alias = {alias: p for p, alias in alias_by_path.items()}
        fingerprint_budget = _FingerprintBudget()
        for path_key, stored in conn.execute('SELECT path, fingerprint FROM photos').fetchall():
            if path_key not in path_by_alias or not _fingerprint_unknown(stored):
                continue
            target = path_by_alias[path_key]
            if fingerprint_budget.exhausted and target.suffix.lower() in (
                    _JPEG_SUFFIXES | _PNG_SUFFIXES):
                continue
            fingerprint = fingerprint_budget.take(target) or _FINGERPRINT_RETRY
            if fingerprint != stored:
                conn.execute('UPDATE photos SET fingerprint=? WHERE path=?',
                             (fingerprint, path_key))

        removed = 0
        held_unreadable = 0
        alias_on_disk = set(alias_by_path.values())
        is_ignored = photos_ignore_matcher(ignore)
        for path_key in list(existing):
            # A 'MISSING:'-prefixed key is reconcile's own bookkeeping, not a
            # stale cache entry: it never matches a real on-disk alias (the
            # prefix makes sure of that), so without this guard an ordinary
            # scan run between a no-exif reconcile and a later --with-exif
            # retry would erase the row's source_id/path history that the
            # retry needs to heal it. Only reconcile (rematch or re-flag)
            # ever removes or transforms a MISSING: row -- except in the two
            # cases below, where keeping it is no longer bookkeeping:
            #
            #   - the file has reappeared at the exact alias the row
            #     remembers. The scrape loop above already inserted a fresh row
            #     for that alias, so the synthetic row is a stale duplicate,
            #     not history an --with-exif retry still needs.
            #   - the alias it remembers now sits under photos_ignore. Nothing
            #     can ever heal that row: the ignore-aware walk guarantees the
            #     file is never seen again, so 'wait for a retry' becomes
            #     'keep this caption, these keywords and these person matches
            #     searchable forever', out of the one subtree the human asked
            #     the archive to stop looking at. Ignoring a subtree sweeps its
            #     catalogued rows (the promise the live branch below keeps),
            #     and a missing row is a catalogued row.
            if _is_missing_key(path_key):
                live = _live_alias(path_key)
                if live in alias_on_disk or _alias_is_ignored(live, is_ignored):
                    conn.execute('DELETE FROM photos WHERE path=?', (path_key,))
                    _delete_path_rows(
                        conn, ('photo_keywords', 'photo_face_regions', 'photo_people'), path_key
                    )
                    removed += 1
                continue
            if path_key not in alias_on_disk:
                # Not on disk, or in a folder that would not open. The ignore
                # test comes first because that answer does not depend on the
                # walk at all: an excluded row is swept whether or not its
                # folder could be listed, which keeps the photos_ignore
                # promise exact. Everything else under an unreadable folder is
                # unverified, not absent, and unverified rows are kept - see
                # this function's docstring for why preserving beats both
                # deleting and aborting.
                if (not _alias_is_ignored(path_key, is_ignored)
                        and _under_unreadable_dir(path_key, unreadable_dirs)):
                    held_unreadable += 1
                    continue
                conn.execute('DELETE FROM photos WHERE path=?', (path_key,))
                _delete_path_rows(conn, ('photo_keywords', 'photo_face_regions', 'photo_people'), path_key)
                removed += 1

        # Re-resolve edtf for the keyworded rows from their stored columns,
        # not just the re-scraped ones. edtf derives entirely from
        # (date_pattern, exif_date), both already cached, so this is cheap
        # pure-Python with no exiftool involved - and it is what heals a
        # catalog scanned before the DATE: keyword resolved at all (#40):
        # those rows are unchanged on disk, so the incremental scrape above
        # never revisits them. Only rows with a keyword can resolve, so only
        # those are visited (a few hundred on a real library, not the whole
        # catalog).
        for path_key, exif_date, date_pattern, edtf in conn.execute(
            'SELECT path, exif_date, date_pattern, edtf FROM photos '
            'WHERE date_pattern IS NOT NULL'
        ).fetchall():
            resolved = _resolve_photo_edtf(date_pattern, exif_date)
            if resolved != edtf:
                conn.execute(
                    'UPDATE photos SET edtf=? WHERE path=?', (resolved, path_key))

        _group_photos(conn)
        unreadable_source_dirs = _rebuild_photo_people(conn, archive_root)

        conn.execute('DELETE FROM photo_fts')
        keywords_by_path = _load_keywords_by_path(conn)
        for path, title, caption, user_comment in conn.execute(
            'SELECT path, title, caption, user_comment FROM photos'
        ):
            keywords = ' '.join(keywords_by_path.get(path, []))
            conn.execute(
                'INSERT INTO photo_fts(path, title, caption, user_comment, keywords) VALUES (?,?,?,?,?)',
                (path, title or '', caption or '', user_comment or '', keywords),
            )

        conflicts = conn.execute(
            'SELECT COUNT(*) FROM photo_groups WHERE date_conflict=1'
        ).fetchone()[0]
        groups = conn.execute('SELECT COUNT(*) FROM photo_groups').fetchone()[0]
        dated_groups = conn.execute(
            'SELECT COUNT(*) FROM photo_groups WHERE edtf_resolved IS NOT NULL'
        ).fetchone()[0]
        # Keyworded photos the archive deliberately does not read a date from
        # (SPEC §20 defines the letter grammar only). Reported so a library
        # keyworded in a non-spec form reads as undated WITH a reason.
        nonspec_dates = sum(
            1 for (pattern,) in conn.execute(
                'SELECT date_pattern FROM photos WHERE date_pattern IS NOT NULL')
            if _is_nonspec_date_keyword(pattern)
        )

        # Record the settings this catalog was built from, in the same
        # transaction as the rows they produced. The walk above visited every
        # file the current photos_ignore/roots allow and the sweep removed the
        # rows for everything else, so as of this commit the catalog and the
        # config agree - and that is exactly what photoindex_status compares
        # against later, since editing either setting moves no photo's mtime
        # and the watermark would never notice. Stamped only here: opening the
        # cache for a tag-person or a set-summary changes no membership, so
        # those commands must not claim the catalog has caught up.
        write_cache_meta(
            conn, PHOTOINDEX_CONFIG_KEY, photoindex_config_fingerprint(fha_config))
        # A completed scan is what a schema upgrade's "scan due" waits for,
        # and - when this scan rescraped every photo for it - what the
        # face-region backfill waits for. A photo this scan could not read
        # must not be lost track of (#220, Codex), but must not hold the
        # markers forever either (stand-in review D1: one permanently corrupt
        # photo made every scan a full rescrape, and the catalog stale for
        # good). So, the unindexed rule the stale-hold below already uses:
        #   - a miss with no row, or a changed row, is retried by every later
        #     incremental scan anyway - it holds nothing;
        #   - a row the face backfill needed but could not rescrape (its
        #     stored mtime/size still match) gets its stored mtime cleared,
        #     so later incremental scans retry exactly that row, and it is
        #     counted with the unindexed misses that keep the catalog stale;
        #   - only a folder the walk could not list holds the markers, since
        #     nothing can say which rows under it still need a rescrape.
        if needs_face_backfill:
            for p in unreadable:
                alias = alias_by_path[p]
                if existing.get(alias) == on_disk[p]:
                    conn.execute('UPDATE photos SET mtime=NULL WHERE path=?', (alias,))
                    backfill_missed.append(p)
        if not unreadable_dirs:
            conn.execute('DELETE FROM meta WHERE key=?', (PHOTOINDEX_SCAN_DUE_KEY,))
            if needs_face_backfill:
                conn.execute('DELETE FROM meta WHERE key=?', (_FACE_BACKFILL_KEY,))

        conn.commit()
    finally:
        conn.close()

    # #48: snapshot the photoindex path manifest this scan actually saw, so a
    # later DELETION (a photo, a person profile, a sources/photos record) is
    # detectable even though nothing else's mtime moves when a file
    # disappears - see _lib.py's "Freshness manifests" section. A full
    # replace, not an incremental patch: this scan already walked the whole
    # photos root (on_disk/alias_by_path cover every live file it found,
    # ignore-pruned) and just recomputed photo_people from a fresh read of
    # person/source records, so there is nothing in the old manifest worth
    # preserving - unlike run_reconcile just below, which only re-verifies
    # the few paths it actually touched and patches those incrementally
    # (`update_path_manifest`) rather than re-stating the whole root. An
    # unreadable folder THIS scan hit already holds the catalog stale via
    # `_hold_cache_stale`'s mtime pullback below regardless of what this
    # manifest records, so no special-casing is needed here for that case
    # either - same reasoning as `build_index`'s manifest write.
    photo_manifest = {alias_by_path[p]: on_disk[p][0] for p in on_disk}
    photo_manifest.update(photoindex_record_manifest(archive_root))
    write_path_manifest(photoindex_manifest_path(archive_root), photo_manifest)

    # A file the scan could not read is a file whose current metadata never
    # reached the catalog. Committing above just stamped photos.sqlite with
    # "now", which is newer than that photo - so `photoindex_status()` would
    # call the catalog fresh, and `fha find --text` would keep serving the
    # old caption (or nothing at all for a brand-new file) with nobody ever
    # told to scan again. Pull the cache's mtime back behind the oldest such
    # file so status keeps reporting 'stale' until a later scan reads it,
    # exactly as run_reconcile does for the files it leaves unscraped.
    #
    # Only files whose cached row does NOT match what is on disk count here:
    # under --full an unreadable photo is re-sent to exiftool even though its
    # stored mtime/size still match the file, and its row is as current as it
    # ever was. Holding the whole catalog stale for that would mean one
    # permanently corrupt photo could never be scanned clean again.
    #
    # A folder the walk could not list is the same missed signal one level up:
    # its photos never reached the catalog either, and this run cannot say
    # whether the rows it kept for them still describe anything. It has no
    # readable file inside to sit behind, so the times come from the folder
    # and its parent (_unreadable_dir_hold_mtimes).
    #
    # A folder under sources/ that would not open is the third case. It holds
    # no photo, but the `source-people` tier is read from there, so this run
    # could not confirm who the affected photos show - the rows were kept
    # rather than recomputed (`_rebuild_photo_people`), and the catalog must
    # keep saying so.
    unindexed = [
        p for p in unreadable
        if existing.get(alias_by_path[p]) != on_disk[p]
    ] + backfill_missed
    behind = [on_disk[p][0] for p in unindexed]
    behind += _unreadable_dir_hold_mtimes(unreadable_dirs)
    behind += unreadable_dir_hold_mtimes(unreadable_source_dirs)
    stale_hold_failed = (
        bool(unindexed or unreadable_dirs or unreadable_source_dirs)
        and not _hold_cache_stale(db_path, behind))

    # The Result carries the exit code and `_cmd_scan` renders it (TOOLING §1),
    # so anything that made the CLI warn has to make the engine's own Result
    # say so too - otherwise a headless caller reading `.exit_code` is told the
    # scan was clean when the CLI would have printed a warning about the very
    # same run.
    incomplete = bool(unreadable_dirs or unreadable or unreadable_source_dirs)
    return Result(
        ok=not incomplete,
        exit_code=(EXIT_WARNINGS if incomplete else EXIT_CLEAN),
        data={
            'stale_hold_failed': stale_hold_failed,
            'photos_root': str(photos_root), 'root_found': True,
            'total': len(on_disk), 'scraped': scraped,
            'unchanged': len(on_disk) - scraped - len(unreadable), 'removed': removed,
            'unreadable': len(unreadable),
            'unreadable_sample': [str(p) for p in unreadable[:5]],
            'unreadable_unindexed': len(unindexed),
            'unreadable_dirs': [alias for alias, _p in unreadable_dirs],
            'held_unreadable': held_unreadable,
            'unreadable_record_dirs': [
                _record_dir_label(p, archive_root) for p in unreadable_source_dirs],
            'ignore_patterns': ignore,
            'groups': groups, 'dated_groups': dated_groups,
            'nonspec_date_keywords': nonspec_dates, 'conflicts': conflicts,
            'rebuilt_reason': rebuilt_reason,
        },
    )


# ── CLI ───────────────────────────────────────────────────────────────────

def _add_photoindex_args(p: argparse.ArgumentParser) -> None:
    """
    Attach photoindex's arguments and deferred-subcommand stubs to `p`.

    Shared by `register()` (the `fha photoindex` dispatcher path) and
    `_standalone_main()` (`python tools/photoindex.py` direct invocation) so
    the two entry points cannot drift apart - without this, a fix applied to
    one path (e.g. adding a new stubbed sub-command) would silently miss the
    other.
    """
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')
    p.add_argument('--full', action='store_true', help='Rescan every file via exiftool, bypassing the incremental mtime/size check')
    add_no_wait_argument(p)
    p.set_defaults(func=_cmd_scan)
    deferred = p.add_subparsers(dest='photoindex_command', metavar='SUBCOMMAND')

    # default=SUPPRESS so omitting the child --root does NOT clobber a value
    # already parsed from the parent `photoindex` form
    # (`fha photoindex --root X find ...`); argparse otherwise resets the shared
    # dest back to the subparser's default. The attribute stays absent when neither
    # form supplies it, which `_cmd_find`'s getattr(..., None) handles.
    find_p = deferred.add_parser('find', help='Query the photo catalog')
    find_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    find_p.add_argument('--person', metavar='p-id', help='Photos resolved to this p-id (any confidence tier)')
    find_p.add_argument('--keyword', metavar='TERM', help='Case-insensitive substring match against cached keywords')
    find_p.add_argument('--edtf', metavar='EDTF', help='Bounds-overlap filter against each photo\'s resolved date')
    find_p.add_argument('--text', metavar='TEXT', help='Full-text search over title/caption/comment/keywords (photo_fts)')
    find_p.add_argument('--files', action='store_true', help='Show every matching raw row instead of one path per group')
    find_p.add_argument('--under', metavar='PATH', help='Only groups with a variant under this folder (relative to the photos root)')
    find_p.add_argument('--not-under', metavar='PATH', dest='not_under', help='Drop groups with any variant under this folder (relative to the photos root)')
    find_p.set_defaults(func=_cmd_find)

    gallery_p = deferred.add_parser(
        'gallery', help='Build a clickable single-file HTML page of the matching photos'
    )
    gallery_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    gallery_p.add_argument('--person', metavar='p-id', help='Photos resolved to this p-id (any confidence tier)')
    gallery_p.add_argument('--keyword', metavar='TERM', help='Case-insensitive substring match against cached keywords')
    gallery_p.add_argument('--edtf', metavar='EDTF', help='Bounds-overlap filter against each photo\'s resolved date')
    gallery_p.add_argument('--text', metavar='TEXT', help='Full-text search over title/caption/comment/keywords (photo_fts)')
    gallery_p.add_argument('--out', metavar='FILE', help='Write the page here instead of the default generated/gallery/ landing spot')
    gallery_p.add_argument('--under', metavar='PATH', help='Only groups with a variant under this folder (relative to the photos root)')
    gallery_p.add_argument('--not-under', metavar='PATH', dest='not_under', help='Drop groups with any variant under this folder (relative to the photos root)')
    gallery_p.set_defaults(func=_cmd_gallery)

    triage_p = deferred.add_parser('triage', help='Rank unprocessed photo groups by evidence signals')
    triage_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    triage_p.add_argument('--top', metavar='N', type=int, default=10, help='Show this many top candidates (default 10)')
    triage_p.add_argument('--under', metavar='PATH', help='Only rank groups with a variant under this folder (relative to the photos root)')
    triage_p.add_argument('--not-under', metavar='PATH', dest='not_under', help='Skip groups with any variant under this folder (relative to the photos root)')
    triage_p.set_defaults(func=_cmd_triage)

    report_p = deferred.add_parser('report', help='List photo groups with conflicting variant dates')
    report_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    report_p.set_defaults(func=_cmd_report)

    reconcile_p = deferred.add_parser(
        'reconcile', help='Re-match moved photos by name and SOURCE: keyword; flag the rest as missing'
    )
    reconcile_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    reconcile_p.add_argument(
        '--with-exif', action='store_true',
        help='Read embedded SOURCE: keywords from untracked files to re-match missing paths (requires exiftool)',
    )
    reconcile_p.add_argument(
        '--dry-run', action='store_true', dest='dry_run',
        help='Report the rematch/missing/new-file plan without changing the cache',
    )
    add_no_wait_argument(reconcile_p, under_parent=True)
    reconcile_p.set_defaults(func=_cmd_reconcile)

    tag_p = deferred.add_parser('tag-person', help='Write a bare p-id keyword onto matched or explicit photos')
    tag_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    tag_p.add_argument('person_id', metavar='p-id', help='Person to tag')
    tag_p.add_argument('--from-face-tag', metavar='TAG', help='Tag every photo whose cached face region carries this name')
    tag_p.add_argument('--paths', nargs='+', metavar='PATH', help='Tag these specific catalog paths')
    tag_p.add_argument('--dry-run', action='store_true', dest='dry_run', help='Preview the candidate list without writing or prompting')
    tag_p.set_defaults(func=_cmd_tag_person)

    untag_p = deferred.add_parser(
        'untag-person', help='Take a wrong p-id keyword back off a photo (the inverse of tag-person)')
    untag_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    untag_p.add_argument('photo', metavar='PHOTO', help='The photo, as fha photoindex find prints it (or its file path)')
    untag_p.add_argument('person_id', metavar='p-id', help='Person whose tag to remove')
    untag_p.add_argument('--dry-run', action='store_true', dest='dry_run', help='Preview the photo list without writing or prompting')
    untag_p.set_defaults(func=_cmd_untag_person)

    publish_p = deferred.add_parser(
        'publish', help='Mark photos for the family site (PUBLISH: Family Site), with an album or a related person, event or place')
    publish_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    publish_p.add_argument('targets', nargs='+', metavar='PHOTO-OR-FOLDER', help='Photos (as fha photoindex find prints them, or file paths) or folders')
    publish_p.add_argument('--album', metavar='NAME', help='Also write ALBUM: NAME (the site shows albums listed in fha.yaml site: albums:)')
    publish_p.add_argument('--related', action='append', metavar='ID', help='Also write RELATED: ID for a person, event or place the photo belongs with (repeatable)')
    publish_p.add_argument('--remove', action='store_true', help='Take the marks off instead (PUBLISH, or only the --album / --related ones named)')
    publish_p.add_argument('--recursive', action='store_true', help='Include photos in subfolders of a folder target')
    publish_p.add_argument('--dry-run', action='store_true', dest='dry_run', help='Preview the changes without writing or prompting')
    publish_p.set_defaults(func=_cmd_publish)

    summary_p = deferred.add_parser(
        'set-summary', help='Write an AI summary into a photo\'s embedded comment, preserving human text'
    )
    summary_p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS, help='Archive root (overrides auto-detection)')
    summary_p.add_argument('path', nargs='?', metavar='PATH', help='One catalog photo path to write (as printed by fha photoindex find)')
    summary_p.add_argument('--group', metavar='GROUP-ID', help='Write every variant in this photo group instead of one file (e.g. "SOURCE:s-ab12cd34ef")')
    summary_p.add_argument('--text', required=True, metavar='TEXT', help='The new summary text (stored AI-marked, as "AI: <text>")')
    summary_p.add_argument('--append', action='store_true', help='Keep an existing AI summary and add this one below it instead of replacing it')
    summary_p.add_argument('--dry-run', action='store_true', dest='dry_run', help='Preview the old and new comment per file without writing or prompting')
    summary_p.set_defaults(func=_cmd_set_summary)


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Make your photo library searchable without opening Lightroom.

  fha photoindex                       Scan the photos root into the catalog
  fha photoindex find --person <p-id>  Every photo of someone
  fha photoindex gallery --person <p-id>  A clickable HTML page of the same photos
  fha photoindex triage --top 20       Un-filed photos to process next
  fha photoindex tag-person <p-id>     Tag a face across every copy
  fha photoindex untag-person PHOTO <p-id>  Take a wrong tag back off one photo
  fha photoindex publish <photos or folder>   Mark photos for the family site
  fha photoindex set-summary <path> --text "..."   Update a photo's AI summary

Photos are never renamed; identity lives in the embedded metadata."""


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'photoindex',
        help='Scrape photo metadata into .cache/photos.sqlite',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_photoindex_args(p)


def _resolve_root_and_config(args: argparse.Namespace) -> tuple[Path, dict] | int:
    """
    Resolve --root (or auto-detect) and load fha.yaml, the preamble every
    `_cmd_*` handler needs before it can call its `run_*` function.

    Returns (archive_root, fha_config) on success, or an EXIT_FAILURE int the
    caller should return immediately - callers do
    `resolved = _resolve_root_and_config(args); if isinstance(resolved, int): return resolved`.
    """
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    return archive_root, fha_config


def _print_photoindex_status(
    status: str,
    *,
    require_fresh: bool = False,
    archive_root: Path | None = None,
    fha_config: dict | None = None,
) -> int | None:
    """
    Print the documented absent/unreadable/stale message for a photoindex_status
    value. Returns an EXIT_FAILURE int the caller should return immediately for
    absent/unreadable, or None to keep going (status is 'fresh', or 'stale' -
    stale still queries, it just warns first).

    `require_fresh=True` is for mutating commands like tag-person: a stale
    index may carry face-region/path data for a photo that has since been
    replaced or changed on disk, so writing a P-id keyword from that cache
    would mutate the wrong file's metadata. Those callers must block on
    'stale' and force a rescan rather than warn-and-continue.

    `archive_root` enables working-copy-aware messages: when WC mode is active,
    the next step is "copy a fresh index from the main machine" rather than
    "run fha photoindex" (which is refused in WC mode).

    `fha_config`, with it, adds the reason when the catalog is stale because a
    setting changed rather than because a photo did. "Run fha photoindex" on
    its own reads as nagging when the human just edited one line of fha.yaml
    and touched no photo at all; naming the edit is what makes the rescan make
    sense (AGENTS.md: every message he can see names the cause and the fix).
    """
    in_wc = archive_root is not None and is_working_copy(archive_root)
    drift = (
        photoindex_config_drift(archive_root, fha_config)
        if status == 'stale' and archive_root is not None and fha_config is not None
        else None
    )
    if drift:
        print(f'Note: {drift}.')
    if status == 'absent':
        if in_wc:
            print(
                'ERROR: no photo index found. '
                'Copy a fresh photo index from the main machine.',
                file=sys.stderr,
            )
        else:
            print('ERROR: no photo index found. Run fha photoindex first.', file=sys.stderr)
        return EXIT_FAILURE
    if status == 'unreadable':
        if in_wc:
            print(
                'ERROR: photo index is unreadable. '
                'Copy a fresh photo index from the main machine.',
                file=sys.stderr,
            )
        else:
            print(
                'ERROR: your photo index is unreadable. Run `fha photoindex` to rebuild it.',
                file=sys.stderr,
            )
        return EXIT_FAILURE
    if status == 'old-schema':
        if in_wc:
            print(
                'ERROR: photo index is out of date. '
                'Copy a fresh photo index from the main machine.',
                file=sys.stderr,
            )
        else:
            print(
                'ERROR: your photo index is out of date. Run `fha photoindex` to rebuild it.',
                file=sys.stderr,
            )
        return EXIT_FAILURE
    if status == 'stale':
        if require_fresh:
            if in_wc:
                print(
                    'ERROR: photo index is stale; '
                    'copy a fresh index from the main machine.',
                    file=sys.stderr,
                )
            else:
                print(
                    'ERROR: photo index is stale; run fha photoindex to refresh it before tagging.',
                    file=sys.stderr,
                )
            return EXIT_FAILURE
        if in_wc:
            print(
                'WARNING: photo index is stale; results may be out of date. '
                'Copy a fresh index from the main machine.'
            )
        else:
            print('WARNING: photo index is stale; results may be out of date. Run fha photoindex to refresh.')
    return None


@heavy_command('fha photoindex')
def _cmd_scan(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    if is_working_copy(archive_root):
        print(
            'photoindex scan is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    try:
        summary = run_scan(archive_root, fha_config, full=getattr(args, 'full', False))
    except (RuntimeError, sqlite3.Error) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    if not summary['root_found']:
        print(f"Photos root not found: {summary['photos_root']} - nothing scanned.")
        return EXIT_WARNINGS

    if summary.get('rebuilt_reason'):
        print(
            'Photo index cache was out of date or unreadable '
            f"({summary['rebuilt_reason']}); rebuilt from photo files."
        )

    if summary.get('ignore_patterns'):
        print(
            f"photos_ignore: {len(summary['ignore_patterns'])} pattern(s) active - "
            'matching files are not catalogued, and any previously catalogued '
            'rows for them are removed.'
        )
    print(
        f"Scanned {summary['total']} files under {summary['photos_root']} "
        f"({summary['scraped']} scraped, {summary['unchanged']} unchanged, "
        f"{summary['removed']} removed from cache).\n"
        f"Groups: {summary['groups']} ({summary['dated_groups']} dated, "
        f"{summary['conflicts']} with date conflicts)."
    )
    if summary.get('nonspec_date_keywords'):
        # Undated-with-a-reason. Without this the owner sees photos he can
        # read a date on sitting undated in the catalog and has nothing to
        # go on (AGENTS_TOOLING: a message that says something broke but not
        # what to do is a dead end).
        print(
            f"Note: {summary['nonspec_date_keywords']} photo(s) carry a DATE: "
            'keyword the archive does not read a date from, so they stay '
            'undated. A date keyword says how PRECISE the date is, not what '
            "the date is: it is written as letters - 'DATE: Y!M!D!' (year, "
            "month and day all certain), 'DATE: Y!M~' (year certain, month a "
            "best guess), 'DATE: Y~' (about that year) - and the date itself "
            "is read from the photo's own capture date (the DateTimeOriginal "
            'field every camera and scanner writes). A keyword holding digits '
            "instead - 'DATE: 1880' - is not one of those forms, so it is "
            'left alone rather than guessed at. To date such a photo, rewrite '
            'its DATE: keyword in the letter form, set its capture date to '
            'the date you mean, and run `fha photoindex` again.'
        )
    unreadable_dirs = summary.get('unreadable_dirs') or []
    if unreadable_dirs:
        # The one thing the owner must not be left believing is that a scan
        # which could not open a folder counted the photos in it. Name the
        # folders, say plainly that nothing was removed, and give the one
        # command to run after the folder opens again.
        shown = ', '.join(unreadable_dirs[:5])
        extra_dirs = len(unreadable_dirs) - 5
        if extra_dirs > 0:
            shown += f' and {extra_dirs} more'
        held = summary.get('held_unreadable') or 0
        held_line = (
            f" The {held} photo(s) already catalogued from there were left in "
            'place rather than treated as deleted'
            if held else
            ' Nothing was removed from the catalog for them'
        )
        print(
            f'WARNING: {len(unreadable_dirs)} photo folder(s) could not be '
            f'opened, so this scan did not see what is inside them: {shown}.'
            f'{held_line}, and the catalog stays marked out of date. This is '
            'usually a folder whose permissions changed, or a drive or network '
            'share that is not connected. Reconnect it (or restore your access '
            'to the folder), then run fha photoindex again.',
            file=sys.stderr,
        )
    record_dirs = summary.get('unreadable_record_dirs') or []
    if record_dirs:
        # Not a photo folder - a folder of source RECORDS. The photos are all
        # present; what could not be read is the archive's own statement of
        # who is in them, so say that plainly rather than reusing the photo
        # wording above.
        shown = ', '.join(record_dirs[:5])
        extra = len(record_dirs) - 5
        if extra > 0:
            shown += f' and {extra} more'
        print(
            f'WARNING: {len(record_dirs)} folder(s) of source records could not '
            f'be opened, so this scan could not check which people your sources '
            f'say are in each photo: {shown}. The people already recorded for '
            'those photos were left exactly as they were, and the catalog stays '
            'marked out of date. Restore your access to the folder (or reconnect '
            'the drive it is on), then run fha photoindex again.',
            file=sys.stderr,
        )
    if summary.get('unreadable'):
        sample_list = summary.get('unreadable_sample', [])
        sample = ', '.join(sample_list)
        extra = summary['unreadable'] - len(sample_list)
        more = f' and {extra} more' if extra > 0 else ''
        print(
            f"WARNING: exiftool could not read {summary['unreadable']} file(s), "
            f'skipped (any prior catalog entry was kept): {sample}{more}',
            file=sys.stderr,
        )
    # A new-or-changed file exiftool could not read, and a folder that would
    # not open, both hold the catalog back, so the hold report sits outside
    # both branches - it belongs to whichever of them happened.
    if summary.get('stale_hold_failed'):
        # The catalog is missing content AND now looks current, so nothing
        # later will prompt a rescan. Say what is wrong and name the one
        # command that rebuilds regardless of what the cache claims about
        # itself.
        print(
            'WARNING: the photo catalog could not be marked out of date '
            'afterwards (the .cache folder may be read-only), so searches '
            'and exports will treat it as up to date even though those '
            'photos are missing from it. Run `fha photoindex --full` once '
            'they are readable to rebuild it from scratch.',
            file=sys.stderr,
        )
    elif summary.get('unreadable_unindexed'):
        # Those files are new or changed and never made it into the
        # catalog, so the catalog is deliberately left marked out of date
        # (see run_scan). Say so, or the next `fha find` warning about a
        # stale photo index reads as a second, unexplained fault.
        print(
            f"The photo catalog stays marked out of date until those "
            f"{summary['unreadable_unindexed']} file(s) can be read. "
            'Close anything holding them open (or restore them from '
            'backup if they are damaged), then run fha photoindex again.',
            file=sys.stderr,
        )
    if unreadable_dirs or record_dirs or summary.get('unreadable'):
        return EXIT_WARNINGS
    return EXIT_CLEAN


def _cmd_find(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    person = getattr(args, 'person', None)
    if person:
        person = normalize_id(person)
        # --person filters photo_people, which only ever holds P-ids; a valid but
        # wrong-type id (S-/C-/…) would otherwise pass and silently match nothing.
        if not is_valid_id(person) or id_type_of(person) != 'P':
            print(f'ERROR: {person!r} is not a valid p-id. p-ids look like p-de957bcda1.', file=sys.stderr)
            return EXIT_FAILURE

    try:
        result = run_find(
            archive_root, fha_config,
            person=person,
            keyword=getattr(args, 'keyword', None),
            edtf=getattr(args, 'edtf', None),
            text=getattr(args, 'text', None),
            files=getattr(args, 'files', False),
            under=getattr(args, 'under', None),
            not_under=getattr(args, 'not_under', None),
        )
    except (ValueError, RuntimeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        result['status'], archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    rows = result['rows']
    if not rows:
        print('No photos match.')
        return EXIT_CLEAN

    print(f'Found {len(rows)} photo(s):')
    for row in rows:
        date_label = row['edtf'] or '(no date)'
        caption = row['caption'] or row['title'] or ''
        role = '' if row['is_primary'] else f"  [{row['variant_role'] or 'variant'}]"
        suffix = f'  - {caption}' if caption else ''
        print(f"  {row['path']}  [{date_label}]{role}{suffix}")
    return EXIT_CLEAN


def _cmd_gallery(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    person = getattr(args, 'person', None)
    if person:
        person = normalize_id(person)
        # --person filters photo_people, which only holds P-ids; a valid but
        # wrong-type id (S-/C-/…) would otherwise match nothing silently.
        # Validated here (not in the engine) exactly like _cmd_find.
        if not is_valid_id(person) or id_type_of(person) != 'P':
            print(
                f'ERROR: {person!r} is not a valid person id. A p-id looks like '
                f'p-de957bcda1 (the letter p, a dash, then ten characters). '
                f'Run `fha find <name>` to see the p-id you want.',
                file=sys.stderr,
            )
            return EXIT_FAILURE

    try:
        result = run_gallery(
            archive_root, fha_config,
            person=person,
            keyword=getattr(args, 'keyword', None),
            edtf=getattr(args, 'edtf', None),
            text=getattr(args, 'text', None),
            out=getattr(args, 'out', None),
            under=getattr(args, 'under', None),
            not_under=getattr(args, 'not_under', None),
        )
    except (ValueError, RuntimeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    status = result['status']
    if status == 'working-copy':
        print(
            'photoindex gallery is not available in working-copy mode - '
            'the photo files are on the main machine, so every link in the page '
            'would be broken. Build the gallery there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    exit_code = _print_photoindex_status(
        status, archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    if result.data.get('refused'):
        print(
            f"ERROR: {result['refused']} already exists and was not made by "
            f"fha photoindex gallery - refusing to overwrite it. Move or delete "
            f"that file, or pass --out to write the gallery somewhere else, then "
            f"re-run.",
            file=sys.stderr,
        )
        return EXIT_FAILURE

    if not result.data.get('written'):
        print('No photos match.')
        return EXIT_CLEAN

    # The styling-missing warning is computed in the engine and printed here, at
    # the interface layer (F9), the same way the stale-cache warning travels.
    css_warning = result.data.get('css_warning')
    if css_warning:
        print(css_warning, file=sys.stderr)

    written = Path(result['written'])
    print(f"Built a gallery of {result['matched']} photo(s):")
    print(f'  {written}')
    print(f'  {written.as_uri()}')
    return EXIT_CLEAN


def _cmd_triage(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    try:
        result = run_triage(
            archive_root, fha_config, top=getattr(args, 'top', 10),
            under=getattr(args, 'under', None),
            not_under=getattr(args, 'not_under', None),
        )
    except ValueError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        result['status'], archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    candidates = result['candidates']
    if not candidates:
        print('No unprocessed photo groups found.')
        return EXIT_CLEAN

    print(f'Top {len(candidates)} unprocessed photo group(s) by triage score:')
    for c in candidates:
        signals = ', '.join(c['signals']) if c['signals'] else 'no signals'
        print(f"  {c['path']}  score={c['score']:+d}  [{signals}]")
        print(f"    suggested: fha process {c['path']}")
    return EXIT_CLEAN


def _cmd_report(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    result = run_report(archive_root, fha_config)

    exit_code = _print_photoindex_status(
        result['status'], archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    conflicts = result['conflicts']
    if not conflicts:
        print('No date conflicts found among grouped photo variants.')
        return EXIT_CLEAN

    print(f'Found {len(conflicts)} photo group(s) with conflicting variant dates:')
    for group in conflicts:
        print(f"  {group['group_id']}  (primary: {group['primary_path']})")
        for p in group['photos']:
            date_label = p['edtf'] or '(no date)'
            caption = f"  - {p['caption']}" if p['caption'] else ''
            print(f"    {p['path']}  [{date_label}]{caption}")
    return EXIT_CLEAN


@heavy_command('fha photoindex reconcile')
def _cmd_reconcile(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    try:
        result = run_reconcile(
            archive_root, fha_config,
            with_exif=getattr(args, 'with_exif', False),
            dry_run=getattr(args, 'dry_run', False),
        )
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    if result.get('working_copy'):
        print(
            'photoindex reconcile is not available in working-copy mode - '
            'the photo files are on the main machine. Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    if not result['root_found']:
        print(f"WARNING: photos root not found: {result['photos_root']}", file=sys.stderr)
        return EXIT_WARNINGS

    exit_code = _print_photoindex_status(
        result['status'], archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    if getattr(args, 'dry_run', False):
        print('(dry run - no changes made)')

    by_content = set(result.get('rematched_by_content') or [])
    for old, new in result['rematched']:
        how = '  (same picture, found by its content)' if (old, new) in by_content else ''
        print(f'  RE-MATCHED  {old} -> {new}{how}')
    for path in result['missing']:
        print(f'  MISSING     {_live_alias(path)}')
    for finding in result.get('proposals') or []:
        print(f"  NOT RE-TIED {finding['text']}")
    waiting = result.get('content_waiting') or {}
    if waiting.get('unread'):
        print(_content_waiting_message(waiting))
    unchecked = result.get('content_unchecked') or []
    if unchecked:
        print(f'{len(unchecked)} new photo(s) could not be read just now '
              f'({", ".join(unchecked[:5])}{" …" if len(unchecked) > 5 else ""}), so no '
              'photo was matched by its content this run - nothing was moved on '
              'their account. Close any program using them, then run `fha photoindex '
              'reconcile` again.')
    for source_id, paths in sorted(result['new_sourced'].items()):
        print(f'  NEW (source {source_id})  ' + ', '.join(paths))
    if result['new_unsourced']:
        print('  NEW (unsourced)  ' + ', '.join(result['new_unsourced']))
    if result['new_count']:
        print(
            f"{result['new_count']} new file(s) on disk not yet in the catalog; "
            'run fha photoindex to add them.'
        )

    unreadable_dirs = result.get('unreadable_dirs') or []
    if unreadable_dirs:
        # Reconcile decides what is missing by subtracting what it found on
        # disk from the catalog, so a folder it could not open would otherwise
        # have read as a shelf of lost photos. Say what was skipped and that
        # nothing was declared lost on its account.
        shown = ', '.join(unreadable_dirs[:5])
        extra_dirs = len(unreadable_dirs) - 5
        if extra_dirs > 0:
            shown += f' and {extra_dirs} more'
        held = result.get('held_unreadable') or 0
        held_line = (
            f' The {held} photo(s) catalogued from there were left alone rather '
            'than reported lost'
            if held else
            ' No photo was reported lost on their account'
        )
        print(
            f'WARNING: {len(unreadable_dirs)} photo folder(s) could not be '
            f'opened, so this check did not see what is inside them: {shown}.'
            f'{held_line}. This is usually a folder whose permissions changed, '
            'or a drive or network share that is not connected. Reconnect it '
            '(or restore your access to the folder), then run fha photoindex '
            'reconcile again.',
            file=sys.stderr,
        )

    if result.get('stale_hold_failed'):
        # Reconcile leaves files the catalog has not scraped, and the marker
        # that says so could not be written. Nothing later will notice, so
        # name the rebuild that does not depend on the marker.
        print(
            'WARNING: the catalog still does not hold those files, and it '
            'could not be marked out of date afterwards (the .cache folder '
            'may be read-only). Searches and exports will treat it as up to '
            'date even though it is not. Run `fha photoindex --full` to '
            'rebuild it from scratch.',
            file=sys.stderr,
        )
        return EXIT_WARNINGS

    if (not result['rematched'] and not result['missing']
            and not result['new_count'] and not unreadable_dirs):
        print('reconcile: no drift between the catalog and disk.')
        return EXIT_CLEAN

    return (EXIT_WARNINGS if (result['missing'] or unreadable_dirs or unchecked)
            else EXIT_CLEAN)


def _cmd_tag_person(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    if is_working_copy(archive_root):
        print(
            'photoindex tag-person is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    try:
        plan = run_tag_person_plan(
            archive_root, fha_config, getattr(args, 'person_id', ''),
            from_face_tag=getattr(args, 'from_face_tag', None),
            paths=getattr(args, 'paths', None),
        )
    except ValueError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        plan['status'], require_fresh=True, archive_root=archive_root,
        fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    if plan['already_tagged']:
        print(f"Already tagged with {plan['person_id']}: " + ', '.join(plan['already_tagged']))

    candidates = plan['candidates']
    if not candidates:
        print('No untagged photos to tag.')
        return EXIT_CLEAN

    print(f"Will tag {len(candidates)} photo(s) with {plan['person_id']}:")
    for path in candidates:
        print(f'  {path}')

    # Built and announced BEFORE the prompt: "no safety copies are being kept"
    # is only actionable while the photos are still unwritten.
    backup = OriginalBackup(archive_root, fha_config)
    backup.announce()
    _print_backup_messages(backup)

    if getattr(args, 'dry_run', False):
        print('\n(dry-run: no changes written)')
        return EXIT_CLEAN

    try:
        answer = input('\nTag these photos? [y/N] ').strip().lower()
    except EOFError:
        answer = ''
    if answer != 'y':
        print('Aborted - no changes written.')
        return EXIT_CLEAN

    try:
        result = apply_tag_person(
            archive_root, fha_config, plan['person_id'], candidates, backup=backup)
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _print_backup_messages(result)
    if result['failed']:
        print(
            f"Tagged {len(result['tagged'])} photo(s); {len(result['failed'])} failed:",
            file=sys.stderr,
        )
        for path, error in result['failed']:
            print(f'  {path}: {error}', file=sys.stderr)
        return EXIT_FAILURE

    print(f"Tagged {len(result['tagged'])} photo(s).")
    return EXIT_CLEAN


def _cmd_untag_person(args: argparse.Namespace) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    if is_working_copy(archive_root):
        print(
            'photoindex untag-person is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    try:
        plan = run_untag_person_plan(
            archive_root, fha_config, getattr(args, 'person_id', ''),
            [getattr(args, 'photo', '')],
        )
    except ValueError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        plan['status'], require_fresh=True, archive_root=archive_root,
        fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    if plan['not_tagged']:
        print(f"Not tagged with {plan['person_id']}: " + ', '.join(plan['not_tagged']))
        for path, found in plan.get('carriers', {}).items():
            print(f"  {path} shows {plan['person_id']} only through another copy of the same "
                  f"photo. The keyword is on {', '.join(found)}; untag that one: "
                  f"{fha_launcher()} photoindex untag-person {shell_quote(found[0])} "
                  f"{plan['person_id']}")

    candidates = plan['candidates']
    if not candidates:
        print('No tagged photos to untag.')
        return EXIT_CLEAN

    print(f"Will take {plan['person_id']} off {len(candidates)} photo(s):")
    for path in candidates:
        print(f'  {path}')

    # Announced BEFORE the prompt, for the reason given in _cmd_tag_person.
    backup = OriginalBackup(archive_root, fha_config)
    backup.announce()
    _print_backup_messages(backup)

    if getattr(args, 'dry_run', False):
        print('\n(dry-run: no changes written)')
        return EXIT_CLEAN

    try:
        answer = input('\nUntag these photos? [y/N] ').strip().lower()
    except EOFError:
        answer = ''
    if answer != 'y':
        print('Aborted - no changes written.')
        return EXIT_CLEAN

    try:
        result = apply_untag_person(
            archive_root, fha_config, plan['person_id'], candidates, plan['keywords'],
            backup=backup)
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _print_backup_messages(result)
    if result['failed']:
        print(
            f"Untagged {len(result['untagged'])} photo(s); {len(result['failed'])} failed:",
            file=sys.stderr,
        )
        for path, error in result['failed']:
            print(f'  {path}: {error}', file=sys.stderr)
        return EXIT_FAILURE

    print(f"Untagged {len(result['untagged'])} photo(s).")
    for path in result['still']:
        print(f"  {path} is still found for {plan['person_id']}: a face name on the photo, "
              "the person's face_tags: line, or another copy of the same photo still "
              'ties them. Those are not changed by this command.')
    print(f"To undo: {fha_launcher()} photoindex tag-person {plan['person_id']} --paths "
          + ' '.join(shell_quote(p) for p in result['untagged']))
    print("Lightroom's own catalog may write the keyword back on its next metadata save, "
          'so take it off there too.')
    print('The shared site you built earlier still shows the tag. Run `fha site --full` before '
          'you share it again; a quick `fha site` marks the folder NOT READY TO SHARE until then.')
    return EXIT_CLEAN


# ── Publish (fha photoindex publish) ───────────────────────────────

def _filed_paths(archive_root: Path) -> set[str]:
    """Every file a source record lists (the index's `source_files`), as
    lowercased normalised paths. A photo listed there is a source photo even
    when the file never got its SOURCE: keyword, so `publish` does not mark
    it. Empty when there is no index to ask."""
    db = archive_root / '.cache' / 'index.sqlite'
    if not db.is_file():
        return set()
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
        try:
            rows = conn.execute('SELECT path FROM source_files').fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return set()
    return {posixpath.normpath(str(r[0]).replace('\\', '/')).lower() for r in rows if r[0]}


def _filed_group(conn: sqlite3.Connection, path: str, group_id: str | None,
                 filed: set[str]) -> bool:
    """Is this photo, or any version of it, a file some source record lists?"""
    if not filed:
        return False
    paths = [path]
    if group_id:
        paths += [r[0] for r in conn.execute('SELECT path FROM photos WHERE group_id=?', (group_id,))]
    return any(posixpath.normpath(_live_alias(p)).lower() in filed for p in paths)


def _squash_keyword(text: str) -> str:
    """A keyword as `--remove` compares it: no spaces, case folded."""
    return re.sub(r'\s+', '', str(text)).casefold()


def _known_related_targets(archive_root: Path) -> set[str]:
    """Every person, event and place id a `RELATED:` keyword may name."""
    known = {normalize_id(p) for p in scan_person_record_ids(archive_root)}
    try:
        known |= {normalize_id(e.id) for e in read_events(archive_root) if getattr(e, 'id', None)}
    except Exception:  # noqa: BLE001 - an unreadable event folder just names no events
        pass
    rows, _err = read_places_registry(archive_root)
    known |= {normalize_id(str(r['id'])) for r in rows if r.get('id')}
    return known


def _publish_targets(conn: sqlite3.Connection, archive_root: Path, fha_config: dict,
                     raw: str, recursive: bool) -> list[str]:
    """The catalog paths one `publish` target names: a photo, or a folder's
    catalogued photos (its own photos only, unless `recursive`). Raises
    ValueError for a target that is neither."""
    text = raw.replace('\\', '/').rstrip('/')
    disk = Path(raw)
    if not disk.is_dir():
        try:
            alias_disk = resolve_path(text, fha_config, archive_root)
        except Exception:  # noqa: BLE001 - not an alias form; tried as a photo below
            alias_disk = None
        if alias_disk is not None and alias_disk.is_dir():
            disk = alias_disk
    if disk.is_dir():
        if text == 'photos' or text.startswith('photos/'):
            prefix = text
        else:
            try:
                prefix = path_to_alias(disk.resolve(), 'photos', fha_config, archive_root)
            except OSError:
                prefix = None
        if not prefix:
            raise ValueError(f'{raw!r} is not a folder under the photos root')
        prefix = prefix.rstrip('/')
        out = []
        # A literal prefix, case and all: LIKE would read `_` and `%` in a
        # folder name as wildcards and fold case, so `publish photos/1950_a`
        # would also mark photos/1950-a and photos/1950Xa - photos the owner
        # never named, written into for good.
        head = prefix + '/'
        for (path,) in conn.execute(
                'SELECT path FROM photos WHERE substr(path, 1, ?) = ? ORDER BY path',
                (len(head), head)):
            rest = path[len(prefix) + 1:]
            if recursive or '/' not in rest:
                out.append(path)
        if not out:
            raise ValueError(f'no catalogued photos in {raw!r}'
                             + ('' if recursive else ' (add --recursive to include its subfolders)'))
        return out
    return [_resolve_catalog_path(conn, archive_root, fha_config, raw)]


def run_publish_plan(
    archive_root: Path,
    fha_config: dict,
    targets: list[str],
    *,
    album: str | None = None,
    related: list[str] | None = None,
    remove: bool = False,
    recursive: bool = False,
) -> Result:
    """
    Work out what `fha photoindex publish` would write, without writing
    (TOOLING §9). Marking a photo `PUBLISH: Family Site` is how a photo that
    is not a source reaches the shared family site (SPEC §21); `--album`
    adds `ALBUM: name` and `--related` adds `RELATED: <id>` beside it.

    Returns a Result whose data is {'status', 'plan': [{'path', 'add',
    'remove'}], 'sources': [path], 'unchanged': [path], 'album_listed':
    bool|None}. A source photo is never marked PUBLISH (it is on the site
    anyway) but still takes an album or a RELATED keyword. Raises
    ValueError for a bad target or id.
    """
    if not targets:
        raise ValueError('name at least one photo or folder')
    related_ids: list[str] = []
    # Taking a RELATED: mark off matches the text on the photo, whatever it
    # says: a mistyped or unknown code (lint W196) must be removable with the
    # command W196 names, so --remove checks nothing about the code.
    related_off = {_squash_keyword(f'{RELATED_KEYWORD_PREFIX}{raw}') for raw in related or []}
    for raw in ([] if remove else related or []):
        if not is_valid_id(raw) or id_type_of(raw) not in ('P', 'E', 'L'):
            raise ValueError(f'{raw!r} is not a person, event or place id (p-…, e-… or l-…)')
        related_ids.append(normalize_id(raw))
    if related_ids:
        known = _known_related_targets(archive_root)
        for rid in related_ids:
            if rid not in known:
                raise ValueError(f'{rid} is not a known person, event or place in the archive')
    album = ' '.join(album.split()) if album else None
    if album is not None and not album:
        raise ValueError('--album needs a name')

    status, _lag = photoindex_status(archive_root, fha_config)
    empty = {'status': status, 'plan': [], 'sources': [], 'unchanged': [], 'album_listed': None}
    if status in ('absent', 'unreadable'):
        return Result(ok=False, exit_code=EXIT_FAILURE, data=empty)

    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    conn.row_factory = sqlite3.Row
    try:
        if not _schema_is_usable(conn):
            return Result(ok=False, exit_code=EXIT_FAILURE,
                          data={**empty, 'status': _unusable_status(status)})
        try:
            paths: list[str] = []
            for raw in targets:
                for p in _publish_targets(conn, archive_root, fha_config, raw, recursive):
                    if p not in paths:
                        paths.append(p)
            filed = _filed_paths(archive_root)
            source_groups = {
                r['group_id'] for r in conn.execute(
                    "SELECT DISTINCT group_id FROM photos WHERE source_id IS NOT NULL "
                    "AND source_id != '' AND group_id IS NOT NULL")}
            plan, sources, unchanged = [], [], []
            for path in paths:
                row = conn.execute('SELECT group_id, source_id FROM photos WHERE path=?',
                                   (path,)).fetchone()
                is_source = (bool(row['source_id']) or (row['group_id'] in source_groups)
                             or _filed_group(conn, path, row['group_id'], filed))
                held = [r['keyword'] for r in conn.execute(
                    'SELECT keyword FROM photo_keywords WHERE path=?', (path,))]
                add: list[str] = []
                drop: list[str] = []
                if remove:
                    if album is None and not related_off:
                        drop = [k for k in held if is_publish_keyword(k)]
                    if album is not None:
                        drop += [k for k in held if album_keyword_name(k) is not None
                                 and album_name_key(album_keyword_name(k)) == album_name_key(album)]
                    if related_off:
                        drop += [k for k in held if is_related_keyword(k)
                                 and _squash_keyword(k) in related_off]
                else:
                    if is_source:
                        sources.append(path)
                    elif not any(is_publish_keyword(k) for k in held):
                        add.append(PUBLISH_KEYWORD)
                    if album is not None and not any(
                            album_keyword_name(k) is not None
                            and album_name_key(album_keyword_name(k)) == album_name_key(album)
                            for k in held):
                        add.append(f'{ALBUM_KEYWORD_PREFIX}{album}')
                    have = {related_keyword_target(k) for k in held}
                    add += [f'{RELATED_KEYWORD_PREFIX}{rid}' for rid in related_ids if rid not in have]
                if add or drop:
                    plan.append({'path': path, 'add': add, 'remove': drop})
                elif not (is_source and not remove and album is None and not related_ids):
                    unchanged.append(path)
            album_listed = None
            if album is not None and not remove:
                _mode, listed, _w = site_photo_settings(fha_config)
                album_listed = album_name_key(album) in {album_name_key(a) for a in listed}
            return Result(data={'status': status, 'plan': plan, 'sources': sources,
                                'unchanged': unchanged, 'album_listed': album_listed})
        except sqlite3.Error:
            return Result(ok=False, exit_code=EXIT_FAILURE, data={**empty, 'status': 'unreadable'})
    finally:
        conn.close()


def apply_publish(
    archive_root: Path, fha_config: dict, plan: list[dict],
    backup: OriginalBackup | None = None,
) -> Result:
    """
    Write a `run_publish_plan` plan into the photos (every keyword field,
    SPEC §20 rule 3, through the one keyword writer) and patch the catalog
    so the site sees the marks without a rescan. Each photo is written and
    cached on its own: one locked file never undoes the others. Same
    contract as `apply_tag_person` for a cache failure after files changed.
    """
    if is_working_copy(archive_root):
        return Result(
            ok=True, exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'written': [], 'failed': []},
        ).add('warning',
              'photoindex publish is not available in working-copy mode - the photo '
              'files are on the main machine. Run this command there.')
    if not plan:
        return Result(data={'written': [], 'failed': []})
    if backup is None:
        backup = OriginalBackup(archive_root, fha_config)
        backup.announce()
    written: list[str] = []
    failed: list[tuple[str, str]] = []
    abs_by_path: dict[str, Path] = {}
    conn = sqlite3.connect(str(archive_root / '.cache' / 'photos.sqlite'))
    try:
        try:
            for item in plan:
                path = item['path']
                abs_path = resolve_path(path, fha_config, archive_root)
                abs_by_path[path] = abs_path
                error = write_embedded_keywords(
                    abs_path, add=item['add'], remove=item['remove'],
                    backup=backup, command='fha photoindex publish')
                if error is not None:
                    failed.append((path, error))
                    continue
                written.append(path)
                for kw in item['remove']:
                    conn.execute('DELETE FROM photo_keywords WHERE path=? AND keyword=?', (path, kw))
                for kw in item['add']:
                    conn.execute(
                        'INSERT INTO photo_keywords(path, keyword) SELECT ?, ? WHERE NOT EXISTS '
                        '(SELECT 1 FROM photo_keywords WHERE path=? AND keyword=?)',
                        (path, kw, path, kw))
            if written:
                _refresh_photo_fts_keywords(conn, written)
            conn.commit()
        except sqlite3.Error as e:
            done = ', '.join(written) if written else 'none'
            raise RuntimeError(
                f'photo cache update failed after writing keywords to: {done} ({e})') from e
    finally:
        conn.close()
    if written:
        # The files' bytes changed; record their new times so the catalog
        # does not read as out of date because of this command (#48).
        updates: dict[str, float] = {}
        for path in written:
            try:
                updates[path] = abs_by_path[path].stat().st_mtime
            except OSError:
                pass
        if updates:
            update_path_manifest(photoindex_manifest_path(archive_root), updates)
    result = Result(ok=(not failed), exit_code=(EXIT_FAILURE if failed else EXIT_CLEAN),
                    data={'written': written, 'failed': failed}, changed=list(written))
    return _add_backup_messages(result, backup)


def _cmd_publish(args: argparse.Namespace, confirm=None) -> int:
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved
    if is_working_copy(archive_root):
        print('photoindex publish is not available in working-copy mode - the photo '
              'files are on the main machine. Run this command there.', file=sys.stderr)
        return EXIT_CLEAN
    remove = bool(getattr(args, 'remove', False))
    try:
        plan = run_publish_plan(
            archive_root, fha_config, list(getattr(args, 'targets', None) or []),
            album=getattr(args, 'album', None), related=getattr(args, 'related', None) or [],
            remove=remove, recursive=bool(getattr(args, 'recursive', False)))
    except ValueError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        plan['status'], require_fresh=True, archive_root=archive_root, fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    if plan['sources']:
        print(f"{len(plan['sources'])} photo(s) are sources, which the family site shows "
              "already, so they get no PUBLISH mark:")
        for path in plan['sources']:
            print(f'  {path}')
    if plan['unchanged']:
        print(f"{len(plan['unchanged'])} photo(s) already "
              + ('have none of these marks:' if remove else 'carry these marks:'))
        for path in plan['unchanged']:
            print(f'  {path}')
    items = plan['plan']
    if not items:
        print('Nothing to change.')
        return EXIT_CLEAN
    verb = 'take marks off' if remove else 'mark'
    print(f'Will {verb} {len(items)} photo(s):')
    for item in items:
        change = ', '.join([f'+ {k}' for k in item['add']] + [f'- {k}' for k in item['remove']])
        print(f"  {item['path']}  ({change})")
    if plan['album_listed'] is False:
        print(f"\nNote: the album is not in fha.yaml `site: albums:` yet, so the family "
              f"site will not show it as an album until you add it there.")

    backup = OriginalBackup(archive_root, fha_config)
    backup.announce()
    _print_backup_messages(backup)

    if getattr(args, 'dry_run', False):
        print('\n(dry-run: no changes written)')
        return EXIT_CLEAN
    ask = confirm or _confirm_write
    if not ask('\nWrite these marks into the photos? [y/N] '):
        print('Aborted - no changes written.')
        return EXIT_CLEAN
    try:
        result = apply_publish(archive_root, fha_config, items, backup=backup)
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    _print_backup_messages(result)
    if result['failed']:
        print(f"Changed {len(result['written'])} photo(s); {len(result['failed'])} failed:",
              file=sys.stderr)
        for path, error in result['failed']:
            print(f'  {path}: {error}', file=sys.stderr)
        return EXIT_FAILURE
    print(f"Changed {len(result['written'])} photo(s).")
    return EXIT_CLEAN


def _confirm_write(prompt: str) -> bool:
    """
    The default [y/N] confirmation for set-summary's live write path.

    A module-level callable (rather than an inline input()) so tests and
    headless harnesses can inject an answer - the same injectable-confirm
    seam as `fha places geocode`. EOF (a closed stdin, a piped run) declines:
    an original-file write must never proceed on a missing answer.
    """
    try:
        return input(prompt).strip().lower() == 'y'
    except EOFError:
        return False


def _one_line(text: str | None) -> str:
    """Collapse a comment to one displayable line for the preview (display only)."""
    if not text:
        return '(none)'
    return ' '.join(text.split())


def _cmd_set_summary(args: argparse.Namespace, confirm=None) -> int:
    if confirm is None:
        confirm = _confirm_write
    resolved = _resolve_root_and_config(args)
    if isinstance(resolved, int):
        return resolved
    archive_root, fha_config = resolved

    if is_working_copy(archive_root):
        print(
            'photoindex set-summary is not available in working-copy mode - '
            'the photo files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    try:
        plan = run_set_summary_plan(
            archive_root, fha_config, getattr(args, 'text', ''),
            path=getattr(args, 'path', None),
            group=getattr(args, 'group', None),
            append=getattr(args, 'append', False),
        )
    except (ValueError, RuntimeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    exit_code = _print_photoindex_status(
        plan['status'], require_fresh=True, archive_root=archive_root,
        fha_config=fha_config)
    if exit_code is not None:
        return exit_code

    for path, error in plan['failed']:
        print(
            f'WARNING: could not read the current comment on {path} ({error}) - '
            'this file will be skipped.',
            file=sys.stderr,
        )

    rows = plan['plan']
    if not rows:
        print('No photos to update.', file=sys.stderr)
        return EXIT_FAILURE if plan['failed'] else EXIT_CLEAN

    print(f'Will update the summary on {len(rows)} photo(s):')
    for row in rows:
        print(f"  {row['path']}")
        print(f"    now:  {_one_line(row['old'])}")
        print(f"    new:  {_one_line(row['new'])}")
        if row['preserved_human']:
            print('    (the existing human-written text is kept; the AI summary is added below it)')

    # Announced before the prompt, for the reason given in _cmd_tag_person.
    backup = OriginalBackup(archive_root, fha_config)
    backup.announce()
    _print_backup_messages(backup)

    if getattr(args, 'dry_run', False):
        print('\n(dry-run: no changes written)')
        return EXIT_FAILURE if plan['failed'] else EXIT_CLEAN

    if not confirm('\nWrite these summaries? [y/N] '):
        print('Aborted - no changes written.')
        return EXIT_CLEAN

    try:
        result = run_set_summary(
            archive_root, fha_config, plan['text'],
            [row['path'] for row in rows], append=plan['append'], backup=backup,
        )
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _print_backup_messages(result)
    if result['preserved_human']:
        print(
            'Kept the human-written text on: ' + ', '.join(result['preserved_human'])
        )
    if result['failed'] or plan['failed']:
        print(
            f"Updated {len(result['written'])} photo(s); "
            f"{len(result['failed']) + len(plan['failed'])} failed:",
            file=sys.stderr,
        )
        for path, error in plan['failed'] + list(result['failed']):
            print(f'  {path}: {error}', file=sys.stderr)
        return EXIT_FAILURE

    print(f"Updated {len(result['written'])} photo(s).")
    return EXIT_CLEAN


# ── Standalone ────────────────────────────────────────────────────────────

def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha photoindex',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_photoindex_args(parser)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
