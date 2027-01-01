#!/usr/bin/env python3
"""
lint.py - fha lint: verify the archive against the spec.

  fha lint [--root PATH]             Walk and check the archive; report-only
  fha lint --with-exif               Also verify embedded SOURCE: keywords, and stray
                                     documents-root person keywords (W131) (slow)
  fha lint --json                    Machine-readable JSON output
  fha lint --changed [REF]           Report only on files changed since git REF
                                     (default HEAD) and the records they link to
  fha lint --timings                 Print seconds per group of checks (stderr)
  fha lint --format-check            Check formatting without fixing
  fha lint --format-write            Apply the formatter: key order, lowercase IDs, value first, blank lines, section order
  fha lint --mint-stubs              Create missing person stubs (E005 set)
  fha lint --spawn-questions         Append questions for E009 contradictions
  fha lint --fix-ids                 Complete hand-authored id-less records AND
                                     id-less claims (mint, rename, alias, stamp);
                                     template placeholder ids (P-__________)
                                     count as missing and are replaced in place
  fha lint --fix-reciprocal          Add the missing mirror edge for each W116
  fha lint --fix-applied             Add the entry each W115 says an accepted claim
                                     is missing from an opted-in relationships: list
  fha lint --fix-duplicates          Remove the bare duplicate entry each W160 names
  fha lint --fix-surnames            Record the surname: each W138 file name implies
  fha lint --fix-aliases             Bring each W111 record's aliases: into step

Exit codes: 0 = clean, 1 = warnings only, 2 = errors, 3 = tool failure.
SPEC §16, TOOLING §3.

HOW IT WORKS - TWO PASSES, NO PRIOR INDEX
------------------------------------------
Lint is fully self-contained: it does NOT require `fha index` to have run.
It builds its own in-memory Registry on the first pass, then runs cross-file
checks on the second pass once the full picture is available.

Pass 1 - walk and collect  (_walk_archive):
  Read every person and source file; register IDs, claims, token references,
  and metadata.  File-level checks fire here - the ones that don't need to see
  the rest of the archive: bad IDs, missing required fields, malformed EDTF
  dates, duplicate claim IDs within a source.

Pass 2 - cross-file checks  (_cross_file_checks):
  With the complete Registry in hand, check things that require the whole
  picture: orphan token references, duplicate record IDs, summary-block drift
  against accepted claims, vitals gaps for curated persons, merged-person
  references, and reverse asset inventory.

WHY IN-MEMORY, NOT THE SQLITE INDEX
  The SQLite index may not exist, or may be stale.  Lint is the source of
  truth - the index must match what lint accepts, never the other way around.
  Building a fresh Registry per run ensures lint is always consistent with
  what's actually on disk.
"""

from __future__ import annotations

import argparse
import datetime
import json
import marshal
import os
import posixpath
import contextlib
import io
import re
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    one_record_two_sites,             # W162's rule, shared with fha compare and fha process
    without_page,
    split_book_volumes,                # W223
    RECORD_SITE_NAMES,
    PERSON_FRONTMATTER_KEY_ORDER,
    SOURCE_FRONTMATTER_KEY_ORDER,
    one_person_problems,              # W163-W165: dates that cannot all be true
    family_problems,                  # W166-W170: the same, across a family
    ParentEdge,
    PARENTAGE_CLAIM_TYPES,
    LIVING_CUTOFF_YEARS,              # W173: probably not living
    role_sex_conflicts,               # W171: a role word against `sex:`
    calendar_gap_of,                  # W172: a date inside a calendar gap
    calendar_conversion_shown,        # W172: the claim shows it was converted
    PLAUSIBLE_MIN_PARENT_AGE,
    born_by_estimate,
    claim_date_range,
    lived_claims_from_claims,
    plausibility_input_from_claims,
    plausibility_message,
    sqlite_readonly_uri,
    record_collection_index,
    site_data_reader,
    source_site_record,
    RECIPROCAL_RELATIONSHIP_TYPE,     # relationships: entries an accepted claim owes (SPEC §9)
    RELATIONSHIP_ENTRY_ROLES,
    add_relationship_entry,
    append_relationship_entry,
    claim_backs_relationship_entry,
    claim_owed_relationship_entries,
    claim_parentage_pids,
    claim_pids_in_role,
    claim_relationship_entry_type,
    claim_relationship_nature,
    claim_all_roles_by_person,
    claim_persons_with_roles,
    claim_role_pids,
    claim_spouse_pids,
    format_relationship_entry,
    plan_relationship_entries,
    relationship_entry_applies,
    relationship_entry_nature,
    relationship_plan_lines,
    RETIRED_NEEDS_REVIEW,
    claim_status,
    claim_fields_cut_by_hash,
    PERSON_FREE_TEXT_FIELDS,
    PLACE_FREE_TEXT_FIELDS,
    SOURCE_FREE_TEXT_FIELDS,
    INBOX_NOTES_FREE_TEXT_FIELDS,
    source_needs_details,
    INBOX_PROCESSED_DIRNAME,
    text_fields_cut_by_hash,
    claim_is_parked,
    file_name_surname_mismatch,
    MERGE_NOTE_FIELD,
    merge_note_problem,
    merge_pointer,
    merge_survivor_map,
    SurvivorAliasMap,
    through_survivors,
    person_surname,
    set_surname_line,
    recorded_surname,
    stub_slug_name,
    name_words,
    person_name_slot,
    fold_accents,
    configure_utf8_stdout,
    CLAIMS_RE,
    CLAIM_ROLE_SYNONYMS,   # SPEC §8.3's two role lists, re-exported so the
    CLAIM_ROLE_WORDS,      # tests check lint's view of them against SPEC
    CLAIM_TYPES,
    COMPANION_KINDS,
    CROCKFORD_ALPHA,
    DEATH_CLAIM_TYPES,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FRONT_RE,
    ID_RE,
    LEVEL_TO_SEVERITY,
    PENDING_REBUILD_DAMAGED,
    PENDING_REBUILD_PRIVACY,
    PENDING_REBUILD_URGENT_AT,
    PENDING_REBUILD_WARN_AT,
    PROVISIONAL_VITAL_FIELDS,
    SIGNIFICANCE,
    SOURCE_TYPES,
    EVIDENCE_VALUES,
    INFORMATION_VALUES,
    PERSON_SEX_VALUES,
    SOURCE_CLASS_VALUES,
    mint_ids,
    external_pages,                # W109: a person's `external_duplicates:` (SPEC A.7)
    external_reviewed_days,         # W109: a person's `external_reviewed:` (SPEC A.7)
    extract_link_tokens,
    extract_tokens,
    VITAL_TYPES,
    Finding,
    Result,
    alias_clashes,
    build_alias_map,
    claim_item_key_indent,
    claims_edit_problem,
    contradiction_question_heading,
    claim_death_reading,
    death_reading_why,
    claim_dates_rule_out,           # W178: an event's date against its claims' dates
    dates_are_two_events,           # W174: two dates that cannot be one event (fha compare's rule)
    PlaceReader,                    # W178: the registry, read once for every event,
    claim_places_rule_out,          # W178: an event's place against its claims' places
    read_events,                    # W175-W181: event records (SPEC §15a), one shared reader
    RECORDS_TO_GET_REL,             # W182: notes/records-to-get.md (SPEC §17d)
    read_records_to_get,
    records_to_get_path,
    NARRATIVES_REL,                 # W191: notes/narratives/ (SPEC §17e)
    narrative_paths, read_narrative,
    public_prose, public_prose_sections, narrative_is_restricted, load_site_module,
    home_moved_section_links, home_moved_section_message,
    GeneratedRegionStamps, generated_region_edit_message,  # W201 (#623)
    site_photo_settings, album_name_key, album_keyword_name, is_publish_keyword,
    is_related_keyword, related_keyword_target,
    read_household,                 # W192: a census source's ## Household block (SPEC §14)
    newspaper_name,                 # W193: a source's `newspaper:` (SPEC §14)
    source_display_title, source_display_note,  # W193: a source's reader title and note
    source_copy_of,                 # W215: a source's `copy_of:` (SPEC Appendix A.6)
    source_named_as, identified_by_near_miss,   # W216: a source's `named_as:` (SPEC §14)
    read_set_aside, set_aside_words, walk_documents,  # W217: set-aside records (SPEC §9)
    id_mentions, ids_re,
    unfinished_set_aside_text, unfinished_set_asides,  # E022: a set-aside cut off part way
    lost_source_words, source_id_held,  # W218: a file with the id of a source that is not there
    leftover_words, photo_of_exiftool_tmp,  # W219: what exiftool left beside a photo or document
    is_generated_text,
    SET_ASIDE_DIR,
    DOCUMENTS_SET_ASIDE_DIR,
    HOME_SECTIONS,                  # E010: the parts of `site: home: headings:`
    site_setting_hint, site_setting_unknown_keys,
    read_page_sections, PAGE_SECTIONS,  # W203: a person's `page_sections:` (SPEC §9)
    TEXT,                           # W157: the free-text marker for text_fields_cut_by_hash
    source_original_problem,        # W182: a source `original:` the tools cannot read
    source_documents_layout,        # W183, W184: SPEC §12.1's rule, the one reorganize moves by
    DOCUMENTS_TYPE_FOLDERS,
    resolve_event_links, resolve_event_ref,
    event_schema_problems,
    EVENT_SUBJECT_KINDS,
    SUBJECTS_NONE,
    apply_private_fence,
    private_fence_problems,
    edtf_bounds, edtf_bounds_strict,
    file_entry_is_searched_copy,
    file_entry_is_page_copy,
    files_carry_searchable_text,
    unsaved_image_checker,
    finding_to_message,
    bracket_given_name,
    is_genetic_parent_subtype,
    nonbirth_bracket_label,
    normalize_living,
    person_public_variants,
    merge_aliases_into_frontmatter,
    person_alias_mirror,
    person_other_name_entries, person_restricted_names,
    name_items,
    person_other_name_entries,
    parse_place_coords,
    publication_marker,
    same_name_key,
    person_name_key,
    is_placeholder_name,
    alias_entry_key,
    sync_person_aliases,
    yaml_alias_entry,
    reconcile_bracket_entries,
    parentage_parties,
    photo_alias_is_ignored,
    photos_ignore_matcher,
    photos_ignore_patterns,
    pending_rebuild_logs,
    pending_rebuild_path,
    pending_rebuild_read,
    INDEX_PENDING_TARGET,
    photo_reconcile_route,
    role_meaning,
    role_near_miss,
    resolve_claim_persons_with_roles,
    spouse_extended_base,
    spouse_parties,
    vital_subjects,
    event_role_gaps,      # E021/W147: an event claim naming several people says whose event it is
    VITAL_SUBJECT_ROLES,
    roles_by_person,
    extract_token_ids,
    cited_source_ids,
    extract_wikilinks,
    link_field_refs,
    resolve_ref,
    alias_key_text,
    strip_link_wrapper,
    is_merged_meta,
    strip_generated_region,   # cut the generated summary region out before E013 reads
    SUMMARY_REGION,
    relationship_entry_claim_ids,   # an entry's claims: list (SPEC §9)
    frontmatter_edit_problem,       # re-parse a rewritten header before saving it
    relationship_entry_hypothesis,  # an entry's hypothesis: h-… link (SPEC §9)
    relationship_entry_is_guess,    # status: hypothesis (SPEC §9)
    relationship_tie_key,           # (person, role, nature) an entry records
    claimless_duplicate_entries,    # W160: a bare entry beside a sourced twin
    sourced_duplicate_entries,      # W160: a second sourced entry for one tie
    drop_claimless_duplicates,      # --fix-duplicates: drop the ones holding no owner text
    subtype_misuse,                 # W158: a role, record or kinship word as subtype
    relationship_sides_missing,  # W159: does the index derive any edge from it
    optional_scalar,                # a subtype as the index stores it
    relationship_claims_value,      # the claims: ["[[c-…]]"] value tools write
    collapse_relationship_entries,  # one entry per person and role after a write
    carries_person_record_fields,
    fmt_id_display,
    format_edtf_error,
    format_roots_orphan_warning,
    format_source_type_error,
    format_w120_message,
    id_type_of,
    humanize_edtf,
    is_catalogued_photo_name,
    PHOTO_EXTENSIONS,
    is_fixture_path,
    is_person_file_kind,
    is_template_file,
    is_working_copy,
    is_valid_edtf,
    files_entry_is_main,
    flag_true,
    is_valid_id,
    read_keyword_rows,
    keyword_values_from_row,
    FhaConfigError,
    load_fha_yaml,
    normalize_date,
    normalize_id,
    parse_question_blocks,
    identity_open_vitals,
    question_priority,
    parse_filename,
    read_places_registry,
    place_kind_key,
    place_kind_words,
    is_place_page,
    place_frontmatter_lines,
    place_note_stem,
    place_page_files,
    place_page_id,
    place_page_prose_lines,
    is_owned_place_note,
    parse_frontmatter_strict,
    read_ahead,
    read_record,
    read_text_exact,
    read_text_or_report,
    frontmatter_fence_span,
    reapply_newline,
    resolve_path,
    check_transcript_markers,
    source_text_files,
    split_transcript_notes,
    private_fence_spans,
    resolve_root_arg,
    resolve_root_generation,
    root_generation_seed_position,
    roots_change_orphans,
    sex_slot_is_defaulted,
    shell_quote,
    fha_launcher,
    needs_powershell_quote,
    undecodable_file_recorder,
    unreadable_dir_recorder,
    walk_files,
    LINK_RECORD_DIRS,
    LinkWriter,
    plan_rename_links,
    rename_link_writer,
    rename_links_message,
    write_rename_links,
    rename_links_stuck,
    convert_written_links,
    link_mode,
    link_mode_setting,
    rewrite_record_links_to_stems,
    write_text_exact_atomic,
    yaml_inline,
    safe_load_yaml,
)
from _lib import add_no_wait_argument, heavy_command  # one long run at a time
import site_own_pages  # the owner's own pages on the site
import last_check   # what a whole check found, kept for the report and doctor

import yaml

configure_utf8_stdout()

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  Data model
#    Registry                    - in-memory snapshot of one lint pass
#
#  Constants / small helpers
#    _SOURCE_FILENAME_RE         - grammar check for source filenames (SPEC §13)
#    _PERSON_FILENAME_RE         - grammar check for person filenames (SPEC §13)
#    _is_placeholder_id          - template placeholder id (P-__________) = MISSING
#    REQUIRED_*_FIELDS           - required frontmatter keys per record type
#    _normalize_alias_path       - backslash→slash normalisation for path comparison
#    _mapped_root, _path_to_alias - resolve fha.yaml alias roots to absolute paths
#    _resolved_within_asset_roots - E011 containment: is a resolved files: path
#                                   actually under documents/ or photos/?
#    _is_generated_file / _never_mintable - GENERATED views + READMEs are never records
#    _resolve_person_ref         - one persons:/roles: ref → P-id (alias map first)
#    _claim_person_ids           - resolved P-ids from a claim's persons: field
#    _id_near_miss               - a ref that LOOKS like a mistyped record code
#    _parse_summary_block        - parse **Born/Died/…:** lines from a profile body
#    _edtf_gloss                 - plain-language gloss for a canonical EDTF value
#    _check_date_value           - forgiving date check: valid/loose-W109/broken-E014
#    _collect_token_refs         - scan a text block for [ID] tokens → registry
#    _hypothesis_definitions     - h-ids defined by question entries (SPEC §17b)
#    _question_blocks            - split a questions.md into per-heading blocks
#    _w122_message               - W122: filename says generated page, content says person
#    _person_label               - `Ada Hartley (P-…)` for findings; ID alone if nameless
#
#  Pass 1 - walk and collect
#    _walk_archive               - top-level coordinator; calls the _process_* functions
#    _process_person_file        - index one person file + file-level checks
#                                   (returns the record it read; content decides the kind)
#    _process_source_file        - index one source file + file-level checks + claims
#    _check_inbox_notes          - W157 on the inbox's waiting notes files
#
#  Bracket / Ahnentafel checks (W103, W110, W119, W120, W127, W129)
#    _build_parent_edge_claims   - parent → {child → ParentEdge} from the accepted,
#                                   non-negated relationship/birth claims the indexer
#                                   derives parent edges from (lint's twin of it),
#                                   keeping the claim ids behind each tie
#    _build_child_edges          - parent → {child → {nature,…}}: its projection
#    _build_children_of          - parent → {children}; genetic_only filters numbering
#    _check_bracket_lists        - W103: stale bracket lists + missing `+ spouse` half
#    _build_ahnentafel_lint      - BFS from root_person using in-memory registry;
#                                   root_position seeds it at #1 ('self') or #2
#                                   ('children' - root_generation:, issue #72)
#    _check_ahnentafel_placement - W110: person file in wrong Ahnentafel folder;
#                                   also emits W127 (root_person anchored a generation
#                                   too high - silent when root_generation: children
#                                   says that is deliberate), W120 (slot defaulted,
#                                   sex: unrecorded), and W129 (root_generation: is
#                                   set to neither self nor children)
#    _check_direct_line_stubs    - W119: direct-line ancestor still filed as a stub
#                                   (report-only lead; brackets --fix-promote applies)
#
#  Relationship reconciliation (W115, W116, W160)
#    _check_claimless_duplicates : W160: an entry citing no evidence beside a sourced twin
#    _kin_claims_by_person       : accepted kin claims per person, read once (reverse W115)
#    _check_relationships_reconciliation - sourced relationships: entry vs claim
#    _check_reciprocity          - W116: a sourced edge unmirrored on the other person
#    _claim_by_id / _role_pids / _claim_backs_edge - claim lookup + role matching
#
#  Pass 2 - cross-file checks
#    _cross_file_checks          - top-level coordinator for all cross-file rules
#    _check_summary_line         - E013/W104: one **Label:** segment vs accepted claims
#    _has_question_for           - E009: co-occurrence check across question blocks
#    _get_person_accepted_claims - build accepted-claim list for one person
#    _check_reverse_inventory    - E011: document files vs source inventory lists
#    _check_embedded_source_keywords - E012: exiftool SOURCE: keyword vs inventory;
#                                   also runs W131 off the same exiftool pass
#    _run_exiftool_keyword_rows  - ONE exiftool keyword read (_lib.read_keyword_rows) over
#                                   one batch of files (monkeypatchable seam,
#                                   mirrors photoindex.py's own _run_exiftool -
#                                   tools never import tools)
#    _read_exif_keywords         - batches paths through _run_exiftool_keyword_rows
#                                   and reduces each batch immediately: a SOURCE:
#                                   S-id set for EVERY file (E011/E012), full raw
#                                   Keywords/Subject values kept only for
#                                   documents-root paths (W131's own scope) - never
#                                   accumulates a whole scan's rows before reducing
#    _read_source_keywords       - _read_exif_keywords's SOURCE:-id map alone,
#                                   kept as its own entry point for API stability
#    _check_stray_person_keywords - W131: documents-root keyword naming a known
#                                   person absent from the source's own people: list
#    _check_generated_headers    - W105: hand-edits below a GENERATED header
#    _check_obsidian_links      - W161: with links: obsidian, links Obsidian cannot
#                                   follow (an ID target or a stale file name), or
#                                   an unknown links: value in fha.yaml
#    _link_writer_for            - the run's _lib.LinkWriter, built from the registry
#    _check_readme_age           - W108: README.md older than SPEC.md
#    _check_agent_drift          - E018: deprecated commands in AGENTS.md
#    _check_same_record_two_sites : W162: two sources that are one record saved
#                                   from two sites (record_collections.json)
#    _check_untranscribed_evidence - W124: accepted claims on evidence the
#                                   archive holds no words for (no transcript)
#    _check_transcript_markers   - W209: a transcript's draft marker the family site would
#                                   read as damaged and leave the whole transcription off for
#    _transcript_notes_outside_heading - W211: working notes (a notes-like last
#                                   section, a claim id) the site prints as the record's words
#    _check_range_start_dates    - W212: a source dated the first year of a year range in
#                                   its own title (the collection's start, not the record's)
#    _check_newspaper_citations  - W213: a newspaper source whose `citation:` leaves out the
#                                   paper, the date or a page its Notes hold (#858)
#    _check_namesake_deaths      - W214: an accepted death or burial dated as the death of
#                                   another person with the same name
#    _check_private_fences       - W210: a private fence line missing its `-->`, or a
#                                   closing fence line with no fence open (#827)
#    _check_evidence_paths      - W137: a claim/prose cites a photos- or documents-
#                                   root file by path that no source owns (#249)
#    _check_died_but_living      - W136: an accepted death/burial for a person still
#                                   treated as living (living: unknown or true)
#    _check_role_sex, _check_calendar_gaps - W171 a role against sex:, W172 a date in a calendar gap
#    _check_corroboration_dates  - W174: claims linked by corroborates: whose dates
#                                   cannot be one event
#    _check_events               - W175-W181: event records (SPEC §15a): form, links
#                                   to nothing, a claim on two events, stored date/
#                                   place vs claims, subjects: none on a wedding,
#                                   a private name typed unlinked, a by-request link
#    _check_records_to_get       - W182: a notes/records-to-get.md line the tools
#                                   cannot read (no person, no heading, a stamp
#                                   with no date)
#    _check_home_links           - W200: notes/home.md links a homepage section
#                                  that is now a page of its own
#    _check_hand_edited_regions  - W201: a GENERATED region changed by hand since
#                                  the tools last wrote it (the refresh rewrites it)
#    _check_config_shapes        - E010: a setting in fha.yaml that holds the wrong kind of thing
#    _check_site_settings        - W206: a `site:` setting in fha.yaml the build does not read
#    _check_site_hide            - W207: a record's `site: hide:` the build cannot use
#    _check_own_style_rules      - W208: a rule in the owner's own CSS that matches nothing
#    _check_place_kinds          - W202: a place kind: not on the list (built-in
#                                  words plus fha.yaml place_kinds:)
#    _check_site_photo_marks     - W194-W197: a photo marked for the family site with
#                                  no home, an unused site album, a bad RELATED: code,
#                                  a hand-picked photo RELATED: to a living person
#    _check_page_sections        - W203: a person's page_sections: names a section
#                                  the site does not know, or is not a line or list
#    _check_story_records        - W191-W193: a narrative (SPEC §17e) or a census
#                                   ## Household block (§14) the tools cannot read,
#                                   or linking nothing; a summary: or series: that
#                                   is not one line of text; a source's
#                                   display_title: or display_note: the site cannot show
#    _check_source_copies        - W215: a source's copy_of: naming no source, itself,
#                                   or written on both sides (Appendix A.6)
#    _check_named_as             - W216: a source's named_as: the tools cannot read, or
#                                   naming someone not in the archive or not on the source
#    _check_unfinished_set_aside - E022: a `fha set-aside --apply` run cut off part way
#                                   (its journal still there); `--resume-undo` puts it back
#    _check_set_aside_references - W217: a record that still names someone or something
#                                   the owner set aside (SPEC §9), never E004/E005
#    _check_files_of_no_source   - W218: a photo or document that carries the id of a
#                                   source that is not there (a filing cut short, a lost record)
#    _left_by_exiftool           - W219: the second file beside a photo or document whose
#                                   last change was cut off, which is no page of anything
#    _check_own_site_pages       - W220-W222: the owner's own site pages (SPEC §12.5):
#                                   an entry that cannot be used, a shared page that
#                                   names someone the shared site keeps private, links
#                                   that lead nowhere on it
#    _check_name_marked_private  - W185: a person's name: is the text the record
#                                   marks private in another name field
#    _check_question_priority    - W190: a question's priority: that is not
#                                   high, normal or low
#    _check_place_pages          - W186-W189: place pages (SPEC §15) out of step
#                                   with places.yaml: two for one place, a place
#                                   gone, a title unlike the name, stale aliases:
#    _check_source_folders       - W183/W184: one summary each for sources whose
#                                   documents `fha reorganize` would move (loose
#                                   multi-file sources; files left in another
#                                   type's folder), from _source_folder_drift
#    _check_dates_that_cannot_be_true - W163-W170: one person's own dates, and a
#                                   family's, that cannot all be true (_lib's
#                                   plausibility engine)
#    _plausibility_input         - the registry's accepted claims as that engine's
#                                   input, built once per run and kept on the registry
#    _claim_ref                  - `c-… (sources/…/file.md)` for a finding's message
#    _check_roots_change         - W121: a roots: change orphaned filed assets
#                                   (runs first; the E011 fallout follows it)
#    _check_unreadable_dirs      - W123: a record folder this lint could not open
#                                   (runs last; the caveat on everything above)
#    _check_undecodable_files    - W128: a file this lint could not read as UTF-8
#                                   (additive: once in _run_lint_core so every
#                                    caller reports it, again after the format
#                                    pass - see its docstring)
#
#  Format checks / fix modes
#    format_record_text          - the formatter: key order, ID case, value first, blank lines, section order
#    _check_format               - W109: what --format-write would change (read-only)
#    _fix_format                 - apply conservative format fixes
#    _file_newline               - the file's own newline style, for inserted lines
#                                   (byte-preserving IO itself is _lib's
#                                    read_text_exact / write_text_exact_atomic)
#    _wrap_unfenced_claims / _fix_claims_fence - verified ```yaml wrap for W114
#    _fix_mint_ids               - complete id-less records: mint + rename + alias
#    _claim_id_missing           - absent/blank/placeholder claim id = mintable
#    _fix_mint_claim_ids         - complete id-less claims: mint id, stamp reviewed
#    _claim_item_spans           - split the claims YAML into per-item spans
#    _fix_mint_stubs             - create stubs for the E005 set (--mint-stubs)
#    _e009_question_heading      - value:-quoting question heading for one spawn (#55)
#    _fix_spawn_questions        - append question entries for E009 set (--spawn-questions)
#    _fix_reciprocal             - append missing mirror edges for the W116 set (--fix-reciprocal)
#    _fix_applied                : write the entries accepted claims owe for the W115 set (--fix-applied)
#    _fix_duplicates             : drop the bare W160 entries, never one holding owner text (--fix-duplicates)
#    _check_file_name_surnames   - W138: the file name sorts under a surname the record does not read
#    _fix_surnames               - write the surname: line W138 suggests (--fix-surnames)
#    _fix_aliases                : bring W111 records' aliases: into step (--fix-aliases)
#
#  Main entry / CLI
#    _git_changed_files          : files differing from a git ref, plus new ones (--changed)
#    _texts_at_ref               : those files' text at the ref, in one git call (removed IDs)
#    _changed_scope / _in_changed_scope: the files a --changed report keeps
#                                   (changed ones and the records they link to or from)
#    _UnchangedRecords           : records of files unchanged since the ref, kept
#                                   in .cache under their blob id (--changed)
#    whole_check                 : the core passes over everything, kept for `fha report`
#    run_lint                    - orchestrates both passes; returns a Result
#    _cmd_lint                   - render a lint Result (human text or --json) → exit code
#    register                    - attach 'lint' to the main fha parser
#    _run_lint                   - argparse → run_lint → _cmd_lint bridge
#    _standalone_main            - for `python tools/lint.py` direct invocation
#
# ─────────────────────────────────────────────────────────────────────────────


# ── Registry built during a lint run ─────────────────────────────────────────

class Registry:
    """
    In-memory snapshot of everything found in one lint pass.

    Populated entirely by Pass 1 (_walk_archive).  Read by Pass 2
    (_cross_file_checks) once every file has been processed.

    Lint builds its own Registry rather than reading the SQLite index so it
    can run without `fha index` having been run, and so lint is always
    consistent with what's on disk rather than with a potentially stale cache.
    """

    def __init__(self, archive_root: Path, fha_config: dict):
        self.archive_root = archive_root
        self.fha_config = fha_config
        self.is_fixture = is_fixture_path(archive_root)
        self.is_working_copy = is_working_copy(archive_root)
        # How `fha reconcile` could find a moved photo here, worked out on the
        # first missing photos-root entry (see _photo_heal_route): None until
        # then, so a lint run with nothing missing never walks the photos root.
        self.photo_heal_route: str | None = None

        # id → list of paths where that id appears as THE record id (frontmatter)
        self.person_profile_paths: dict[str, list[Path]] = {}   # P-id → [profile paths]
        self.person_companion_paths: dict[str, list[Path]] = {}  # P-id → [companion paths]
        self.source_paths: dict[str, Path] = {}   # S-id → path
        self.claim_ids: dict[str, str] = {}        # C-id → source S-id
        self.place_ids: set[str] = set()           # L-ids
        # L-id -> the place it sits `within` (places.yaml), for W178's
        # "Fairview is in Kansas" reading of an event's stored place.
        self.place_within: dict[str, str] = {}
        # lowercased place name or alt_name -> the L-ids that carry it, so
        # an event's `place: "[[Fairview]]"` resolves as the index reads it.
        self.place_names: dict[str, set[str]] = {}
        # L-id -> its places.yaml row, for the place page checks (W186-W189).
        self.place_rows: dict[str, dict] = {}
        # Every place page in places/ (SPEC §15), with its text as read.
        self.place_pages: list[tuple[Path, str]] = []
        self.hypothesis_ids: set[str] = set()      # H-ids
        # Event records (SPEC §15a), every file under events/ as
        # `_lib.read_event` read it, readable or not; and E-id -> the files
        # that carry it (two files with one e-id is W175).
        self.events: list = []
        self.event_paths: dict[str, list[Path]] = {}
        # h-id -> every file that DEFINES it, once per definition (W146)
        self.hypothesis_def_paths: dict[str, list[Path]] = {}

        # id → path (for any type, first seen)
        self.all_record_ids: dict[str, Path] = {}

        # Claims by source: {S-id: [claim_dict, ...]}
        self.source_claims: dict[str, list[dict]] = {}

        # Persons: {P-id: meta_dict}
        self.person_meta: dict[str, dict] = {}

        # Person profile bodies: {P-id: body_text} - read once during the walk so
        # the needs-sourcing backlog can scan for `(TODO: import source)` prose
        # without re-reading every file.
        self.person_bodies: dict[str, str] = {}
        # Each profile's own body, by its file: for the checks that must not
        # see a companion's text, without opening the profile again.
        self.profile_bodies: dict[Path, str] = {}

        # Source files whose `## Claims` content was read UNfenced (a human forgot
        # the ```yaml fence): {S-id: path}. `fha lint --fix-claims-fence` wraps them.
        self.unfenced_claim_sources: dict[str, Path] = {}

        # Hand-authored records with NO id: and a filename lacking the `_{ID}`
        # suffix - a valid pre-machine state (SPEC §4/§10). Auto-mintable, not an
        # error: [(path, 'P'|'S')]. `fha lint --fix-ids` mints + renames + aliases.
        self.idless_records: list[tuple[Path, str]] = []

        # Records whose id: is still a template placeholder (`P-__________`) -
        # a subset marker for idless_records so the auto-mintable listing and
        # `--fix-ids` can say "the placeholder will be replaced" instead of
        # "no ID yet", and so the fixer knows to rewrite the existing id: line
        # rather than insert a second one.
        self.placeholder_id_paths: set[Path] = set()

        # Source meta: {S-id: meta_dict}
        self.source_meta: dict[str, dict] = {}

        # Every readable source record's `files:` list, id or not, duplicate
        # id or not: [(path, meta)]. W183/W184 feed it all to the layout rule,
        # because a scan an id-less note also lists is shared and
        # `fha reorganize` leaves it where it is; lint must not ask him to run
        # a reorganize that then moves nothing.
        self.source_file_lists: list[tuple[Path, dict]] = []

        # Source record bodies: {S-id: body_text}, kept for W137's prose scan.
        self.source_bodies: dict[str, str] = {}

        # Source file inventory: {S-id: {alias/path, ...}}
        self.source_inventory: dict[str, set[str]] = {}

        # All token IDs referenced in prose/frontmatter (value → list of (path, line))
        self.token_refs: dict[str, list[tuple[Path, int]]] = {}
        # The same for pictures put in the writing (`![[s-…|caption]]`), which
        # keep the ID they were placed by.
        self.placed_pictures: set[tuple[str, Path, int]] = set()
        # Claim links written against a source (`[[s-…#Claims|c-…]]`):
        # (claim id, the source the link names, path, line), for the E004
        # check that the claim belongs to that source.
        self.claim_link_sources: list[tuple[str, str, Path, int]] = []

        # Non-ID name/stem wikilinks in prose (lowercased target → [(path, line)]).
        # `[[Ken Smith]]` lands here, not in token_refs; used to tell a LATENT
        # name clash from an ACTIVE one (a link that actually uses the ambiguous
        # name and so must be pinned to an ID).
        self.name_link_refs: dict[str, list[tuple[Path, int]]] = {}

        # Source frontmatter cross-link fields ({S-id: {'people': [...], ...}}),
        # captured raw so Pass 2 can resolve them through the alias map.
        self.source_links: dict[str, dict[str, list[str]]] = {}

        # Questions file content (for E009)
        self.questions_content: str = ''

        # Research files content (for E009)
        self.research_content: dict[Path, str] = {}

        # Missing reciprocal relationship edges (W116), captured structurally so
        # `--fix-reciprocal` can append the mirror without re-parsing messages.
        # Each: {other_pid, owner_pid, mirror_role, subtype, claim_id}
        self.missing_mirrors: list[dict] = []
        # Accepted claims an opted-in block leaves out (W115), as (person,
        # claim) pairs, for `--fix-applied`.
        self.unapplied_claims: set[tuple[str, str]] = set()
        # People with a claimless duplicate entry (W160), for `--fix-duplicates`.
        self.claimless_duplicate_pids: set[str] = set()
        # W138: (profile path, surname to record) for `--fix-surnames`.
        self.surname_fixes: list[tuple[Path, str]] = []
        # W111: record files whose aliases: `--fix-aliases` brings into step.
        self.alias_fixes: list[Path] = []

        # Record folders Pass 1 could not list (W123). A lint that reports
        # "0 errors" is a certificate, and it must not be issued over records
        # nobody could read: whatever is filed in these folders was never
        # checked against the spec at all.
        self.unreadable_dirs: list[Path] = []

        # Files this lint tried to read but could not decode as UTF-8 (W128,
        # #68) - the same "a clean bill of health must not be issued over
        # records nobody read" reasoning as unreadable_dirs, one level down: a
        # folder that lists fine can still hold a file saved in another
        # encoding, and every read site below feeds the SAME list (via
        # `_lib.undecodable_file_recorder`) so one file touched by more than
        # one pass earns exactly one warning. Filled throughout the run, not
        # only in Pass 1 - `_check_agent_drift` and `--format-check`'s
        # `_check_format` read AFTER Pass 2, so `_check_undecodable_files` is
        # deliberately called once, at the very end of each entry point
        # (`run_lint` / `run_lint_silent`), never from inside a single pass.
        self.undecodable_files: list[Path] = []

        # One recorder over that list, built once and handed to every read
        # site (rather than each site building its own over the same list):
        # the sites are spread across three functions and two entry points,
        # and "which pass constructed the callback" is exactly the detail
        # nobody should have to keep straight to get one warning per file.
        self.note_undecodable = undecodable_file_recorder(self.undecodable_files)

        # Paths `_check_undecodable_files` has already turned into a W128.
        # The emitter runs more than once (once inside `_run_lint_core`, so
        # EVERY caller of the core pass reports these - `fha report`'s exit
        # code is the lint verdict and would otherwise certify an archive
        # clean over files it never read - and again in `run_lint` after
        # `--format-check`'s later reads discover more). Reporting is
        # therefore additive, never repeated.
        self.undecodable_reported: set[Path] = set()

        # IDs claimed by a record this lint SKIPPED because it could not read
        # it (W128), read off the filename rather than the frontmatter - see
        # `_register_unread_record_id`. Consulted by `all_known_ids` and
        # `has_person` so the archive AROUND an unreadable record still lints,
        # and by nothing else: the record has no meta, no claims and no body
        # here, so every check that needs its CONTENT correctly skips it.
        self.unread_record_ids: set[str] = set()

        # Every id the owner set aside (SPEC §9: `set-aside/*/MANIFEST.md`,
        # `_lib.read_set_aside`), read once at the start of Pass 1. Counted by
        # `all_known_ids` and `has_person` as unread ids are, so a leftover
        # link to Edwin Pryor is never an E004/E005 and `--mint-stubs` never
        # makes a new stub for him; W217 names each such reference instead.
        self.set_aside: dict = {}

        # The alias resolve map (alias_lower → canonical id), built once at the
        # start of Pass 2 from everything Pass 1 collected. Claim persons:/roles:
        # references resolve through it (TOOLING §3 E004: "resolved through the
        # alias map first"), so the fix modes and the backlog that run after
        # Pass 2 see the same resolution the checks did. Empty during Pass 1.
        self.alias_map: dict[str, str] = {}

        # Seconds spent per check family, in the order the families ran, for
        # `fha lint --timings`. `lap` closes the family that just finished.
        self.timings: dict[str, float] = {}
        self._lap_mark = time.perf_counter()

        # `fha lint --changed`: the `_path_key` spellings of the files the
        # report keeps (`_changed_scope`), set once the walk has read every
        # record; None for a full report. A check whose findings all land on
        # one record's file asks `reports_on` and skips the records the
        # report would drop anyway (see "What --changed runs" above
        # `_git_changed_files`).
        self.report_scope: set[str] | None = None
        self._reports_on_seen: dict[str, bool] = {}
        # A narrowed run keeps the texts the walk read (str(path) ->
        # (frontmatter, body), or (text,) for a notes file), so working out
        # the scope does not read every record a second time. None otherwise.
        self.record_texts: dict[str, tuple[str, ...]] | None = None
        # A narrowed run's one-file checks that wait for the scope:
        # (path, check) in the order the walk met them (`_defer_or_run`).
        self.deferred_checks: list[tuple[Path, Any]] | None = None
        # A narrowed run's records for files unchanged since the ref.
        self.unchanged_records: _UnchangedRecords | None = None

    def reports_on(self, path: Path | str) -> bool:
        """Whether this run's report keeps a finding on `path`: always, for a
        full lint; for `--changed`, the rule the final filter applies
        (`_in_changed_scope`). Only for findings whose code is not in
        `_ALWAYS_KEPT_WITH_CHANGED`, which the filter keeps wherever they are."""
        if self.report_scope is None:
            return True
        key = str(path)
        kept = self._reports_on_seen.get(key)
        if kept is None:
            kept = _in_changed_scope(path, self.archive_root, self.report_scope)
            self._reports_on_seen[key] = kept
        return kept

    def lap(self, family: str) -> None:
        """Charge the time since the last lap to `family` (`--timings`).

        Called once after each group of checks, so a slow family shows up by
        name instead of hiding inside one total. A family charged at two
        points (the unreadable-file check runs twice) adds up."""
        now = time.perf_counter()
        self.timings[family] = self.timings.get(family, 0.0) + (now - self._lap_mark)
        self._lap_mark = now

    def all_known_ids(self) -> set[str]:
        """All IDs that have a defining record in the archive."""
        ids: set[str] = set()
        ids.update(self.person_profile_paths.keys())
        ids.update(self.person_companion_paths.keys())
        ids.update(self.source_paths.keys())
        ids.update(self.claim_ids.keys())
        ids.update(self.place_ids)
        ids.update(self.hypothesis_ids)
        ids.update(self.event_paths.keys())
        ids.update(self.unread_record_ids)
        ids.update(self.set_aside)
        return ids

    def has_person(self, pid: str) -> bool:
        """Return True if pid has at least a stub or profile record."""
        pid = normalize_id(pid)
        return (pid in self.person_profile_paths
                or pid in self.person_companion_paths
                or pid in self.unread_record_ids
                or pid in self.set_aside)


# ── Filename grammar patterns (SPEC §13) ─────────────────────────────────────
_SOURCE_FILENAME_RE = re.compile(
    r'^[a-z0-9][a-z0-9\-]*_S-[0-9a-hjkmnp-tv-z]{10}$', re.I
)
_PERSON_FILENAME_RE = re.compile(
    # Optional MERGED-INTO-P-<survivor>__ tombstone prefix (SPEC §9): a merged
    # person's file persists forever under this rename, so the grammar must
    # accept it rather than flag the spec-mandated form as a bad filename.
    # The primary-sort-name slot before `__` is OPTIONAL (SPEC §13): a surname-less
    # person (a mononym, an enslaved ancestor by given name, a patronymic, a
    # foundling) leads with the double underscore, e.g. `__caesar_P-…`.
    # Both name slots admit interior hyphens (`smith-jones__anne`,
    # `hartley__mary-jane`) - SPEC §13 never forbids them, and hyphenated
    # surnames/given names are ordinary names, not grammar errors ("forgiving,
    # not fussy"). Both slots hold digits too, anywhere, because SPEC §13 says
    # "letters and digits only": "Ann Lot #2 Doe" files as
    # `doe__ann_lot_2_p-…` and "2nd Lt" as `2nd_lt`, the names
    # `_lib.person_name_slot` builds. A hyphen cannot lead a slot, and the companion-kind suffix is untouched: kind classification
    # lives in _lib.parse_filename (an endswith test on `_research`/`_timeline`/
    # `_sources-index`/`_draft-queue`), which a hyphen inside a NAME slot can
    # never satisfy - the kind needs its own leading underscore.
    r'^(MERGED-INTO-P-[0-9a-hjkmnp-tv-z]{10}__)?'
    r'([a-z0-9][a-z0-9_-]*)?__[a-z0-9][a-z0-9_-]*(_[a-z][a-z0-9\-]*)?'
    r'_P-[0-9a-hjkmnp-tv-z]{10}$', re.I
)

# A copy-paste template's placeholder id value, e.g. `P-__________` (the shipped
# archive-template forms are exactly TYPE dash + ten underscores; >=4 tolerates a
# hand-shortened run). Underscores are not in the Crockford Base32 alphabet, so
# this can never collide with a real id. A record carrying one is treated as
# having NO id (auto-mintable, `--fix-ids` replaces the placeholder) - the
# template's own comment promises "LINT WILL CREATE FOR YOU LATER IF MISSING",
# so a hard E002 here would break the template's contract with the human.
_PLACEHOLDER_ID_RE = re.compile(r'^[PSCLHE]-_{4,}$', re.I)


def _is_placeholder_id(value: str) -> bool:
    """True when an id: value is a template placeholder (`P-__________`), which
    lint treats as MISSING rather than malformed - see _PLACEHOLDER_ID_RE."""
    return bool(_PLACEHOLDER_ID_RE.fullmatch(str(value).strip()))


# ── Required-field sets ───────────────────────────────────────────────────────

REQUIRED_PERSON_FIELDS = {'id', 'name', 'living'}
REQUIRED_SOURCE_FIELDS = {'id', 'title', 'source_type'}
REQUIRED_CLAIM_FIELDS  = {'id', 'type', 'persons', 'value', 'status', 'confidence'}

# Controlled vocabularies validated by E019 (SPEC §8.1 status lifecycle, §8.5
# confidence). Values outside these sets are typos that would silently corrupt
# accepted-claim rollups (e.g. `status: acccepted` is never counted as accepted).
VALID_CLAIM_STATUS = frozenset({
    'suggested', 'accepted', 'disputed', 'rejected', 'superseded',
})
VALID_CONFIDENCE = frozenset({'high', 'medium', 'low'})

# ── Summary block parsing (E013) ──────────────────────────────────────────────

_SUMMARY_LABEL_RE = re.compile(
    r'\*\*(Born|Died|Married|Parents|Children):\*\*'
)
_SOURCE_KEYWORD_RE = re.compile(r'^SOURCE:\s*(S-[0-9a-hjkmnp-tv-z]{10})$', re.I)


def _normalize_alias_path(path_text: str) -> str:
    """Normalize stored archive paths to forward-slash alias form."""
    return path_text.replace('\\', '/').lstrip('./')


def _mapped_root(alias: str, registry: Registry) -> Path:
    """Return the absolute disk root for an asset alias such as documents or photos."""
    return resolve_path(alias, registry.fha_config, registry.archive_root)


def _resolved_root(alias: str, registry: Registry) -> Path:
    """The asset root for `alias` with links followed, worked out once per run.

    Every document file and every `files:` entry is compared against these
    roots, and resolving a root again for each one took seconds on a large
    archive. `fha.yaml` does not change during a run, so one answer serves."""
    cache = registry.__dict__.setdefault('_resolved_roots', {})
    if alias not in cache:
        cache[alias] = _mapped_root(alias, registry).resolve()
    return cache[alias]


def _entry_may_redirect(entry: os.DirEntry) -> bool:
    """Whether resolving this folder entry could lead somewhere else.

    A symlink does, and so does a Windows junction, which Python 3.12 and
    later no longer report as a symlink (`is_junction`). Any other Windows
    reparse point is treated the same way to be safe; the folder listing
    already carries its attributes, so asking costs nothing. A `files:` entry
    naming a junction that leads out of the archive must still be E011."""
    if entry.is_symlink() or getattr(entry, 'is_junction', lambda: False)():
        return True
    reparse = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0)
    except OSError:
        return True
    return bool(reparse and attrs & reparse)


def _resolve_in_folder(path: Path, registry: Registry) -> Path:
    """`path.resolve()`, resolving each folder only once per run.

    Lint resolves every asset file it compares with a root (each `files:`
    entry, each file in the documents root), and on Windows each resolve is a
    slow system call: twenty thousand of them took over ten seconds. A file
    that is not itself a link resolves to its folder's resolved path plus its
    own name, and an archive keeps many files in each folder, so the folder's
    answer is kept and reused, together with the names of the links in it
    (one folder listing tells both). A name that is a link of any kind
    (`_entry_may_redirect`: a symlink, a Windows junction, any reparse
    point), a name such as `..`, or a file in a folder that is there but
    cannot be listed still goes through the full resolve. A folder that is
    not there at all holds no links, so its files share its answer too."""
    if path.name in ('', '.', '..'):
        return path.resolve()
    cache = registry.__dict__.setdefault('_resolved_folders', {})
    folder = str(path.parent)
    if folder not in cache:
        try:
            with os.scandir(path.parent) as entries:
                links = {os.path.normcase(e.name) for e in entries
                         if _entry_may_redirect(e)}
            cache[folder] = (path.parent.resolve(), links)
        except FileNotFoundError:
            # A folder that is not there holds no links, so each missing
            # file in it resolves to the folder's own answer plus its name.
            # An archive whose documents drive is not connected names
            # thousands of such files, and resolving each one walks up the
            # whole missing path again.
            try:
                cache[folder] = (path.parent.resolve(), set())
            except (OSError, RuntimeError):
                cache[folder] = None
        except (OSError, RuntimeError):
            cache[folder] = None
    known = cache[folder]
    if known is None or os.path.normcase(path.name) in known[1]:
        return path.resolve()
    return known[0] / path.name


def _path_to_alias(path: Path, alias: str, registry: Registry) -> str | None:
    """Convert a resolved asset path back to its stable alias/path spelling."""
    root = _resolved_root(alias, registry)
    try:
        rel = _resolve_in_folder(path, registry).relative_to(root)
    except ValueError:
        return None
    return f'{alias}/{rel.as_posix()}'


def _resolved_within_asset_roots(resolved: Path, registry: Registry) -> bool:
    """True if `resolved` lands inside the configured documents/ or photos/ root.

    A deliberate local twin of process.py's `_is_under` / packet.py's
    `_is_under_root` (tools never import tools - TOOLING §15). Added so E011
    can actually catch a `files:` entry a hand edit (or a '..' segment, or a
    doubled slash) has carried outside both configured roots - `fha process
    refile` and `fha packet` each grew their own containment check for
    exactly this shape (round-2 #163 audit), but until this, `fha lint`'s own
    E011 check tested only `resolved.exists()` and had NOTHING to say about
    an entry that resolves to a real file OUTSIDE the archive: the packet
    warning that names this problem points here (`fha lint`), and this is
    what makes that pointer true rather than a dead end.

    Each root is resolved once per run (`_resolved_root`) and each folder
    once (`_resolve_in_folder`): every `files:` entry in the archive passes
    through here.
    """
    try:
        target = _resolve_in_folder(resolved, registry)
    except (OSError, RuntimeError):
        return False
    for alias in ('documents', 'photos'):
        try:
            if target.is_relative_to(_resolved_root(alias, registry)):
                return True
        except (OSError, RuntimeError):
            continue
    return False


# The generated-file ownership marker (TOOLING §1): a file is tool-owned when
# this is the prefix of its FIRST NON-BLANK line - never merely present in the
# body. Mirrors views.py's `first_nonblank_line(...).startswith(_GEN_MARKER)`
# ownership test (its marker adds "by fha views"; this one is tool-agnostic so
# any generator's output is recognized). Local copy on purpose - consolidating
# the check into _lib.py is noted follow-up work, not done here.
_GENERATED_MARKER = '<!-- GENERATED'


def _is_generated_file(path: Path) -> bool:
    """True when path's first non-blank line starts the GENERATED header.

    Generated views (couple-folder sources-index.md and friends) carry no `id:`
    BY DESIGN - they are rebuilt by `fha views`, never hand-completed. Without
    this check the id-less classifier proposed them as "hand-authored, no ID
    yet" and `--fix-ids` injected frontmatter ABOVE the header and renamed them
    into phantom person/source records with permanent garbage IDs."""
    try:
        return _is_generated_file_text(path.read_text(encoding='utf-8', errors='ignore'))
    except OSError:
        return False


def _is_generated_file_text(text: str) -> bool:
    """`_is_generated_file` for a file already read."""
    for line in text.splitlines():
        if line.strip():
            return line.startswith(_GENERATED_MARKER)
    return False


def _link_writer_for(registry: Registry) -> LinkWriter:
    """The link writer for this run (SPEC §18 link mode), its file names,
    claim sources and person names taken from the registry, so a check or a
    fix never scans the tree again. Built once and kept on the registry."""
    cached = getattr(registry, '_link_writer', None)
    if cached is not None:
        return cached
    stems: dict[str, str] = {}
    for pid, paths in registry.person_profile_paths.items():
        if paths:
            stems[normalize_id(pid)] = sorted(paths)[0].stem
    for sid, path in registry.source_paths.items():
        stems[normalize_id(sid)] = path.stem
    names = {normalize_id(pid): meta.get('name')
             for pid, meta in registry.person_meta.items()}
    # An event link names the event's file and shows its title (SPEC §18).
    for eid, paths in registry.event_paths.items():
        named = sorted(p for p in paths
                       if (parse_filename(p) or {}).get('id_str') == normalize_id(eid))
        if named:
            stems.setdefault(normalize_id(eid), named[0].stem)
    for event in registry.events:
        if event.readable and event.id and event.title:
            names.setdefault(normalize_id(event.id), event.title)
    claim_sources = {normalize_id(cid): normalize_id(sid)
                     for cid, sid in registry.claim_ids.items()}
    # A link to a merged record points at its survivor: a person's tombstone
    # names it, and a merged source's ID sits in its keeper's aliases:.
    survivors = {normalize_id(k): normalize_id(v)
                 for k, v in _registry_merge_survivors(registry).items()}
    for sid, meta in registry.source_meta.items():
        aliases = (meta or {}).get('aliases') or []
        for alias in aliases if isinstance(aliases, list) else [aliases]:
            aid = normalize_id(str(alias))
            if id_type_of(aid) == 'S' and aid not in stems:
                survivors.setdefault(aid, normalize_id(sid))
    links = LinkWriter(registry.archive_root, link_mode(registry.fha_config), stems=stems,
                       claim_sources=claim_sources, names=names, survivors=survivors)
    registry._link_writer = links
    return links


def _check_obsidian_links(registry: Registry, findings: list[Finding]) -> None:
    """W161: fha.yaml's `links:` is not a known value, or, with `links:
    obsidian` (SPEC §18), a record holds person, source or claim links that
    Obsidian cannot follow: an ID-form target (`[[p-…|Name]]`) or a file
    name left stale by a rename. A place link counts once its place note
    exists in places/ (`fha views places`, SPEC §15). One finding per
    record, counting its links and naming the command that rewrites them.

    The question asked is exactly "would `fha normalize-links --obsidian`
    change this file's links?" (`_lib.rewrite_record_links_to_stems`), so
    lint and the fix can never disagree. The stems, claim sources and names
    come from this run's registry, so nothing is read twice. A claim link
    carrying its own words (`[[c-…|the census line]]`) cannot be rewritten
    and is named on its own line with the hand fix. Silent in `id` mode."""
    mode, problem = link_mode_setting(registry.fha_config)
    if problem:
        findings.append(Finding('W', 'W161', registry.archive_root / 'fha.yaml', problem))
        return
    if mode != 'obsidian':
        return
    links = _link_writer_for(registry)
    fix = 'fha normalize-links --obsidian --write'
    files: list[Path] = []
    for sub in LINK_RECORD_DIRS:
        base = registry.archive_root / sub
        if not base.is_dir():
            continue
        # One file's links are reported on that file only, so `--changed`
        # reads only the files its report keeps.
        files += [path for path in sorted(walk_files(base, suffix='.md'))
                  if registry.reports_on(path)
                  and not is_template_file(path)]
    records = len(files)
    # A place page's prose takes links like any record (SPEC §15); its lists
    # are skipped by the rewrite itself, as every GENERATED region is.
    files += [path for path, _text in registry.place_pages if registry.reports_on(path)]
    for n, path in enumerate(files):
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            continue    # W128 / W123 report an unreadable file
        if '[[' not in text or (n < records and _is_generated_file_text(text)):
            continue
        _new, count, worded = rewrite_record_links_to_stems(text, links)
        if count:
            findings.append(Finding('W', 'W161', path,
                f'{count} link(s) here name an ID or an old file name, so Obsidian '
                'cannot follow them (fha.yaml says links: obsidian). Fix: '
                f'`{fix}` points each one at the file it means.'))
        for link in worded:
            findings.append(Finding('W', 'W161', path,
                f'{link} links a claim with words of its own, which Obsidian cannot '
                'follow and which the stem form cannot keep. Fix it by hand: write '
                'it as [[source file name#Claims|c-…]] and put the words beside it.'))


# A Markdown H1 needs a space after the `#`: `#todo` is an Obsidian tag in
# his notes, not a title, and must never be read as one (W188).
_PAGE_TITLE_RE = re.compile(r'^#[ \t]+(.*?)\s*#*\s*$')


def _place_page_aliases_wanted(lid: str, place: dict) -> list[str]:
    """The `aliases:` `fha views places` keeps on a place's page: the ID,
    then the name and alt names (`_lib.place_frontmatter_lines`)."""
    alts = place.get('alt_names')
    lines = place_frontmatter_lines({
        'id': lid, 'name': place.get('name'), 'lat': None, 'lon': None,
        'alt_names': [str(a) for a in alts] if isinstance(alts, list) else []})
    loaded = yaml.safe_load('\n'.join(lines)) or {}
    return [str(a) for a in loaded.get('aliases') or []]


def _place_page_title(text: str) -> str | None:
    """A page's H1, the first `# ` line after its frontmatter and outside a
    code block; None without one."""
    lines = text.lstrip('\ufeff').splitlines()
    span = frontmatter_fence_span(lines)
    in_code = False
    for line in lines[(span[1] + 1) if span else 0:]:
        if line.lstrip().startswith(('```', '~~~')):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = _PAGE_TITLE_RE.match(line)
        if m and m.group(1):
            return m.group(1)
    return None


def _check_question_priority(registry: Registry, findings: list[Finding]) -> None:
    """W190: a question's `priority:` is not `high`, `normal` or `low`.

    For the owner: `fha report` lists the questions to put to a relative with
    the `high` ones first. A word it does not know ("urgent", "hi") is listed
    as normal, so a question he meant to ask first could sit in the middle of
    the list. One gentle warning per question, naming it and the three words;
    case does not matter and no line at all is fine (SPEC §17b). Read through
    the same `_lib.parse_question_blocks` the report uses, over the same two
    places: notes/questions.md and every person research file."""
    sources = [(registry.archive_root / 'notes' / 'questions.md', registry.questions_content)]
    sources += sorted(registry.research_content.items())
    for path, text in sources:
        for heading, info in parse_question_blocks(text or '').items():
            if question_priority(info['priority']) is None:
                findings.append(Finding('W', 'W190', path,
                    f'The question "{heading}" has `priority: {info["priority"]}`, which the '
                    'report reads as normal. Write high, normal or low (or remove the line '
                    'for normal).'))


def _check_place_pages(registry: Registry, findings: list[Finding]) -> None:
    """W186-W189: a place page (SPEC §15) out of step with the registry.

    The owner keeps his writing about the Hartley house on its page, and the
    tools find the page by the place's ID in its file name and `aliases:`.
    Each check names what went wrong and the one step that puts it right;
    none of them touches the page, and a page is never removed.

      W186  two pages for one place: the tools keep one current, and the
            other's words drift out of sight.
      W187  a page whose place is no longer in places.yaml: nothing keeps it
            current and no link reaches it. Never removed; only reported.
      W188  the page's title no longer matches the place's name (case and
            spacing aside). The title is his, so only noted.
      W189  `aliases:` out of step with places.yaml (`fha views places`
            rewrites them), or a file at the page's own name whose
            `aliases:` do not begin with the place's ID, so the tools do not
            treat it as the page."""
    root = registry.archive_root

    def shown(path: Path) -> str:
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            return str(path)

    by_place: dict[str, list[Path]] = {}
    for path, text in registry.place_pages:
        lid = place_page_id(path)
        by_place.setdefault(lid, []).append(path)
        place = registry.place_rows.get(lid)
        if place is None:
            findings.append(Finding('W', 'W187', path,
                f'This is the page for {fmt_id_display(lid)}, which is no longer in '
                'places/places.yaml, so nothing keeps its lists current and no link reaches '
                'it. It is never removed. If the place was merged or renumbered, move your '
                "writing to that place's page (`fha places page <l-id>` makes one); if it "
                'was removed by mistake, put it back in places.yaml.'))
            continue
        name = ' '.join(str(place.get('name') or '').split())
        title = _place_page_title(text)
        if name and title and ' '.join(title.split()).casefold() != name.casefold():
            findings.append(Finding('W', 'W188', path,
                f'The page\'s title "# {title}" no longer matches the place\'s name in '
                f'places.yaml, "{name}". The title is yours: change it to the name if the '
                'place was renamed, or leave it if you meant it.'))
        meta = parse_frontmatter_strict(text.lstrip('\ufeff')) or {}
        have = meta.get('aliases')
        have = [str(a) for a in (have if isinstance(have, list) else [have])]
        want = _place_page_aliases_wanted(lid, place)
        # The ID compares without case, as every ID does (SPEC §7).
        if ([normalize_id(have[0])] + have[1:] if have else have) != \
                [normalize_id(want[0])] + want[1:]:
            findings.append(Finding('W', 'W189', path,
                f'The page\'s `aliases:` ({", ".join(have)}) are out of step with '
                f'places.yaml ({", ".join(want)}), so Obsidian may not suggest the page '
                'under its current names. `fha views places` rewrites them.'))

    for lid, paths in sorted(by_place.items()):
        if len(paths) < 2:
            continue
        place = registry.place_rows.get(lid)
        current = (root / 'places' / f'{place_note_stem(lid, place.get("name"))}.md'
                   if place else None)
        extra = sorted(paths, key=lambda p: (p == current, str(p)))
        name = (place or {}).get('name') or fmt_id_display(lid)
        findings.append(Finding('W', 'W186', extra[0],
            f'{name} has {len(paths)} pages: {", ".join(shown(p) for p in sorted(paths))}. '
            f'The tools keep only {shown(current) if current else "one"} current. Move your '
            'writing from the others into it, then delete them.'))

    # A file at a registered place's own page name that is not its page
    # (and not the generated note): its `aliases:` lost the place's ID.
    paged = {p for p, _t in registry.place_pages}
    for lid, place in sorted(registry.place_rows.items()):
        path = root / 'places' / f'{place_note_stem(lid, place.get("name"))}.md'
        if path in paged or not path.is_file() or is_owned_place_note(path):
            continue
        # A page lint could not read (saved as cp1252, say) is named under
        # W128 with the real fix; its aliases may be fine, so no W189 here.
        try:
            read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            continue
        findings.append(Finding('W', 'W189', path,
            f'This file has the page name for {place.get("name") or fmt_id_display(lid)}, '
            f'but its frontmatter `aliases:` do not begin with {fmt_id_display(lid)}, so the '
            "tools do not treat it as the place's page: its lists are not kept and links "
            f'do not reach it. If it is the page, make {fmt_id_display(lid)} the first line '
            'under `aliases:`; if not, rename it.'))


def _never_mintable(path: Path) -> bool:
    """True for files the id-less/auto-mintable classifier must never claim:
    generated views (tool-owned, id-less by design) and README.md files (the
    quickstart kit ships READMEs inside people/, which are documentation, not
    person records)."""
    return path.name.lower() == 'readme.md' or _is_generated_file(path)


def _retired_source_holder(token_id: str, alias_map: dict[str, str],
                           registry) -> str | None:
    """The source whose `aliases:` lists `token_id`, an S-id with no record of
    its own (a source merged away, #300); None for anything else."""
    if id_type_of(token_id) != 'S':
        return None
    holder = resolve_ref(token_id, alias_map)
    if holder and holder != normalize_id(token_id) and holder in registry.source_paths:
        return holder
    return None


def _resolve_person_ref(ref: str, alias_map: dict[str, str] | None) -> str | None:
    """One persons:/roles: reference → a normalized P-id, or None when inert.

    The same tolerance source frontmatter `people:` already gets (TOOLING §3
    E004: targets are "resolved through the alias map first"): an ID-shaped
    target is kept even when dangling (E005 owns integrity); a name resolves
    only when the alias map knows it unambiguously AND it names a person; an
    unknown or ambiguous name is "an inert note-link, not a finding" and
    contributes nothing. Mirrors _lib.resolve_typed_ref(want='P') - the shared
    helper index.py now consumes - so lint and the index agree on which persons
    a claim names (lint keeps this local copy until the K4 consolidation wave)."""
    if id_type_of(ref):
        return through_survivors(normalize_id(ref), alias_map)
    resolved = resolve_ref(ref, alias_map) if alias_map else None
    if resolved and id_type_of(resolved) == 'P':
        return through_survivors(resolved, alias_map)
    return None


def _claim_person_ids(claim: dict, alias_map: dict[str, str] | None = None) -> list[str]:
    """Return normalized P-ids from a claim's persons: field.

    Entries pass through link_field_refs (bare IDs, quoted or unquoted
    wikilinks all reduce to their target) and then _resolve_person_ref, so
    `persons: ["[[Sam Rivera]]"]` - the form the quickstart teaches - joins to
    its person record instead of producing a literal `[[sam rivera]]` string.
    Callers without an alias map (there are none in the lint passes, but the
    default keeps the helper safe standalone) still get wrapped bare-ID
    tolerance."""
    if not isinstance(claim, dict):
        return []   # a malformed claims entry (a bare string) is lint fodder, not a crash
    out: list[str] = []
    for ref in link_field_refs(claim.get('persons')):
        pid = _resolve_person_ref(ref, alias_map)
        if pid:
            out.append(pid)
    return out


# Plain nouns for the record-type prefixes, used when a near-miss code is
# described to the human ("looks like a person code but ...").
_TYPE_WORD = {'P': 'person', 'S': 'source', 'C': 'claim', 'L': 'place',
              'H': 'hypothesis', 'E': 'event'}


def _id_near_miss(ref: str) -> tuple[str | None, str] | None:
    """(type letter or None, plain description) when `ref` looks like a
    MISTYPED record code; None when it reads as an ordinary name.

    A reference that almost parses as an ID must produce a finding, never
    silence: `P-de957bcda` (nine characters) or `P-de957bcdal` (an `l`, a
    letter Crockford Base32 leaves out) is a typo'd code, and treating it as
    an inert name-link silently detaches the claim from its person - the
    index drops the row and `fha stubs` skips it, so nothing anywhere would
    ever mention the typo. Two shapes qualify:

      - a type prefix (`P-`/`S-`/`C-`/`L-`/`H-`/`E-`) whose body fails the ID
        grammar (wrong length, or letters outside 0-9 a-z minus i l o u) -
        the type letter is returned so the message can name the record kind;
      - a bare 8-12 character token that is mostly Crockford characters AND
        carries a digit (a code pasted without its prefix) - type None.

    The TOOLING contract that an unresolved NAME stays an inert note-link is
    preserved: names have no type prefix, and the bare shape demands a digit
    plus >=80% Crockford characters, which words never combine. Template
    placeholders (`C-__________`) are excluded - their story belongs to the
    E010/`--fix-ids` path, not the typo net. Callers check the alias map
    FIRST, so a string that genuinely resolves is never flagged.
    """
    s = ref.strip()
    if not s or is_valid_id(s) or _is_placeholder_id(s):
        return None
    pm = re.match(r'^([PSCLHE])-(.*)$', s, re.I)
    if pm:
        letter, body = pm.group(1).upper(), pm.group(2)
        # Only a body that actually looks like a (mistyped) code is a near-miss:
        # code-length-ish, purely alphanumeric, and carrying a digit the way a
        # random Base32 id does. A plain note-link that merely starts with a
        # type letter and a hyphen (`L-something`, `C-note`, `C-Grandpa's`) is
        # left as the inert note-link the TOOLING contract promises, not a
        # blocking error - words don't combine near-code-length, all-alnum, AND
        # a digit.
        if re.fullmatch(r'[0-9A-Za-z]{8,12}', body) and any(ch.isdigit() for ch in body):
            if len(body) != 10:
                return letter, (
                    f'is {len(body)} character(s) after the {letter}- instead of 10 - '
                    f'codes are exactly 10 characters from the alphabet 0-9 a-z '
                    f'minus i l o u')
            bad = sorted({ch for ch in body if ch.lower() not in CROCKFORD_ALPHA})
            if bad:
                listed = ', '.join(repr(ch) for ch in bad)
                return letter, (
                    f'contains {listed} - the code alphabet is 0-9 a-z minus i l o u')
        return None
    # A bare code pasted without its prefix is EXACTLY 10 characters. Requiring
    # that (not the old 8-12 window) keeps a name+year token like `Anna1850` or
    # `John1042` - shorter, and a perfectly ordinary free-text name - out of the
    # blocking-error net (SPEC/TOOLING: unresolved names stay inert note-links).
    if (re.fullmatch(r'[0-9A-Za-z]{10}', s) and any(ch.isdigit() for ch in s)
            and not s.isdigit()):
        crockford = sum(1 for ch in s if ch.lower() in CROCKFORD_ALPHA)
        if crockford / len(s) >= 0.8:
            return None, (
                'reads like a bare record code missing its type prefix - codes '
                'are written like P-de957bcda1 (type letter, hyphen, then 10 '
                'characters)')
    return None


def _vocab_finding(path: Path, what: str, field: str, value: object,
                   valid: tuple[str, ...] | list[str]) -> Finding:
    """W141: a word outside one of the small closed vocabularies (claim
    `information` / `evidence`, source `source_class`, person `sex`). A
    warning: the record still reads, but every tool that looks for the real
    word passes this one by, so the analysis it records is lost."""
    return Finding('W', 'W141', path,
        f'{what} has {field}: {str(value)!r}, which the tools do not recognise. '
        f'Use one of: {", ".join(valid)}.')


def _near_miss_text(ref: str, near: tuple[str | None, str]) -> str:
    """One phrase describing a near-miss ref, e.g.
    `'P-de957bcda' looks like a person code but is 9 character(s)...`."""
    letter, detail = near
    if letter:
        return f'{ref!r} looks like a {_TYPE_WORD[letter]} code but {detail}'
    return f'{ref!r} {detail}'


def _parse_summary_block(body: str, claim_source=None) -> list[tuple[str, str, list[str], list[str]]]:
    """
    Parse the summary block from a curated profile body.
    Handles both multi-line and inline (single-line) summary blocks.
    Returns list of (label, segment_text, p_ids, s_ids) for each **Label:** occurrence.
    """
    # Collapse the body to one searchable string up to the first ## section
    # (summary block is before ## Biography etc.). A generated summary region
    # is the tools' own reading of the accepted claims, rewritten on every
    # refresh: only lines a human wrote are checked for drift (SPEC §16).
    body = strip_generated_region(body, SUMMARY_REGION)
    section_break = re.search(r'^##\s+\w', body, re.M)
    summary_text = body[:section_break.start()] if section_break else body

    # Find all label positions
    matches = list(_SUMMARY_LABEL_RE.finditer(summary_text))
    if not matches:
        return []

    results = []
    for i, m in enumerate(matches):
        label = m.group(1)
        seg_start = m.end()
        seg_end = matches[i + 1].start() if i + 1 < len(matches) else len(summary_text)
        segment = summary_text[seg_start:seg_end].strip()

        # The citation is the contract: extract the bare IDs from the segment's
        # tokens (new `[[P-…|display]]` or legacy `[P-…]`), comparing on the ID and
        # ignoring any display text. extract_token_ids handles both bracket forms.
        seg_ids = extract_token_ids(segment)
        p_ids = [i for i in seg_ids if id_type_of(i) == 'P']
        # A claim link cites the source holding the claim (`claim_source`).
        s_ids = cited_source_ids(segment, claim_source or (lambda _cid: None))
        results.append((label, segment, p_ids, s_ids))

    return results


# ── Forgiving date handling (PR 05) ──────────────────────────────────────────

def _edtf_gloss(edtf: str) -> str:
    """Plain-language gloss for a canonical EDTF value.

    Used when lint suggests a normalized date so the human sees the meaning, not
    just the code: '1870~' is shown as 'about 1870', '187X' as 'the 1870s'.
    """
    if '/' in edtf:
        # A range reads through the shared reader, so a hedge on its
        # endpoints is said in words ('1891~/1893~' -> 'about 1891 to
        # about 1893'), never echoed as 'between 1891~ and 1893~' (#293).
        return humanize_edtf(edtf)
    before_m = re.match(r'^\[\.{2}(.+)\]$', edtf)
    if before_m:
        return f'on or before {before_m.group(1)}'
    after_m = re.match(r'^\[(.+)\.{2}\]$', edtf)
    if after_m:
        return f'on or after {after_m.group(1)}'
    decade_m = re.match(r'^(\d{3})X$', edtf)
    if decade_m:
        return f'the {decade_m.group(1)}0s'
    if edtf.endswith('~'):
        return f'about {edtf[:-1]}'
    if edtf.endswith('?'):
        return f'{edtf[:-1]}, uncertain'
    return edtf


def _check_date_value(
    value: object,
    field: str,
    prefix: str,
    path: Path,
    findings: list[Finding],
) -> None:
    """Check one date field the forgiving way (PR 05 - "forgiving, not fussy").

    Three outcomes, in line with AGENTS.md → "Who you serve":
      - Already valid EDTF → nothing.
      - Loose but clear ("circa 1870", "1870s", "before 1920") → a gentle W109
        suggestion naming the canonical form and its meaning.  The human's intent
        is plain; only the spelling differs, so this is never a hard error.  The
        archive still reads the loose value correctly (edtf_bounds normalizes it),
        so nothing downstream breaks while the human gets a nudge toward the
        stored form.
      - Genuinely unreadable → E014 with copyable examples (format_edtf_error),
        one plain message rather than a wall of codes.

    `prefix` is an optional lead-in such as 'Claim C-… : ' so claim-level and
    source-level dates read naturally with the same helper.
    """
    val = str(value).strip()
    if not val or is_valid_edtf(val):
        return
    suggestion = normalize_date(val)
    if suggestion:
        findings.append(Finding('W', 'W109', path,
            f'{prefix}{field} {val!r} understood as {suggestion!r} '
            f'({_edtf_gloss(suggestion)}); store it that way to match the archive date form'))
    else:
        findings.append(Finding('E', 'E014', path,
            f'{prefix}{format_edtf_error(val, field=field)}'))


# ── Walk and collect ─────────────────────────────────────────────────────────

def _body_line_offset(rec: dict) -> int:
    """How many file lines come before a record's body (its frontmatter and
    two fences), so a line counted in the body is reported as the line the
    owner sees when he opens the file. FRONT_RE: `---`, the fields, `---`."""
    fm = rec.get('frontmatter')
    return fm.count('\n') + 3 if fm else 0


def _check_private_fences(text: str, path: Path, findings: list[Finding],
                          line_offset: int = 0) -> None:
    """W210: a private fence line the shared site cannot read as written (#827).
    A fence opening line missing its `-->` hides everything after it on every
    shared copy, and a closing line with no fence open above it means the
    words he meant to fence show; either way he learns of it here, while the
    file is fresh, not from the built site. The reading is
    `_lib.private_fence_problems`, on the same grammar the site cuts with."""
    for line, sentence in private_fence_problems(text):
        findings.append(Finding('W', 'W210', path, f'line {line + line_offset}: {sentence}'))


def _collect_token_refs(text: str, path: Path, registry: Registry,
                        line_offset: int = 0) -> None:
    """Index citation tokens in text.

    ID tokens (`[[S-…]]`, legacy `[S-…]`) go to `token_refs` for the E004/E005
    resolution checks. Non-ID name/stem wikilinks (`[[Ken Smith]]`) go to
    `name_link_refs` - they are ordinary Obsidian links, never E004 candidates,
    but a name link is what makes a name clash ACTIVE (must be pinned to an ID).
    `line_offset` is added to each line number when `text` is a record body,
    so the number is the file's own."""
    for lineno, line in enumerate(text.splitlines(), start=1 + line_offset):
        for tid, _disp, _frag, span, named in extract_link_tokens(line):
            registry.token_refs.setdefault(tid, []).append((path, lineno))
            if line[:span[0]].endswith('!'):
                registry.placed_pictures.add((tid, path, lineno))
            if named:
                registry.claim_link_sources.append((tid, named, path, lineno))
        for target, _disp, _frag, _span in extract_wikilinks(line):
            if id_type_of(target):
                continue   # ID wikilinks are already handled above
            registry.name_link_refs.setdefault(target.lower(), []).append((path, lineno))


# A `## Hypotheses` heading: where person files once listed working answers,
# before they became question entries with `id:`/`guess:` (SPEC §17b).
_HYPOTHESES_SECTION_RE = re.compile(r'^##[ \t]*Hypotheses[ \t]*$', re.M | re.I)


def _hypothesis_definitions(body: str) -> list[str]:
    """Every h-id DEFINED in `body`, once per definition (so a repeat shows):
    question entries' `- id:` lines, where a working answer is the question
    itself (SPEC §17b)."""
    return [info['id'] for info in parse_question_blocks(body).values() if info.get('id')]


def _check_old_hypotheses_section(body: str, path: Path, findings: list[Finding]) -> None:
    """W150: a person file still listing working answers under a separate
    `## Hypotheses` heading. No tool reads that list, so the guesses in it
    are missing from `fha find`, the report and every view until each
    becomes a question entry."""
    if _HYPOTHESES_SECTION_RE.search(body or ''):
        findings.append(Finding('W', 'W150', path,
            'This file lists working answers under a `## Hypotheses` heading, which the '
            'tools no longer read, so those guesses are missing from `fha find` and the '
            'report. Move each one into a question entry (SPEC §17b): a `## Q:` heading '
            'in notes/questions.md, or in this person\'s research file under '
            '`## Open Questions`, with its `id: h-...` and `guess:` lines (`basis:` and '
            '`verify:` too, if it has them). Then delete the `## Hypotheses` section.'))


def _person_label(registry: Registry, pid: str) -> str:
    """How a person is named in a finding: `Ada Hartley (P-…)`, or the bare P-id.

    Two sentinels have to be handled rather than printed. A record with no
    `name:` key at all would otherwise put a lowercase `p-…` where the reader
    expects a name, and a record whose `name:` is present but empty parses to
    None, which formats as the literal word "None" - a person addressed as
    None in a message about her own family is the kind of line that makes a
    tool look untrustworthy about everything else it just said. Falling back to
    the ID alone says exactly as much as is known.
    """
    name = str(registry.person_meta.get(pid, {}).get('name') or '').strip()
    return f'{name} ({fmt_id_display(pid)})' if name else fmt_id_display(pid)


def _w122_message(path: Path, parsed: dict, meta: dict) -> str:
    """W122: the file's name says generated page, the file itself says person.

    Written for a genealogist with a paper-filing mental model (AGENTS.md,
    "Who you serve"), so it says four things and no more: what the tools
    thought, that reading it as this person's own record is the right answer,
    the one rename that ends the confusion, and that keeping the name is a
    perfectly good choice. No jargon - the words "frontmatter", "companion" and
    "kind slot" are the machinery, and the machinery is ours to operate.

    The suggested name simply drops the last word of the name part. A person
    filename never has to carry every given name (SPEC §13's slug is a sort
    aid, not the name itself); the full name lives on the `name:` line and
    nothing else about the record changes. When dropping that word would leave
    no name at all (`hartley__timeline_P-…`, someone whose one given name IS
    the word), no filename is proposed - the message asks for one instead of
    offering `hartley___P-…`.
    """
    kind = parsed['kind']
    who = str(meta.get('name') or '').strip()
    # Trim by length, not by matching text: the filename's id may be written in
    # any case (`_P-…` / `_p-…`) while parse_filename lowercases it.
    id_display = fmt_id_display(parsed['id_str'])
    before_id = path.stem[:-(len(parsed['id_str']) + 1)]   # …__marie_timeline
    shortened = before_id[:-(len(kind) + 1)]               # …__marie
    if shortened and not shortened.endswith('_'):
        rename = (f'rename this file to {shortened}_{id_display}{path.suffix} - '
                  f'the file name does not have to carry every given name, and '
                  f'the full name stays on the name: line inside')
    else:
        rename = (f'give the file a name that does not end in "{kind}" just '
                  f'before the code - the file name does not have to carry '
                  f'every given name, and the full name stays on the name: '
                  f'line inside')
    subject = f'{who}\'s' if who else 'this person\'s'
    word = kind.replace('-', ' ')
    return (
        f'The name of {path.name} ends in "{kind}", which is how this archive '
        f'names the {word} page it builds for a person - but the file holds a '
        f'person\'s own details, so the tools read it as {subject} record. That '
        f'is the right reading and nothing is missing; the only oddity is that '
        f'a {word} page built for this person comes out named '
        f'{before_id}_{kind}_{id_display}{path.suffix}, with the word twice. '
        f'To clear it up, {rename}. If "{kind}" really is part of this '
        f'person\'s name, leave the file exactly as it is: the record is read '
        f'correctly either way, and this note will simply keep appearing.'
    )


def _walk_archive(archive_root: Path, registry: Registry, findings: list[Finding]) -> None:
    """
    Pass 1: walk the archive tree and populate the registry.

    File-level checks fire here - the ones that don't need to see the whole
    archive.  Anything that requires knowing whether another record exists
    (orphan references, vitals gaps, summary-block drift) is deferred to Pass 2.

    Walk order: places → people → sources → notes.  Places are indexed first
    so their L-ids are available when Pass 2 checks place references in claims.
    """

    # Places. Delegates the actual parsing to `_lib.read_places_registry` -
    # the exact function `fha claim`'s write-time place lookup uses - so the
    # two never again classify the same file differently (Codex review, PR
    # #150 follow-up: a valid-YAML-but-wrong-shape file, e.g. `not_a_list:
    # true`, used to be silently coerced to zero places here with no
    # finding at all, while the write path separately reported it as
    # malformed - `fha lint` said "no issues" on the exact archive state
    # that told the human something else was broken). Reported under the
    # same E010 parse-problem code every other "this record can't be read"
    # finding in this module uses. Still wrapped in `except Exception`: an
    # undecodable-bytes places.yaml raises `UnicodeDecodeError`, which is a
    # `ValueError` rather than the `OSError` `read_places_registry` itself
    # catches (#68's known gap for `except OSError` in this codebase), and
    # lint must never crash on a bad archive.
    places_path = archive_root / 'places' / 'places.yaml'
    try:
        place_problems: list[str] = []
        places_rows, places_error = read_places_registry(archive_root, place_problems)
    except Exception as e:
        findings.append(Finding('E', 'E010', places_path, f'places.yaml could not be read: {e}'))
        places_rows, places_error = [], None
    else:
        if places_error is not None:
            findings.append(Finding('E', 'E010', places_path, places_error))
        findings.extend(Finding('E', 'E010', places_path, p) for p in place_problems)
    if places_rows and places_path.is_file():
        # W157 needs the raw lines: the parsed names have already lost the
        # text after a ` #`. The file read fine just above.
        try:
            places_text = places_path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            places_text = ''
        _check_frontmatter_text_cut_by_hash(places_path, places_text,
                                            PLACE_FREE_TEXT_FIELDS, findings, 'place')
    for place in places_rows:
        pid = normalize_id(str(place.get('id', '')))
        if pid and pid.startswith('l-'):
            registry.place_ids.add(pid)
            registry.place_rows.setdefault(pid, place)
            registry.all_record_ids[pid] = places_path
            within = normalize_id(strip_link_wrapper(str(place.get('within') or '')))
            if within:
                registry.place_within[pid] = within
            for name in [place.get('name')] + name_items(place.get('alt_names')):
                if isinstance(name, str) and name.strip():
                    registry.place_names.setdefault(name.strip().lower(), set()).add(pid)
            coord_problem = parse_place_coords(place)[2]
            if coord_problem:
                findings.append(Finding('W', 'W109', places_path,
                                        coord_problem.removeprefix('places/places.yaml: ')))

    # `walk_files`/read recorders, not rglob + bare read_text: lint's whole
    # product is the sentence "your archive matches the spec", and either
    # would hand it that sentence over material it never actually read - a
    # folder rglob silently skipped, or a file whose bytes would not decode
    # (#68: `UnicodeDecodeError` is a ValueError, not an OSError, so the
    # `except OSError` this codebase uses everywhere else does not catch it,
    # and the read used to raise straight out of `fha lint`). Every record
    # read below shares these two recorders; W123/W128 report what they
    # caught at the end of the run.
    on_error = unreadable_dir_recorder(registry.unreadable_dirs)
    on_decode_error = registry.note_undecodable
    registry.set_aside = read_set_aside(archive_root)

    # W152: capture history left at `.cache/capture_log.jsonl`, where no tool
    # reads it and backups and git skip it - one cache wipe from gone.
    old_capture_log = archive_root / '.cache' / 'capture_log.jsonl'
    if old_capture_log.is_file():
        findings.append(Finding('W', 'W152', old_capture_log,
            'Older capture history is still in .cache/capture_log.jsonl, where no tool '
            'reads it and backups skip it, so those searches are missing from "already '
            'searched". Move it into the notes folder: if notes/capture-log.jsonl does not '
            'exist, move the file there under that name; if it does, paste this file\'s '
            'lines at the top of it. Then delete .cache/capture_log.jsonl and run '
            '`fha index`.'))

    # Notes: load questions + research for E009 check
    questions_path = archive_root / 'notes' / 'questions.md'
    if questions_path.exists():
        text = read_text_or_report(questions_path, on_decode_error=on_decode_error)
        if text is not None:
            registry.questions_content = text
            for info in parse_question_blocks(text).values():
                if info.get('id'):
                    registry.hypothesis_def_paths.setdefault(info['id'], []).append(
                        questions_path)

    # People
    people_root = archive_root / 'people'
    if people_root.exists():
        for path in _walk_ahead(
                registry, sorted(walk_files(people_root, suffix='.md', on_error=on_error))):
            rec = _process_person_file(path, registry, findings)
            # Collect research file content for E009. The record it just read
            # comes back so the kind is decided by CONTENT here too: a file
            # named `…_research_P-….md` that carries a person record is that
            # person's profile (SPEC §13's kind slot is also a legal last given
            # name), and a profile's own ## Open Questions is a plain list for
            # relatives (SPEC §16b), never §17b question entries. Reading it as
            # research pulled her whole file into the E009 scope.
            if rec is not None and is_person_file_kind(path, 'research', rec['meta']):
                text = rec.get('text')
                if text is None:   # a record kept from an earlier `--changed` run
                    text = read_text_or_report(path, on_decode_error=on_decode_error)
                if text is not None:
                    registry.research_content[path] = text

    # Sources
    sources_root = archive_root / 'sources'
    if sources_root.exists():
        for path in _walk_ahead(
                registry, sorted(walk_files(sources_root, suffix='.md', on_error=on_error))):
            _process_source_file(path, registry, findings)

    # Events (SPEC §15a): read through the one shared reader, which never
    # raises. A file that will not read stays on the list, so W175 can say
    # so; its e-id still counts as a record from its filename, so links to
    # it elsewhere are not reported as broken.
    for event in read_events(archive_root, on_error=on_error,
                             on_decode_error=on_decode_error):
        registry.events.append(event)
        if '<!--' in (event.body or ''):
            # The event's file as written, so the line is the file's own.
            event_text = read_text_or_report(event.path, on_decode_error=on_decode_error)
            if event_text is not None:
                _check_private_fences(event_text, event.path, findings)
        eid = event.id if id_type_of(event.id) == 'E' else ''
        if not eid:
            parsed = parse_filename(event.path)
            if parsed and parsed.get('id_type') == 'E':
                eid = normalize_id(parsed['id_str'])
        if eid:
            registry.event_paths.setdefault(eid, []).append(event.path)
            registry.all_record_ids.setdefault(eid, event.path)

    # Notes FTS (for token refs)
    notes_root = archive_root / 'notes'
    if notes_root.exists():
        for path in sorted(walk_files(notes_root, suffix='.md', on_error=on_error)):
            text = read_text_or_report(path, on_decode_error=on_decode_error)
            if text is None:
                continue
            if registry.record_texts is not None:
                registry.record_texts[str(path)] = (text,)
            _collect_token_refs(text, path, registry)
            _check_private_fences(text, path, findings)
            # Collect H-ids from notes
            for m in ID_RE.finditer(text):
                if m.group(1).upper() == 'H':
                    registry.hypothesis_ids.add(normalize_id(m.group(0)))

    # Place pages (SPEC §15): the owner's prose is link-checked like any
    # record's; the lists the tools keep on the page are not his to fix, so
    # only `place_page_prose_lines` is read, with the file's own line numbers.
    for path in place_page_files(archive_root):
        text = read_text_or_report(path, on_decode_error=on_decode_error)
        if text is None or not is_place_page(path, text):
            continue
        registry.place_pages.append((path, text))
        _collect_token_refs('\n'.join(place_page_prose_lines(text)), path, registry)
        _check_private_fences(text, path, findings)

    # W146: one h-id written on two working answers. SPEC §7: an h-id is
    # never reused - with two, `fha find` and the report show only one guess
    # and the other silently disappears from them.
    for hid, def_paths in sorted(registry.hypothesis_def_paths.items()):
        if len(def_paths) < 2:
            continue
        where = ', '.join(sorted({p.relative_to(archive_root).as_posix()
                                  if p.is_relative_to(archive_root) else str(p)
                                  for p in def_paths}))
        findings.append(Finding(
            'W', 'W146', def_paths[0],
            f'{fmt_id_display(hid)} is written on {len(def_paths)} working answers '
            f'({where}). Each guess needs its own h-id, or the tools show only one '
            'of them. Keep it on one entry and give the other a new id '
            '(`fha id mint H`).'))


def _walk_ahead(registry: Registry, paths: list[Path]) -> Iterable[Path]:
    """The walk's files, read ahead (`_lib.read_ahead`) when this run reads
    them all from disk; a narrowed `--changed` run opens only a few."""
    return read_ahead(paths) if registry.unchanged_records is None else paths


def _read_walk_record(registry: Registry, path: Path) -> dict:
    """The walk's read of one person or source file: from disk, with the
    file's whole text under `text`, or, in a narrowed `--changed` run, from
    the records kept for files unchanged since the ref (`_UnchangedRecords`),
    without it."""
    if registry.unchanged_records is not None:
        return registry.unchanged_records.read(path, registry.note_undecodable)
    texts: dict[Path, str] = {}
    rec = read_record(path, on_decode_error=registry.note_undecodable, keep_text=texts)
    rec['text'] = texts.get(path)
    return rec


def _keep_text(registry: Registry, path: Path, rec: dict) -> None:
    """Keep a record's text for a narrowed run's scope (`Registry.record_texts`)."""
    if registry.record_texts is not None:
        registry.record_texts[str(path)] = (rec.get('frontmatter') or '',
                                            rec.get('body') or '')


def _defer_or_run(registry: Registry, path: Path, check) -> None:
    """Run a one-file check on `path` now, or, in a narrowed `--changed`
    run, once the scope is known and only if the report keeps `path`.

    Only for a slow check that reads nothing but this one file and what the
    walk had already read before it (the people, for a source), and writes
    nothing but findings on `path` whose codes are not in
    `_ALWAYS_KEPT_WITH_CHANGED`: skipping it then drops only findings the
    report would drop. The deferred checks still run in the walk's order, so
    the findings come out as they did."""
    if registry.deferred_checks is None:
        check()
    else:
        registry.deferred_checks.append((path, check))


def _register_unread_record_id(path: Path, registry: Registry) -> None:
    """Claim a skipped record's ID from its FILENAME so the archive around it
    still lints (#68).

    A record whose bytes will not decode is skipped (W128), and a skipped
    record used to take its ID out of `all_record_ids` with it - so every
    `[[P-…]]` pointing at Great-Grandma became an E004 "references unknown
    person", and every source citing her an E005. Six invented errors, in
    files that are perfectly correct, about a person who is right there on
    disk: the human would go looking for a broken link and find nothing wrong.

    SPEC §13 puts the ID in the filename as well as the frontmatter, and the
    filename is bytes this pass CAN read. Registering it says the only true
    thing available - "a record with this ID exists at this path" - and
    nothing more: the file is still absent from `person_meta`/`source_meta`,
    so none of the checks that need its CONTENT run over an empty stand-in
    (no `name:`, no vitals, no claims, no summary). A file with no ID in its
    name registers nothing; there is nothing to register.
    """
    parsed = parse_filename(path)
    rid = normalize_id(str(parsed.get('id_str', ''))) if parsed else ''
    if rid:
        registry.unread_record_ids.add(rid)


def _process_person_file(path: Path, registry: Registry,
                         findings: list[Finding]) -> dict | None:
    """Process one person file into the registry, with file-level checks.

    Returns the record it read (frontmatter + body), or None for a file that
    is not a record at all (a `_TEMPLATE.*` copy). The caller needs the same
    frontmatter to decide whether this is a research companion, and reading
    the file twice to answer the same question is how the two readings drifted
    apart in the first place.
    """
    if is_template_file(path):
        return None   # `_TEMPLATE.*` is a teaching template, not a record
    rec = _read_walk_record(registry, path)
    if rec.get('undecodable'):
        # The file's bytes are not UTF-8, so nothing below was read from it
        # (#68). Returning here rather than checking an empty record is the
        # whole point: every check downstream would otherwise report a missing
        # `id:`, a filename that disagrees with frontmatter, and an absent
        # `name:` - three errors invented out of bytes nobody read, aimed at a
        # record that is very probably correct. The file earns exactly one
        # W128, already recorded by the callback above.
        _register_unread_record_id(path, registry)
        return None
    meta = rec['meta']

    # Parse errors → E010
    for code, msg in rec['parse_errors'] + [('E010', m) for _field, m in rec['field_errors']]:
        findings.append(Finding('E', code, path, msg))
    _keep_text(registry, path, rec)
    _defer_or_run(registry, path, lambda: _check_frontmatter_text_cut_by_hash(
        path, rec.get('frontmatter') or '', PERSON_FREE_TEXT_FIELDS, findings, 'person'))

    pid_raw = str(meta.get('id', ''))
    pid = normalize_id(pid_raw)
    id_placeholder = _is_placeholder_id(pid_raw)

    # E002: ID format check. A template placeholder (`P-__________`) is not
    # malformed - it is the shipped "fill me in later" value, handled as a
    # MISSING id below so the record stays auto-mintable, never a hard error.
    if pid_raw and not id_placeholder and not is_valid_id(pid_raw):
        findings.append(Finding('E', 'E002', path, f'Malformed ID: {pid_raw!r}'))

    # What this file IS: its own content first, the filename as a hint.
    #
    # SPEC §13 puts the companion kind immediately before the P-id
    # (`hartley__thomas_timeline_P-…`), but underscores are legal inside given
    # names, so that slot is shared with the last given name and the grammar
    # cannot separate them. Reading the stem alone filed Marie Timeline
    # Hartley's record under the companion paths, where none of the §9 profile
    # checks run - and lint reported the archive clean while she had no index
    # row anywhere (`_lib.carries_person_record_fields`). Content can only
    # promote a file to a profile, never demote one, so a sparse stub named as
    # a profile stays a profile.
    stem = path.stem
    parsed = parse_filename(path)
    is_person_record = carries_person_record_fields(meta)
    is_companion = bool(
        parsed and parsed.get('is_companion', False) and not is_person_record)

    # W122: the filename and the content disagree, and the tools resolved it
    # in the content's favour. Reported rather than settled in silence - the
    # human is the only one who knows whether "Timeline" is this person's name.
    if parsed and parsed.get('kind_ambiguous') and is_person_record:
        findings.append(Finding('W', 'W122', path,
                                _w122_message(path, parsed, meta)))

    # h-ids defined by this file's question entries (SPEC §17b), before any
    # id checks so a mid-graduation (id-less) file's working answers still
    # count as existing records for E004.
    _check_old_hypotheses_section(rec['body'], path, findings)
    for hid in _hypothesis_definitions(rec['body']):
        registry.hypothesis_ids.add(hid)
        registry.hypothesis_def_paths.setdefault(hid, []).append(path)

    if id_placeholder:
        registry.placeholder_id_paths.add(path)
        if parsed:
            # The filename already carries the real code; the frontmatter just
            # wasn't updated. That is the E003 filename-vs-record mismatch, with
            # the fix being a paste, not a mint.
            findings.append(Finding('E', 'E003', path,
                f'id: is still the template placeholder {pid_raw!r}, but the filename '
                f'already carries {fmt_id_display(parsed["id_str"])} - paste that code '
                f'into the id: line.'))
        # From here the record is treated as having no id at all: no E002, and
        # (when the filename has no id either) it lands on the auto-mintable
        # list, where --fix-ids replaces the placeholder with a fresh id.
        pid_raw, pid = '', ''

    # E002: Filename grammar check
    if pid and not is_companion:
        # Profile filename: {primary_sort_name}__{given}[_{kind}]_{P-id}.md
        # (the sort-name slot may be empty: a surname-less `__caesar_P-…`).
        if _PERSON_FILENAME_RE.fullmatch(stem):
            pass
        elif '__' not in stem:
            # No double-underscore sort separator. Don't reject a hand-named
            # one-word file (SPEC §13): guide toward the grammar. The surname-less
            # convention is to LEAD with `__` (`__caesar_P-…`); a name that should
            # sort under a surname wants `{surname}__{given}_P-…`.
            findings.append(Finding('W', 'W117', path,
                f'Person filename {path.name} has no "__" sort separator. The sort '
                f'name goes before "__" ({{surname}}__{{given}}_p-…); for someone with '
                f'no surname, lead with the double underscore (__{stem.split("_")[0]}_p-…). '
                f'Rename if it should sort under a surname; otherwise this is fine.'))
        else:
            findings.append(Finding('E', 'E002', path,
                f'Person filename fails SPEC §13 grammar: {path.name}'))
    elif pid and is_companion:
        if not _PERSON_FILENAME_RE.fullmatch(stem):
            findings.append(Finding('E', 'E002', path,
                f'Person companion filename fails SPEC §13 grammar: {path.name}'))
    elif not parsed and 'P-' in stem.upper():
        findings.append(Finding('E', 'E002', path,
            f'Person filename missing valid trailing P-id: {path.name}'))

    # E003: Filename ID vs record ID
    if parsed and pid:
        file_id = normalize_id(parsed['id_str'])
        if file_id != pid:
            findings.append(Finding('E', 'E003', path,
                f'Filename ID {file_id!r} ≠ record id {pid!r}'))

    if not pid:
        # Generated companion files (timeline, sources-index, draft-queue) carry
        # no frontmatter `id:`, but their filename still encodes the P-id; derive
        # it from there so W110 placement checks (which scan person_companion_paths)
        # still see these files instead of silently missing stray ones.
        if is_companion and parsed:
            pid = normalize_id(parsed['id_str'])
            registry.person_companion_paths.setdefault(pid, []).append(path)
        elif parsed and not meta and not rec['parse_errors'] and not rec.get('undecodable'):
            # A person file whose `---` block is gone (#267 review): nothing
            # raises and nothing reports, but every tool now reads no name, no
            # `living:` and no `restricted:` - exporters withhold the person
            # and point the human here, so this must say what is wrong.
            findings.append(Finding('E', 'E010', path,
                'Person record has no frontmatter block: the `---` line at the top '
                'and the fields under it (id:, name:, living:, ...) are missing or '
                'empty, so no tool can read who this is or whether they asked to '
                'be left out. Put back the opening and closing `---` lines around '
                'the fields (compare another person file), then run `fha index`.'))
        elif not pid_raw and parsed is None and not _never_mintable(path):
            # A hand-authored, id-less record (no `id:`, no `_{P-id}` in the
            # filename). Not an error - auto-mintable on the next `fha lint
            # --fix-ids`. Surfaced (not silently dropped, which was the data-loss
            # trap) so the human sees it. GENERATED views (a couple folder's
            # sources-index.md) and README.md files are id-less BY DESIGN, never
            # mintable - see _never_mintable.
            registry.idless_records.append((path, 'P'))
        # Can't do further cross-reference checks without an id, but the record
        # still goes back to the caller: its content is what decides whether
        # this is a research companion, id or no id.
        return rec

    # Register in registry
    if is_companion:
        registry.person_companion_paths.setdefault(pid, []).append(path)
        # Accumulate companion body text so _needs_sourcing_backlog can scan TODOs
        # across all files belonging to this person, not just the profile.
        registry.person_bodies[pid] = registry.person_bodies.get(pid, '') + '\n' + rec['body']
    else:
        registry.person_profile_paths.setdefault(pid, []).append(path)
        registry.person_meta[pid] = meta
        registry.person_bodies[pid] = rec['body']
        registry.profile_bodies[path] = rec['body']

    registry.all_record_ids[pid] = path

    # E010: Required fields (only on profile files, not companions). One that
    # is there but holds the wrong kind of thing was named above.
    misread = dict(rec['field_errors'])
    if not is_companion:
        for field in REQUIRED_PERSON_FIELDS:
            if meta.get(field) in (None, '') and field not in misread:
                findings.append(Finding('E', 'E010', path,
                    f'Person profile missing required field: {field!r}'))
        # W141: sex outside SPEC §9's vocabulary (an old `U` included).
        sex = meta.get('sex')
        if sex not in (None, '') and str(sex).strip() not in PERSON_SEX_VALUES:
            finding = _vocab_finding(path, 'Person record', 'sex', sex,
                                     sorted(PERSON_SEX_VALUES))
            finding.message += (f' To fix it: fha person set-sex {meta.get("id") or "<p-id>"} '
                                'M|F|intersex|unknown')
            findings.append(finding)
        # E014 / W109: the provisional `birth:` / `death:` estimate (SPEC §9)
        # is EDTF too. A season (`1880-21`) or a day no calendar has written
        # there was read as no date at all, and nothing said so (#506).
        for field in sorted(PROVISIONAL_VITAL_FIELDS):
            raw = meta.get(field)
            _check_date_value('' if raw is None else raw, field, 'Person record: ',
                              path, findings)
        # W109: a day under `external_reviewed:` (SPEC A.7) nothing can compare.
        _days, bad_days = external_reviewed_days(meta)
        for site, written in bad_days.items():
            findings.append(Finding('W', 'W109', path,
                'Person record: external_reviewed: '
                + (f'{site}: {written or "(nothing)"} is not a past day. Write the day '
                   f'someone last looked at {site} as year-month-day, such as 2026-06-11.'
                   if site else
                   f'reads {written!r}, not a list of sites. Write one indented line per '
                   'site under it, such as `wikitree: 2026-06-11`.')))
        # W109: one site under two spellings, where a tool would read only one.
        spelt: dict[str, set[str]] = {}
        for field in ('external_ids', 'external_reviewed', 'external_duplicates'):
            block = meta.get(field)
            for site in block if isinstance(block, dict) else ():
                spelt.setdefault(str(site).strip().lower(), set()).add(str(site))
        for site, names in spelt.items():
            if len(names) > 1:
                findings.append(Finding('W', 'W109', path,
                    f'Person record: the site {site} is written {" and ".join(sorted(names))}, '
                    f'so a page there can be missed. Write {site}: everywhere under '
                    'external_ids:, external_reviewed: and external_duplicates:.'))
        # W109: a second page (`external_duplicates:`) no list can read.
        for site, wrong, _left_out in external_pages(meta)[1]:
            findings.append(Finding('W', 'W109', path,
                f'Person record: external_duplicates: {(site + ": ") if site else ""}{wrong}. '
                'Under each site, write one line per page, such as '
                '`- {id: Hartley-7001, reviewed: 2026-06-11}`; the date may be left out.'))
        # W154: a `relationships:` entry backed by a single `claim:` key, the
        # old one-entry-per-claim shape. No tool reads that key, so the tie
        # reads as unsourced until it is written `claims: [...]`.
        old_claim_keys = [e for e in (meta.get('relationships') or [])
                          if isinstance(e, dict) and 'claim' in e]
        if old_claim_keys:
            findings.append(Finding('W', 'W154', path,
                f'{len(old_claim_keys)} relationships: '
                f'{"entry links its claim" if len(old_claim_keys) == 1 else "entries link their claim"} '
                'with `claim:`, an old key the tools no longer read, so the tie reads as '
                'unsourced. Rename it to `claims:` and put the link in a list: '
                '`claim: "[[c-…]]"` becomes `claims: ["[[c-…]]"]`. Where two entries name '
                'the same person in the same role, keep one and list both claims in it.'))

    # Collect token refs from body
    _collect_token_refs(rec['body'], path, registry, line_offset=_body_line_offset(rec))
    _check_private_fences(rec['body'], path, findings, line_offset=_body_line_offset(rec))

    # merged_into: the survivor id counts as a known record (W107 resolves through it)
    merged_into = normalize_id(str(meta.get('merged_into', '')))
    if merged_into:
        registry.all_record_ids.setdefault(merged_into, path)

    return rec


def _photo_heal_route(registry: Registry) -> str:
    """How `fha reconcile` could re-tie a moved photo here (#289): the shared
    `_lib.photo_reconcile_route` answer ('catalog', 'exif' or 'none'), worked
    out once per lint run and kept on the registry, because the catalog check
    walks the photos root and must not run once per entry."""
    if registry.photo_heal_route is None:
        registry.photo_heal_route = photo_reconcile_route(
            registry.archive_root, registry.fha_config)
    return registry.photo_heal_route


def _missing_photo_message(file_path_str: str, registry: Registry) -> str:
    """E011 text for a photos-root `files:` entry whose file is not on disk.

    A photo is never renamed and carries its source's ID as an embedded
    keyword, not in its name, so its fix differs from a document's: the
    reconcile command needs the keyword (see `_photo_heal_route`), and an entry
    that is not a photo at all has no keyword to be found by. Each branch
    names what will work; the roots: hint stays, since a changed mapping
    looks the same from here and no reconcile can fix it.
    """
    roots_hint = ('if the roots: mapping in fha.yaml changed instead, see the '
                  'W121 finding on fha.yaml - reconcile cannot help there, '
                  'because nothing moved')
    hand_edit = (f"edit the `file: {file_path_str}` line in this record's "
                 "frontmatter to the photo's new path under photos/")
    name = file_path_str.replace('\\', '/').rsplit('/', 1)[-1]
    if not is_catalogued_photo_name(name):
        return (f'Inventory file not found on disk: {file_path_str!r} - it sits '
                'in the photos folder but is not a photo, so `fha reconcile` has '
                f'no keyword to find it by. If you moved it, {hand_edit}; '
                f'{roots_hint}')
    route = _photo_heal_route(registry)
    if route == 'none':
        return (f'Inventory file not found on disk: {file_path_str!r} - if you '
                f'moved the photo within the photos folder, {hand_edit}. '
                '(Reconcile finds a moved photo by the SOURCE: keyword inside '
                'it, but here there is no up-to-date photo catalog and no '
                'exiftool to read that keyword with. Once exiftool is installed '
                '- `fha doctor` checks it - `fha reconcile --with-exif` can do '
                'this for you.) '
                f'{roots_hint[0].upper()}{roots_hint[1:]}')
    command = '`fha reconcile`' if route == 'catalog' else '`fha reconcile --with-exif`'
    return (f'Inventory file not found on disk: {file_path_str!r} - if the photo '
            f'was moved within the photos folder, {command} finds it again by '
            'the SOURCE: keyword inside it and re-ties this record (preview with '
            f'--dry-run). If the photo never got that keyword (it was attached by '
            f'hand), {hand_edit}, or run {command} to see same-named candidates; '
            f'{roots_hint}')


# Fields SPEC 2.1 retired. An older record keeps working with them in place -
# no tool reads them - so a leftover is one gentle line per record, never an
# error: the owner deletes it when convenient, or never.
_RETIRED_CLAIM_FIELDS = ('significance', 'significance_reason', 'asset')
_RETIRED_FILE_FIELDS = ('language', 'digitized')


def _check_retired_fields(meta: dict, claims: list, path: Path,
                          findings: list[Finding]) -> None:
    """W143: name, once per source record, any retired field it still carries."""
    found: list[str] = []
    for f in (meta.get('files') or []):
        if isinstance(f, dict):
            found += [k for k in _RETIRED_FILE_FIELDS if k in f and k not in found]
    for claim in claims or []:
        if isinstance(claim, dict):
            found += [k for k in _RETIRED_CLAIM_FIELDS if k in claim and k not in found]
    if found:
        names = ', '.join(f'`{k}`' for k in found)
        findings.append(Finding('W', 'W143', path,
            f'This record still carries {names}, which the archive no longer uses '
            '(SPEC 2.1); nothing reads it, so it is safe to delete those lines.'))


# A `## AI Passes` body heading: where records once kept their AI passes.
_AI_PASSES_SECTION_RE = re.compile(r'^##[ \t]+AI[ \t]+Passes[ \t]*$', re.MULTILINE | re.IGNORECASE)


def _check_ai_passes(meta: dict, body: str, path: Path, findings: list[Finding]) -> None:
    """W144: AI passes a reader cannot use (SPEC §14, AI contract rule 3).
    Each `ai_passes:` entry is a mapping with `date` (EDTF), `by` and `task`;
    `note` is optional. A record still keeping its passes in a `## AI Passes`
    body section is named too: no tool reads that section, so those passes
    are invisible until they move into the frontmatter. A warning: the pass
    happened either way, and a later reader only loses the who or when of it."""
    if _AI_PASSES_SECTION_RE.search(body or ''):
        findings.append(Finding('W', 'W144', path,
            'This record keeps its AI passes in a `## AI Passes` section, which the '
            'tools no longer read. Move each pass into the `ai_passes:` list in the '
            'frontmatter, one `- {date: 2026-06-11, by: <model>, task: claims}` entry '
            'per pass (SPEC §14), then delete the section.'))
    if 'ai_passes' not in meta:
        return
    passes = meta.get('ai_passes')
    shape = ('each entry is `- {date: 2026-06-11, by: <model>, task: claims}` '
             '(SPEC §14)')
    if not isinstance(passes, list):
        findings.append(Finding('W', 'W144', path,
            f'ai_passes: should be a list of passes - {shape}.'))
        return
    for n, entry in enumerate(passes, 1):
        if not isinstance(entry, dict):
            problem = 'is not a date/by/task entry'
        else:
            missing = [k for k in ('date', 'by', 'task')
                       if not str(entry.get(k) or '').strip()]
            if missing:
                problem = 'has no ' + ' or '.join(f'{k}:' for k in missing)
            elif not is_valid_edtf(str(entry.get('date')).strip()):
                problem = f'has a date: that is not a date ({entry.get("date")!r})'
            else:
                continue
        findings.append(Finding('W', 'W144', path,
            f'ai_passes: entry {n} {problem} - {shape}.'))


def _check_main_file_mark(meta: dict, path: Path, findings: list[Finding]) -> None:
    """W145: a source whose main-file mark (SPEC §14 `is_primary: true` - the
    file a reader opens first) is unclear: more than one entry carries it, or
    an entry still says `role: primary`, the old mark no tool reads, so the
    file it meant is not opened first. A record marking no file is not
    reported: a reader opens its only file. A warning: every file is still
    listed and found; only which to open first is unclear."""
    files = meta.get('files')
    if not isinstance(files, list):
        return
    entries = [e for e in files if isinstance(e, dict) and e.get('file')]
    flagged = [e for e in entries if flag_true(e.get('is_primary'))]
    old_mark = [e for e in entries
                if str(e.get('role') or '').strip().lower() == 'primary']
    if old_mark:
        shown = ', '.join(str(e.get('file')) for e in old_mark)
        fix = ('Delete that `role: primary` line'
               if flagged else
               'Replace that `role: primary` line with `is_primary: true` on the file '
               'to open first')
        findings.append(Finding('W', 'W145', path,
            f'{shown} says `role: primary`, an old way of marking the main file that '
            f'the tools no longer read. {fix} (SPEC §14).'))
    if len(flagged) <= 1:
        return
    shown = ', '.join(str(e.get('file')) for e in flagged)
    findings.append(Finding('W', 'W145', path,
        f'{len(flagged)} files are marked as this source\'s main file ({shown}); '
        'keep `is_primary: true` on one only. For a photo, '
        '`fha source set-primary <s-id> --file NAME` makes the change.'))


# A frontmatter `people:` list line holding a bare person ID and a comment.
_PEOPLE_ID_COMMENT_RE = re.compile(
    r'^\s*-\s*["\']?([Pp]-[0-9a-hjkmnp-tv-z]{10})["\']?\s+#\s*(.*?)\s*$')


def _check_people_name_comments(path: Path, frontmatter: str, registry: Registry,
                                findings: list[Finding]) -> None:
    """W151: a source's `people:` still written the old way, a bare ID with
    the person's name as a comment (`- p-…  # Margaret Cole`). The tools read
    the ID; the name sits in a comment no tool reads or keeps current. A
    comment that is anything but the person's name is a note and is left
    alone."""
    lines = f'---\n{frontmatter}\n---'.split('\n')
    span = frontmatter_fence_span(lines)
    in_people = False
    hits: list[tuple[str, str]] = []
    for line in lines[span[0] + 1:span[1]]:
        if line[:1] not in (' ', '\t', '-') and line.strip():
            in_people = line.split(':', 1)[0].strip() == 'people'
            continue
        if not in_people:
            continue
        m = _PEOPLE_ID_COMMENT_RE.match(line.rstrip('\r'))
        if not m:
            continue
        pid = normalize_id(m.group(1))
        name = str((registry.person_meta.get(pid) or {}).get('name') or '').strip()
        if name and ' '.join(m.group(2).split()).casefold() == ' '.join(name.split()).casefold():
            hits.append((pid, name))
    if hits:
        shown = ', '.join(f'`- "[[{pid}|{name}]]"`' for pid, name in hits)
        findings.append(Finding('W', 'W151', path,
            f'people: lists {len(hits)} '
            f'{"person" if len(hits) == 1 else "people"} the old way, an ID with the '
            'name as a comment after it, which no tool reads or keeps up to date. '
            f'Write each as a link with the name in it instead: {shown}.'))


# The `fha claim` flag that rewrites each free-text claim field (W156).
_CLAIM_FIELD_FLAGS = {'value': '--value', 'notes': '--notes',
                      'place_text': '--place-text', 'anchor': '--anchor'}


def _check_claim_text_cut_by_hash(path: Path, body: str,
                                  findings: list[Finding]) -> None:
    """W156: a claim's free text cut short at a ` #` (#355).

    `value: Lot #4 of block 2` reads as "Lot": YAML takes the rest as a
    comment, and the index, timelines and site show the stub with no
    warning. Found in the raw claims block (`_lib.claim_fields_cut_by_hash`),
    since the parsed value has already lost the tail. The fix is the
    human's: `fha claim --value` (or quotes typed by hand) keeps the whole
    line; a real comment can simply be deleted. Nothing here edits a claim.

    The command is offered only for text a pasted command carries intact in
    every Windows shell: for a `$`, a backtick, a straight or curly `"`
    (`_lib.needs_powershell_quote`), PowerShell and Command Prompt need
    different spellings (`_lib.shell_quote` prints
    PowerShell's, #400), so for those the hand-quoted line is the one fix
    given (a command that saved different words would be worse than
    none)."""
    for hit in claim_fields_cut_by_hash(body):
        cid, key, whole = hit['claim_id'], hit['key'], hit['whole']
        who = f'Claim {fmt_id_display(cid)}' if cid else 'A claim'
        hand = f'`{key}: {yaml_inline(whole)}`'
        flag = _CLAIM_FIELD_FLAGS.get(key)
        if cid and flag and not needs_powershell_quote(whole):
            fix = (f'run `{fha_launcher()} claim {fmt_id_display(cid)} {flag} '
                   f'{shell_quote(whole)}`, or put quotes around it by hand: {hand}')
        else:
            fix = f'put quotes around it by hand in the record file: {hand}'
        # `value_org` is kept in the file but shown by no tool.
        shown = ('is read' if key not in _CLAIM_FIELD_FLAGS
                 else 'reaches the index, timelines and the site')
        if key == 'notes':
            aside = 'it can simply be deleted'
        else:
            aside = 'it can simply be deleted, or moved into notes: to keep it'
        read = f'Only {hit["kept"]!r} {shown}' if hit['kept'] else f'Nothing {shown}'
        findings.append(Finding('W', 'W156', path,
            f'{who}\'s {key}: stops at the "#". {read}; '
            f'"{hit["dropped"]}" is read as a hidden comment and dropped. If it is all '
            f'part of the {key}, {fix}. If the part after # is a real comment, {aside}.'))


# The `fha person` flag that rewrites just that one frontmatter field (W157).
# Only the estimate places qualify: `fha person rename` would also rename the
# person's files, which is more than putting quotes around a line.
_PERSON_FIELD_FLAGS = {'birth_place': '--birth-place', 'death_place': '--death-place'}


def _check_frontmatter_text_cut_by_hash(path: Path, block: str, fields: dict,
                                        findings: list[Finding],
                                        record: str = 'record') -> None:
    """W157: a displayed frontmatter field cut short at a ` #` (#364).

    `title: Deed to Lot #4 of block 2` reads as "Deed to Lot": YAML takes the
    rest as a comment, and every page, the index and the site show the stub
    with no warning. The frontmatter twin of W156, found the same way
    (`_lib.text_fields_cut_by_hash` on the raw block) with the same fix
    rules: a command only when one rewrites just that field and the text
    survives being pasted (`_lib.needs_powershell_quote` false), else the hand-quoted
    line. A `#` two spaces or more past the text, with a space after it, is
    a comment written on purpose, as the templates do, and is left alone.
    `record` is `person`, `source`, `place` or `notes` (an inbox notes
    file, whose cut value `fha process` would copy into the new source);
    for `places.yaml` the hit names its place. Nothing here edits a
    record."""
    for hit in text_fields_cut_by_hash(block, fields):
        key, field, whole, rid = hit['key'], hit['field'], hit['whole'], hit['record_id']
        owner = ''
        if record == 'place':
            owner = f"place {fmt_id_display(rid)}'s " if rid else "a place's "
        if '.' in field:
            what = f'The {key}: under {owner}{field.split(".", 1)[0]}:'
        elif hit['item']:
            what = f'An entry of {owner}{key}:'
        else:
            what = f'{owner}{key}:'
            what = what[0].upper() + what[1:] if owner else what
        # A real comment after the text stays on the fixed line.
        hand = (f'`- {yaml_inline(whole)}{hit["aside"]}`' if hit['item'] and '.' not in field
                else f'`{key}: {yaml_inline(whole)}{hit["aside"]}`')
        where = {'place': 'places.yaml', 'notes': 'the notes file'}.get(record, 'the record file')
        flag = _PERSON_FIELD_FLAGS.get(field) if record == 'person' else None
        if rid and flag and not needs_powershell_quote(whole):
            fix = (f'run `{fha_launcher()} person estimate {fmt_id_display(rid)} {flag} '
                   f'{shell_quote(whole)}`, or put quotes around it by hand: {hand}')
        else:
            fix = f'put quotes around it by hand in {where}: {hand}'
        if record == 'notes':
            read = (f'Only {hit["kept"]!r} is read, so that is what `fha process` copies '
                    'into the new source' if hit['kept'] else
                    'Nothing is read, so `fha process` leaves it out of the new source')
        else:
            read = (f'Only {hit["kept"]!r} is read, so that is what every page, the index '
                    'and the site show' if hit['kept'] else
                    'Nothing is read, so every page, the index and the site show it empty')
        findings.append(Finding('W', 'W157', path,
            f'{what} stops at the "#". {read}; "{hit["dropped"]}" is read as a hidden comment'
            f'{"" if record == "notes" else " and dropped"}. If it is all part of the {key}, {fix}. If the '
            'part after # is a note to yourself, it can simply be deleted, or kept by '
            'leaving two spaces before the # and one after it.'))


def _subtype_misuse_message(cid: str, subtype: str, kind: str) -> str:
    """W158's words for one claim: what `subtype:` is for, and where the
    word written there belongs instead (`_lib.subtype_misuse` names the kind)."""
    head = (f'Claim {cid} says `subtype: {subtype}`, but subtype names the nature of '
            'the tie (biological, adoptive, step, foster, half and the like, SPEC §8.2), ')
    if kind == 'role':
        why = ("not anyone's part in it. Who plays which part belongs in `roles:` "
               '(`parent:`, `child:`, `spouse:`, `sibling:`).')
    elif kind == 'record':
        why = ("not what the record says. Keep that wording in the claim's `notes:`, "
               "and put each person's part in `roles:`.")
    else:
        why = ('not the degree of kinship. Say that with a role in `roles:` instead, '
               'for example a `grandchild:` or `cousin:` line naming each person.')
    return (f'{head}{why} Then write the nature in subtype, or delete the line when there '
            'is none to state (a parent and child with no subtype are read as '
            'biological). The family tree and the person pages read this word as the '
            'nature, so until it is fixed the tie shows with it.')


def _one_sided_roles(claim: dict, alias_map: dict[str, str]) -> list[str]:
    """W159: what is missing from a relationship claim's `roles:` map that
    names one side of a tie only, as the end of a sentence about the claim.

    Which half is missing is `_lib.relationship_sides_missing`, which
    `fha claim` asks before it writes one."""
    problems: list[str] = []
    no_tie = ('so it records no tie and nobody\'s family tree gains a link from it.')
    for have, lack, keys in relationship_sides_missing(claim, alias_map):
        if have == lack:
            tie = 'marriage' if have == 'spouse' else 'sibling'
            problems.append(
                f'names one person under `{have}:`, {no_tie} A {tie} tie needs both '
                f'people on that line: `{have}: [p-…, p-…]`.')
            continue
        under = ', '.join(f'`{k}:`' for k in keys)
        problems.append(
            f'names a {have} (under {under}) and no {lack}, {no_tie} '
            f'Add the {lack} to roles: (an indented `{lack}: [p-…]` line), or change '
            f'the role if this was not a {have} here.')
    return problems


def _check_inbox_notes(archive_root: Path, fha_config: dict,
                       findings: list[Finding]) -> None:
    """W157 for the notes files waiting in the inbox (SPEC §12.1).

    A `{stem}.notes.md` beside a scan, or a bundle folder's `notes.md`, can
    say `title: Deed to Lot #4 of block 2`. `fha process` copies its title,
    citation and the rest into the new source, so the cut text would land
    there too, and the notes file is deleted once it is used. Saying so
    while the item still waits gives the human the chance to add the quotes
    first. Only the frontmatter is read: the walk skips `processed/` (the
    kept originals) and the `_TEMPLATE` copy, and a file that will not open
    or decode is left to `fha process`, which refuses it with the fix."""
    inbox = resolve_path('inbox', fha_config, archive_root)
    if not inbox.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(inbox):
        if Path(dirpath) == inbox:
            dirnames[:] = [d for d in dirnames if d.casefold() != INBOX_PROCESSED_DIRNAME]
        for name in sorted(filenames):
            low = name.lower()
            if not (low == 'notes.md' or low.endswith('.notes.md')) or is_template_file(name):
                continue
            path = Path(dirpath) / name
            try:
                rec = read_record(path, on_decode_error=lambda _p: None)
            except OSError:
                continue
            if rec.get('undecodable'):
                continue
            _check_frontmatter_text_cut_by_hash(path, rec.get('frontmatter') or '',
                                                INBOX_NOTES_FREE_TEXT_FIELDS, findings,
                                                'notes')


def _process_source_file(path: Path, registry: Registry, findings: list[Finding]) -> None:
    """Process one source file into the registry, with file-level checks."""
    if is_template_file(path):
        return   # `_TEMPLATE.*` is a teaching template, not a record
    rec = _read_walk_record(registry, path)
    if rec.get('undecodable'):
        # Same as the person walk above: an unread source is reported as
        # unread (W128), never linted as an empty one (#68).
        _register_unread_record_id(path, registry)
        return
    meta = rec['meta']
    _keep_text(registry, path, rec)
    registry.source_file_lists.append((path, meta))   # W183/W184 ownership

    for code, msg in rec['parse_errors'] + [('E010', m) for _field, m in rec['field_errors']]:
        findings.append(Finding('E', code, path, msg))

    sid_raw = str(meta.get('id', ''))
    sid = normalize_id(sid_raw)
    id_placeholder = _is_placeholder_id(sid_raw)

    # E002: ID format. A template placeholder (`S-__________`) is handled as a
    # MISSING id below (auto-mintable), never as malformed - same doctrine as
    # the person walk.
    if sid_raw and not id_placeholder and not is_valid_id(sid_raw):
        findings.append(Finding('E', 'E002', path, f'Malformed ID: {sid_raw!r}'))
        return

    # E002 / filename grammar: {slug}_{S-id}.md
    stem = path.stem
    parsed = parse_filename(path)

    if id_placeholder:
        registry.placeholder_id_paths.add(path)
        if parsed:
            findings.append(Finding('E', 'E003', path,
                f'id: is still the template placeholder {sid_raw!r}, but the filename '
                f'already carries {fmt_id_display(parsed["id_str"])} - paste that code '
                f'into the id: line.'))
        sid_raw, sid = '', ''

    # A hand-authored, id-less record (no `id:`, no `_{S-id}` in the filename) is
    # a valid pre-machine state - auto-mintable, not an E002 grammar error.
    # GENERATED views and README.md files are id-less by design and are neither
    # mintable nor grammar-checked (same guard as the person walk).
    if not sid_raw and parsed is None:
        if not _never_mintable(path):
            registry.idless_records.append((path, 'S'))
        return
    if not _SOURCE_FILENAME_RE.fullmatch(stem):
        findings.append(Finding('E', 'E002', path,
            f'Source filename fails SPEC §13 grammar: {path.name}'))
    if parsed:
        file_id = normalize_id(parsed['id_str'])
        if sid and file_id != sid:
            findings.append(Finding('E', 'E003', path,
                f'Filename ID {file_id!r} ≠ record id {sid!r}'))

    if not sid:
        return

    # E001: duplicate source IDs
    if sid in registry.source_paths:
        findings.append(Finding('E', 'E001', path,
            f'Duplicate source ID {sid} (also in {registry.source_paths[sid]})'))

    registry.source_paths[sid] = path
    registry.source_meta[sid] = meta
    registry.source_bodies[sid] = rec.get('body') or ''
    registry.all_record_ids[sid] = path

    # E010: Required fields. One that is there but holds the wrong kind of
    # thing was named above.
    misread = dict(rec['field_errors'])
    for field in REQUIRED_SOURCE_FIELDS:
        if meta.get(field) in (None, '') and field not in misread:
            findings.append(Finding('E', 'E010', path,
                f'Source record missing required field: {field!r}'))

    # E005: a source's people: list must resolve, because index.py consumes it.
    # The field is now name-first-capable (`people: ["[[Ken Smith]]"]`): a bare
    # P-id that names no record is still the integrity error it always was, but a
    # name link is resolved against the alias map in Pass 2 (where every person is
    # known), so it is captured here rather than judged. An unresolved *name* is
    # never a hard error - it is forgiving input, not a typo'd ID.
    people_refs = link_field_refs(meta.get('people'))
    for ref in people_refs:
        if id_type_of(ref) == 'P' and not registry.has_person(normalize_id(ref)):
            findings.append(Finding('E', 'E005', path,
                f'Source people: references person {fmt_id_display(normalize_id(ref))} but no '
                'person record exists - create a stub with `fha stubs`, or fix the P-id.'))
    registry.source_links[sid] = {
        'people': people_refs,
        'places': link_field_refs(meta.get('places')),
    }

    # E007 / E017 / source_type check
    source_type = str(meta.get('source_type', ''))
    if source_type and source_type not in SOURCE_TYPES:
        findings.append(Finding('W', 'W109', path,
            format_source_type_error(source_type)))
    source_class = meta.get('source_class')
    if source_class not in (None, '') and str(source_class).strip() not in SOURCE_CLASS_VALUES:
        findings.append(_vocab_finding(path, 'Source', 'source_class', source_class,
                                       SOURCE_CLASS_VALUES))

    # W134 (#191 follow-up, #114): source_type: ephemera requires people: to
    # stay strictly empty (SPEC §14) - it is the one source_type whose entire
    # point is "kept for texture, names no one in the family," so a non-empty
    # people: list here is not a research gap to fill, it is the invariant
    # the type exists to promise being broken - by a hand edit, or an AI pass
    # that filled the field out of habit before checking the source_type. Left
    # unchecked, a resolved entry indexes straight into source_people
    # (index.py reads people: regardless of source_type) and the source then
    # wrongly appears on that person's page, packet, and timeline, exactly
    # what `ephemera` exists to avoid. Fires on ANY entry, resolved or not -
    # an unresolved name link would dodge E005 too, and it still contradicts
    # the strict-empty rule the moment it's written.
    if source_type == 'ephemera' and people_refs:
        count = len(people_refs)
        findings.append(Finding('W', 'W134', path,
            f'source_type: ephemera requires people: to stay empty (SPEC §14), '
            f'but this source lists {count} {"entry" if count == 1 else "entries"}: '
            f'{", ".join(str(r) for r in people_refs)}. If this is someone genuinely '
            'in your archive, ephemera is the wrong type for this source - re-type it '
            'to whatever fits (newspaper, book, ...) and keep the people: link. Only '
            'clear people: instead if this entry does not really belong here (a '
            'mistaken link, or a name not actually tied to anyone in your archive).'))

    # E017: DNA sources must be restricted AND keep their raw files under
    # documents/dna/ (SPEC §8.5.5). The `restricted` marker is open (SPEC §19,
    # TOOLING §3): any non-empty value satisfies the rule - the plain boolean,
    # `restricted: dna`, or another free-text type - so only an absent/false
    # flag fails E017.
    if source_type == 'dna':
        if not _is_restricted(meta.get('restricted')):
            findings.append(Finding('E', 'E017', path,
                'DNA source must have restricted: true'))
        for f in (meta.get('files') or []):
            if not isinstance(f, dict):
                continue
            fpath = str(f.get('file', '')).replace('\\', '/')
            parts = [seg for seg in fpath.split('/') if seg]
            if len(parts) < 2 or parts[0] != 'documents' or parts[1] != 'dna':
                findings.append(Finding('E', 'E017', path,
                    f'DNA source file must be under documents/dna/: {fpath!r}'))

    _check_ai_passes(meta, rec.get('body') or '', path, findings)
    _defer_or_run(registry, path, lambda: (
        _check_people_name_comments(path, rec.get('frontmatter') or '', registry, findings),
        _check_claim_text_cut_by_hash(path, rec.get('body') or '', findings),
        _check_frontmatter_text_cut_by_hash(path, rec.get('frontmatter') or '',
                                            SOURCE_FREE_TEXT_FIELDS, findings, 'source')))
    _check_main_file_mark(meta, path, findings)

    # E014: source_date EDTF check (forgiving: loose-but-clear → W109 suggestion)
    _check_date_value(meta.get('source_date', ''), 'source_date', '', path, findings)

    # Claims
    claims = rec['claims']
    registry.source_claims[sid] = claims

    # W114: claims typed under ## Claims without the ```yaml fence. read_record
    # already reads them (so no data is lost - they index fine), but the fence is
    # the canonical form; offer to wrap it rather than leave the record untidy.
    if rec.get('unfenced_claims'):
        registry.unfenced_claim_sources[sid] = path
        findings.append(Finding('W', 'W114', path,
            'Claims under "## Claims" are not in a ```yaml fence. They still read '
            'correctly, but run `fha lint --fix-claims-fence` to wrap them in the '
            'canonical fenced block.'))

    for claim in claims:
        if not isinstance(claim, dict):
            continue

        cid_raw = str(claim.get('id', ''))
        cid = normalize_id(cid_raw)
        cid_placeholder = _is_placeholder_id(cid_raw)
        if cid_placeholder:
            # A template placeholder (`C-__________`) counts as no id at all -
            # never E002 - and --fix-ids replaces it in place.
            cid_raw, cid = '', ''

        # E002: Claim ID format
        if cid_raw and not is_valid_id(cid_raw):
            findings.append(Finding('E', 'E002', path,
                f'Malformed claim ID: {cid_raw!r}'))
            continue

        if not cid:
            if cid_placeholder:
                findings.append(Finding('E', 'E010', path,
                    f'Claim id is still the template placeholder '
                    f'(value={claim.get("value", "?")!r}) - run `fha lint --fix-ids` '
                    f'to replace it with a real code, or fill one in by hand '
                    f'(`fha id mint C`).'))
            else:
                findings.append(Finding('E', 'E010', path,
                    f'Claim missing required field: id (value={claim.get("value", "?")!r})'))
            continue

        # E001: duplicate claim IDs
        if cid in registry.claim_ids:
            findings.append(Finding('E', 'E001', path,
                f'Duplicate claim ID {cid} (also in source {registry.claim_ids[cid]})'))
        registry.claim_ids[cid] = sid
        registry.all_record_ids[cid] = path

        # E010: Required claim fields
        for field in REQUIRED_CLAIM_FIELDS:
            if ((field not in claim or claim[field] in (None, '', []))
                    and f'{claim.get("id")}.{field}' not in misread):
                findings.append(Finding('E', 'E010', path,
                    f'Claim {cid} missing required field: {field!r}'))

        # E007: Claim type vocabulary
        claim_type = str(claim.get('type', ''))
        if claim_type and claim_type not in CLAIM_TYPES:
            findings.append(Finding('E', 'E007', path,
                f'Claim {cid} type {claim_type!r} is not a known claim type. '
                f'Use one of: {", ".join(sorted(CLAIM_TYPES))} '
                '(for anything else, use type: event or note with a free-text subtype:).'))

        # W153: `subtype: child-of` / `spouse-of`, an old way of saying which
        # part each person plays. No tool reads it: the roles: map says it,
        # and subtype: names the bond's nature (SPEC §8.2).
        old_subtype = str(claim.get('subtype') or '').strip().lower()
        if old_subtype in ('child-of', 'spouse-of'):
            if old_subtype == 'child-of':
                fix = ('Delete that line: the `roles:` map (`child:` and `parent:`) says '
                       'who is whose child. If you know the bond\'s nature, write it '
                       'instead, e.g. `subtype: adoptive`.')
            else:
                fix = ('Delete that line and make sure `roles:` names both people as '
                       '`spouse:` (e.g. `roles: {spouse: [p-…, p-…]}`) - without that, '
                       'this marriage is missing from the family tree.')
            findings.append(Finding('W', 'W153', path,
                f'Claim {cid} says `subtype: {old_subtype}`, an old way of writing a '
                f'relationship that the tools no longer read. {fix}'))

        # W158: a relationship claim's subtype that is not a nature at all.
        # The tree, the site and lint's own W115 read `subtype:` as the
        # nature of the tie, so `mother` or `survived-by` there gives the
        # person's page a second, odd line for the same child, and a careless
        # subtype is often the sign the roles were written carelessly too.
        if claim_type == 'relationship':
            misuse = subtype_misuse(claim.get('subtype'))
            if misuse:
                findings.append(Finding('W', 'W158', path,
                    _subtype_misuse_message(cid, str(claim.get('subtype')).strip(), misuse)))

        # E006: accepted claim must have reviewed
        # A blank `reviewed:` line is YAML null and reads as absent here, as it
        # does for W139 - not as the text 'None'.
        status = str(claim.get('status', ''))
        reviewed = str(claim.get('reviewed') or '').strip()
        if status == 'accepted' and not reviewed:
            findings.append(Finding('E', 'E006', path,
                f'Accepted claim {cid} has no reviewed: date saying when it was accepted. '
                f'Add `reviewed: YYYY-MM-DD` under its status: line, or run '
                f'`fha claim {cid} --status accepted` to record it as accepted today.'))
        # W139: SPEC 8.4 asks for the date on every settled verdict, not only
        # accepted. A warning rather than E006's error: an archive kept for
        # years holds many disputed or rejected claims marked before the rule
        # said so, nothing reads the date to decide anything, and an error
        # would stop every lint-gated step over a missing note of when.
        elif (status in ('disputed', 'rejected', 'superseded')
              and not str(claim.get('reviewed') or '').strip()):
            findings.append(Finding('W', 'W139', path,
                f'Claim {cid} is {status} but has no reviewed: date saying when that was '
                f'decided. Add `reviewed: YYYY-MM-DD` under its status: line (the day it '
                f'was decided, if you know it), or run `fha claim {cid} --status {status}` '
                f'to record it as decided today.'))

        # W142: the retired `needs-review` status (SPEC §8.1 has no such word).
        # No tool reads it any more, so the claim sits outside every review
        # queue until it is fixed; this names the fix rather than E019's bare
        # "not a valid status".
        if status.strip().lower() == RETIRED_NEEDS_REVIEW:
            findings.append(Finding('W', 'W142', path,
                f'Claim {cid} says `status: needs-review`, a word the archive no longer '
                'uses, so it is left out of every review list until it is changed. It '
                'meant "looked at, not settled yet", which is now written '
                '`status: suggested` with a `reviewed:` date: change the line to '
                '`status: suggested` and keep its `reviewed:` line (or add one with the '
                f'day it was last looked at), or run `fha claim {cid} --status suggested` '
                'to record it as looked at today.'))
        # E019: status / confidence must come from their controlled vocabularies
        # (SPEC §8.1, §8.5). A typo'd value lints clean today but silently drops
        # the claim from accepted-claim rollups, so catch it.
        elif status and status not in VALID_CLAIM_STATUS:
            findings.append(Finding('E', 'E019', path,
                f'Claim {cid} status {status!r} is not a valid review status. '
                f'Use one of: {", ".join(sorted(VALID_CLAIM_STATUS))}.'))
        conf_value = str(claim.get('confidence', ''))
        if conf_value and conf_value not in VALID_CONFIDENCE:
            findings.append(Finding('E', 'E019', path,
                f'Claim {cid} confidence {conf_value!r} is not valid - use high, medium, or low.'))

        # E014: Claim date EDTF check (forgiving: loose-but-clear → W109 suggestion)
        _check_date_value(claim.get('date', ''), 'date', f'Claim {cid}: ', path, findings)

        # W141: the Mills analysis words (SPEC A.3). Optional, so only a word
        # that is present and outside the list is reported; a warning, since
        # the claim still reads - the word is just never recognised.
        for field, valid in (('information', INFORMATION_VALUES),
                             ('evidence', EVIDENCE_VALUES)):
            word = claim.get(field)
            if word not in (None, '') and str(word).strip() not in valid:
                findings.append(_vocab_finding(path, f'Claim {cid}', field, word, valid))

        # E015: a relationship claim must have a roles: MAP (SPEC §8.3). A list
        # such as `roles: [parent, child]` names nobody's part, so like a missing
        # map it cannot say who is the parent and who the child.
        roles = claim.get('roles')
        if claim_type == 'relationship' and not (isinstance(roles, dict) and roles):
            problem = ('is missing its roles: map' if not roles else
                       'has a roles: line that is not a map of role to person')
            findings.append(Finding('E', 'E015', path,
                f'Claim {cid} (type: relationship) {problem}, so the tools cannot tell '
                'who is who. Write roles: on its own line, then one indented line per '
                'part naming who plays it, e.g. `child: p-…` and `parent: [p-…]` '
                '(or `spouse: [p-…, p-…]`). '
                f'`fha claim {cid} --role child:p-… --role parent:p-…` writes it.'))

        # W109: accepted claim missing notes when it's substantive OR a low-confidence vital
        sig = SIGNIFICANCE.get(claim_type, 'incidental')
        confidence = str(claim.get('confidence', ''))
        if status == 'accepted' and not claim.get('notes'):
            is_substantive = sig == 'substantive'
            is_low_confidence_vital = sig == 'vital' and confidence == 'low'
            if is_substantive or is_low_confidence_vital:
                findings.append(Finding('W', 'W109', path,
                    f'Claim {cid} ({claim_type}) is accepted but has no notes: context - '
                    'add a short notes: line explaining the evidence behind it.'))

    _check_retired_fields(meta, claims, path, findings)

    # E011: file inventory checks
    # In working-copy mode absent assets are assumed-present-elsewhere; skip.
    inventory_paths: set[str] = set()
    for f in (meta.get('files') or []):
        if not isinstance(f, dict):
            continue
        file_path_str = str(f.get('file', ''))
        file_status = str(f.get('status', ''))

        if not file_path_str:
            continue

        inventory_paths.add(_normalize_alias_path(file_path_str))
        if registry.is_working_copy:
            continue  # assets assumed-present on main machine; never flag as missing

        resolved = resolve_path(file_path_str, registry.fha_config, registry.archive_root)

        if not _resolved_within_asset_roots(resolved, registry):
            findings.append(Finding('E', 'E011', path,
                f'Inventory file {file_path_str!r} resolves outside the configured '
                "documents/photos roots - this looks like a hand-edited files: entry "
                "gone wrong (a '..' segment, or a doubled slash). `fha reconcile` "
                "cannot help (nothing moved): edit the file: value in this record's "
                'frontmatter by hand to a path that stays inside documents/ or '
                'photos/, then re-run.'))
            continue

        if not resolved.exists():
            if file_status == 'missing-fixture':
                # Allowed in example-archive/ and tests/fixtures/ as a W-level finding
                if registry.is_fixture:
                    pass   # allowed in fixture contexts, no warning needed
                else:
                    findings.append(Finding('E', 'E011', path,
                        f'status: missing-fixture is only allowed in example-archive/ or tests/fixtures/; '
                        f'file {file_path_str!r} is missing', missing=resolved))
            elif file_path_str.replace('\\', '/').split('/', 1)[0] == 'photos':
                findings.append(Finding('E', 'E011', path,
                    _missing_photo_message(file_path_str, registry), missing=resolved))
            else:
                findings.append(Finding('E', 'E011', path,
                    f'Inventory file not found on disk: {file_path_str!r} - if the '
                    'file was moved within the documents folder, `fha reconcile` '
                    're-ties it automatically (preview with --dry-run); if the '
                    'roots: mapping in fha.yaml changed instead, see the W121 '
                    'finding on fha.yaml - reconcile cannot help there, because '
                    'nothing moved', missing=resolved))
    registry.source_inventory[sid] = inventory_paths

    # W102: suggested-claim backlog - drafts nobody has looked at yet. A
    # parked claim (suggested with a reviewed: date, SPEC §8.1) was looked at,
    # so it is not backlog; `fha report` §1b lists those instead.
    suggested = [c for c in claims
                 if str(c.get('status', '')).strip() == 'suggested'
                 and not str(c.get('reviewed') or '').strip()]
    if suggested:
        findings.append(Finding('W', 'W102', path,
            f'{len(suggested)} suggested claim(s) awaiting review'))

    # Collect token refs
    _collect_token_refs(rec['body'], path, registry, line_offset=_body_line_offset(rec))
    _check_private_fences(rec['body'], path, findings, line_offset=_body_line_offset(rec))


# ── Bracket and Ahnentafel checks (W103, W110, W119, W120, W127) ─────────────

# The claim types that put a parent edge in the tree, and the only ones lint may
# derive one from: `index.py` `_derive_relationships` mints parentage from these
# two and nothing else. `birth` joined the list in #71 - a birth register is the
# plainest parentage evidence an archive ever holds.
_PARENTAGE_CLAIM_TYPES = PARENTAGE_CLAIM_TYPES


def _check_merge_pointers(registry: Registry, findings: list[Finding],
                          survivors: dict[str, str]) -> None:
    """E020 / W140: a merge record the tools cannot follow.

    E020 - a tombstone (`status: merged`) whose `merged_into:` names nobody, or
    whose chain of merges comes back round to itself. `fha index` then leaves
    every claim naming it where it is (SPEC §9: a broken pointer must never
    move evidence onto nobody), so the survivor's timeline and tree are
    missing them and nothing else says so - an error, naming the line to fix.

    W140 - one half of a merge without the other: `merged_into:` on a record
    not marked `status: merged`, or `status: merged` with no `merged_into:`.
    The tools move claims only on a finished tombstone (`_lib.merge_pointer`),
    so the record's claims stay where they are; the warning says which line
    is missing so the merge can be finished or undone deliberately. Also a
    `merge_moved:` note a hand edit has damaged: the merge itself stands, but
    the note is what would take it apart. A merge with no note, made before
    the tools wrote one, is not a finding.
    """
    for pid, meta in sorted(registry.person_meta.items()):
        path = (registry.person_profile_paths.get(pid) or [registry.all_record_ids.get(pid, Path(pid))])[0]
        shown = fmt_id_display(pid)
        status_merged = str(meta.get('status') or '').strip().lower() == 'merged'
        raw_target = normalize_id(str(meta.get('merged_into') or '').strip())
        if status_merged != bool(raw_target):
            if raw_target:
                findings.append(Finding('W', 'W140', path,
                    f'{shown} has merged_into: {fmt_id_display(raw_target)} but is not marked '
                    '`status: merged`, so the tools still treat it as its own person and its '
                    'claims stay on it. If the merge is real, finish it with `fha confirm merge '
                    f'{shown} --into {fmt_id_display(raw_target)} --reason "..."`; if not, '
                    'delete the merged_into: line.'))
            else:
                findings.append(Finding('W', 'W140', path,
                    f'{shown} is marked `status: merged` but has no merged_into: line saying '
                    'who it was merged into, so its claims count for no one else. Add '
                    '`merged_into: <survivor P-id>` (find the survivor with `fha find`), or '
                    'remove the status: merged line if it was not merged.'))
            continue
        damage = merge_note_problem(meta[MERGE_NOTE_FIELD]) if MERGE_NOTE_FIELD in meta else None
        if status_merged and damage:
            findings.append(Finding('W', 'W140', path,
                f'{shown} keeps a note of what its merge moved ({MERGE_NOTE_FIELD}:), but '
                f'{damage}. The merge itself stands, and nothing else reads the note, but '
                'taking the merge apart would need it. Put its lines back from git or a '
                f'backup, or delete the whole {MERGE_NOTE_FIELD}: field to do without it.'))
        if not status_merged or pid in survivors:
            continue
        # A finished tombstone that does not resolve: find out why, for the message.
        seen = [pid]
        current = raw_target
        reason = 'missing'
        while True:
            if current in seen:
                reason = 'loop'
                break
            nxt_meta = registry.person_meta.get(current)
            if nxt_meta is None:
                break
            seen.append(current)
            current = merge_pointer(nxt_meta.get('status'), nxt_meta.get('merged_into'))
            if not current:
                break   # an unfinished link further along: W140 names it
        if reason == 'loop':
            chain = ' -> '.join(fmt_id_display(p) for p in seen + [current])
            findings.append(Finding('E', 'E020', path,
                f'{shown} is merged into a chain that comes back to itself ({chain}), so '
                'there is no surviving person and the claims that name it count for no one '
                'else. Open the records in that chain and point the last merged_into: at '
                'the one person that is not merged.'))
        elif current and current not in _known_person_ids(registry):
            findings.append(Finding('E', 'E020', path,
                f'{shown} is merged into {fmt_id_display(current)}, but no person record has '
                'that id, so the claims that name it count for no one else. Correct the '
                f'merged_into: line (find the right person with `fha find`), or restore the '
                f'record for {fmt_id_display(current)}.'))


def _known_person_ids(registry: Registry) -> set[str]:
    """Every person record on disk: the ones lint read, plus the ones it could
    not (not UTF-8, frontmatter that will not parse), known by the id in their
    filename (#68). `fha index` keeps a row for those from the filename too
    (#267), so a merge pointing at one still resolves there - lint must agree,
    or it reports a missing survivor and invites the owner to make a second
    Thomas (#304 review)."""
    return set(registry.person_meta) | {
        rid for rid in registry.unread_record_ids if id_type_of(rid) == 'P'}


def _registry_merge_survivors(registry: Registry) -> dict[str, str]:
    """{merged P-id: survivor} from the person records - the registry twin of
    `index._merge_survivors`, through the same `_lib.merge_survivor_map` rule.

    Computed once per lint pass (Pass 2 runs after every record is read, and
    the person set does not change after that) and kept on the registry."""
    cached = getattr(registry, '_merge_survivors', None)
    if cached is not None:
        return cached
    pointers: dict[str, str] = {}
    for pid, meta in registry.person_meta.items():
        target = merge_pointer(meta.get('status'), meta.get('merged_into'))
        if target:
            pointers[pid] = target
    survivors = merge_survivor_map(pointers, _known_person_ids(registry))
    registry._merge_survivors = survivors
    return survivors


def _build_child_edges(registry: Registry) -> dict[str, dict[str, set[str]]]:
    """parent_pid → {child_pid: {nature, …}} from the claims that derive parentage.

    The claims themselves are kept by `_build_parent_edge_claims`, which this
    projects, so the date checks (W167-W170) read exactly these ties.

    This is lint's in-memory twin of the indexer's `relationships` table, and it
    has to read the SAME claims the same way. A twin that reads a narrower set
    tells the human their correctly-written record is broken and names a fix
    that cannot work: `fha views brackets --fix` reads the index, so it will not
    make the change lint is asking for, no matter how many times it is run.
    Three rules, each one the indexer's:

      - **Which types** - `relationship` and `birth` (`_PARENTAGE_CLAIM_TYPES`).
        Since #71/#82 a birth claim whose `roles:` map names a child and a
        parent puts that bond in the tree, so every check built on this map
        (W103 brackets, W110/W119/W127 Ahnentafel, E013 summary drift) has to
        see it too.
      - **Never negated** - a `negated: true` claim is a researched absence,
        "we looked and she was not his daughter" (SPEC §8.6). It must not mint
        an edge, or lint spends its warnings asking for the very bond the
        research denied.
      - **Roles, scoped to `persons:`** - `_lib.parentage_parties` through
        `_claim_parentage_pids`, the same rule and the same wrapper W126 uses.
        A `roles:` entry naming somebody left out of `persons:` is a broken map,
        not a secret extra parent, and reading first-role-per-person is also
        what makes `roles: {child: [P-a], parent: [P-a]}` derive nothing rather
        than filing a man as his own father. That broken-map shape is itself
        reported, for any role on any claim, by W133.

    A parent/child edge is identified by its `roles:` map (it names both a
    `child` and a `parent`), NOT by `subtype:` - `subtype` names the *nature* of
    the bond (biological, adoptive, step, …; SPEC §8.2). One pair may carry
    several natures across sources (a biological AND an adoptive edge - the
    co-valid NPE/adoption case), so each child maps to the SET of its edge
    natures. Scalars and lists are both accepted in either role (SPEC §8.4); a
    `birth` claim normally carries no subtype at all,
    which reads as genetic - exactly what the SQLite twin's
    `COALESCE(LOWER(c.subtype), '')` does with the same claim.

    A parent or child who is a merged record (SPEC §9 tombstone) is read as
    the survivor (`_registry_merge_survivors`), as the index writes
    `claim_persons`: a birth filed against the duplicate before the merge
    still puts the survivor's parents in the tree.
    """
    return {ppid: {cpid: set(edge.natures) for cpid, edge in kids.items()}
            for ppid, kids in _build_parent_edge_claims(registry).items()}


def _build_parent_edge_claims(registry: Registry) -> dict[str, dict[str, ParentEdge]]:
    """parent_pid → {child_pid: ParentEdge}: `_build_child_edges`'s ties with
    the ids of the claims that make each one, so "born after her mother died"
    can name the record that links the mother. The reading rules are the
    ones `_build_child_edges` documents; this is their one home."""
    survivors = _registry_merge_survivors(registry)
    edges: dict[str, dict[str, ParentEdge]] = {}
    for claims in registry.source_claims.values():
        for claim in claims:
            if (not isinstance(claim, dict)
                    or str(claim.get('status', '')) != 'accepted'
                    or claim.get('negated') in (True, 'true')
                    or str(claim.get('type', '')) not in _PARENTAGE_CLAIM_TYPES):
                continue
            # Role values resolve like persons: entries (wrapped IDs and
            # unambiguous names both land on their P-id; registry.alias_map is
            # populated before any Pass 2 caller runs), so brackets/Ahnentafel
            # derive the same edges the index's relationships table does.
            child_ids, parent_ids = _claim_parentage_pids(claim, registry.alias_map)
            if not child_ids or not parent_ids:
                continue
            child_ids = {survivors.get(p, p) for p in child_ids}
            parent_ids = {survivors.get(p, p) for p in parent_ids}
            subtype = str(claim.get('subtype', '')).strip().lower()
            cid = normalize_id(str(claim.get('id') or ''))
            for cpid in sorted(child_ids):
                for ppid in sorted(parent_ids):
                    edge = edges.setdefault(ppid, {}).setdefault(
                        cpid, ParentEdge(natures=set(), claims=[]))
                    edge.natures.add(subtype)
                    if cid and cid not in edge.claims:
                        edge.claims.append(cid)
    for kids in edges.values():
        for edge in kids.values():
            edge.claims.sort()
    return edges


def _build_children_of(registry: Registry, genetic_only: bool = False) -> dict[str, set[str]]:
    """parent_pid → {child_pids} from the accepted claims that derive parentage.

    With `genetic_only`, an edge survives only if at least one of its natures is
    genetic (SPEC §12.2) - so the Ahnentafel NUMBERING walk skips adoptive, step,
    foster, guardian, and social parents, while the bracket and relationship views
    (genetic_only=False) still show every child. An unset or unrecognised nature
    defaults to genetic. Bloodline filtering changes numbering only; every parent edge stays
    visible elsewhere.
    """
    children_of: dict[str, set[str]] = {}
    for ppid, kids in _build_child_edges(registry).items():
        for cpid, natures in kids.items():
            if genetic_only and not any(is_genetic_parent_subtype(s) for s in natures):
                continue
            children_of.setdefault(ppid, set()).add(cpid)
    return children_of


def _check_bracket_lists(registry: Registry, findings: list[Finding]) -> None:
    """W103: stale couple-folder bracket lists.

    For each digit-prefixed directory under people/ (excluding stubs/connections),
    derives the expected bracket list from the accepted parent/child claims
    (`_build_child_edges`, by their roles: map) whose parent names a person
    residing in that folder, marking a child who joined other than by birth
    (`Ruth (adopted)`).
    ALL children appear - direct-line children with their own folder included -
    mirroring the bracket convention documented in TOOLING §7.

    WHY ALL CHILDREN: see _check_w103_brackets in views.py.  Same invariant, same
    source data, different backend (in-memory registry instead of SQLite).
    """
    child_edges = _build_child_edges(registry)
    children_of = {ppid: set(kids) for ppid, kids in child_edges.items()}

    # Build pid → folder name for all persons with profile files in people/
    pid_to_folder: dict[str, str] = {}
    people_dir = registry.archive_root / 'people'
    excluded = {'stubs', 'connections'}
    for pid, paths in registry.person_profile_paths.items():
        for p in paths:
            if (p.parent.parent == people_dir
                    and p.parent.name.lower() not in excluded
                    and re.match(r'^\d', p.parent.name)):
                pid_to_folder[pid] = p.parent.name
                break

    # Invert: folder name → {person_ids in that folder}
    folder_to_pids: dict[str, set[str]] = {}
    for pid, fname in pid_to_folder.items():
        folder_to_pids.setdefault(fname, set()).add(pid)

    # Check each couple folder
    for folder_name, folder_pids in sorted(folder_to_pids.items()):
        # Current bracket names from the folder name
        m = re.search(r'\[([^\]]*)\]', folder_name)
        current_names = (
            [n.strip() for n in m.group(1).split('+') if n.strip()]
            if m else []
        )

        # Derive expected children names.  Mirror views.py _check_w103_brackets
        # exactly: drop stray occupants (a folder member who is a child of another
        # member) from the PARENT set, then take all children of the remaining
        # members.  Subtracting a stray's children instead would also drop a
        # grandchild that ALSO has a direct child-of edge to a folder parent -
        # views keeps that child, so lint must too.
        member_children = {
            cpid
            for ppid in folder_pids
            for cpid in children_of.get(ppid, set())
        }
        stray_pids = member_children & folder_pids
        parents = folder_pids - stray_pids

        # All children of the (non-stray) folder parents, each marked with its
        # nature relative to THIS couple: a child with at least one genetic edge to
        # a folder parent reads as a birth child (bare given name); one joined only
        # by a social/legal bond reads `Given (adopted)`. Mirrors
        # views._check_w103_brackets so both backends derive identical lists.
        child_natures: dict[str, set[str]] = {}
        for ppid in parents:
            for cpid, natures in child_edges.get(ppid, {}).items():
                child_natures.setdefault(cpid, set()).update(natures)

        derived_entries = []
        for cpid, natures in child_natures.items():
            # `.get('name', '')`'s '' default only fires when the key is
            # missing; a hand-blanked `name:` line (YAML null, key present)
            # would otherwise str()-convert to the literal text 'None' -
            # which is truthy, so `if not name` below would treat a
            # nameless record as named and include it in the bracket label.
            name = str(registry.person_meta.get(cpid, {}).get('name') or '')
            if not name:
                continue
            label = None
            if not any(is_genetic_parent_subtype(s) for s in natures):
                for s in sorted(natures):
                    label = nonbirth_bracket_label(s)
                    if label:
                        break
            names = [name] + person_public_variants(registry.person_meta.get(cpid, {}))
            derived_entries.append((bracket_given_name(name), label, names))
        # Keeps a still-true hand-written token ("Louise" for Ada Louise) -
        # the shared rule, so lint and views agree on every folder.
        derived_names = reconcile_bracket_entries(derived_entries, current_names)

        # The same pass also proposes the missing `+ second spouse` half of the
        # base name (add-only, never rewrites, never guesses) - the shared
        # `_lib.spouse_extended_base` rule, mirroring views so both backends
        # derive identical target names.
        base_name = re.sub(r'\s*\[[^\]]*\]', '', folder_name).rstrip()
        partner_names = {
            pid: str(registry.person_meta.get(pid, {}).get('name', '') or '')
            for pid in parents
        }
        new_base, other_name = spouse_extended_base(
            base_name, sorted(parents), partner_names)

        bracket_stale = sorted(current_names) != sorted(derived_names)
        if bracket_stale or new_base != base_name:
            parts = []
            if new_base != base_name:
                parts.append(
                    f'couple folder names only one partner - add {other_name}')
            if bracket_stale:
                parts.append(
                    f'stale bracket list [{" + ".join(sorted(current_names))}] '
                    f'-> [{" + ".join(derived_names)}]')
            findings.append(Finding('W', 'W103',
                people_dir / folder_name,
                '; '.join(parts) + '; run `fha views brackets --fix` to update'))


def _build_ahnentafel_lint(
    root_pid: str, children_of: dict[str, set[str]], registry: Registry,
    sex_gaps: list[dict] | None = None,
    root_position: int = 1,
) -> dict[str, int]:
    """BFS from root_pid → {person_id: Ahnentafel position} using in-memory data.

    Same algorithm as _build_ahnentafel_map in views.py, but works from the
    in-memory registry rather than the SQLite relationships table.  Parents are
    determined by inverting children_of: a person P is a parent of Q if Q is
    in children_of[P].

    `root_position` mirrors `_lib.build_ahnentafel_map`'s parameter of the same
    name: where root_pid itself lands (1 for `root_generation: self`, the
    default; 2 for `root_generation: children` - SPEC §12.2/§12.4, issue #72).
    Everything past the seed is unchanged - root_pid's own parents are still
    found by inverting children_of and still land at 2*root_position and
    2*root_position+1, so this must stay in step with `_lib.build_ahnentafel_map`
    exactly as the rest of this function already does.

    `sex_gaps`, when a list is passed, collects the W120 set exactly as
    `_lib.build_ahnentafel_map` does: single-resolved-parent placements where
    that parent's `sex:` is not a recorded M/F, appended as {'pid', 'pos'} -
    the slot was a default, not a derivation, and the resulting folder numbers
    look confident while being a guess W110 can never catch.

    Determinism on same-sex / unknown pairs: lex-first P-id takes the even slot.
    With three or more genetic contributors (assisted reproduction), the two
    Ahnentafel slots are filled by the documented TOOLING 7 rule, not by the two
    lowest-P-id parents - see the multi-parent branch below. This must stay in
    step with build_ahnentafel_map in _lib.py, which does the same selection from
    the SQLite relationships table.
    """
    # Build child_pid → {parent_pids} from children_of for quick upward lookup
    parents_of: dict[str, set[str]] = {}
    for ppid, cset in children_of.items():
        for cpid in cset:
            parents_of.setdefault(cpid, set()).add(ppid)

    pid_to_pos: dict[str, int] = {root_pid: root_position}
    queue: list[tuple[str, int]] = [(root_pid, root_position)]

    while queue:
        pid, n = queue.pop(0)
        parent_pids = sorted(parents_of.get(pid, set()))
        if not parent_pids:
            continue

        if len(parent_pids) == 1:
            pp = parent_pids[0]
            sex = str(registry.person_meta.get(pp, {}).get('sex', 'U') or 'U')
            pos = 2 * n if sex != 'F' else 2 * n + 1
            if pp not in pid_to_pos:
                pid_to_pos[pp] = pos
                queue.append((pp, pos))
                if sex_gaps is not None and sex_slot_is_defaulted(sex):
                    sex_gaps.append({'pid': pp, 'pos': pos, 'sex': sex})
        else:
            # Two or more genetic parent edges - assisted reproduction (e.g. a
            # donor-egg mother, a surrogate-genetic mother, and a donor-sperm
            # father). The two-slot Ahnentafel model numbers exactly one
            # contributor per slot (father 2n, mother 2n+1). Taking the two
            # lowest-P-id parents could seat two female contributors in both
            # slots and drop the sperm contributor, so apply the TOOLING 7 rule:
            # rank each contributor for each slot by (sex-fitness, P-id) - father
            # prefers M, then U, then F; mother prefers F, then U, then M; P-id
            # breaks ties. Extra contributors beyond the two slots are left
            # unnumbered (the bracket list shows them). This reproduces the old
            # two-parent behaviour for every sex combination while staying
            # deterministic for three or more, matching _lib.build_ahnentafel_map.
            def _sex_of(pp: str) -> str:
                return str(registry.person_meta.get(pp, {}).get('sex', 'U') or 'U')

            def _father_rank(pp: str) -> tuple[int, str]:
                return ({'M': 0, 'U': 1, 'F': 2}.get(_sex_of(pp), 1), pp)

            def _mother_rank(pp: str) -> tuple[int, str]:
                return ({'F': 0, 'U': 1, 'M': 2}.get(_sex_of(pp), 1), pp)

            father = min(parent_pids, key=_father_rank)
            mother = min((pp for pp in parent_pids if pp != father),
                         key=_mother_rank)
            for pp, pos in [(father, 2 * n), (mother, 2 * n + 1)]:
                if pp not in pid_to_pos:
                    pid_to_pos[pp] = pos
                    queue.append((pp, pos))

    return pid_to_pos


def _check_ahnentafel_placement(registry: Registry, findings: list[Finding]) -> dict[str, int]:
    """W110: direct-line person files in the wrong couple folder.

    Requires root_person in fha.yaml.  Builds the Ahnentafel map from the
    in-memory registry, then verifies every direct-line person's profile files
    live in the couple folder whose numeric prefix equals their expected position
    (or position−1 if they hold the odd/mother slot).

    Also emits W129, W127 and W120, the findings about the derivation itself
    rather than about the folders - all three live here because all three are
    read off the same walk this function runs, and none can be checked by
    comparing folders to numbers:

    - W129 (#72): fha.yaml's `root_generation` is set to something other than
      `self` or `children`. Checked before the walk - an unresolvable
      configuration is never guessed at, so the whole Ahnentafel pass (W110,
      W119, W127) is skipped exactly as it already is for an unresolvable
      `root_person`.
    - W127 (#70): `root_person` has a genetic child on record and
      `root_generation` is NOT `children`, so the walk starts one generation
      too high and every couple folder below it is numbered one generation
      high with it. Silent when `root_generation: children` is set, because
      that field says in as many words that root_person having a child on
      record is deliberate (SPEC §12.2's "#1 = the children, collectively") -
      W127 exists to catch the ACCIDENTAL version of this same setup, and
      `root_generation: children` is now the sanctioned way to have it on
      purpose (#72). Emitted before the walk, off the same `children_of` map
      the walk is about to use.
    - W120: a placement the map builder made by DEFAULT rather than derivation
      - a lone linked parent with no recorded `sex:` silently takes the father
      (even) slot, so the folder numbers above them look confirmed while being
      a guess (the views twin reports the same set).

    Skips persons in people/connections/ or people/stubs/.

    Returns the derived {P-id: position} map (empty when root_person is absent
    or unresolvable, or `root_generation` is invalid) so the W119 direct-line-
    stub check right after it reads the same derivation instead of running the
    BFS twice.
    """
    root_person_raw = registry.fha_config.get('root_person')
    if not root_person_raw:
        return {}

    root_pid = normalize_id(str(root_person_raw))
    if not registry.has_person(root_pid):
        findings.append(Finding('W', 'W110', registry.archive_root / 'fha.yaml',
            f'root_person {root_pid!r} has no person record - '
            'Ahnentafel placement checks (W110) skipped; '
            'fix root_person in fha.yaml or run fha stubs'))
        return {}

    # W129 (#72): root_generation must be 'self' or unset (the default) or
    # 'children' - anything else is rejected here rather than silently read
    # as 'self', because a typo would otherwise renumber the whole tree with
    # no explanation. Checked before children_of: an unusable config value
    # means the whole Ahnentafel pass below has nothing safe to derive.
    try:
        root_generation = resolve_root_generation(registry.fha_config)
    except FhaConfigError as e:
        findings.append(Finding('W', 'W129', registry.archive_root / 'fha.yaml',
            f'{e} Ahnentafel placement checks (W110/W119/W127) are skipped '
            'until it is fixed.'))
        return {}
    root_position = root_generation_seed_position(root_generation)

    # Ahnentafel numbering follows only the genetic pedigree (SPEC §12.2); social
    # and legal parent edges are shown in the bracket list but never numbered.
    children_of = _build_children_of(registry, genetic_only=True)

    # W127: root_person itself has an accepted genetic child on record (#70).
    # SPEC §12.2 fixes the convention - "#1 = the children, collectively" -
    # root_person must be anchored at the YOUNGEST generation. Point it at
    # someone with a child on record instead and every direct-line couple
    # folder below derives one generation high, and no other check can say so:
    # W110, W119 and `fha views brackets` all only verify that the folders
    # match the numbers THIS SAME WALK produced, so on an archive whose folders
    # were built to the wrong anchor they are all satisfied. They cannot see
    # that the walk itself started one rung too high. `children_of` is the
    # identical genetic-only, accepted-claims map the walk below is about to
    # BFS from root_pid with, so this check sees exactly the edges that would
    # number the tree wrong and nothing else - a suggested-only, disputed,
    # negated, or purely social/legal (adoptive, step, …) child claim is silent
    # here for the same reason it is silent in the walk itself. Silent too when
    # `root_generation: children` is set (#72): a child on record is then the
    # EXPECTED shape, not the accidental one this warning exists to catch.
    root_children = sorted(children_of.get(root_pid, set()))
    if root_generation != 'children' and root_children:
        extra = '' if len(root_children) == 1 else f' (and {len(root_children) - 1} more)'
        findings.append(Finding('W', 'W127', registry.archive_root / 'fha.yaml',
            f'root_person {_person_label(registry, root_pid)} has a child on record - '
            f'{_person_label(registry, root_children[0])}{extra}. SPEC §12.2 anchors #1 at '
            'the youngest generation, so this numbers every couple folder one '
            'generation high - and nothing else can tell you, because W110, W119 and '
            '`fha views brackets` only check that the folders match the numbers this '
            'same walk derives. Fix it by adding `root_generation: children` to fha.yaml '
            '(root_person stays who it is; their children become #1, collectively, SPEC '
            '§12.2) - or by re-anchoring root_person to a child directly - then run '
            '`fha index` and `fha views brackets --realign` to realign the '
            'already-promoted folders. Leave this as-is if anchoring at yourself with '
            "today's numbering is deliberate."))

    sex_gaps: list[dict] = []
    pid_to_pos = _build_ahnentafel_lint(root_pid, children_of, registry, sex_gaps,
                                         root_position=root_position)

    # W120: a lone linked parent with no recorded sex took the father (even)
    # slot by DEFAULT - a normal early-research state (SPEC never requires
    # `sex:` up front), but the derived folder numbers above them look
    # confident while being a guess, and W110 can never catch it because the
    # folders match their own flawed derivation. Report-only: the fix is a
    # fact about a person, which only the human can record.
    for gap in sex_gaps:
        pid = gap['pid']
        # `.get('name', pid)`'s pid fallback only fires when the key is
        # missing; a blank `name:` line would str()-convert to the literal
        # text 'None' instead of falling back to the id the way an actually
        # nameless record already does.
        name = str(registry.person_meta.get(pid, {}).get('name') or pid)
        profile_paths = registry.person_profile_paths.get(pid, [])
        where = (profile_paths[0] if profile_paths
                 else registry.archive_root / 'fha.yaml')
        findings.append(Finding('W', 'W120', where, format_w120_message(
            name, gap['pos'], gap.get('sex'), '`fha views brackets`')))

    people_dir = registry.archive_root / 'people'
    excluded = {'stubs', 'connections'}

    for pid, pos in pid_to_pos.items():
        if pos < 2:
            continue
        expected_prefix = pos if pos % 2 == 0 else pos - 1

        all_paths = (
            registry.person_profile_paths.get(pid, [])
            + registry.person_companion_paths.get(pid, [])
        )
        for p in all_paths:
            folder_name = p.parent.name
            if folder_name.lower() in excluded:
                continue
            if p.parent.parent != people_dir:
                continue
            m = re.match(r'^(\d+)', folder_name)
            if not m:
                # See the sex_gaps loop above: `.get('name', pid)`'s pid
                # fallback never fires for a blank (not just missing) name.
                name = str(registry.person_meta.get(pid, {}).get('name') or pid)
                findings.append(Finding('W', 'W110', p,
                    f'{name} (Ahnentafel {pos}) is in folder {folder_name!r} with no '
                    f'numeric prefix, expected prefix {expected_prefix}; '
                    f'run `fha views brackets --fix` to correct'))
                continue
            actual_prefix = int(m.group(1))
            # Canonical placement: digit prefix followed by a space.
            # Suffix folders like '040b …' share the numeric prefix but are never
            # the correct location for a direct-line person file.
            if re.match(r'^(\d+) ', folder_name) and actual_prefix == expected_prefix:
                continue
            name = str(registry.person_meta.get(pid, {}).get('name') or pid)
            findings.append(Finding('W', 'W110', p,
                f'{name} (Ahnentafel {pos}) is in folder prefix {actual_prefix}, '
                f'expected prefix {expected_prefix}; '
                f'run `fha views brackets --fix` to correct'))

    return pid_to_pos


def _check_direct_line_stubs(
    registry: Registry, findings: list[Finding], pid_to_pos: dict[str, int]
) -> None:
    """W119: direct-line ancestors still filed as stubs - a lead, never a defect.

    The mirror of `fha views brackets` check 4 (the established
    lint-detects / brackets-fixes split W103 and W110 already follow): any
    person with a DERIVED Ahnentafel position >= 2 whose record is
    `tier: stub` or still lives under people/stubs/. These are exactly the
    people the W110 placement machinery deliberately skips, and on a live
    archive this fires for every not-yet-curated ancestor at once - which is
    the POINT (it is the research-lead surface `fha report` §7b narrates),
    so the severity is warning, permanently: a stub is a legitimate state
    (SPEC §4) and the graduation is always the human's explicit act. The fix
    named is the previewed batch (`fha views brackets --fix-promote`) or the
    single-person verb; lint itself never promotes anyone.

    `pid_to_pos` comes from `_check_ahnentafel_placement` (empty when
    root_person is absent/unresolvable - that condition already carries its
    own W110 note, so this check stays silent rather than doubling it).
    """
    for pid, pos in sorted(pid_to_pos.items(), key=lambda kv: kv[1]):
        if pos < 2:
            continue
        meta = registry.person_meta.get(pid)
        if meta is None:
            continue   # referenced but recordless - the E005 / fha stubs set
        if str(meta.get('status', '')) == 'merged':
            continue
        profile_paths = registry.person_profile_paths.get(pid, [])
        if not profile_paths:
            continue
        profile = profile_paths[0]
        in_stubs = profile.parent.name.lower() == 'stubs'
        is_stub_tier = str(meta.get('tier') or 'stub').strip().lower() != 'curated'
        if not (is_stub_tier or in_stubs):
            continue
        # `.get('name', pid)`'s pid fallback only fires when the key is
        # missing, not when a hand-blanked `name:` line parses as YAML null -
        # that would otherwise str()-convert to the literal text 'None' and
        # show as "None (Ahnentafel N) is a direct-line ancestor..." below.
        name = str(meta.get('name') or pid)
        display_pid = fmt_id_display(pid)
        findings.append(Finding('W', 'W119', profile,
            f'{name} (Ahnentafel {pos}) is a direct-line ancestor still filed '
            'as a stub - a research lead, not a defect; when you are ready to '
            'curate them, run `fha views brackets --fix-promote` (previewed, '
            f'confirmed) or `fha person promote {display_pid}`'))


# ── Cross-file checks ─────────────────────────────────────────────────────────

def _is_restricted(value) -> bool:
    """True when a `restricted:` value marks the record as restricted.

    The marker is open (SPEC §19): the plain boolean `true`, or any free-text
    type (`dna`, `by-request`, `deadname`, …), all mean restricted. Only an
    absent or explicitly-false flag is unrestricted. `read_record` coerces
    booleans to the strings `'true'`/`'false'`, so both forms are handled."""
    if value in (None, False, '', 'false'):
        return False
    return True


def _variant_values(variants) -> list[str]:
    """Flatten a `name_variants:` list to its display strings.

    A variant is normally a bare string, but a private prior name (a deadname,
    SPEC §9/§18) is written as a `{value:, restricted: true}` mapping so it can
    be redacted on export. Either way the *value* is what resolves through the
    alias surface - so a `[[prior name]]` link still finds the person (no E004)
    and the clash check still sees the name. The `restricted` flag matters only
    to the exporters; here we want the plain string."""
    out: list[str] = []
    # A hand-typed single value (`name_variants: 1913`) is one variant.
    if variants is not None and not isinstance(variants, list):
        variants = [variants]
    for v in variants or []:
        if isinstance(v, dict):
            value = v.get('value')
            if value:
                out.append(str(value))
        elif v:
            out.append(str(v))
    return out


def _alias_records(registry: Registry) -> list[dict]:
    """Assemble the records `build_alias_map`/`alias_clashes` operate on, from
    everything Pass 1 collected: persons (id + name + variants + stems), sources
    (id + stems), and the bare IDs of places/hypotheses (so a stem colliding with
    one is caught). Place names are not available to lint's on-disk registry, so
    place-name clashes are out of scope here (the index carries those).

    `status` rides along so `_lib._record_alias_strings` can hold a merged
    tombstone to its bare P-id: the tombstone keeps its `name:` for human
    readability, but the merge folded that name into the survivor, and
    registering it here too would clash the folded name out of the resolve
    map (and mint a fresh W112 for every completed merge)."""
    records: list[dict] = []
    for pid, meta in registry.person_meta.items():
        records.append({
            'id': pid,
            'name': meta.get('name'),
            'name_variants': _variant_values(meta.get('name_variants')),
            'aliases': meta.get('aliases') or [],
            'status': meta.get('status'),
        })
    for sid, meta in registry.source_meta.items():
        records.append({'id': sid, 'aliases': meta.get('aliases') or []})
    for rid in (registry.place_ids | registry.hypothesis_ids):
        records.append({'id': rid})
    return records


def _self_alias_ok(meta: dict, cid: str) -> bool:
    """True if a record either declares no `aliases:` (hasn't opted into the
    layer, so it is not nagged) or its `aliases:` already includes its own ID.

    Scoped this way on purpose: pre-alias records simply have no `aliases:` field
    and are left alone (forgiving, AGENTS.md), while a record that DID add aliases
    carries the self-ID the tools write first in every one."""
    aliases = meta.get('aliases')
    if not aliases:
        return True
    entries = aliases if isinstance(aliases, list) else [aliases]
    present = {alias_key_text(str(a)).lower() for a in entries}
    return normalize_id(cid) in present


def _person_alias_gaps(meta: dict, pid: str) -> tuple[list[str], bool]:
    """What a person's `aliases:` lacks against SPEC §9's mirror, and whether
    it holds a restricted name as plain text.

    Returns (missing, holds_restricted): `missing` is the own ID and then each
    name `person_alias_mirror` gives (`name:` and the public values of
    `name_variants:`, `name_at_birth:`, `married_name:` and `also_known_as:`)
    not yet listed. Only a record
    that opted into the alias layer is checked (the same scoping as the
    self-ID check). A merged tombstone, or an `aliases:` written as a single
    value rather than a list, is checked for its own ID only: a tombstone's
    list holds just its bare ID by design (SPEC §9)."""
    aliases = meta.get('aliases')
    if not aliases:
        return [], False
    if not isinstance(aliases, list) or is_merged_meta(meta):
        return ([] if _self_alias_ok(meta, pid) else [fmt_id_display(pid)]), False
    # A wikilink-form entry (`"[[Name]]"`, or an unquoted `[[Name]]` YAML
    # reads as a nested list) is the same handle as the plain name.
    present = {alias_entry_key(a) for a in aliases if a is not None}
    missing = [] if normalize_id(pid) in present else [fmt_id_display(pid)]
    missing += [v for v in person_alias_mirror(meta) if v.lower() not in present]
    # A private name copied in with two spaces or a separate accent mark is
    # still the private name (`same_name_key`).
    public = {same_name_key(v) for v in person_alias_mirror(meta)}
    restricted = person_restricted_names(meta)
    return missing, bool((restricted - public) & {same_name_key(a) for a in present})


def _name_marked_private_field(meta: dict) -> str | None:
    """The other-name field that marks this person's own `name:` private, or
    None. Compared by `same_name_key` (case, Unicode form and runs of spaces
    ignored), as `person_public_variants` compares; the first such field in
    record order is named."""
    name = same_name_key(meta.get('name') or '')
    if not name or name == 'unknown':
        return None
    for field, value, marker in person_other_name_entries(meta):
        if marker not in (None, False, '', 'false') and same_name_key(value) == name:
            return field
    return None


def _check_name_marked_private(registry: Registry, findings: list[Finding]) -> None:
    """W185: a person's `name:` is the same text the record marks private in
    `name_variants:`, `name_at_birth:`, `married_name:` or `also_known_as:`.

    Every page, export and folder shows `name:`, so the private mark on the
    other field does nothing, and the record contradicts itself. Only the
    owner knows which is right (the name should stay private, or it is fine
    to share), so this names both fields and both fixes and changes nothing.
    A merged record shows its survivor everywhere, never its own `name:`, so
    it is skipped."""
    for pid, meta in registry.person_meta.items():
        if is_merged_meta(meta):
            continue
        field = _name_marked_private_field(meta)
        if not field:
            continue
        path = registry.person_profile_paths.get(pid, [Path(pid)])[0]
        findings.append(Finding('W', 'W185', path,
            f'name: is the same name this record marks private (restricted) in '
            f'{field}:. Every page and export shows name:, so the private mark does '
            f'nothing. If the name should stay private, give the person the name '
            f'they are known by: `fha person rename {fmt_id_display(pid)} "Name"` '
            f'(add --dry-run to preview). If it is fine to share, take '
            f'`restricted:` off that {field}: entry.'))


def _alias_checks(registry: Registry, findings: list[Finding]) -> None:
    """The alias-layer maintenance + integrity checks (Pass 2).

      - W111 alias mirror: a record that uses `aliases:` but omits its own ID,
        or a person whose `aliases:` lacks their `name:` or one of their
        public other names (SPEC §9, §18), or holds a restricted one as
        plain text.
        `fha lint --fix-aliases` brings each one into step.
      - W185 a person's `name:` is a name the record marks private in another
        name field (`_check_name_marked_private`).
      - W112 latent clash: one string names ≥2 records, but nothing links by it
        yet - normal in genealogy (same-name people), just a heads-up.
      - W113 active clash: a real `[[John Smith]]` (prose) or `people: [[John
        Smith]]` (frontmatter) link uses an ambiguous name - must be pinned to an
        ID. The system never guesses which record; the human (or `fha
        normalize-links`) chooses.
    """
    # W111: the alias mirror, where the record opted into the alias layer.
    for pid, meta in registry.person_meta.items():
        missing, holds_restricted = _person_alias_gaps(meta, pid)
        if not missing and not holds_restricted:
            continue
        path = registry.person_profile_paths.get(pid, [Path(pid)])[0]
        parts = []
        own = fmt_id_display(pid)
        if own in missing:
            parts.append(f"aliases: is missing this record's own ID {own}")
        names = [m for m in missing if m != own]
        if names:
            which = 'that name' if len(names) == 1 else 'those names'
            parts.append(f'aliases: does not list {", ".join(names)} from the '
                         f"person's names, so typing [[ in Obsidian does not suggest "
                         f'this person by {which}')
        if holds_restricted:
            parts.append('aliases: holds a restricted name as plain text, '
                         'where nothing marks it private')
        registry.alias_fixes.append(path)
        findings.append(Finding('W', 'W111', path,
            '; '.join(parts) + '. Run `fha lint --fix-aliases` (add --dry-run to preview).'))
    for sid, meta in registry.source_meta.items():
        if not _self_alias_ok(meta, sid):
            path = registry.source_paths.get(sid, Path(sid))
            registry.alias_fixes.append(path)
            findings.append(Finding('W', 'W111', path,
                f"aliases: is missing this record's own ID {fmt_id_display(sid)}. Run "
                '`fha lint --fix-aliases` (add --dry-run to preview).'))

    _check_name_marked_private(registry, findings)

    # W112 / W113 - name/stem clashes.
    clashes = alias_clashes(_alias_records(registry))
    # The first source whose frontmatter people:/places: uses each string, in
    # the order the sources were read (people: before places: within one).
    # Read once for all clashes: a big archive has thousands of clashes, and
    # walking every source's links for each one made lint check the same
    # links millions of times.
    frontmatter_site: dict[str, Path] = {}
    if clashes:
        for sid, links in registry.source_links.items():
            for field in ('people', 'places'):
                for ref in links.get(field, []):
                    key = strip_link_wrapper(ref).lower()
                    if key in clashes and key not in frontmatter_site:
                        frontmatter_site[key] = registry.source_paths.get(sid, Path(sid))
    for name, ids in sorted(clashes.items()):
        # Active sites: a prose name-wikilink, or a frontmatter people:/places:
        # entry that uses the ambiguous string. The first one carries the
        # finding, and a prose link comes before a frontmatter one.
        active_sites: list[tuple[Path, int | None]] = list(registry.name_link_refs.get(name, []))
        if name in frontmatter_site:
            active_sites.append((frontmatter_site[name], None))
        id_list = ', '.join(fmt_id_display(i) for i in ids)
        if active_sites:
            site_path, _line = active_sites[0]
            findings.append(Finding('W', 'W113', site_path,
                f"'{name}' is ambiguous - it names {len(ids)} records ({id_list}); a link uses "
                f'it but the system never guesses which. Pin it to an ID (run `fha normalize-links`).'))
        else:
            anchor = registry.all_record_ids.get(ids[0], Path(ids[0]))
            findings.append(Finding('W', 'W112', anchor,
                f"'{name}' names {len(ids)} records ({id_list}); any link to it must be pinned "
                'to an ID (it cannot resolve by name alone).'))


# ── Relationship reconciliation (W115 / W116) ─────────────────────────────────
#
# The person-doc `relationships:` block (SPEC §9) is the human-writable surface
# where relationship claims are applied to the lives they concern. A SOURCED
# entry (it carries `claim:`/`source:`) must reconcile against an accepted kin
# claim - same pair, same role, same nature (subtype). A kin claim is whatever
# the indexer derives an edge from: a `relationship`, a `marriage`, or a `birth`
# claim whose `roles:` map names a child and a parent, and never a `negated:
# true` one (SPEC §8.6 - a researched absence derives nothing, so it backs no
# entry and demands none). An entry that cites a missing claim, a negated one,
# or one whose nature disagrees with the entry, is W115.
# A sourced edge recorded on one person but not mirrored on the other is W116;
# `fha lint --fix-reciprocal` offers to append the missing mirror. UNSOURCED
# beliefs (no link, or `status: hypothesis`) are never findings - they land on
# the informational needs-sourcing backlog, exactly like a provisional birth.

# Which entries an accepted claim owes, and on whom, is one rule shared with
# `fha claim` (which writes the entries when the human accepts the claim) and
# `--fix-applied` (which writes the ones still missing): it lives in _lib
# (`claim_owed_relationship_entries` and the helpers below), so the writer
# never adds an entry this check then calls wrong. The private names stay so
# the rest of lint reads as before.
_EDGE_ROLE_MAP = RELATIONSHIP_ENTRY_ROLES
_RECIPROCAL_ROLE = RECIPROCAL_RELATIONSHIP_TYPE
_role_pids = claim_role_pids
_pids_in_role = claim_pids_in_role
_entry_subtype = relationship_entry_nature
_claim_subtype_norm = claim_relationship_nature
_claim_all_roles_by_person = claim_all_roles_by_person
_claim_role_pairs = claim_persons_with_roles
_claim_spouse_pids = claim_spouse_pids
_claim_parentage_pids = claim_parentage_pids
_claim_backs_edge = claim_backs_relationship_entry
_person_reconcilable_role_label = claim_relationship_entry_type


def _claim_by_id(registry: Registry, cid: str) -> dict | None:
    """Return the claim dict for a C-id, or None. Claims live under their source,
    so this resolves the C-id → S-id index then scans that source's claims."""
    sid = registry.claim_ids.get(cid)
    if not sid:
        return None
    for claim in registry.source_claims.get(sid, []):
        if isinstance(claim, dict) and normalize_id(str(claim.get('id', ''))) == cid:
            return claim
    return None


def _claim_vital_subjects(
    claim: dict, alias_map: dict[str, str] | None = None,
) -> list[str] | None:
    """Whose own Born/Died/Married this claim supplies, read the way the index
    reads it - the registry-world twin of `_lib.claim_is_own_vital` (which
    reads `claim_persons` off the SQL index) for the lint paths that work from
    the raw claim dict instead: the needs-sourcing backlog
    (`_accepted_vital_pids`) and the W104 summary-citation check
    (`_check_summary_line`).

    Resolves `persons:`/`roles:` through `_lib.resolve_claim_persons_with_roles`
    and hands the pairs to `_lib.vital_subjects`, exactly the two calls the
    W101 vitals-gap check above already makes on the same claim dict shape -
    one rule, one home, so a person's own needs-sourcing backlog entry and
    W104 summary check can no longer credit a claim that `claim_is_own_vital`
    rejects for every site/GEDCOM/WikiTree/chart consumer (#126 reopened,
    #136)."""
    persons_with_roles = resolve_claim_persons_with_roles(claim, alias_map)
    return vital_subjects(str(claim.get('type', '')), persons_with_roles)


def _profile_path_for(registry: Registry, pid: str) -> Path:
    """Best on-disk path to attach a finding to for a person."""
    paths = registry.person_profile_paths.get(pid)
    if paths:
        return paths[0]
    return registry.all_record_ids.get(pid, Path(pid))


def _check_reciprocity(
    registry: Registry, findings: list[Finding],
    owner_pid: str, other_pid: str, role: str, claims: list[dict], alias_map: dict[str, str],
) -> None:
    """W116: a sourced edge on owner_pid should be mirrored on other_pid, pointing
    at the same claim(s). Offers `--fix-reciprocal` rather than demanding both
    ends. `claims` are the claims backing owner_pid's one entry for the tie."""
    mirror_role = _RECIPROCAL_ROLE.get(role)
    if not mirror_role or not claims:
        return     # a tie we can't mirror automatically (e.g. member-of an org)
    cids = [normalize_id(str(c.get('id', ''))) for c in claims]
    cids = [c for c in dict.fromkeys(cids) if c]
    other_meta = registry.person_meta.get(other_pid) or {}
    guess_waiting = False
    for e in (other_meta.get('relationships') or []):
        if not isinstance(e, dict):
            continue
        if set(cids) & set(relationship_entry_claim_ids(e)):
            return     # mirror present, same claim
        e_to = resolve_ref(str(e.get('to', '')), alias_map) if e.get('to') else None
        e_to = normalize_id(e_to) if e_to else None
        if e_to == owner_pid and str(e.get('type', '')).strip().lower() == mirror_role:
            if relationship_entry_is_guess(e):
                if _entry_subtype(e) != (_claim_subtype_norm(claims[0], mirror_role) or _entry_subtype(e)):
                    continue   # a guess of another nature: not this tie, no promise
                # A guess is not a mirror of a sourced tie: left alone, the
                # other side keeps drawing as a guess what the evidence has
                # settled. The fix adds the sourced entry beside the guess and
                # never rewrites it; W155 then names the leftover guess for the
                # owner to fold in (SPEC §9).
                guess_waiting = True
                continue
            return     # mirror present, matched by person + role
    owner_name = str(registry.person_meta.get(owner_pid, {}).get('name') or fmt_id_display(owner_pid))
    other_name = str(other_meta.get('name') or fmt_id_display(other_pid))
    claims_shown = ', '.join(fmt_id_display(c) for c in cids)
    if guess_waiting:
        message = (
            f"{other_name}'s record still has the '{mirror_role}' tie to {owner_name} as a "
            f"guess (`status: hypothesis`), but {owner_name}'s record cites the evidence "
            f"(claim {claims_shown}). Run `fha lint --fix-reciprocal` to add the sourced "
            f"entry beside it (preview with --dry-run); the guess is left as you wrote it, "
            f"and lint then names it so you can delete it, keeping any note it carries.")
    else:
        message = (
            f"{fmt_id_display(other_pid)} is missing the reciprocal '{mirror_role}' edge to "
            f"{owner_name} - it is recorded on {fmt_id_display(owner_pid)}'s relationships: "
            f"(claim {claims_shown}). Run `fha lint --fix-reciprocal` "
            f"to add the mirror (preview with --dry-run).")
    findings.append(Finding('W', 'W116', _profile_path_for(registry, other_pid), message))
    registry.missing_mirrors.append({
        'other_pid': other_pid,
        'owner_pid': owner_pid,
        'mirror_role': mirror_role,
        'subtype': _claim_subtype_norm(claims[0], mirror_role),
        'claim_ids': cids,
    })


def _entry_is_settled(registry: Registry, entry: Any, pid: str, alias_map) -> bool:
    """A `relationships:` entry the evidence has settled: not a guess, and
    citing at least one claim that records THIS tie - accepted, not negated,
    naming these two people in these roles (`_claim_backs_edge`, the W115
    test), and of the entry's nature (an adoptive-parent claim does not
    settle a biological guess). An entry citing a `source:` is settled when
    that source holds such a claim. A claims list or source holding only
    suggested, disputed or mismatched claims has settled nothing, so a guess
    beside it is still the owner's live belief and stays on the
    needs-sourcing list."""
    if not isinstance(entry, dict) or relationship_entry_is_guess(entry):
        return False
    role = str(entry.get('type', '')).strip().lower()
    other = resolve_ref(str(entry.get('to', '')), alias_map) if entry.get('to') else None
    # The tie must name a person, read through any merge (as W115 reads it):
    # an unresolved or ambiguous name matches no claim, rather than every one.
    other = through_survivors(normalize_id(other), alias_map) if other else None
    if not other:
        return False
    nature = _entry_subtype(entry)
    candidates = [_claim_by_id(registry, normalize_id(cid))
                  for cid in relationship_entry_claim_ids(entry)]
    if entry.get('source'):
        # A `source:` entry: the source's own claims, the search W115 runs.
        sid = normalize_id(strip_link_wrapper(str(entry.get('source'))))
        candidates += [c for c in registry.source_claims.get(sid, []) if isinstance(c, dict)]
    return any(claim and _claim_backs_edge(claim, pid, other, role, alias_map)
               and _claim_subtype_norm(claim, role) in ('', nature)
               for claim in candidates)


def _check_relationship_guesses(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W155: a `relationships:` guess that no longer stands on its own (SPEC §9).

    Two cases, both read from structured fields only:
      - a `status: hypothesis` entry for a person and role that also has a
        sourced entry (`claims:` or `source:`). The evidence settled the guess;
        the two are one tie, and the leftover guess makes the tree draw a
        dashed line beside the solid one and the backlog call a sourced
        parent unsourced.
      - a `hypothesis:` link to an h-id that no question entry defines. A
        ruled-out guess leaves its question entry (SPEC §17a), so the tie it
        supported is ruled out too - or the id is mistyped.
    Merged tombstones are skipped: their blocks are their pre-merge view."""
    survivors = getattr(alias_map, 'survivors', None) or {}
    defined = set(registry.hypothesis_def_paths)
    resolve = lambda ref: resolve_ref(ref, alias_map)  # noqa: E731
    for pid in sorted(registry.person_meta):
        block = registry.person_meta[pid].get('relationships')
        if not isinstance(block, list) or not block or pid in survivors:
            continue
        path = _profile_path_for(registry, pid)
        if not registry.reports_on(path):
            continue    # W155 is on this person's own record
        sourced_ties = {relationship_tie_key(e, resolve) for e in block
                        if _entry_is_settled(registry, e, pid, alias_map)}
        sourced_ties.discard(None)
        for entry in block:
            if not isinstance(entry, dict):
                continue
            role = str(entry.get('type') or '').strip() or 'relationship'
            target = _friendly_to(entry.get('to')) or '(unnamed)'
            if (relationship_entry_is_guess(entry)
                    and relationship_tie_key(entry, resolve) in sourced_ties):
                findings.append(Finding('W', 'W155', path,
                    f'The {role} guess for {target} (`status: hypothesis`) sits beside a '
                    f'{role} entry for the same person that cites an accepted claim, so '
                    'the evidence has settled it: the two are one tie. Delete the guess '
                    'entry (its `to:`, `type:` and `status: hypothesis` lines), moving '
                    'anything worth keeping onto the sourced entry - a `hypothesis: h-...` '
                    'line keeps the record of which working answer was settled.'))
            link = relationship_entry_hypothesis(entry)
            if link and link not in defined:
                if not link.startswith('h-'):
                    detail = (f'`hypothesis: {link}` is not a working-answer id; they look '
                              'like h-4f20aa91c3.')
                elif not relationship_entry_is_guess(entry):
                    # A sourced entry stands on its evidence, whatever became
                    # of the guess it once settled: only the link line is stale.
                    detail = (f'no question entry defines {link}, so the link names a working '
                              'answer that is no longer written down. The tie itself rests on '
                              'its evidence and stays. Restore the question entry\'s '
                              f'`- id: {link}` line if it was removed by mistake, or delete '
                              f'only the `hypothesis: {link}` line from this entry.')
                else:
                    detail = (f'no question entry defines {link}. If that guess was ruled '
                              'out, the tie it supported is ruled out too: remove this entry, '
                              'or point it at the working answer that replaced it. If the id '
                              'is mistyped, correct it: a working answer\'s id is the '
                              '`- id: h-...` line of its question entry, in notes/questions.md '
                              'or the person\'s research file.')
                findings.append(Finding('W', 'W155', path,
                    f'The {role} entry for {target} names the working answer it rests on, '
                    f'but {detail}'))


def _check_claimless_duplicates(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W160: a `relationships:` entry citing no evidence beside a sourced
    entry for the same tie (`_lib.claimless_duplicate_entries`), or a second
    entry citing evidence for a tie an earlier entry already cites
    (`_lib.sourced_duplicate_entries`), so the person's page lists the same
    parent or child twice. The second kind is always the owner's merge to
    make: writers fold such a pair themselves unless the later entry holds a
    note, another key or a comment, so `--fix-duplicates` never touches it.

    Read from each record's own block, so it costs one pass over the entries
    and needs no claim lookups. Only a record with such a pair is read again
    as text, to say whether `--fix-duplicates` can drop the entry or it holds
    the owner's own words and must go by hand. Merged tombstones are skipped,
    as W155 skips them."""
    survivors = getattr(alias_map, 'survivors', None) or {}
    resolve = lambda ref: resolve_ref(ref, alias_map)  # noqa: E731
    for pid in sorted(registry.person_meta):
        block = registry.person_meta[pid].get('relationships')
        if not isinstance(block, list) or len(block) < 2 or pid in survivors:
            continue
        path = _profile_path_for(registry, pid)
        if not registry.reports_on(path):
            # W160 is on this person's own record. The pids the fix mode
            # reads are not collected either, but a narrowed run never fixes.
            continue
        positions = claimless_duplicate_entries(block, resolve)
        for n in sourced_duplicate_entries(block, resolve):
            entry = block[n]
            role = str(entry.get('type') or '').strip() or 'relationship'
            target = _friendly_to(entry.get('to')) or '(unnamed)'
            findings.append(Finding('W', 'W160', path,
                f'{target} has two {role} entries, both citing evidence, so the page '
                'lists them twice. A tool merges such a pair only when nothing typed '
                'by hand would be lost, and never removes a note or comment: merge the '
                'two entries by hand, putting every claim in one claims: list and '
                'keeping the note.'))
        if not positions:
            continue
        try:
            planned = drop_claimless_duplicates(read_text_exact(path), resolve)
        except (OSError, UnicodeDecodeError):
            planned = None
        # The text and the parsed header list the same entries in the same
        # order, so a position names one entry in both.
        by_hand = {n for n, _e in planned[2]} if planned is not None else set()
        if planned is None or planned[1]:
            registry.claimless_duplicate_pids.add(pid)
        for n in positions:
            entry = block[n]
            role = str(entry.get('type') or '').strip() or 'relationship'
            target = _friendly_to(entry.get('to')) or '(unnamed)'
            head = (f'The {role} entry for {target} cites no evidence (no claims:, no '
                    f'source:) and sits beside a {role} entry for the same person that '
                    'does, so the page lists them twice. ')
            if planned is None:
                tail = ('Its relationships: list is not written as a simple list, so '
                        'remove it by hand if it is a duplicate.')
            elif n in by_hand:
                tail = ('It holds more than the name and role (a note, another line or a '
                        'comment), so no tool removes it: remove it by hand if it is a '
                        'duplicate, moving anything worth keeping onto the entry that '
                        'cites the evidence.')
            else:
                tail = ('Run `fha lint --fix-duplicates` to remove it (preview with '
                        '--dry-run).')
            findings.append(Finding('W', 'W160', path, head + tail))


def _kin_claims_by_person(
    registry: Registry, alias_map: dict[str, str], wanted: set[str] | None = None,
) -> dict[str, list[tuple[str, str, list[tuple[str, str, str, str]]]]]:
    """P-id -> [(C-id, entry type, owed entries)] for every accepted kin
    claim naming that person, in archive order: the reverse half of W115,
    read once. The owed entries are the ones `_lib.claim_owed_relationship_entries`
    says the claim owes that person, worked out once per claim.

    The reverse check asks, for each person with a `relationships:` block,
    which accepted kin claims name them. Walking every claim in the archive
    once per such person took minutes on a large archive. A claim can only
    name people listed in its `persons:` or its `roles:`, so each claim is
    read once here, labelled for each of those people by
    `_person_reconcilable_role_label` (the same rule as before) and filed
    under them. Each list keeps the order the claims sit in the archive, so
    the findings come out in the order they always did.

    `wanted` (a narrowed `--changed` run) limits the lists to those people:
    each one's list is the same as it would be in the full map."""
    by_person: dict[str, list[tuple[str, str, list[tuple[str, str, str, str]]]]] = {}
    for claims in registry.source_claims.values():
        for claim in claims:
            if not isinstance(claim, dict) or str(claim.get('status', '')) != 'accepted':
                continue
            if str(claim.get('type', '')) not in ('relationship', 'marriage', 'birth'):
                continue
            cid = normalize_id(str(claim.get('id', '')))
            if not cid:
                continue
            named = dict.fromkeys(_claim_person_ids(claim, alias_map))
            roles = claim.get('roles')
            if isinstance(roles, dict):
                for role_name in roles:
                    named.update(dict.fromkeys(sorted(_role_pids(claim, role_name, alias_map))))
            owed_all: list[tuple[str, str, str, str]] | None = None
            for pid in named:
                if wanted is not None and pid not in wanted:
                    continue
                label = _person_reconcilable_role_label(claim, pid, alias_map)
                if label is not None:
                    if owed_all is None:
                        owed_all = claim_owed_relationship_entries(claim, alias_map)
                    by_person.setdefault(pid, []).append(
                        (cid, label, [o for o in owed_all if o[0] == pid]))
    return by_person


def _names_reported_person(registry: Registry, block: list, alias_map) -> bool:
    """Whether any entry in a `relationships:` block names a person whose
    record this run reports on, read as `_check_relationships_reconciliation`
    reads `to:` (through the alias map and any merge). Over-answering yes
    only costs time; the report is filtered anyway."""
    for entry in block:
        if not isinstance(entry, dict) or not entry.get('to'):
            continue
        other = resolve_ref(str(entry.get('to', '')), alias_map)
        other = through_survivors(normalize_id(other), alias_map) if other else None
        if other and registry.reports_on(_profile_path_for(registry, other)):
            return True
    return False


def _check_relationships_reconciliation(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W115/W116 over every person-doc `relationships:` block (SPEC §9).

    Only persons who opted into the block are checked - like W111's self-alias,
    a record with no `relationships:` is left alone. For each SOURCED entry: the
    backing claim must exist and record this edge (else W115), its nature must
    match (else W115), and the other person should mirror it (else W116). The
    reverse direction (an accepted kin claim naming this person but absent from
    their block) is also W115, so an opted-in block stays complete.

    A kin claim here is whatever the indexer derives a kin edge from: a
    `relationship` claim, a `marriage` claim, and - since #71 - a `birth` claim
    whose `roles:` map names a child and a parent. Both directions read the
    same list, so an entry citing a birth claim reconciles and a birth claim
    the block omits is reported, exactly as for the other two.

    A `negated: true` claim is on neither side of that ledger (SPEC §8.6). It
    derives no edge, so it backs no entry and it asks for none: a block that
    omits "they did not marry" is complete. An entry that cites one anyway gets
    its own wording, because the claim is not the thing that needs fixing."""
    survivors = getattr(alias_map, 'survivors', None) or {}
    kin_claims_by_person: dict[str, list[tuple[str, str]]] | None = None   # built on first use
    for pid in sorted(registry.person_meta):
        block = registry.person_meta[pid].get('relationships')
        # `relationships: []` is an empty list the person keeps (SPEC §9):
        # still opted in, so the reverse check below still asks for ties.
        if not isinstance(block, list):
            continue
        if pid in survivors:
            # A merged record's block is its pre-merge view; its claims now
            # count for the survivor (SPEC §9), so measuring the block against
            # them would report drift that is only the merge. W107 lists the
            # tombstone's leftovers for cleanup instead (#304 review).
            continue
        profile_path = _profile_path_for(registry, pid)
        # A narrowed `--changed` run: W115 is on this person's record, W116
        # on the record of the person an entry names. A person whose record
        # the report drops is still read for the W116s it owes a record the
        # report keeps, but not checked the other way.
        own = registry.reports_on(profile_path)
        if not own and not _names_reported_person(registry, block, alias_map):
            continue
        referenced_cids: set[str] = set()

        for entry in block:
            if not isinstance(entry, dict):
                continue
            role = str(entry.get('type', '')).strip().lower()
            other_pid = resolve_ref(str(entry.get('to', '')), alias_map) if entry.get('to') else None
            # `to:` reads through the merge like the claims do (#304 review):
            # Mary's entry still naming her son's merged duplicate is the same
            # edge the index derives for the survivor, not a W115.
            other_pid = through_survivors(normalize_id(other_pid), alias_map) if other_pid else None
            status = str(entry.get('status', '')).strip().lower()
            entry_cids = relationship_entry_claim_ids(entry)
            is_sourced = bool(entry_cids or entry.get('source')) and status != 'hypothesis'
            if not is_sourced:
                continue   # an unsourced belief → needs-sourcing backlog, not a finding

            # One entry per person and role may list several backing claims
            # (`claims:`, SPEC §9); each is checked on its own.
            matched_claims: list[dict] = []
            for cid in entry_cids:
                referenced_cids.add(cid)
                claim = _claim_by_id(registry, cid)
                if claim is None and cid in registry.set_aside:
                    continue   # it left with a set-aside record: W217 names the entry
                if claim is None:
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: {role or 'edge'} entry links claim {fmt_id_display(cid)}, "
                        f"but no such claim exists - fix the link, or add the claim to its source."))
                    continue
                if claim.get('negated') in (True, 'true'):
                    # Its own branch because the generic wording ("check its
                    # persons and roles") would send the human to inspect a
                    # claim that is written perfectly well. A negated claim is
                    # a researched absence (SPEC §8.6); the entry and the claim
                    # say opposite things, and only the human knows which one
                    # is the mistake.
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: {role or 'edge'} entry links claim {fmt_id_display(cid)}, but "
                        f"that claim records a researched ABSENCE (`negated: true`) - it is the finding "
                        f"that this {role or 'relationship'} did NOT hold, so it backs no edge and "
                        f"`fha index` derives none from it. Either cite the claim that does record the "
                        f"edge, or remove the entry if the negated claim is the settled answer."))
                    continue
                if not _claim_backs_edge(claim, pid, other_pid, role, alias_map):
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: entry links claim {fmt_id_display(cid)}, but that claim does "
                        f"not record this {role or 'relationship'} edge - check its persons and roles."))
                    continue
                matched_claims.append(claim)
            if not entry_cids:
                sid = normalize_id(strip_link_wrapper(str(entry.get('source'))))
                if sid in registry.set_aside and sid not in registry.source_paths:
                    continue   # a set-aside source: W217 names the entry
                cands = [c for c in registry.source_claims.get(sid, [])
                         if isinstance(c, dict) and _claim_backs_edge(c, pid, other_pid, role, alias_map)]
                if not cands:
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: {role or 'edge'} entry cites source {fmt_id_display(sid)}, but it "
                        f"carries no accepted relationship claim for this edge - accept one, or link the "
                        f"claim directly with claims: [\"[[c-…]]\"]."))
                    continue
                matched_claims.append(cands[0])
                # Every claim in the source that records this tie is applied
                # by the entry, as the writer reads it
                # (`_lib.relationship_entry_applies`).
                referenced_cids.update(normalize_id(str(c.get('id', ''))) for c in cands)
            if not matched_claims:
                continue

            entry_subtype = _entry_subtype(entry)
            for matched in matched_claims:
                claim_subtype = _claim_subtype_norm(matched, role)
                if entry_subtype and claim_subtype and entry_subtype != claim_subtype \
                        and subtype_misuse(claim_subtype):
                    # The claim's word is not a nature at all (W158 on the
                    # claim), so the record is not what needs changing: point
                    # at the claim, or the owner copies the wrong word over.
                    mcid = normalize_id(str(matched.get('id', '')))
                    src = registry.source_paths.get(registry.claim_ids.get(mcid, ''))
                    where = f' in {src.name}' if src else ''
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: entry for claim {fmt_id_display(mcid)} says subtype "
                        f"{entry_subtype!r} but the claim says {claim_subtype!r}, which is not "
                        f"a nature (lint W158 on the claim). Fix the claim{where}, not this "
                        f"entry: move that word out of its subtype, and this note clears once "
                        f"the two agree."))
                elif entry_subtype and claim_subtype and entry_subtype != claim_subtype:
                    findings.append(Finding('W', 'W115', profile_path,
                        f"relationships: entry for claim {fmt_id_display(normalize_id(str(matched.get('id', ''))))} "
                        f"says subtype {entry_subtype!r} but the claim says {claim_subtype!r} - make the nature match."))

            if other_pid:
                _check_reciprocity(registry, findings, pid, other_pid, role, matched_claims, alias_map)

        # Reverse: an opted-in block should apply every accepted kin claim that names this person.
        if not own:
            continue
        if kin_claims_by_person is None:
            kin_claims_by_person = _kin_claims_by_person(
                registry, alias_map,
                None if registry.report_scope is None else
                {p for p in registry.person_meta
                 if registry.reports_on(_profile_path_for(registry, p))})
        for cid, label, owed in kin_claims_by_person.get(pid, []):
            # Each entry the claim owes this person is checked on its own
            # (the rule `fha claim` writes by), so a birth claim cited on the
            # father's entry still asks for the mother's. A claim naming
            # nobody on the other side owes no entry anyone could write; it is
            # applied once any entry cites it.
            if owed:
                sid = registry.claim_ids.get(cid)
                missing = [etype for _p, etype, other, _n in owed
                           if not any(relationship_entry_applies(e, cid, sid, other, etype,
                                                                 alias_map)
                                      for e in block)]
                if not missing:
                    continue
                # Name the tie that is missing: a claim recording a parent
                # tie and a marriage, with the parent entry already written,
                # is asking for the spouse entry.
                label = ' and '.join(dict.fromkeys(missing))
            elif cid in referenced_cids:
                continue
            findings.append(Finding('W', 'W115', profile_path,
                f"{fmt_id_display(pid)} has a relationships: block but accepted claim "
                f"{fmt_id_display(cid)} (a {label} edge naming them) isn't applied in it. Run "
                f"`fha lint --fix-applied` to add the entry citing the claim (preview with "
                f"--dry-run), or remove the block if it's not meant to be complete."))
            # Captured structurally for `--fix-applied`, as W116 is for
            # `--fix-reciprocal`, so the fix never re-parses the message.
            registry.unapplied_claims.add((pid, cid))


def _cross_file_checks(registry: Registry, findings: list[Finding], with_exif: bool = False) -> None:
    """
    Pass 2: checks that require the full registry.

    Called after _walk_archive has finished, so every ID, claim, and token
    reference is already registered.  Rules that check existence of other
    records (E004 orphan refs, E005 missing persons, E013 summary drift,
    W101 vitals gaps) all live here.
    """

    known_ids = registry.all_known_ids()

    # The resolve map, built once and stashed on the registry: every claim
    # persons:/roles: reference below resolves through it, and the fix modes
    # + needs-sourcing backlog (which run after this pass) reuse it so their
    # view of "which persons does this claim name" matches the checks'.
    #
    # It is a SurvivorAliasMap: a persons:/roles: entry naming a merged record
    # reads as the survivor (SPEC §9), in every pairing rule (parentage,
    # spouses, vital subjects, roles), exactly as `fha index` writes
    # `claim_persons` - so lint never reports a tree the index did not build
    # (#304 review: `roles: {child: <tombstone>}` beside `persons: [<survivor>]`
    # used to drop the child and raise a false E013).
    alias_map = SurvivorAliasMap(build_alias_map(_alias_records(registry)),
                                 _registry_merge_survivors(registry))
    registry.alias_map = alias_map

    # Alias-layer maintenance + integrity (self-alias, name/stem clashes).
    _alias_checks(registry, findings)
    registry.lap('names and aliases')

    # W115/W116: reconcile each person-doc relationships: block against claims,
    # and check reciprocity. The alias map resolves a forgiving `to:` to a P-id.
    _check_relationships_reconciliation(registry, findings, alias_map)

    # W155: relationship guesses left beside the evidence that settled them,
    # or resting on a working answer no question entry defines.
    _check_relationship_guesses(registry, findings, alias_map)

    # W160: an entry citing no evidence beside a sourced one for the same tie.
    _check_claimless_duplicates(registry, findings, alias_map)
    registry.lap('relationships blocks')

    # W161: with `links: obsidian`, a link Obsidian cannot follow.
    _check_obsidian_links(registry, findings)
    registry.lap('obsidian links')

    # W186-W189: place pages out of step with places.yaml (SPEC §15).
    _check_place_pages(registry, findings)
    registry.lap('place pages')

    # W190: a question's `priority:` that is not high, normal or low.
    _check_question_priority(registry, findings)

    # E001: duplicate person profiles
    for pid, paths in registry.person_profile_paths.items():
        if len(paths) > 1:
            findings.append(Finding('E', 'E001', paths[0],
                f'Duplicate person profile ID {pid}: {[str(p) for p in paths]}'))

    # E004 / E005: check all token references resolve
    for token_id, refs in registry.token_refs.items():
        tid_type = token_id[0].upper() if token_id else ''

        if token_id not in known_ids and _retired_source_holder(token_id, alias_map, registry):
            # W107 (#300): a source id that a merge retired - it sits in the
            # survivor's `aliases:`, so the link still finds the right record.
            # Gradual cleanup, like a link to a merged person, not an orphan.
            # A picture placed by it stays: by the survivor's id the site
            # could show another of its pictures (SPEC §18 "Embeds").
            holder = _retired_source_holder(token_id, alias_map, registry)
            for ref_path, ref_line in refs:
                if (token_id, ref_path, ref_line) in registry.placed_pictures:
                    continue
                findings.append(Finding('W', 'W107', ref_path,
                    f'[{fmt_id_display(token_id)}] at line {ref_line} names a merged '
                    f'source (now {fmt_id_display(holder)}, which lists it in its '
                    f'aliases:); update to the survivor S-id'))
        elif token_id not in known_ids:
            # E004: orphan reference. `fha stubs` only mints P-ids - naming it
            # for an H-id misdirects (issue #56's own complaint: the prefix is
            # unambiguous, so the hint can say the right thing instead of the
            # one that only ever applies to persons). A working answer has no
            # minting tool of its own; its h-id is written on the question
            # entry when the guess is (SPEC §17b).
            if tid_type == 'H':
                fix_hint = ('A working answer is defined on its question: add '
                            '`- id:` with `- guess:` under that question\'s `## Q:` '
                            'heading (notes/questions.md or the person\'s research '
                            'file), or fix the ID.')
            else:
                fix_hint = 'Create the missing record (for a person, run `fha stubs`) or fix the ID.'
            for ref_path, ref_line in refs[:3]:   # report first 3 sites
                findings.append(Finding('E', 'E004', ref_path,
                    f'Orphan reference [{token_id}] (line {ref_line}) - no matching record. '
                    f'{fix_hint}'))

        if tid_type == 'P' and not registry.has_person(token_id):
            # E005: referenced person has no record at all
            for ref_path, ref_line in refs[:1]:
                findings.append(Finding('E', 'E005', ref_path,
                    f'P-id {token_id} referenced at line {ref_line} but no person record exists - '
                    'create a stub with `fha stubs`, or fix the ID.'))

    # E004: a source link shown as a claim of another source
    # (`[[s-A#Claims|c-of-B]]`). The tools read it as the claim, so the
    # citation goes to B while the writer named A; WikiTree treats it as
    # citing both. An unknown claim is already an orphan above.
    claim_home = {
        normalize_id(str(c['id'])): sid
        for sid, claims in registry.source_claims.items()
        for c in claims if isinstance(c, dict) and c.get('id')
    }
    for cid, named, ref_path, ref_line in registry.claim_link_sources:
        home = claim_home.get(cid)
        if home and home != named:
            findings.append(Finding('E', 'E004', ref_path,
                f'Link at line {ref_line} names source {fmt_id_display(named)} but shows '
                f'claim {fmt_id_display(cid)}, which belongs to {fmt_id_display(home)}. '
                f'Fix the link to cite the source that holds the claim, or the claim '
                f'that belongs to that source.'))

    registry.lap('links between records')

    # E005: persons referenced in claim `persons:` fields must have a record.
    # References resolve through the alias map first (TOOLING §3 E004): a
    # wrapped or bare P-id that names no record is the integrity error; a name
    # that resolves is fine; an unresolved/ambiguous NAME is an inert
    # note-link, never an E005 dead end (_claim_person_ids drops it).
    #
    # Every finding in this loop is on the claim's own source file, so a
    # narrowed `--changed` run skips the sources its report drops.
    for sid, claims in registry.source_claims.items():
        src_path = registry.source_paths.get(sid, Path(sid))
        if not registry.reports_on(src_path):
            continue
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            for ppid in _claim_person_ids(claim, alias_map):
                if not registry.has_person(ppid):
                    findings.append(Finding('E', 'E005', src_path,
                        f'Claim {claim.get("id","?")} references person {fmt_id_display(ppid)} but no '
                        'person record exists - create a stub with `fha stubs`, or fix the P-id.'))

            # E005, near-miss net: a persons: entry that LOOKS like a mistyped
            # code (P-de957bcda, nine characters) must be said out loud - left
            # inert it silently detaches the claim from its person everywhere
            # (index drops the row, stubs skips it). A name that resolves is
            # fine; an unresolvable plain NAME stays the inert note-link the
            # TOOLING contract promises.
            for raw_ref in link_field_refs(claim.get('persons')):
                if id_type_of(raw_ref) or (alias_map and resolve_ref(raw_ref, alias_map)):
                    continue
                near = _id_near_miss(raw_ref)
                if near:
                    findings.append(Finding('E', 'E005', src_path,
                        f'Claim {claim.get("id","?")} persons: {_near_miss_text(raw_ref, near)}; '
                        f"fix the typo or use the person's name as written."))

            # W118: a claim whose persons: names people but resolves to NONE of
            # them detaches silently - it joins no one's timeline, vitals, or
            # merge checks, and (unlike a dead P-id or a near-miss code, which
            # are E005) leaves no other signal. This is the exact gap the
            # forgiving name-link contract opens: an unresolved plain NAME stays
            # an inert note-link (never an error), but a claim that names ONLY
            # unresolved people is very likely a typo/rename, so warn - never
            # block. Suppressed when a ref is already a near-miss E005 above, to
            # avoid double-reporting the same broken reference.
            person_refs = link_field_refs(claim.get('persons'))
            if person_refs and not _claim_person_ids(claim, alias_map):
                already_flagged = any(
                    _id_near_miss(r) for r in person_refs
                    if not id_type_of(r) and not (alias_map and resolve_ref(r, alias_map)))
                if not already_flagged:
                    listed = ', '.join(repr(str(r)) for r in person_refs)
                    findings.append(Finding('W', 'W118', src_path,
                        f'Claim {claim.get("id","?")} persons: {listed} resolves to no '
                        'person record, so the claim attaches to no one (it will be '
                        "missing from every timeline, vitals tally, and merge check). "
                        'Check the spelling, add the name as an alias on the right '
                        'person, or create the person - or leave it if it is only a note.'))

            # W133: a roles: value resolves to a person absent from the
            # claim's own persons: list (#126 review, #173 follow-up) - a
            # broken map, typically from a hand-edit that added a roles:
            # line without also adding that person to persons: (write
            # `roles: {deceased: [P-dead]}` and forget `persons: [..., P-dead]`).
            # Every place that turns roles: into (pid, role) pairs -
            # `_lib.resolve_claim_persons_with_roles`, index.py's
            # `_index_source` - only walks persons: entries and asks each one
            # "does any role name you", so a role target absent from
            # persons: is never looked at at all: the pair is dropped before
            # `vital_subjects`/`spouse_parties`/`parentage_parties` ever see
            # it, exactly the "broken map, not a secret extra parent/spouse"
            # treatment `_build_child_edges` and `_claim_spouse_pids` already
            # document above. For most role words that is a quiet no-op. For
            # `roles: deceased:` (or any other claim where dropping the
            # role's target leaves the claim's remaining people all unroled)
            # it is worse than a no-op: it can leave a SURVIVOR - the widow,
            # say - as the only named person left, and `vital_subjects`'s
            # single-person legacy fallback (case 2) then reads HER as the
            # one who died. That is the #126 bug W132 exists to catch,
            # reintroduced through a hand-edit mistake the deceased: role
            # itself invites. Checked on every claim regardless of type or
            # status: a broken roles:/persons: pairing is a hand-edit mistake
            # the moment it is written, not only once the claim is accepted,
            # so the human sees it before review rather than after.
            # W159: an accepted relationship claim whose roles name one side
            # of a tie only. It records nothing in the tree, and until now the
            # only sign was a W115 on the person asking for an entry nobody
            # could write. Asked only when the index derives no edge from the
            # claim (_lib.relationship_claim_records_tie, the index's own
            # rule), so the advice can never cost a tie the claim records.
            if (str(claim.get('type', '')) == 'relationship'
                    and str(claim.get('status', '')) == 'accepted'
                    and claim.get('negated') not in (True, 'true')):
                for problem in _one_sided_roles(claim, alias_map):
                    findings.append(Finding('W', 'W159', src_path,
                        f'Claim {claim.get("id", "?")} (type: relationship) {problem}'))

            if isinstance(claim.get('roles'), dict):
                claim_person_ids = set(_claim_person_ids(claim, alias_map))
                for role_name in claim['roles']:
                    for pid in sorted(_role_pids(claim, role_name, alias_map)):
                        if pid in claim_person_ids:
                            continue
                        findings.append(Finding('W', 'W133', src_path,
                            f'Claim {claim.get("id","?")} roles: {role_name}: names '
                            f'{fmt_id_display(pid)} but persons: does not include '
                            f'them, so this role target is silently dropped rather '
                            "than read as a participant in this claim - if the "
                            "record derives anything from this role (a death's "
                            "subject, a marriage's spouse, a birth's parent), the "
                            'derivation reads as though the role were never given, '
                            'which can leave whoever else the claim left unroled '
                            "wrongly read as the record's own subject instead. Add "
                            f'{fmt_id_display(pid)} to persons: too, or remove this '
                            'roles: entry if it does not belong on this claim.'))

            # W135 (#65): the same person named twice in one claim's persons:
            # - typically a name-link pasted beside the P-id it resolves to
            # (`[P-a, "[[Alice Smith]]"]`), or a merge that rewrote one entry
            # onto an id already present. Every reader now counts PEOPLE, not
            # entries (_lib.spouse_parties folds, index._derive_relationships
            # dedupes, the spouse inserts refuse p1 == p2 - PR #61), so a
            # true repeat is inert; the warning is tidy-up for the human
            # reading the file. Compared on the RESOLVED id, so a P-id and a
            # name-link for the same person count as one.
            #
            # A NAME that resolves onto a code already listed is not always a
            # repeat, though (#215 audit): "[[John Smith]]" beside John Sr.'s
            # code may have been written for his son, who has no record yet,
            # and the only John Smith in the archive is the father. Fathers and
            # sons sharing a name is ordinary in this work, so that shape is
            # never called harmless and never handed a one-line command that
            # would erase the son: the human is asked which it is.
            refs = link_field_refs(claim.get('persons'))
            resolved = [(ref, _resolve_person_ref(ref, alias_map)) for ref in refs]
            claim_pids = [pid for _ref, pid in resolved if pid]
            repeated = sorted({p for p in claim_pids if claim_pids.count(p) > 1})
            if repeated:
                names = ', '.join(_person_label(registry, p) for p in repeated)
                by_name = [ref for ref, pid in resolved
                           if pid in repeated and not id_type_of(ref)]
                unique_pids = list(dict.fromkeys(claim_pids))
                # The claim's id as written, as TEXT: YAML reads a hand-typed
                # `id: 123` as an integer, and formatting that crashed the
                # whole lint run before it could report the E002 that says
                # the id is malformed (Codex, #215).
                claim_id_text = str(claim.get('id') or '').strip()
                # Only a command that will actually run: a real claim id,
                # every entry resolved, and every one a person with a record
                # (`fha claim --persons` refuses a dangling P-id and a
                # non-person code - #215 audit).
                command_works = (
                    id_type_of(claim_id_text) == 'C'
                    and len(claim_pids) == len(refs)
                    and all(id_type_of(pid) == 'P' and registry.has_person(pid)
                            for pid in unique_pids))
                command = ('`fha claim '
                           f'{fmt_id_display(claim_id_text)} --persons '
                           + ','.join(fmt_id_display(p) for p in unique_pids) + '`'
                           if command_works else '')
                if by_name:
                    written = ', '.join(f'"[[{r}]]"' for r in by_name)
                    keep_once = (f'run {command} to keep them once'
                                 if command_works else
                                 "delete the name from that claim's persons: line")
                    findings.append(Finding('W', 'W135', src_path,
                        f'Claim {claim.get("id","?")} lists {names} by code, and again '
                        f'by the name {written}. If the name means the same person, '
                        f'{keep_once}. If it was meant for a different person with the '
                        'same name (a father and son, say), give that person their own '
                        'record with `fha person new "Name"` and put their code there '
                        'instead.'))
                else:
                    fix = (f'To tidy it, run {command} (it keeps each person once).'
                           if command_works else
                           'To tidy it, open the source file and delete the '
                           "repeated entry from that claim's persons: line.")
                    findings.append(Finding('W', 'W135', src_path,
                        f'Claim {claim.get("id","?")} lists {names} more than once in '
                        'persons:. Nothing is wrong because of it - every tool counts '
                        'each person once - but the list reads as if two people were '
                        f'named. {fix}'))

            # W125: a marriage/divorce naming more than two people without
            # saying which two were the couple. Certificates routinely name the
            # couple AND both sets of parents, and listing all six in persons:
            # is correct (SPEC §8.3) - but then only the roles: map says who
            # married whom. Without a usable one the index cannot tell the
            # couple from their parents and deliberately records NO spouse link
            # rather than guessing one (_lib.spouse_parties). That silence is
            # safe but invisible: the couple simply never appears in the tree.
            # This warning is what makes it visible, and it is the whole reason
            # the indexer is allowed to stay quiet.
            # The condition IS the derivation rule, not a count of people: a
            # couple claim that resolves two or more distinct persons and
            # yields no couple. That single test covers every shape the
            # silence takes - more than two people with no roles: map, more
            # than two with a map resolving fewer than two spouses (one typo'd
            # id, one spouse left out of persons:), and exactly two where the
            # map calls one of them something other than a spouse. A
            # "more than two people" heuristic could see only the first two,
            # and the third would be exactly the silence this exists to
            # prevent, going unreported.
            # Distinct PERSONS, not persons: entries: a bare P-id and a
            # name-link for one man are two entries and one person, and there
            # is no couple to ask about (spouse_parties folds them together for
            # the same reason).
            # Only claims that actually derive edges can lose one. Derivation
            # reads `accepted`, non-negated claims (index.py
            # _derive_relationships), so a `suggested` claim's missing roles:
            # map has cost nothing yet - the repair there is review, which W102
            # already tracks, and this warning starts the day it is accepted.
            # A NEGATED marriage is a researched absence, "we looked and they
            # did not marry" (SPEC §8.6); telling the human a marriage is
            # missing from the tree because of it would be backwards.
            claim_type = str(claim.get('type', '')).strip().lower()
            derives_spouses = claim_type in ('marriage', 'divorce')
            derives_edges = (
                str(claim.get('status', '')).strip() == 'accepted'
                and claim.get('negated') not in (True, 'true'))
            if derives_spouses and derives_edges:
                named = _claim_person_ids(claim, alias_map)
                distinct = {pid: None for pid in named}   # ordered, deduplicated
                if len(distinct) >= 2 and not _claim_spouse_pids(claim, alias_map):
                    where_they_go = (
                        ' - they will be missing from the family tree, from '
                        '`fha relate`, and from the charts on their pages. ')
                    if len(distinct) > 2:
                        # The certificate shape: too many people, nothing saying
                        # which two of them are the couple.
                        cost = ('no marriage is recorded as ending'
                                if claim_type == 'divorce' else
                                'no marriage is recorded between any of them')
                        findings.append(Finding('W', 'W125', src_path,
                            f'Claim {claim.get("id","?")} (type: {claim_type}) names '
                            f'{len(distinct)} people but does not say which two of them '
                            f'were the couple, so {cost}{where_they_go}'
                            'Leave everyone in persons: (a certificate names the parents '
                            'too, and that is right) and add a roles: map naming the '
                            'pair - `roles:` then an indented `spouse: [p-…, p-…]` line, '
                            f'or `fha claim {claim.get("id","?")} --role spouse:p-…,p-…` with '
                            'a --role for each of the others.'))
                    else:
                        # Exactly two people, and the claim placed one of them
                        # somewhere other than the couple. It HAS said which two
                        # of them were the couple - it said these two were not -
                        # so the certificate wording would read as nonsense here.
                        all_roles = _claim_all_roles_by_person(claim, alias_map)
                        elsewhere = ', '.join(
                            f'{fmt_id_display(pid)} a {" and ".join(all_roles[pid])}'
                            for pid in distinct
                            if all_roles.get(pid) and 'spouse' not in all_roles[pid])
                        cost = ('no marriage is recorded as ending'
                                if claim_type == 'divorce' else
                                'no marriage is recorded between them')
                        findings.append(Finding('W', 'W125', src_path,
                            f'Claim {claim.get("id","?")} (type: {claim_type}) names '
                            f'2 people, but its roles: map calls {elsewhere} rather than '
                            f'a spouse, so {cost}{where_they_go}'
                            'If these two were the couple, name them both - `roles:` then '
                            'an indented `spouse: [p-…, p-…]` line. If they were not, the '
                            'couple is missing from persons: - add them there.'))

            # W126: an accepted birth claim that names other people and gets no
            # parentage into the tree (issue #71). A birth record is where an
            # archive states parentage most plainly - "born to X and Y" - and
            # `persons: [child, father, mother]` is the habit everyone writes.
            # But that order is a habit, not a contract (SPEC §8.3: positional
            # convention alone is too fragile), and the extra person on a birth
            # register is as often an informant or the attending physician as a
            # parent. So the indexer derives a parent edge from the roles: map
            # or from nothing at all (_lib.parentage_parties) - and without
            # this warning, primary parentage evidence would sit accepted in
            # the archive contributing exactly nothing, which is the state the
            # issue was filed about wearing a different hat.
            # The condition starts from the derivation rule, as in W125: two
            # or more distinct persons named, and no parent edge derived. That
            # covers every shape the silence takes - no roles: map, a map
            # naming a child and leaving someone else unroled, and a map
            # naming parents and nobody born. (`mother:` and `father:` are
            # not a silence: SPEC §8.3 reads them as `parent:`.)
            # One shape is NOT a silence (#260, SPEC §8.3): a map that names
            # the child and gives everyone else some role - the child and the
            # informant, a grandparent written `grandparent:` (a descriptive
            # role: it places her and derives nothing), or two people's own
            # births copied off their son's certificate, which names no
            # parents of theirs. That claim has said all its record says, and
            # a warning nothing can clear without inventing a role only
            # teaches the owner to skip past W126's real cases.
            # Distinct PERSONS, not persons: entries: a bare P-id and a
            # name-link for one baby are two entries and one person, and one
            # person is not a parentage to ask about.
            # Only accepted, non-negated claims derive edges, so only those can
            # lose one: a suggested claim's repair is review (W102 tracks that
            # backlog) and a negated birth claim (SPEC §8.6) exists to deny the
            # very bond this would ask it to record.
            # Scoped to `birth` alone. A `relationship` claim missing its map
            # is E015's business - `roles:` is REQUIRED there - and couple
            # claims are W125's, so no claim collects two warnings for one map.
            if claim_type == 'birth' and derives_edges:
                named = _claim_person_ids(claim, alias_map)
                distinct = {pid: None for pid in named}   # ordered, deduplicated
                children, parents = _claim_parentage_pids(claim, alias_map)
                if len(distinct) >= 2 and not (children and parents):
                    where_it_goes = (
                        ' - the parents will be missing from the family tree, '
                        'from `fha relate`, and from the charts on their pages. ')
                    head = (f'Claim {claim.get("id","?")} (type: birth) names '
                            f'{len(distinct)} people')
                    all_roles = _claim_all_roles_by_person(claim, alias_map)
                    role_children = [pid for pid in distinct
                                     if 'child' in all_roles.get(pid, [])]
                    role_parents = [pid for pid in distinct
                                    if 'parent' in all_roles.get(pid, [])]
                    if role_children:
                        # Half a map: it says who was born and leaves someone
                        # else unplaced. Reading the unplaced as the parents is
                        # precisely the guess the indexer refuses. When nobody
                        # is unplaced the map is whole and there is nothing to
                        # ask (#260) - the child arm alone has this exit.
                        # Placement reads EVERY key a person is listed under,
                        # by its meaning, as the index does (#266; `mother:`
                        # is `parent`). A person is unplaced when (1) the
                        # claim gives them no role, or (2) any of their keys
                        # means `parent`: this arm only runs when no parent
                        # edge was derived, and a parent listing always
                        # derives one unless the same person is also the
                        # child (nobody is their own parent, so the index
                        # reads them as the child only). Any other word
                        # places them - SPEC §8.3's descriptive roles
                        # (`grandparent:`, `sibling:`) included, since the
                        # record said who they were. A child who ALSO
                        # carries another role - the adult registering her
                        # own delayed birth as informant, a twin who reported
                        # it - is placed: the index reads her as a child, and
                        # warning would ask her to delete a true fact.

                        def _unplaced_reason(pid: str) -> str | None:
                            keys = all_roles.get(pid, [])
                            if not keys:
                                return 'no role given'
                            for key in keys:
                                meant = role_near_miss(key)
                                if meant and meant != 'sibling':    # a brother is no parent, and is placed
                                    return (f'under `{key}:`, which looks like '
                                            f'`{meant}:` written another way - the archive '
                                            'reads it as a description only')
                            if 'parent' in keys:
                                return 'listed both as the person born and as a parent'
                            return None

                        reasons = {pid: _unplaced_reason(pid) for pid in distinct}
                        unplaced = [pid for pid in distinct if reasons[pid]]
                        if unplaced:
                            listing = ', '.join(
                                f'{fmt_id_display(pid)} ({reasons[pid]})'
                                for pid in unplaced)
                            self_parent = any('parent' in all_roles.get(pid, [])
                                              for pid in unplaced)
                            others = any('child' not in all_roles.get(pid, [])
                                         for pid in unplaced)
                            findings.append(Finding('W', 'W126', src_path,
                                f'{head} and says who was born, but '
                                + ('lists the person born as a parent too'
                                   if self_parent else
                                   'marks none of the others as a parent')
                                + f', so no parent link is recorded'
                                f'{where_it_goes}'
                                f'Not yet placed: {listing}. '
                                + ('Nobody is both the person born and a parent: '
                                   'take them off whichever of the `child:` and '
                                   '`parent:` lines is wrong. ' if self_parent else '')
                                + ('If they are the parents, add them to the roles: '
                                   'map - an indented `parent: [p-…, p-…]` line beside '
                                   'the `child:` one (`parent:` covers a mother and a '
                                   'father alike). If they are not, give each one the '
                                   'part they played instead - an `informant:`, '
                                   '`witness:`, `midwife:` or `physician:` line - and '
                                   'this note clears.' if others else '')))
                    elif role_parents:
                        # The mirror: the parents are marked and nobody is
                        # marked as born. The subject is not positional either.
                        marked = (f'marks one of them as a parent'
                                  if len(role_parents) == 1 else
                                  f'marks {len(role_parents)} of them as parents')
                        findings.append(Finding('W', 'W126', src_path,
                            f'{head} and {marked}, but does not say who was born, '
                            f'so no parent link is recorded{where_it_goes}'
                            'Add an indented `child: [p-…]` line to the roles: map '
                            'naming the person this record is the birth of.'))
                    else:
                        # The reporter's shape: a certificate of live birth,
                        # accepted, naming the child and both parents, and
                        # contributing nothing to the pedigree.
                        findings.append(Finding('W', 'W126', src_path,
                            f'{head} but does not say which of them was born and '
                            f'which are the parents, so no parent link is recorded'
                            f'{where_it_goes}'
                            'Leave everyone in persons: (a birth record names the '
                            'parents too, and that is right) and add a roles: map - '
                            '`roles:` then indented `child: [p-…]` and '
                            '`parent: [p-…, p-…]` lines, or '
                            f'`fha claim {claim.get("id","?")} --role child:p-… '
                            '--role parent:p-…,p-…`.'))

            # W126, the self-parent variant (#266 review): a claim that lists one
            # person under both `child:` and `parent:` and still derives a
            # parent edge from someone else. The index reads that person as the
            # child only (nobody is their own parent), so their `parent:` line
            # silently says nothing; the arm above only speaks when NO parent
            # edge was built, which is the other half of this shape.
            if claim_type in ('birth', 'relationship') and derives_edges:
                children, parents = _claim_parentage_pids(claim, alias_map)
                if children and parents:
                    all_roles = _claim_all_roles_by_person(claim, alias_map)
                    both = [pid for pid in dict.fromkeys(_claim_person_ids(claim, alias_map))
                            if {'child', 'parent'} <= set(all_roles.get(pid, []))]
                    if both:
                        who = ', '.join(fmt_id_display(pid) for pid in both)
                        findings.append(Finding('W', 'W126', src_path,
                            f'Claim {claim.get("id","?")} (type: {claim_type}) lists {who} '
                            'both as the child and as a parent. Nobody is their own '
                            'parent, so the archive reads them as the child only and '
                            'their `parent:` listing records nothing. Take them off '
                            'whichever of the `child:` and `parent:` lines is wrong.'))

            # W126, the misspelt-role variant on a relationship claim (SPEC §8.3
            # "Role words"): `parents:` or `parnet:` is someone meaning
            # `parent:`, but it reads as a description and derives nothing.
            # The map is present, so E015 is quiet, and unlike a birth claim
            # nobody is left unroled - without this the parent never reaches
            # the tree and nothing says why. Same near-miss rule as the birth
            # arm above (`_lib.role_near_miss`).
            roles_map = claim.get('roles')
            if claim_type == 'relationship' and derives_edges and isinstance(roles_map, dict):
                for key in roles_map:
                    meant = role_near_miss(key)
                    if not meant:
                        continue
                    pids = _role_pids(claim, key, alias_map)
                    who = (', '.join(fmt_id_display(pid) for pid in sorted(pids))
                           or 'nobody the archive can find')
                    findings.append(Finding('W', 'W126', src_path,
                        f'Claim {claim.get("id","?")} (type: relationship) lists {who} '
                        f'under `{key}:`, which looks like `{meant}:` written another '
                        'way - the archive reads it as a description only, so no link '
                        'is recorded for them and they will be missing from the family '
                        f'tree. Rename the line to `{meant}:`.'))

            # W132: an accepted-or-parked death/burial/baptism claim
            # naming 2+ people with NO roles: map at all - the zero-role-signal
            # shape `_lib.vital_subjects` (#126, reopened) now answers [] for
            # rather than guessing "everyone named is their own record".
            # Birth already has W126 and marriage/divorce already have W125;
            # death/burial/baptism never had a claim-specific warning at all
            # (W101 only covers death, only for curated people, and never
            # names the claim itself), so without this a claim shaped like
            # this can silently drop out of every `claim_is_own_vital`
            # consumer it actually reaches - the site's summary block, the
            # GEDCOM writer's BIRT/DEAT, the WikiTree infoboxes, and (death
            # only - see `where_it_goes` below) the tree view's chart node
            # labels - with nothing telling the human to add a roles: map.
            #
            # Deliberately NARROWER than W125/W126's own condition: this
            # fires only on `vital_subjects`' case 2a (no named person
            # carries ANY role, and 2+ are named), never on its case 5
            # (SOME role is present, but nobody is left unroled - "every
            # person named was named as somebody else"). Case 5 is a claim
            # that DID answer the question, just not in any of these
            # people's favor - `roles: {spouse: [widow], child: [informant]}`
            # on a claim naming only the widow and the informant, say - and
            # SPEC's silence there is deliberate (`vital_subjects`'s own
            # docstring, cases 2a vs 5), not a gap this warning exists to
            # surface. Testing `not any(role for _, role in
            # persons_with_roles)` alongside `subjects == []` is what tells
            # the two apart without re-deriving vital_subjects' own headcount
            # logic inline.
            #
            # Deliberately WIDER than W125/W126 on status and on `negated`
            # (#173 follow-up, second round). W125/W126 gate on
            # `derives_edges` (accepted, non-negated) because they warn about
            # a TREE EDGE a claim of this shape would otherwise have created -
            # a `suggested` claim, parked or not, has not earned one yet (W102
            # tracks that backlog instead) and a negated claim never derives
            # one at all (SPEC §8.6). Case 2a's ambiguity is a different
            # problem: it is the exact shape `xref.py` puts in its own
            # `unscoped_vital_claim_ids` (see that module's docstring), and
            # `fha xref` compares both accepted and parked claims (`suggested`
            # with a `reviewed:` date, SPEC §8.1), of EITHER polarity. A
            # negated claim naming two zero-role people
            # ("neither A nor B died, contrary to a rumor") has the identical
            # bystander-vs-joint-subject ambiguity a positive claim of the
            # same shape has - negation says the event didn't happen, not
            # which named person it didn't happen to - so a confirmed
            # positive death for the bystander can read as "contradicting" a
            # negation that was never really about them. An earlier version
            # of this fix (in xref.py) treated a negated case 2a claim as
            # automatically "about everyone named", modeled on how a
            # counterpart-less marriage/divorce negation is handled - but
            # marriage is symmetric (the claim IS about the relationship
            # BETWEEN the people it names) and a vital event happens to
            # exactly one person, so that model does not transfer. Matching
            # accepted-or-parked claims and dropping the
            # `negated` check here (instead of reusing `derives_edges`) keeps
            # W132 and `fha xref`'s own scoping in lockstep, so a human always
            # has exactly one path - `roles: deceased:`/`child:` - to resolve
            # an ambiguous claim of this shape, whichever tool surfaces it
            # first and whichever polarity the claim has.
            status_now = claim_status(claim)
            is_parked = claim_is_parked(claim)
            w132_in_scope = status_now == 'accepted' or is_parked
            if claim_type in ('death', 'burial', 'baptism') and w132_in_scope:
                persons_with_roles = resolve_claim_persons_with_roles(claim, alias_map)
                subjects = vital_subjects(claim_type, persons_with_roles)
                has_any_role = any(role for _pid, role in persons_with_roles)
                if subjects == [] and not has_any_role:
                    named = _claim_person_ids(claim, alias_map)
                    distinct = {pid: None for pid in named}   # ordered, deduplicated
                    # The impact sentence is branched by claim type rather
                    # than shared, because "chart node" and "GEDCOM" are not
                    # true of every type here (#173 follow-up, post-merge
                    # review): `gedcom._load_vitals` and
                    # `views._build_nodes_bulk` both hard-code
                    # `c.type IN ('birth', 'death')`, so a baptism or burial
                    # claim is never read by either one - adding `roles:`
                    # cannot restore something those two consumers never
                    # looked at in the first place, and telling a
                    # non-technical owner it will is a false promise. Only
                    # `death` genuinely reaches every consumer named below;
                    # `burial` and `baptism` reach just the site's summary
                    # box and (if the owner has mapped that type in
                    # wikitree_templates.yaml) a WikiTree infobox field, so
                    # those two are the only ones named for them.
                    # A claim that is parked (not yet accepted) or
                    # `negated` (a confirmed ABSENCE, never meant to display
                    # as a positive vital fact) independently never reaches
                    # any of the consumers named below, whether or not
                    # `roles:` names a subject (post-merge Codex review of
                    # #173/#192, round 3): the summary box, chart node,
                    # GEDCOM export, and WikiTree profile all separately
                    # require an ACCEPTED, non-negated claim before they will
                    # show anything at all. Promising "add roles: and it will
                    # appear here" to an owner whose claim is still pending
                    # review, or who wrote a deliberate negation, describes a
                    # repair that cannot deliver what it says - `roles:`
                    # alone only makes the claim ATTRIBUTABLE to a specific
                    # person and eligible for `fha xref`'s own comparison
                    # (the reason W132 covers this shape at all - #126/#173),
                    # not a guarantee it will render anywhere yet.
                    is_negated = bool(claim.get('negated'))
                    will_display = status_now == 'accepted' and not is_negated
                    if not will_display:
                        why = (
                            'once accepted' if is_parked and not is_negated
                            else 'a negated claim never does, by design' if is_negated
                            else 'once accepted and not negated'
                        )
                        where_it_goes = (
                            " - it is not attributable to anyone yet, so `fha xref` "
                            "cannot compare it against other claims about the same "
                            f"person. Adding roles: fixes that attribution now; it "
                            f"will not additionally appear in any summary box, chart "
                            f"node, GEDCOM, or WikiTree output until {why}. "
                        )
                    elif claim_type == 'death':
                        where_it_goes = (
                            " - it is not recorded as anyone's own record and will "
                            'not appear in anyone\'s summary box, chart node, GEDCOM, '
                            'or WikiTree profile. ')
                    else:
                        where_it_goes = (
                            " - it is not recorded as anyone's own record and will "
                            'not appear in anyone\'s summary box or WikiTree profile. ')
                    if claim_type == 'baptism':
                        # Baptism shares birth's subject-role vocabulary
                        # (VITAL_SUBJECT_ROLES: child), so the repair mirrors
                        # W126's own: a child: line says who was baptized.
                        findings.append(Finding('W', 'W132', src_path,
                            f'Claim {claim.get("id","?")} (type: baptism) names '
                            f'{len(distinct)} people but does not say who was '
                            f'baptized{where_it_goes}'
                            'Add a roles: map - an indented `child: [p-…]` line '
                            'naming who was baptized (and, if useful, `parent: '
                            '[p-…, p-…]` for the parents alongside).'))
                    else:
                        # death/burial: `roles: deceased:` (SPEC §8.3, #173
                        # follow-up) names the subject(s) directly - the
                        # only shape that can represent two people who died
                        # in one event with nobody else on the record to
                        # leave unroled. The older convention (say who
                        # everyone ELSE was and leave the subject unroled,
                        # _lib.vital_subjects case 4) still works and is
                        # offered as the alternative for the ordinary,
                        # single-decedent-plus-informant shape.
                        verb = 'died' if claim_type == 'death' else 'was buried'
                        findings.append(Finding('W', 'W132', src_path,
                            f'Claim {claim.get("id","?")} (type: {claim_type}) names '
                            f'{len(distinct)} people but does not say which of them '
                            f'{verb}{where_it_goes}'
                            f'Add a roles: map - either `deceased: [p-…]` naming '
                            f'directly who {verb} (list more than one id if they '
                            f'{verb} together), or leave the person who {verb} '
                            'unroled and name who everyone else is instead - '
                            '`spouse: [p-…]`, `child: [p-…]`, `parent: [p-…]`, or '
                            '`witness: [p-…]`.'))

            # place reference - forgiving (PR 05): never reject a place the human
            # typed.  A well-formed L-id (bare or [[wrapped]]) that doesn't
            # resolve is a broken link (E004, an integrity problem).  A NAME that
            # resolves via the alias map to a registered place is fine.  Anything
            # else is just the place as-written in the wrong field - point to
            # place_text:, don't error.
            place_raw = strip_link_wrapper(str(claim.get('place', ''))).strip()
            if place_raw:
                if id_type_of(place_raw) == 'L':
                    place_ref = normalize_id(place_raw)
                    if place_ref not in registry.place_ids:
                        findings.append(Finding('E', 'E004', src_path,
                            f'Claim {claim.get("id","?")} place {fmt_id_display(place_ref)} '
                            f'is not a registered place - register it with `fha places` '
                            f'or fix the L-id'))
                elif id_type_of(resolve_ref(place_raw, alias_map) or '') == 'L':
                    pass   # a place name that resolves unambiguously - nothing to say
                else:
                    findings.append(Finding('W', 'W109', src_path,
                        f'Claim {claim.get("id","?")} place: {place_raw!r} is not a place '
                        f'L-id - put the place as written in place_text: instead, or run '
                        f'`fha places` to register it and get an L-id'))

            # E004: corroborates/contradicts targets, resolved through the alias
            # map first. An ID-shaped target (bare or [[wrapped]]) that names no
            # record stays the error it always was; a name target that resolves
            # is fine; an unresolved name is an inert note-link, not a finding -
            # unless it is a NEAR-MISS code (C-de957bcda, nine characters), which
            # is a typo to fix, not a note-link to ignore.
            for link_type in ('corroborates', 'contradicts'):
                for t in link_field_refs(claim.get(link_type)):
                    if id_type_of(t):
                        tid = normalize_id(t)
                        if tid not in registry.claim_ids and tid not in known_ids:
                            findings.append(Finding('E', 'E004', src_path,
                                f'Claim {claim.get("id","?")} {link_type}: {tid} not found - '
                                f'fix the ID, or point it at an existing claim.'))
                    elif not (alias_map and resolve_ref(t, alias_map)):
                        near = _id_near_miss(t)
                        if near:
                            findings.append(Finding('E', 'E004', src_path,
                                f'Claim {claim.get("id","?")} {link_type}: {_near_miss_text(t, near)}; '
                                f'fix the typo, or point it at an existing claim by its full C-id.'))

            # E009: contradicts without an open question referencing both claims.
            # Targets go through link_field_refs so a wrapped `[[C-…]]` is
            # checked as its bare C-id (the form questions cite).
            if claim.get('contradicts'):
                cid = normalize_id(str(claim.get('id', '')))
                for t in link_field_refs(claim.get('contradicts')):
                    if not id_type_of(t):
                        continue   # a name target has no C-id for a question to cite
                    tid = normalize_id(t)
                    # Check if an open question references both C-ids
                    if not _has_question_for(cid, tid, registry):
                        findings.append(Finding('E', 'E009', src_path,
                            f'Claim {cid} contradicts {tid} but no open question records the conflict - '
                            'run `fha lint --spawn-questions` to open one, or add a `## Q:` block to notes/questions.md.'))

    registry.lap('claims (people, roles, places, contradictions)')

    # E013: summary block drift for curated profiles
    children_of = _build_children_of(registry)   # parent_pid → {child_pids}
    claim_source = {**registry.alias_map, **{    # a merged source's id: the one that was kept
        normalize_id(str(c['id'])): sid
        for sid, claims in registry.source_claims.items()
        for c in claims if isinstance(c, dict) and c.get('id')
    }}
    for pid, paths in registry.person_profile_paths.items():
        profile_path = paths[0]
        meta = registry.person_meta.get(pid, {})
        if str(meta.get('tier', '')) != 'curated':
            continue
        if not registry.reports_on(profile_path):
            continue    # E004/E013/W104 are on the profile only

        summary = _parse_summary_block(registry.profile_bodies[profile_path], claim_source.get)
        if not summary:
            continue

        # Gather accepted claims for this person
        person_claims = _get_person_accepted_claims(pid, registry)

        for label, text, p_ids, s_ids in summary:
            _check_summary_line(label, text, p_ids, s_ids, person_claims,
                                registry, profile_path, findings,
                                profile_pid=pid, children_of=children_of)

    # W101: vitals gaps for curated people
    survivors = _registry_merge_survivors(registry)
    for pid in registry.person_profile_paths:
        meta = registry.person_meta.get(pid, {})
        if str(meta.get('tier', '')) != 'curated':
            continue
        if not registry.reports_on(registry.person_profile_paths[pid][0]):
            continue    # W101 is on the profile only
        living = str(meta.get('living', 'unknown'))

        person_claims = _get_person_accepted_claims(pid, registry)
        # Positive-fact set only: a negated claim ("not born in 1900") is a
        # confirmed absence, not a settled vital, so it must not satisfy the
        # birth/death completeness check below. The marriage branch keeps its
        # own explicit negated-marriage rule (a negated marriage IS a
        # completeness signal - "never married").
        #
        # A claim only counts toward pid's OWN vitals when pid is actually
        # among that claim's vital_subjects(...) - named as the record's
        # SUBJECT (child on a birth, spouse on a marriage), not merely named
        # somewhere on it as a parent, witness, or informant. Without this,
        # a person who only appears as a parent on their CHILD's birth claim
        # reads as having their own birth covered - the false-negative twin
        # of issue #126 (a false life-date), same root cause (#136).
        claimed_types: set[str] = set()
        negated_marriage = False
        for c in person_claims:
            ctype = str(c.get('type', ''))
            negated = c.get('negated') in (True, 'true')
            persons_with_roles = resolve_claim_persons_with_roles(c, registry.alias_map)
            subjects = vital_subjects(ctype, persons_with_roles)
            if subjects is not None:
                subjects = [survivors.get(q, q) for q in subjects]
            if subjects is not None and pid not in subjects:
                continue   # named on the claim but not its actual subject - asserts nothing about pid's own vitals
            if ctype == 'marriage' and negated:
                negated_marriage = True
            if not negated:
                claimed_types.add(ctype)

        missing_vitals = []
        for vital in ('birth', 'marriage', 'death'):
            if vital == 'death' and living in ('true', 'unknown'):
                continue   # death not applicable while living
            if vital == 'marriage':
                if meta.get('no_known_marriages') in (True, 'true'):
                    continue   # confirmed no marriages
                if negated_marriage:
                    continue
            if vital not in claimed_types:
                missing_vitals.append(vital)

        if missing_vitals:
            profile_path = registry.person_profile_paths[pid][0]
            findings.append(Finding('W', 'W101', profile_path,
                f'Curated person {pid} missing vital(s): {", ".join(missing_vitals)}'))

    # W130: curated profile missing one of the four SPEC §16 hand-written
    # sections. Curated-tier only (a stub's sections are legitimately still
    # empty or absent - SPEC §4 - so checking every stub would turn a research
    # backlog signal into noise across an archive's whole stub population,
    # exactly the outcome W119 is careful to avoid for tier itself). The
    # GENERATED ## Sources region is deliberately NOT checked here: no other
    # generated companion's existence is lint-mandated either (a missing
    # timeline/draft-queue is not a finding), and this section is no
    # different - its absence just means nobody has run `fha views
    # sources-index` yet, not a defect in the record.
    for pid in registry.person_profile_paths:
        meta = registry.person_meta.get(pid, {})
        if str(meta.get('tier', '')) != 'curated':
            continue
        profile_path = registry.person_profile_paths[pid][0]
        if not registry.reports_on(profile_path):
            continue    # W130 is on the profile only
        # NOT registry.person_bodies: that bucket deliberately CONCATENATES
        # every file sharing this P-id (profile + a separate _research
        # companion, when one exists - see the Pass 1 walk, `person_bodies[pid]
        # = person_bodies.get(pid, '') + '\n' + rec['body']`) for the §16-
        # unrelated TODO-source backlog (`_needs_sourcing_backlog`, which
        # wants every `(TODO: import source)` marker regardless of which file
        # it lives in). A research companion's OWN `## Research Notes`
        # heading would silently satisfy THIS check for a PROFILE that never
        # got one if it read that same concatenated bucket - this check is
        # about the profile specifically, so it reads the profile's own body
        # instead.
        body = registry.profile_bodies[profile_path]
        missing_sections = [
            heading for heading in
            ('Biography', 'Stories', 'Research Notes', 'Friends & Family')
            if not re.search(rf'^##\s+{re.escape(heading)}\s*\r?$', body, re.M)
        ]
        if missing_sections:
            findings.append(Finding('W', 'W130', profile_path,
                f'Curated person {pid} missing section(s): {", ".join(missing_sections)} '
                '- SPEC §16 gives every curated record the same section set; add the '
                'heading(s) by hand (or with `fha person edit --section ...`) when ready.'))

    registry.lap('curated people (summaries, vitals, sections)')

    # W106: accepted claims missing Mills analysis fields
    for sid, claims in registry.source_claims.items():
        src_path = registry.source_paths.get(sid, Path(sid))
        for claim in claims:
            if str(claim.get('status', '')) == 'accepted':
                missing_mills = []
                if not claim.get('information'):
                    missing_mills.append('information')
                if not claim.get('evidence'):
                    missing_mills.append('evidence')
                if missing_mills:
                    cid = claim.get('id', '?')
                    findings.append(Finding('W', 'W106', src_path,
                        f'Accepted claim {cid} missing Mills field(s): {", ".join(missing_mills)}'))

    # W162 is worked out first and reported in its place below: it opens every
    # site-data file, and notes what W124 asks of the same files.
    image_unsaved: dict[str, bool] = {}
    two_sites: list[Finding] = []
    _check_same_record_two_sites(registry, two_sites, image_unsaved)
    # W124: accepted claims resting on evidence nobody has written out
    _check_untranscribed_evidence(registry, findings, image_unsaved)
    # W209: a transcript the site would leave off for a damaged draft marker;
    # W211: working notes in one that the site would print as its words
    _check_transcript_markers(registry, findings)
    findings += two_sites
    _check_evidence_paths(registry, findings)
    # W212: a source dated the start year of a year range in its own title
    _check_range_start_dates(registry, findings)
    # W213: a newspaper citation that leaves out the paper, date or page
    _check_newspaper_citations(registry, findings)

    # W136: an accepted death, but the person is still treated as living
    _check_died_but_living(registry, findings, alias_map)
    # W214: an accepted death or burial dated as a namesake's death
    _check_namesake_deaths(registry, findings, alias_map)
    _check_file_name_surnames(registry, findings)

    registry.lap('accepted claims (evidence and analysis)')

    # W163-W170: one person's own dates, and a family's, that cannot all be true
    _check_dates_that_cannot_be_true(registry, findings)
    # W173: marked living: unknown, but the family's dates say over 110
    _check_probably_not_living(registry, findings, alias_map)
    # W171, W172: a role that contradicts `sex:`, a date in a calendar gap
    _check_role_sex(registry, findings, alias_map)
    _check_calendar_gaps(registry, findings)
    # W174: records linked by corroborates: whose dates cannot be one event
    _check_corroboration_dates(registry, findings, alias_map)
    registry.lap('dates that cannot all be true')

    # W175-W181: event records (SPEC §15a)
    _check_events(registry, findings, alias_map)
    registry.lap('event records')

    # W182: lines in notes/records-to-get.md the tools cannot read (SPEC §17d)
    _check_records_to_get(registry, findings)

    # W191-W193: narratives, census households, summary and series lines
    _check_story_records(registry, findings)
    # W215, W216: a source's copy_of: and named_as: (SPEC §14, Appendix A.6)
    _check_source_copies(registry, findings, alias_map)
    _check_named_as(registry, findings, alias_map)
    # W217: what still names a record the owner set aside (SPEC §9)
    _check_set_aside_references(registry, findings)

    # W203: a person's page_sections: (SPEC §9)
    _check_page_sections(registry, findings)

    # W194-W197: photos marked for the family site (SPEC §20 rule 9, §21)
    _check_site_photo_marks(registry, findings)

    # W200: notes/home.md links to a homepage section that is now its own page
    _check_home_links(registry, findings)
    # W220-W222: the owner's own site pages (SPEC §12.5)
    _check_own_site_pages(registry, findings)

    # W201: a GENERATED region changed by hand since the tools last wrote it
    _check_hand_edited_regions(registry, findings)

    # W202: a place kind that is not on the list of place kinds
    _check_place_kinds(registry, findings)
    _check_config_shapes(registry, findings)
    _check_site_settings(registry, findings)
    _check_site_hide(registry, findings)
    _check_own_style_rules(registry, findings)

    # W183, W184: documents loose or left behind where `fha reorganize`
    # would move them (SPEC §12.1)
    _check_source_folders(registry, findings)

    # W223: one book volume filed as several sources (SPEC §14, Books)
    _check_split_volumes(registry, findings)

    # W107 (claims): a claim still naming a merged person. Once an error
    # (E016, retired): SPEC §9 has the tools count such a claim for the
    # survivor everywhere - timelines, the tree, pages, exports - so nothing
    # is lost while the pointer resolves. It stays on the gradual-cleanup list
    # beside the prose mentions below. A pointer that does NOT resolve leaves
    # the claim on its tombstone, so the message must not say otherwise:
    # those records get E020, and their claims say they are stuck.
    survivors = _registry_merge_survivors(registry)
    raw_map = dict(alias_map)   # names as written, not read through survivors
    _check_merge_pointers(registry, findings, survivors)
    # Who each claim names, worked out once rather than once per merged
    # record: an archive with many merges otherwise re-reads every claim for
    # each of them.
    claims_naming: list[tuple[Path, dict, set[str]]] | None = None
    for pid, meta in registry.person_meta.items():
        if not merge_pointer(meta.get('status'), meta.get('merged_into')):
            continue
        shown = fmt_id_display(pid)
        target = survivors.get(pid)
        if claims_naming is None:
            claims_naming = []
            for sid, claims in registry.source_claims.items():
                src_path = registry.source_paths.get(sid, Path(sid))
                if not registry.reports_on(src_path):
                    continue    # the finding is on the claim's source
                for claim in claims:
                    if not isinstance(claim, dict):
                        continue
                    named = set(_claim_person_ids(claim, raw_map))
                    roles = claim.get('roles')
                    if isinstance(roles, dict):
                        for role in roles:
                            named |= _role_pids(claim, role, raw_map)
                    claims_naming.append((src_path, claim, named))
        for src_path, claim, named in claims_naming:
            if pid not in named:
                continue
            if target:
                t = fmt_id_display(target)
                msg = (f'Claim {claim.get("id","?")} names {shown}, a record merged into '
                       f'{t}. It already counts for {t} on timelines, the tree and '
                       f'exports; when convenient, change {shown} to {t} in its '
                       'persons:/roles: for gradual cleanup')
            else:
                msg = (f'Claim {claim.get("id","?")} names {shown}, a merged record whose '
                       'merged_into: does not lead to a person (see E020), so this claim '
                       f'still counts only for {shown} and is missing from everyone '
                       'else\'s timeline and tree. Fix the merge first, then change '
                       f'{shown} here to the surviving person\'s id')
            findings.append(Finding('W', 'W107', src_path, msg))

    # W107: direct [token] references to merged persons (gradual cleanup)
    for pid, meta in registry.person_meta.items():
        if str(meta.get('status', '')) == 'merged':
            if pid in registry.token_refs:
                target = meta.get('merged_into', '?')
                display_pid = fmt_id_display(pid)
                for ref_path, ref_line in registry.token_refs[pid]:
                    findings.append(Finding('W', 'W107', ref_path,
                        f'[{display_pid}] at line {ref_line} references merged person '
                        f'(merged into {target}); update to the survivor P-id'))

    registry.lap('merged records')

    # W103: stale folder bracket lists
    _check_bracket_lists(registry, findings)

    # W110: direct-line person in wrong Ahnentafel couple folder
    # W119: direct-line ancestor still filed as a stub (reads W110's derived map)
    pid_to_pos = _check_ahnentafel_placement(registry, findings)
    _check_direct_line_stubs(registry, findings, pid_to_pos)

    registry.lap('family folders and numbering')

    # W104: summary line without supporting accepted claim (handled in E013 pass)
    # W105: hand-edits under GENERATED header
    _check_generated_headers(registry.archive_root, findings,
                             on_decode_error=registry.note_undecodable)

    # W108: README.md older than SPEC.md
    _check_readme_age(registry.archive_root, findings)

    # E011/E012: reverse asset inventory and optional embedded metadata checks
    # In working-copy mode the asset files live on the main machine; skip.
    # The run_lint caller emits a single informational note in data['wc_note'].
    if not registry.is_working_copy:
        _check_reverse_inventory(registry, findings, with_exif)

    registry.lap('generated pages and asset files')

    # W123: a record folder Pass 1 could not open. Last, so it reads as the
    # caveat on everything above it rather than as one more finding among many.
    _check_unreadable_dirs(registry, findings)


def _check_died_but_living(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W136: the archive has accepted someone's death, but still treats them as living.

    A person with an accepted death certificate, grave or obituary whose
    `living:` reads `unknown` is left out of every shared export and the site
    (SPEC §19: unknown counts as living), and the missing-death reminder
    skips them too, so nothing ever pointed at the stale flag. One real
    archive had 27 (#246). `living: true` beside an accepted death is the
    stronger case: someone recorded this person as alive, so either the flag
    or the claim is wrong, and the message says so.

    Who died is `_lib.claim_death_reading`, the rule `fha claim` uses when
    the human accepts the claim, so lint and the accept agree: a person named
    `deceased:`, the one person on a claim with no roles, or (reported here
    but never changed automatically) the one the archive reads as the
    deceased because everyone else on the claim has another part. A claim
    naming several people with no roles names nobody (W132 asks for the
    roles), nor does one whose `roles:` names somebody missing from its
    `persons:` (W133) or a name that resolves to nobody, and a negated claim ("this death did not happen") names nobody
    either. Only `accepted` claims count: a suggested one is not yet a fact.
    A merged record is skipped - W107 already asks for the claim to name the
    survivor. One finding per person, naming the first such claim.
    """
    first_claim = _accepted_death_names(registry, alias_map)

    for pid in sorted(first_claim):
        meta = registry.person_meta.get(pid)
        if meta is None or str(meta.get('status', '')).strip().lower() == 'merged':
            continue
        living = normalize_living(meta.get('living'))
        if living == 'false':
            continue
        cid, ctype, why = first_claim[pid]
        who = _person_label(registry, pid)
        shown = fmt_id_display(pid)
        paths = registry.person_profile_paths.get(pid) or [Path(pid)]
        how = ('' if why is None else
               f' (the claim names nobody `deceased:`; the archive reads {who} as the '
               f'one who died because {why})')
        if living == 'true':
            message = (
                f'{who} is marked as living (living: true), but accepted {ctype} claim '
                f'{cid} records their death{how}. One of the two is wrong. If they have '
                f'died, run `fha person set-living {shown} false` so shared exports and '
                f'the site can include them; if they are alive, look at {cid} again - it '
                'may be about someone else.')
        else:
            state = 'unknown' if living in (None, 'unknown') else repr(meta.get('living'))
            message = (
                f'{who} has an accepted {ctype} claim ({cid}){how} but is still '
                f'living: {state}, which is treated as living, so shared exports and '
                'the site leave them out. If they have died, run '
                f'`fha person set-living {shown} false`.')
        findings.append(Finding('W', 'W136', paths[0], message))


def _accepted_death_names(
    registry: Registry, alias_map: dict[str, str],
) -> dict[str, tuple[str, str, str | None]]:
    """{pid: (first claim id, its type, None when named `deceased:`, else why
    the archive reads them as the one who died)} for everyone
    an accepted, non-negated death or burial claim says died, read as
    `_lib.claim_death_reading` reads it. W136 reports from it, and W173
    skips everyone in it, so the two never ask about one person twice."""
    first_claim: dict[str, tuple[str, str, str | None]] = {}
    for sid in sorted(registry.source_claims):
        for claim in registry.source_claims[sid]:
            if not isinstance(claim, dict):
                continue
            ctype = str(claim.get('type', '')).strip().lower()
            if ctype not in DEATH_CLAIM_TYPES:
                continue
            if str(claim.get('status', '')).strip() != 'accepted':
                continue
            if str(claim.get('negated')).strip().lower() == 'true':
                continue
            # `unsure` (a roles: entry for someone missing from persons:,
            # or a name nobody resolves) names nobody: read without that
            # entry, the widow on a husband's death record looks like the
            # only person on it, and this would tell the owner to mark her
            # as dead (#250 review). W133 reports the orphaned role itself.
            reading = claim_death_reading(claim, alias_map)
            cid = str(claim.get('id') or '?')
            for pid, named in ([(p, True) for p in reading.named]
                               + [(p, False) for p in reading.by_elimination]):
                first_claim.setdefault(
                    pid, (cid, ctype, None if named else death_reading_why(claim, pid, alias_map)))
    return first_claim


def _check_namesake_deaths(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W214: an accepted death or burial whose date is the death of a
    namesake.

    Several people of one name in one place are normal, and the owner keeps
    them apart on purpose. A death date found on a tree page or in an index
    is easily accepted on the wrong one of them, and the site then prints it
    under that man's name. So when an accepted, non-negated death or burial
    claim on person A carries exactly the date recorded as the death of a
    different person B with the same name (an accepted death claim on B, or
    B's `death:` field), the claim is named. Who died is
    `_lib.claim_death_reading`, as for W136. The names are compared as
    `_lib.person_name_key` compares them (case, accents and spacing aside);
    the dates as written, so "1761" and "1761-03-02" do not match. Merged
    records and placeholder names are skipped. One finding per claim,
    naming every namesake it matches. The question that keeps the date off
    the site until he decides is his to write, so the message offers it
    alongside the dispute. Once he has written it (a question whose
    `refs:` name the person and the claim or its source, as
    `_lib.identity_open_vitals` reads them for the site), that claim is
    neither warned about nor matched against, whatever the question's
    status: he has looked at the pair, and a correct same-day death he
    answered must not warn again on every run."""
    def date_of(value) -> str:
        return str(value).strip() if value not in (None, '') else ''

    def active(pid: str) -> bool:
        meta = registry.person_meta.get(pid)
        return meta is not None and str(meta.get('status', '')).strip().lower() != 'merged'

    questions: dict[str, dict] = {}
    texts = [(registry.archive_root / 'notes' / 'questions.md', registry.questions_content)]
    texts += sorted(registry.research_content.items())
    for qpath, text in texts:
        for heading, info in parse_question_blocks(text or '').items():
            # Any state counts: once he has asked about the pair, an answer
            # that keeps the date must not bring the warning back.
            questions[f'{qpath} :: {heading}'] = {**info, 'status': 'open'}
    found: list[tuple[str, str, str, str, str, Path]] = []
    ends: list[tuple[str, str, str, str, Path]] = []      # (pid, cid, type, date, path)
    deaths: dict[str, dict[str, str]] = {}                 # pid -> {date: where}
    for sid in sorted(registry.source_claims):
        path = registry.source_paths.get(sid, Path(sid))
        for claim in registry.source_claims[sid]:
            if not isinstance(claim, dict):
                continue
            ctype = str(claim.get('type', '')).strip().lower()
            if ctype not in DEATH_CLAIM_TYPES:
                continue
            if str(claim.get('status', '')).strip() != 'accepted':
                continue
            if str(claim.get('negated')).strip().lower() == 'true':
                continue
            date = date_of(claim.get('date'))
            if not date:
                continue
            cid = str(claim.get('id') or '?')
            reading = claim_death_reading(claim, alias_map)
            for pid in list(reading.named) + list(reading.by_elimination):
                found.append((pid, cid, ctype, date, sid, path))
    # A claim a question already names with this person is left alone.
    asked = identity_open_vitals(
        questions, ((cid, ctype, sid, [pid]) for pid, cid, ctype, _d, sid, _p in found),
        {**(alias_map or {}), **_registry_merge_survivors(registry)})
    for pid, cid, ctype, date, _sid, path in found:
        if normalize_id(pid) in asked.get(normalize_id(cid), {}):
            continue
        ends.append((pid, cid, ctype, date, path))
        if ctype == 'death':
            deaths.setdefault(pid, {}).setdefault(date, f'claim {cid}')
    for pid, meta in registry.person_meta.items():
        date = date_of(meta.get('death'))
        if date:
            deaths.setdefault(pid, {}).setdefault(date, 'its `death:` field')

    by_name: dict[str, list[str]] = {}
    for pid, meta in registry.person_meta.items():
        name = str(meta.get('name') or '')
        key = person_name_key(name)
        if key and not is_placeholder_name(name) and active(pid):
            by_name.setdefault(key, []).append(pid)

    for pid, cid, ctype, date, path in ends:
        if not active(pid):
            continue
        key = person_name_key(str(registry.person_meta[pid].get('name') or ''))
        others = []
        for other in sorted(by_name.get(key, ())):
            where = deaths.get(other, {}).get(date)
            if other == pid or where is None or where == f'claim {cid}':
                continue
            others.append(f'{_person_label(registry, other)}, in {where}')
        if not others:
            continue
        shown = fmt_id_display(normalize_id(cid)) if cid != '?' else cid
        findings.append(Finding('W', 'W214', path, (
            f'Accepted {ctype} claim {shown} on {_person_label(registry, pid)} gives the date '
            f'{date}, the date already recorded for the death of another person with the same '
            f'name: {"; ".join(others)}. It may be the other person\'s record. Look at both. '
            f'If it is not this person\'s, run `fha claim {shown} --status disputed`. If it '
            'cannot be told yet, write an open question in notes/questions.md whose `refs:` '
            'name this person and the record: the site then marks the fact and leaves it out '
            'of the years under the name. Once a question names them, open or answered, '
            'this warning stops.')))


# The lint code for each kind of date problem `_lib.one_person_problems`
# and `_lib.family_problems` report, written out here so the TOOLING §3
# table test sees every code.
_PLAUSIBILITY_CODES = {
    'death-before-birth': 'W163', 'burial-before-death': 'W163',
    'baptism-before-birth': 'W163', 'burial-before-birth': 'W163',
    'long-life': 'W164',
    'life-after-death': 'W165', 'life-before-birth': 'W165',
    'married-before-born': 'W166', 'married-after-death': 'W166',
    'married-young': 'W166',
    'born-after-mother-died': 'W167', 'born-after-father-died': 'W167',
    'parent-born-after-child': 'W168', 'parent-too-young': 'W168',
    'mother-too-old': 'W168', 'father-too-old': 'W168',
    'siblings-too-close': 'W169',
    'own-ancestor': 'W170',
}


def _plausibility_input(registry: Registry):
    """Every accepted claim in the archive as `_lib`'s date rules read it.

    Built once per lint run and kept on the registry, because each family of
    date checks reads the same input. Merged records count for their
    survivor (SPEC §9), through the same map the rest of lint uses.

    The parent ties are the ones the bracket and numbering checks read
    (`_build_parent_edge_claims`), so a date warning never doubts a tie the
    family tree does not have, or misses one it does."""
    cached = getattr(registry, '_plausibility_input', None)
    if cached is not None:
        return cached
    claims = [claim for sid in sorted(registry.source_claims)
              for claim in registry.source_claims[sid]]
    data = plausibility_input_from_claims(
        claims, registry.person_meta, registry.alias_map,
        _registry_merge_survivors(registry))
    data.parent_edges = {
        (ppid, cpid): edge
        for ppid, kids in _build_parent_edge_claims(registry).items()
        for cpid, edge in kids.items() if ppid != cpid}
    registry._plausibility_input = data
    return data


def _claim_ref(registry: Registry, claim_id: str) -> str:
    """How a date finding points at a claim so he can open it:
    `c-1a2b3c4d5e (sources/vital/birth-ada-hartley_s-….md)`, the path
    relative to the archive. The bare id when its file is not known."""
    shown = fmt_id_display(claim_id)
    sid = registry.claim_ids.get(normalize_id(claim_id))
    path = registry.source_paths.get(sid) if sid else None
    if path is None:
        return shown
    try:
        rel = Path(path).relative_to(registry.archive_root).as_posix()
    except ValueError:
        rel = Path(path).as_posix()
    return f'{shown} ({rel})'


def _check_dates_that_cannot_be_true(registry: Registry, findings: list[Finding]) -> None:
    """W163-W170: "Ada Hartley is recorded as dying 1850, before the birth
    recorded for her, 1871", or "Margaret Cole is recorded as born 1871, but
    her mother Ann Cole died 1869." Accepted dates, one person's own or
    across a family, that cannot all be true, named with every claim and its
    file so he can open them side by side.

    The rules are `_lib.one_person_problems` and `_lib.family_problems` (one
    engine, so the GEDCOM import plan asks the same question). A family
    finding sits on the child's profile (the spouse's, for a marriage; the
    first person by id, for a loop). They fire only when the conflict
    holds for every date the claims allow, and two readings of one fact are
    merged into one range (that disagreement is `fha xref`'s). Each finding
    sits on the profile of the person it is about. A merged record is
    skipped: its claims already count for the survivor. Report only."""
    data = _plausibility_input(registry)
    for problem in one_person_problems(data) + family_problems(data):
        pid = problem.pids[0]
        meta = registry.person_meta.get(pid) or {}
        if str(meta.get('status', '')).strip().lower() == 'merged':
            continue
        code = _PLAUSIBILITY_CODES[problem.kind]
        message = plausibility_message(
            problem, lambda p: _person_label(registry, p),
            lambda cid: _claim_ref(registry, cid))
        findings.append(Finding('W', code, _profile_path_for(registry, pid), message))


def _check_role_sex(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W171: "Ada Hartley is recorded as male, but claim c-... names him as
    the bride." A husband and wife swapped by an import, or a wrong `sex:`,
    shows here before it puts someone in the wrong place on the tree.

    A role word that implies a sex (`_lib.SEX_IMPLYING_ROLES`: mother, wife,
    daughter, bride, widow; father, husband, son, groom, bridegroom, widower)
    against a recorded `sex: M` or `F`. Accepted and suggested claims (a
    mistake is cheapest to fix before accepting); disputed, rejected,
    superseded and negated ones are skipped. A merged record counts for its
    survivor. Someone with a `gender:` recorded is not compared: the role
    words follow identity (SPEC A.7), and neither fix would be right. One
    finding per person and claim, on the person's profile. Report only."""
    survivors = _registry_merge_survivors(registry)
    sex_by_pid = {pid: str(meta.get('sex') or '').strip()
                  for pid, meta in registry.person_meta.items()}
    for sid in sorted(registry.source_claims):
        for claim in registry.source_claims[sid]:
            if not isinstance(claim, dict) or not _claim_in_w171_scope(claim):
                continue
            seen: set[str] = set()
            for pid, role, _implied in role_sex_conflicts(claim, sex_by_pid, alias_map):
                pid = survivors.get(pid, pid)
                meta = registry.person_meta.get(pid) or {}
                if pid in seen or str(meta.get('status', '')).strip().lower() == 'merged':
                    continue
                recorded = sex_by_pid.get(pid, '')
                if recorded not in ('M', 'F') or str(meta.get('gender') or '').strip():
                    continue
                seen.add(pid)
                male = recorded == 'M'
                him = 'him' if male else 'her'
                his = 'his' if male else 'her'
                set_to = 'F' if male else 'M'
                shown = fmt_id_display(pid)
                message = (
                    f'{_person_label(registry, pid)} is recorded as '
                    f'{"male" if male else "female"} (sex: {recorded}), but claim '
                    f'{_claim_ref(registry, str(claim.get("id") or "?"))} names {him} as '
                    f'the {role}. One of the two is wrong. If the claim names the wrong '
                    f'person, fix its roles: in that source record; if {his} sex is '
                    f'recorded wrong, run `fha person set-sex {shown} {set_to}`.')
                findings.append(Finding('W', 'W171', _profile_path_for(registry, pid), message))


def _claim_in_w171_scope(claim: dict) -> bool:
    """Accepted or suggested, and not a claim saying the event did not happen."""
    if claim_status(claim) not in ('accepted', 'suggested'):
        return False
    return str(claim.get('negated')).strip().lower() != 'true'


def _check_calendar_gaps(registry: Registry, findings: list[Finding]) -> None:
    """W172: "3 to 13 September 1752 never happened in England and its
    colonies." Most English dates before 1752 in old records are written in
    the old (Julian) calendar, and a `date:` that falls in a skipped stretch
    is nearly always one of those copied in as it was written.

    A claim's `date:` is always today's (Gregorian) calendar (SPEC §11), so a
    correctly converted old-style day can land in the gap too (25 August 1752
    old style is 5 September 1752). A claim that shows it was converted is
    left alone (`_lib.calendar_conversion_shown`: an Old Style / O.S. /
    Julian marker or a double year in `value` or `notes`, or a `value` day
    that differs from `date:`); any other note does not quiet it (owner,
    2026-11-24). A date that is only a year or a month, or a range reaching
    outside the gap, is never read.
    Accepted and suggested claims, not negated; filed on the source record.
    Report only."""
    for sid in sorted(registry.source_claims):
        path = registry.source_paths.get(sid)
        if path is not None and not registry.reports_on(path):
            continue    # filed on the source record, which the report drops
        for claim in registry.source_claims[sid]:
            if not isinstance(claim, dict) or not _claim_in_w171_scope(claim):
                continue
            date = optional_scalar(claim.get('date'))
            gap = calendar_gap_of(date) if date else None
            if gap is None or path is None or calendar_conversion_shown(claim):
                continue
            message = (
                f'Claim {_claim_ref(registry, str(claim.get("id") or "?"))} gives the date '
                f'{humanize_edtf(date)}, but {gap[2]}, so a record written there never '
                f'carried that day. If this source is from those places, the date was '
                f'probably written in the old (Julian) calendar and copied in as written. '
                f"Keep the record's own date in value:, work out the day in today's "
                f'calendar with `fha date convert "{date}" --from julian`, and put that '
                f'day in date:. If you already converted it, the date is fine: put the '
                f"record's own date in value: (or write Old Style in notes:) and this "
                f'reminder goes away.')
            findings.append(Finding('W', 'W172', Path(path), message))


# A home or a job lasts years: an 1870 census and an 1880 one can both
# support "he lived in Fairview", so W174 never holds their dates apart. A
# relationship is dated by the record that states it, not by when the tie
# began ("son of Andrew" in the 1940 and the 1950 census), and a name form, a
# veteran's or a student's status last the same way.
_W174_STATE_TYPES = ('residence', 'occupation', 'relationship', 'name',
                     'military', 'education')

# A note is not an event at all, so it has no day to hold against another.
_W174_NOT_EVENT_TYPES = _W174_STATE_TYPES + ('note',)

# The vital types whose own person decides whose event it is (SPEC §8.3):
# two of them about different people are two events whatever their dates.
_W174_PERSONAL_TYPES = ('birth', 'baptism', 'death', 'burial', 'marriage', 'divorce')


# The claim types that record one kind of event: a birth and its baptism, a
# death and its burial. A marriage's banns or licence is a `marriage` claim
# already. Every other event type is a kind of its own.
_W174_EVENT_KINDS = {'baptism': 'birth', 'burial': 'death'}


def _w174_kind(claim: dict) -> str | None:
    """The kind of event this claim records, or None for a lasting state or a
    note, whose date W174 never compares."""
    ctype = str(claim.get('type') or '')
    if ctype in _W174_NOT_EVENT_TYPES:
        return None
    return _W174_EVENT_KINDS.get(ctype, ctype)


def _w174_same_event_kind(a: dict, b: dict) -> bool:
    """Can a `corroborates:` link between these two claims join a cluster?
    Only between records of one kind of event. A birth linked to a census, an
    arrival or a household supports that record, and a death linked to a
    marriage supports the marriage, so two children's births or two spouses'
    deaths each linked to one of those are still two events."""
    kind = _w174_kind(a)
    return kind is not None and kind == _w174_kind(b)


def _w174_subjects(claim: dict, alias_map: dict | None) -> set[str]:
    """Whose own birth, death or marriage this is; empty when unsaid."""
    subjects = _claim_vital_subjects(claim, alias_map)
    if subjects is None:   # one person named and no roles: that person
        subjects = [normalize_id(str(p)) for p, _ in
                    resolve_claim_persons_with_roles(claim, alias_map)]
    return {normalize_id(str(p)) for p in subjects}


def _w174_different_people(a: dict, b: dict, alias_map: dict | None) -> bool:
    """Two vital records whose own people share nobody (two burials in one
    family plot) are two events, not one."""
    if str(a.get('type') or '') not in _W174_PERSONAL_TYPES:
        return False
    sa, sb = _w174_subjects(a, alias_map), _w174_subjects(b, alias_map)
    return bool(sa) and bool(sb) and not (sa & sb)


def _check_corroboration_dates(registry: Registry, findings: list[Finding],
                               alias_map: dict | None = None) -> None:
    """W174: "Claims c-a (dated 1838) and c-b (dated 1845) are linked as
    records of one event by corroborates:, but those dates cannot both be
    right for one event."

    A `corroborates:` link says two records support one assertion. Tools
    lean on that, and a link between records whose dates cannot overlap
    (a census year joined to the wrong birth, a link typed on the wrong
    claim) quietly says two different events are one. A cluster is every
    claim joined by `corroborates:` links, either direction, through any
    number of steps, each between records of one kind of event
    (`_w174_same_event_kind`: a birth and its baptism, a death and its
    burial, two marriage records, two census records): any other link ends
    the path, since two births each linked to one census household support
    that household, and two deaths each linked to a marriage support the
    marriage, not one birth or one death. Inside it, two claims of the same
    type whose dates cannot be one event are reported
    (`_lib.dates_are_two_events`, which allows two weeks between them, or a
    year inside an Old Style double-dated window, 1 January to 24 March
    before 1753; `fha compare` reads two people's dates by it). Two birth,
    baptism, death, burial, marriage or divorce records whose own people
    share nobody are reported whatever their dates. Claims of different types
    (a birth and its baptism) are not compared, nor the lasting states in
    `_W174_STATE_TYPES` (residence, occupation, relationship, name, military,
    education), which hold for years rather than one day, nor notes; an
    undated claim, or one whose date cannot be read (E014 reports it), never
    conflicts on its date.
    Rejected and superseded claims are left out. One finding per cluster,
    for its first such pair by claim id, filed on that claim's source
    record. Report only."""
    claims: dict[str, dict] = {}
    for sid in registry.source_claims:
        for claim in registry.source_claims[sid]:
            if not isinstance(claim, dict) or not claim.get('id'):
                continue
            if claim_status(claim) in ('rejected', 'superseded'):
                continue
            claims[normalize_id(str(claim['id']))] = claim
    parent: dict[str, str] = {}

    def find(cid: str) -> str:
        while parent.get(cid, cid) != cid:
            cid = parent[cid]
        return cid

    carriers: dict[str, set[str]] = {}
    for cid, claim in claims.items():
        for t in link_field_refs(claim.get('corroborates')):
            if id_type_of(t):
                tid = normalize_id(t)
            else:   # a name target, as E004 reads it
                tid = normalize_id(str(resolve_ref(t, alias_map) or '')) if alias_map else ''
            if tid not in claims or tid == cid:
                continue
            if not _w174_same_event_kind(claim, claims[tid]):
                continue
            ra, rb = find(cid), find(tid)
            if ra != rb:
                parent[ra] = rb
            carriers.setdefault(cid, set()).add(tid)
    if not carriers:
        return
    members: dict[str, list[str]] = {}
    for cid in sorted(set(carriers) | {t for ts in carriers.values() for t in ts}):
        members.setdefault(find(cid), []).append(cid)
    def bounds_of(claim: dict) -> tuple[str, str]:
        # A date lint cannot read (`1840-13`) is E014's to report; here it
        # counts as undated, so one typo never stops the whole lint run.
        try:
            return edtf_bounds_strict(optional_scalar(claim.get('date')))
        except ValueError:
            return ('', '')

    for cluster in sorted(members.values()):
        bounds = {c: bounds_of(claims[c]) for c in cluster}
        pairs = [(a, b) for i, a in enumerate(cluster) for b in cluster[i + 1:]
                 if str(claims[a].get('type') or '') == str(claims[b].get('type') or '')]
        people = next(((a, b) for a, b in pairs
                       if _w174_different_people(claims[a], claims[b], alias_map)), None)
        dates = next(((a, b) for a, b in pairs
                      if dates_are_two_events(*bounds[a], *bounds[b])), None)
        pair = people or dates
        if pair is None:
            continue
        a, b = pair
        path = registry.source_paths.get(registry.claim_ids.get(a, ''))
        if path is None:
            continue
        linked = ', '.join(fmt_id_display(c) for c in cluster if c in carriers)
        def when(c: str) -> str:
            date = optional_scalar(claims[c].get('date'))
            return f'dated {humanize_edtf(date)}' if date else 'no date'
        if pair == people:
            why = 'but they are about different people, so they cannot be one event'
            fix = ('If one names the wrong person, correct its persons: or roles:. ')
        else:
            why = 'but those dates cannot both be right for one event'
            fix = 'If one date is wrong, correct it with `fha claim <c-id> --date "<date>"`. '
        message = (
            f'Claims {_claim_ref(registry, a)} ({when(a)}) and '
            f'{_claim_ref(registry, b)} ({when(b)}) are both '
            f'{claims[a].get("type")} records linked by corroborates: as support for '
            f'one event, {why}. If they '
            f'are records of different events, delete the link from the corroborates: '
            f'list of the claim that carries it (links are on {linked}). {fix}'
            f'`fha compare <p-id> --fact {claims[a].get("type")}` shows the records '
            f'side by side.')
        findings.append(Finding('W', 'W174', Path(path), message))


# ── Event records (SPEC §15a): W175-W181 ─────────────────────────────────────
#
# An owner who gathers a wedding into one record should hear, plainly, when
# the file is missing what it needs, links to nobody, or would print a living
# cousin's name on a shared site. Every check reads the file through the one
# shared reader (`_lib.read_event`), and none of them blocks anything: they
# are warnings, the owner decides.

_LINKED_TEXT_RE = re.compile(
    r'\[\[[^\[\]]*\]\]|\[[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}\]', re.I)


def _event_title(event) -> str:
    return f'"{event.title}"' if event.title else event.path.name


def _event_person_privacy(meta: dict | None) -> str | None:
    """'restricted' or 'living' for a person a shared site keeps private
    (`living: true` or `unknown`, or no `living:` at all, counts as living,
    SPEC §19), else None."""
    if meta is None:
        return None
    if _is_restricted(meta.get('restricted')):
        return 'restricted'
    if normalize_living(meta.get('living')) in (None, 'true', 'unknown'):
        return 'living'
    return None


def _full_name_typed(name: str, text: str) -> bool:
    """Does a person's full name (two words or more) appear in `text` as
    plain words, outside any link? Case and spacing aside."""
    words = name.split()
    if len(words) < 2 or not text:
        return False
    plain = _LINKED_TEXT_RE.sub(' ', text)
    pattern = r'(?<!\w)' + r'\s+'.join(re.escape(w) for w in words) + r'(?!\w)'
    return re.search(pattern, plain, re.I) is not None


def _registry_places_conn(registry: Registry) -> sqlite3.Connection:
    """The registered places and what each sits `within`, as the small table
    `_lib.claim_places_rule_out` reads, so lint and `fha compare` judge
    "Fairview is in Kansas" by one rule. It carries the name and hierarchy
    that rule builds each place's whole path from, not only the links, the
    alternate names it reads a written-out place by, and the paths the place
    had in the past."""
    conn = sqlite3.connect(':memory:')
    conn.execute('CREATE TABLE places(id TEXT PRIMARY KEY, name TEXT, hierarchy TEXT, within TEXT)')
    conn.execute('CREATE TABLE place_names(place_id TEXT, alt_name TEXT)')
    conn.execute('CREATE TABLE place_history(place_id TEXT, hierarchy TEXT)')
    rows, alternates, history = [], [], []
    for p in sorted(registry.place_ids):
        row = registry.place_rows.get(p) or {}
        rows.append((p, str(row.get('name') or ''), str(row.get('hierarchy') or ''),
                     registry.place_within.get(p)))
        names = row.get('alt_names')
        alternates.extend((p, name) for name in (names if isinstance(names, list) else ())
                          if isinstance(name, str) and name.strip())
        past = row.get('history')
        history.extend((p, str(h['hierarchy'])) for h in (past if isinstance(past, list) else ())
                       if isinstance(h, dict) and h.get('hierarchy'))
    conn.executemany('INSERT INTO places(id, name, hierarchy, within) VALUES (?, ?, ?, ?)', rows)
    conn.executemany('INSERT INTO place_names(place_id, alt_name) VALUES (?, ?)', alternates)
    conn.executemany('INSERT INTO place_history(place_id, hierarchy) VALUES (?, ?)', history)
    return conn


def _check_events(registry: Registry, findings: list[Finding], alias_map=None) -> None:
    """W175-W181 over every event file (SPEC §15a, TOOLING §3e). Report only.

    W175 the file's form (unreadable, a required field missing, `subjects:`
    blank or misshapen, a bad id or date, one e-id on two files); W176 links
    that name no record; W177 a claim on two events; W178 a stored date or
    place the accepted member claims rule out; W179 `subjects: none` on a
    kind that always has a subject; W180 a living or restricted person's
    full name typed unlinked in the title or story; W181 a story linking a
    `restricted: by-request` person.
    """
    if not registry.events:
        return
    known = registry.all_known_ids()
    survivors = _registry_merge_survivors(registry)
    # Lint's alias map has no place names; the index's has. Add each name
    # one place carries (not one two places share, nor one already taken),
    # so `place: "[[Fairview]]"` reads here as `fha find` reads it.
    alias_map = dict(alias_map or {})
    for name, pids in registry.place_names.items():
        if len(pids) == 1 and name not in alias_map:
            alias_map[name] = next(iter(pids))
    claims: dict[str, dict] = {}
    for sid, rows in registry.source_claims.items():
        for claim in rows:
            if isinstance(claim, dict) and claim.get('id'):
                claims[normalize_id(str(claim['id']))] = claim
    undecodable = set(registry.undecodable_files)
    places_conn = place_reader = None
    claim_events: dict[str, list] = {}

    # W175: one e-id written on two files.
    for eid, paths in sorted(registry.event_paths.items()):
        if len(paths) > 1:
            names = ', '.join(p.name for p in paths)
            findings.append(Finding('W', 'W175', paths[0],
                f'{fmt_id_display(eid)} is the code of {len(paths)} event files ({names}). '
                'Each event needs its own code, or `fha find` shows only one of them. Keep '
                'it on one file and give the other a new one (`fha id mint e`), in its '
                '`id:`, its `aliases:` and its file name.'))

    for event in registry.events:
        path = event.path
        if not event.readable:
            if path not in undecodable:   # W128 already names a file that will not decode
                findings.append(Finding('W', 'W175', path,
                    f'This event file cannot be read: {event.reason}. Until it is fixed the '
                    'event is missing from `fha find`, and a shared site or packet leaves it '
                    'out whole.'))
            continue
        title = _event_title(event)
        problems = event_schema_problems(event)
        parsed = parse_filename(path)
        if (parsed and parsed.get('id_type') == 'E' and id_type_of(event.id) == 'E'
                and normalize_id(parsed['id_str']) != event.id):
            problems.append(f'its file name ends in {fmt_id_display(parsed["id_str"])} but its '
                            f'`id:` says {fmt_id_display(event.id)}; make them the same')
        if problems:
            findings.append(Finding('W', 'W175', path,
                f'The event {title} needs fixing: ' + '; '.join(problems) + '.'))

        links = resolve_event_links(event, known, alias_map, survivors)

        # W176: links to nothing.
        if links.unresolved:
            listed = '; '.join(f'{field}: {raw}' for field, raw in links.unresolved)
            tail = ''
            if any(field == 'subjects' for field, _raw in links.unresolved):
                tail = (' A person in subjects: who cannot be found counts as living, so a '
                        'shared site leaves the whole event out until the link is fixed.')
            findings.append(Finding('W', 'W176', path,
                f'The event {title} links to records the archive does not have ({listed}). '
                'Fix each code or name, or take the line out.' + tail))

        for cid in links.claims:
            claim_events.setdefault(cid, []).append(event)

        # W178: the stored answer against the accepted member claims.
        accepted = [claims[c] for c in links.claims
                    if c in claims and claim_status(claims[c]) == 'accepted'
                    and str(claims[c].get('negated') or '').lower() != 'true']
        if event.date and is_valid_edtf(str(event.date)) and accepted:
            ev_bounds = edtf_bounds(str(event.date))
            clashing = []
            for claim in accepted:
                try:
                    cb = edtf_bounds_strict(optional_scalar(claim.get('date')))
                except ValueError:
                    continue
                if claim_dates_rule_out(*ev_bounds, *cb):
                    clashing.append(f'{fmt_id_display(str(claim["id"]))} '
                                    f'({humanize_edtf(optional_scalar(claim.get("date")))})')
            if clashing:
                findings.append(Finding('W', 'W178', path,
                    f'The event {title} is dated {humanize_edtf(str(event.date))}, but its '
                    f'accepted claim(s) {", ".join(clashing)} cannot fall then. Correct the '
                    'event\'s `date:` (it is the settled answer, which the tools never '
                    'change), or the claim\'s date, or take the claim off the event if it '
                    'records a different day.'))
        if links.place and accepted:
            placed = []
            for claim in accepted:
                raw = claim.get('place')
                pid = resolve_event_ref(raw, 'L', known, alias_map) if raw else None
                text = optional_scalar(claim.get('place_text'))
                if pid or text:
                    placed.append((claim, {'place_id': pid, 'place_text': text}))
            if placed:
                if places_conn is None:
                    places_conn = _registry_places_conn(registry)
                    place_reader = PlaceReader(places_conn)
                stored = {'place_id': links.place, 'place_text': None}
                if all(claim_places_rule_out(places_conn, stored, cp, place_reader) for _c, cp in placed):
                    named = ', '.join(fmt_id_display(str(c['id'])) for c, _cp in placed)
                    findings.append(Finding('W', 'W178', path,
                        f'The event {title} is placed at {fmt_id_display(links.place)}, which '
                        f'is not the place of its accepted claim(s) {named} nor a place that '
                        'contains it. Correct the event\'s `place:` or the claim\'s place, '
                        'or take the claim off the event if it records somewhere else.'))

        # W179: a kind that always belongs to someone, written as a group event.
        if (event.subjects_form == SUBJECTS_NONE
                and event.kind.strip().casefold() in EVENT_SUBJECT_KINDS):
            findings.append(Finding('W', 'W179', path,
                f'The event {title} is a {event.kind.strip().lower()}, which always belongs '
                'to someone, but its `subjects:` says none. A shared site leaves it out until '
                'subjects: names whose it is.'))

        # W180: a private person's full name typed as plain words.
        private_text = apply_private_fence(event.story or '', drop=True)
        named_here = []
        for pid in dict.fromkeys(links.subjects + links.people):
            meta = registry.person_meta.get(pid)
            why = _event_person_privacy(meta)
            name = str((meta or {}).get('name') or '').strip()
            if why and name and (_full_name_typed(name, event.title)
                                 or _full_name_typed(name, private_text)):
                named_here.append(f'{name} ({why})')
        if named_here:
            findings.append(Finding('W', 'W180', path,
                f'The event {title} has the full name of {", ".join(named_here)} typed as '
                'plain words in its title or story. A shared site hides a linked name, but '
                'prints typed words as written. Link the name (`[[p-…|name]]`), shorten it, '
                'or put the sentence inside a private fence. Nothing is held back for this; '
                'it is your call.'))

        # W181: a story that links someone who asked to be left out.
        asked = []
        for pid in links.story_people:
            meta = registry.person_meta.get(pid) or {}
            if str(meta.get('restricted') or '').strip().lower() == 'by-request':
                asked.append(str(meta.get('name') or fmt_id_display(pid)).strip())
        if asked:
            findings.append(Finding('W', 'W181', path,
                f'The story of the event {title} links {", ".join(asked)}, who asked to be '
                'left out of shared records. A shared site and packets show the link as '
                '[Restricted Person]; read the paragraph to check nothing else in it says '
                'who they are.'))

    # W177: a claim on two events (a claim belongs to at most one).
    for cid, events in sorted(claim_events.items()):
        ids = list(dict.fromkeys(e.id for e in events))
        if len(ids) < 2:
            continue
        titles = ', '.join(f'{_event_title(e)} ({fmt_id_display(e.id)})' for e in events)
        findings.append(Finding('W', 'W177', events[0].path,
            f'Claim {_claim_ref(registry, cid)} is on {len(ids)} events: {titles}. A claim is '
            'part of one happening, so it belongs to one event; take it off the others. (A '
            'source may be on several: an obituary records a death and a funeral.)'))
    if places_conn is not None:
        places_conn.close()


def _this_year() -> int:
    """Today's year, for W173's "would be over 110 today" (tests pin it)."""
    return datetime.date.today().year


# Pronouns by `sex:`: (he, him, his, His); anything but M or F is "they".
_W173_PRONOUNS = {'M': ('he', 'him', 'his', 'His'), 'F': ('she', 'her', 'her', 'Her')}
_W173_THEY = ('they', 'them', 'their', 'Their')
_W173_CHILD_WORDS = {'M': 'son', 'F': 'daughter'}
_W173_PARENT_WORDS = {'M': 'father', 'F': 'mother'}
_W173_CHAIN_LINKS = 3     # child links named before "records of later generations"


def _check_probably_not_living(
    registry: Registry, findings: list[Finding], alias_map: dict[str, str],
) -> None:
    """W173: "Thomas Hartley shows as Living Person on the family site, but
    his son was born in 1871." Someone marked `living: unknown` is treated as
    living (SPEC §19), so the site and every shared export hide them; when
    their own or their family's accepted records put their birth more than
    LIVING_CUTOFF_YEARS ago, lint names them, the record that says so, and
    the command he runs himself. A provisional `death:` on the record fires
    it too: he already wrote down that they died.

    The latest possible birth year is `_lib.born_by_estimate`: their own
    dated records (any type but `note`), their birth or baptism, a
    provisional `birth:`, a genetic child's estimate less 12 (through
    grandchildren), a genetic mother's death or a genetic father's plus a
    year. Genetic edges only: an adopted child can be older than the parent.
    `living: true` is his own statement and is never questioned; `false` has
    nothing to fix; a missing flag is E010's. Anyone W136 already names is
    skipped. Report only: nothing writes the flag."""
    meta_by_pid = registry.person_meta
    candidates = [pid for pid in sorted(meta_by_pid)
                  if str(meta_by_pid[pid].get('status', '')).strip().lower() != 'merged'
                  and normalize_living(meta_by_pid[pid].get('living')) == 'unknown'
                  # each finding is on that person's record: a narrowed
                  # `--changed` run asks only about the records it reports
                  and registry.reports_on(_profile_path_for(registry, pid))]
    if not candidates:
        return
    survivors = _registry_merge_survivors(registry)
    w136 = {survivors.get(p, p) for p in _accepted_death_names(registry, alias_map)}
    parents_of: dict[str, set[str]] = {}
    children_of: dict[str, set[str]] = {}
    for parent, kids in _build_child_edges(registry).items():
        for child, natures in kids.items():
            if any(is_genetic_parent_subtype(n) for n in natures):
                children_of.setdefault(parent, set()).add(child)
                parents_of.setdefault(child, set()).add(parent)
    claims = [claim for sid in sorted(registry.source_claims)
              for claim in registry.source_claims[sid]]
    lived = lived_claims_from_claims(claims, registry.alias_map, survivors)
    data = _plausibility_input(registry)
    born_by = born_by_estimate(data, meta_by_pid, parents_of, children_of, lived)
    this_year = _this_year()

    def ref(claim) -> str:
        return _claim_ref(registry, claim.claim_id)

    for pid in candidates:
        if pid in w136:
            continue
        meta = meta_by_pid[pid]
        he, him, his, His = _W173_PRONOUNS.get(data.sex.get(pid, ''), _W173_THEY)
        has = 'have' if he == 'they' else 'has'
        is_ = 'are' if he == 'they' else 'is'
        death = optional_scalar(meta.get('death'))
        # Only a date counts: `death: unknown` or `death: "?"` says nothing.
        span = claim_date_range({'date': death}) if death else None
        if span is None or span[1] is None:
            death = None
        estimate = born_by.get(pid)
        if death:
            middle = f'{His} record gives a death estimate ({humanize_edtf(death)}).'
        elif estimate is not None and this_year - estimate.year > LIVING_CUTOFF_YEARS:
            # Born on 31 December of that year at the latest, so this is the
            # youngest age the records allow.
            age = this_year - estimate.year - 1
            was = 'were' if he == 'they' else 'was'
            evidence = _w173_evidence(registry, estimate, (his, His), ref)
            kind = estimate.evidence[0]
            if kind == 'child':
                middle = (f'{evidence}. Nobody is a parent before {PLAUSIBLE_MIN_PARENT_AGE}, '
                          f'so {he} {was} born by {estimate.year} and would be at least '
                          f'{age} today.')
            elif kind in ('own', 'parent-died'):
                middle = (f'{evidence}, so {he} {was} born by {estimate.year} and would be '
                          f'at least {age} today.')
            else:
                middle = f'{evidence}, so {he} would be at least {age} today.'
        else:
            continue
        shown = fmt_id_display(pid)
        message = (
            f'{_person_label(registry, pid)} is marked living: unknown, so the family site '
            f'and shared exports treat {him} as living and show "Living Person" in {his} '
            f'place. {middle} If {he} {has} died, run `fha person set-living {shown} false`; '
            f'if {he} {is_} alive, run `fha person set-living {shown} true` and this stops.')
        findings.append(Finding('W', 'W173', _profile_path_for(registry, pid), message))


def _w173_evidence(registry: Registry, estimate, pronouns: tuple[str, str], ref) -> str:
    """The sentence saying why someone was born by a year: the record, or
    the chain of children down to the record that settles it."""
    his, His = pronouns
    kind = estimate.evidence[0]
    if kind == 'own':
        claim = estimate.evidence[1]
        word = 'school' if claim.ctype == 'education' else claim.ctype
        article = 'An' if word[:1] in 'aeiou' else 'A'
        sex_word = {'his': 'him', 'her': 'her'}.get(his, 'them')
        return f'{article} {word} record names {sex_word} in {estimate.year} ({ref(claim)})'
    if kind in ('birth', 'baptism', 'death', 'burial'):
        claim = estimate.evidence[1]
        return f'{His} {kind} is recorded {humanize_edtf(claim.date)} ({ref(claim)})'
    if kind == 'provisional':
        return f'{His} record gives a birth estimate of {humanize_edtf(estimate.evidence[1])}'
    if kind == 'parent-died':
        _kind, parent, claim = estimate.evidence
        sex = (registry.person_meta.get(parent) or {}).get('sex')
        word = _W173_PARENT_WORDS.get(str(sex or '').strip(), 'parent')
        verb = 'was buried' if claim.ctype == 'burial' else 'died'
        return (f'{His} {word} {_person_label(registry, parent)} {verb} '
                f'{humanize_edtf(claim.date)} ({ref(claim)})')
    # A chain of children: "His son Ben was born by 1888, going by his
    # daughter Cara, born by 1900 (c-…)".
    parts: list[str] = []
    owner_his, owner_His = his, His
    link = estimate
    shown = 0
    while link.evidence[0] == 'child':
        _kind, child, child_est = link.evidence
        if shown == _W173_CHAIN_LINKS:
            parts.append(', going by records of later generations')
            while link.evidence[0] == 'child':
                link = link.evidence[2]
            break
        sex = str((registry.person_meta.get(child) or {}).get('sex') or '').strip()
        word = _W173_CHILD_WORDS.get(sex, 'child')
        name = _person_label(registry, child)
        if shown == 0:
            parts.append(f'{owner_His} {word} {name} was born by {child_est.year}')
        else:
            parts.append(f', going by {owner_his} {word} {name}, born by {child_est.year}')
        owner_his = _W173_PRONOUNS.get(sex, _W173_THEY)[2]
        owner_His = _W173_PRONOUNS.get(sex, _W173_THEY)[3]
        link = child_est
        shown += 1
    final = link.evidence
    if final[0] == 'provisional':
        tail = f' (the birth estimate {humanize_edtf(final[1])} on that record)'
    elif final[0] == 'parent-died':
        tail = f' ({ref(final[2])})'
    else:
        tail = f' ({ref(final[1])})'
    return ''.join(parts) + tail


def _check_file_name_surnames(registry: Registry, findings: list[Finding]) -> None:
    """W138: a person file sorts them under a surname their record no
    longer reads (`_lib.file_name_surname_mismatch`).

    Readers take a surname from the record - a `surname:` line, else
    `name:` (SPEC §13) - so a sort name once set by hand only in the file
    name (`garcia_lopez__maria_jose_…`, from `fha person new --surname`
    before the line existed) is now read as "Lopez". The warning says what
    the file name implies and what is read, and `--fix-surnames` records
    the file name's surname as the line when it maps onto words of `name:`;
    when it does not, the human types the line."""
    for pid, paths in sorted(registry.person_profile_paths.items()):
        meta = registry.person_meta.get(pid) or {}
        path = paths[0]
        mismatch = file_name_surname_mismatch(path.stem, meta)
        if mismatch is None:
            continue
        slot, suggestion = mismatch
        read = person_surname(meta.get('name'), None) or '(none)'
        if suggestion is None:
            message = (
                f"the file name sorts this person under '{slot}', but no words of "
                f"name: spell that, so their surname is read from name: as {read!r}. "
                "If the file name is right, add a surname: line with that surname by "
                "hand (e.g. surname: Garcia Lopez); if name: is right, nothing needs "
                'doing.')
        else:
            line = f'surname: {suggestion}' if suggestion else 'surname: ""'
            implied = repr(suggestion) if suggestion else 'no surname'
            message = (
                f'the file name sorts this person under {implied}, but their surname is '
                f'read from name: as {read!r}, so exports and the site use {read!r}. If '
                f'the file name is right, add `{line}` - `fha lint --fix-surnames` writes '
                'it for every file like this one (preview with --dry-run).')
            registry.surname_fixes.append((path, suggestion))
        findings.append(Finding('W', 'W138', path, message))


def _fix_surnames(
    registry: Registry, archive_root: Path, progress: list[str], changed: list[str],
    dry_run: bool = False,
) -> None:
    """W138 fix: write the `surname:` line each mismatched file name implies
    (`_lib.set_surname_line`). Additive - only files with no `surname:` line
    are listed - and previewed under --dry-run."""
    for path, value in registry.surname_fixes:
        rel = path.relative_to(archive_root)
        line = f'surname: {value}' if value else 'surname: ""'
        if dry_run:
            progress.append(f'--fix-surnames dry-run: would add `{line}` to {rel}')
            continue
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            progress.append(f'--fix-surnames: could not read {rel}; skipped.')
            continue
        nl = _file_newline(text)
        new_lines, problem = set_surname_line(text.split(nl), value)
        if problem:
            progress.append(f'--fix-surnames: {rel} {problem} - add `{line}` by hand.')
            continue
        write_text_exact_atomic(path, nl.join(new_lines))
        changed.append(str(path))
        progress.append(f'Added `{line}` to {rel}')


def _fix_aliases(
    registry: Registry, archive_root: Path, progress: list[str], changed: list[str],
    dry_run: bool = False,
) -> None:
    """W111 fix: bring each listed record's `aliases:` into step.

    A person gets the shared `_lib.sync_person_aliases` rule every name-writing
    verb uses (own ID first, then `name:` and the person's other public
    names; a restricted name taken out), so a backfilled record ends up exactly as
    a freshly written one would. A source, or a merged tombstone (whose list
    holds its bare ID only, SPEC §9), gets its own ID at the head of the
    list. Only the `aliases:` lines change; anything a human added stays.
    Previewed under --dry-run, and a record the surgery cannot edit safely (a
    flow list over several lines) is named for a hand edit."""
    for path in registry.alias_fixes:
        rel = path.relative_to(archive_root) if path.is_absolute() else path
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            progress.append(f'--fix-aliases: could not read {rel}; skipped.')
            continue
        fm = FRONT_RE.match(text)
        try:
            meta = safe_load_yaml(fm.group(1)) if fm else None
        except yaml.YAMLError:
            meta = None
        rid = str(meta.get('id') or '') if isinstance(meta, dict) else ''
        if id_type_of(rid) == 'P' and not is_merged_meta(meta):
            new_text, added, removed = sync_person_aliases(text)
        elif rid:
            inner, added = merge_aliases_into_frontmatter(
                fm.group(1), fmt_id_display(rid), [], _file_newline(text), id_first=True)
            removed = []
            new_text = text[:fm.start(1)] + inner + text[fm.end(1):] if added else text
        else:
            added, removed, new_text = [], [], text
        if not added and not removed:
            progress.append(f'--fix-aliases: {rel} has an aliases: list this fix cannot '
                            'edit safely; add the entries the warning names by hand.')
            continue
        bits = []
        if added:
            bits.append('add ' + ', '.join(added))
        if removed:
            bits.append(f'take out {len(removed)} restricted name(s)')
        summary = ' and '.join(bits)
        if dry_run:
            progress.append(f'--fix-aliases dry-run: would {summary} in {rel}')
            continue
        write_text_exact_atomic(path, new_text)
        changed.append(str(path))
        progress.append(f'aliases: in {rel}: {summary}')


def _check_records_to_get(registry: Registry, findings: list[Finding]) -> None:
    """W182: a line in `notes/records-to-get.md` the tools cannot read.

    For the owner: the list of certificates to order and offices to visit is
    his, written by hand or by a skill on his yes. A line with no person
    before its colon, a line above every heading, or a DONE or REQUESTED with
    no readable date would be skipped by the report and misread by the
    assistant, so the record he meant to order drops out of view with nothing
    said. One warning per line, naming the line and the fix; nothing is
    edited. A missing file is normal (nothing recorded yet).

    Also a source whose `original:` (SPEC A.6) cannot be read as written: a
    misspelled key or a bare `original: yes` would drop that record off the
    report's list to order just as quietly."""
    for sid, meta in sorted(registry.source_meta.items()):
        problem = source_original_problem(meta)
        if problem:
            findings.append(Finding('W', 'W182', registry.source_paths.get(sid),
                f'Source {sid}: {problem}.'))
    path = records_to_get_path(registry.archive_root)
    try:
        entries = read_records_to_get(registry.archive_root)
    except (OSError, UnicodeDecodeError) as e:
        findings.append(Finding('W', 'W182', path,
            f'{RECORDS_TO_GET_REL} could not be read ({e.__class__.__name__}), so the '
            'records you listed to order are out of view. Open it in a text editor and save '
            'it as UTF-8, then run `fha lint` again.'))
        return
    for entry in entries or []:
        for problem in entry['problems']:
            findings.append(Finding('W', 'W182', path,
                f'Line {entry["line"]} of {RECORDS_TO_GET_REL} ({entry["text"][:60]!r}): '
                f'{problem}.'))


# ── W191-W193: what the family site's story pages read (SPEC §14, §15a, §17e) ─
#
# A narrative, a census household or a summary line written so the tools
# cannot read it would drop out of the family site with nothing said: a story
# with no page, a household with no rows, a summary that never shows. Each
# warning names the file and the fix; nothing is edited.

def _read_text_quietly(path: Path) -> str:
    """The file's text, or '' when it cannot be read (W191 says so)."""
    try:
        return path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return ''


def _id_like(ref: str) -> bool:
    return bool(re.fullmatch(r'[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}', ref or '', re.I))


def _check_story_records(registry: Registry, findings: list[Finding]) -> None:
    """W191 a narrative the site cannot read, or one linking a record that is
    not in the archive; W192 a `## Household` block the tools cannot read, or
    a row linking a person who is not in the archive; W193 a person's or an
    event's `summary:`, an event's `series:` or a source's `newspaper:` that
    is not one line of text."""
    known = set(registry.all_known_ids())
    # An ID kept in a record's aliases: (a source merged into another, SPEC
    # §9) still resolves, so a story naming it is pointed at the survivor
    # (W107), never told the record is gone.
    for meta in list(registry.source_meta.values()) + list(registry.person_meta.values()):
        aliases = meta.get('aliases') if isinstance(meta, dict) else None
        for alias in aliases if isinstance(aliases, list) else []:
            if _id_like(str(alias)):
                known.add(normalize_id(str(alias)))
    for path in narrative_paths(registry.archive_root):
        narrative = read_narrative(path)
        rel = f'{NARRATIVES_REL}/{path.name}'
        for problem in narrative['problems']:
            findings.append(Finding('W', 'W191', path, f'The story {rel} {problem}.'))
        fm = FRONT_RE.match(_read_text_quietly(path))
        if fm:
            _check_frontmatter_text_cut_by_hash(path, fm.group(1),
                                                {'title': TEXT, 'summary': TEXT,
                                                 'author': TEXT}, findings)
        for key in ('people', 'places', 'events', 'sources'):
            for ref in narrative[key]:
                if _id_like(ref) and normalize_id(ref) not in known:
                    findings.append(Finding('W', 'W191', path,
                        f'The story {rel} lists {ref} under `{key}:`, and no record has that '
                        'ID. Check the spelling with `fha find`, or remove the line.'))
    for sid, body in sorted(registry.source_bodies.items()):
        household, problems = read_household(body)
        path = registry.source_paths.get(sid)
        for problem in problems:
            findings.append(Finding('W', 'W192', path, f'Source {sid}: {problem}.'))
        for row in (household or {}).get('rows', []):
            for ref in row['refs']:
                if _id_like(ref) and not registry.has_person(ref):
                    findings.append(Finding('W', 'W192', path,
                        f'Source {sid}: row {row["number"]} of the household links {ref}, '
                        'and no person has that ID. Check it with `fha find`, or write the '
                        'name as the census gives it.'))
    for pid, meta in sorted(registry.person_meta.items()):
        if 'summary' not in meta:
            continue
        value = meta.get('summary')
        if isinstance(value, (list, dict)) or '\n' in str(value or '').strip():
            paths = registry.person_profile_paths.get(pid) or [None]
            findings.append(Finding('W', 'W193', paths[0],
                f'Person {pid}: `summary:` should be one sentence on one line, like '
                '`summary: Railroad bookkeeper who raised three children in Fairview.`, '
                'so the site can show it under the name.'))
    for sid, meta in sorted(registry.source_meta.items()):
        if not isinstance(meta, dict) or meta.get('newspaper') is None:
            continue
        value = meta.get('newspaper')
        if optional_scalar(value) is not None and newspaper_name(value) is None:
            findings.append(Finding('W', 'W193', registry.source_paths.get(sid),
                f'Source {sid}: `newspaper:` should be the name of the paper on one line, '
                'like `newspaper: Fairview Champion`, so the site can show it.'))
    for sid, meta in sorted(registry.source_meta.items()):
        if not isinstance(meta, dict):
            continue
        value = meta.get('display_title')
        if value is not None and source_display_title(meta) is None and (
                isinstance(value, (list, dict)) or optional_scalar(value) is not None):
            findings.append(Finding('W', 'W193', registry.source_paths.get(sid),
                f'Source {sid}: `display_title:` should be one line of text, like '
                '`display_title: Recites at the church social, March 1879`, so relatives '
                'can read it as the title.'))
        value = meta.get('display_note')
        if isinstance(value, (list, dict)):
            findings.append(Finding('W', 'W193', registry.source_paths.get(sid),
                f'Source {sid}: `display_note:` should be a sentence or two of plain text, '
                'like `display_note: Kept because the head of the household shares Caleb '
                "Hartley's name.`, so relatives can read it under the title."))
    for event in registry.events:
        summary = (getattr(event, 'meta', None) or {}).get('summary')
        if summary is not None and (isinstance(summary, (list, dict))
                                    or '\n' in str(summary).strip()):
            findings.append(Finding('W', 'W193', event.path,
                f'Event {event.id or event.path.name}: `summary:` should be one sentence on one '
                'line, like `summary: Thomas and Margaret marry in Fairview early in 1871.`, so '
                'the site can show it under the title.'))
        value = (getattr(event, 'meta', None) or {}).get('series')
        if isinstance(value, (list, dict)):
            findings.append(Finding('W', 'W193', event.path,
                f'Event {event.id or event.path.name}: `series:` should be the name of the '
                'series as plain text, like `series: Hartley reunions`, so its other events '
                'can be listed beside it.'))
        fm = FRONT_RE.match(_read_text_quietly(event.path))
        if fm:
            _check_frontmatter_text_cut_by_hash(event.path, fm.group(1),
                                                {'title': TEXT, 'series': TEXT, 'summary': TEXT},
                                                findings)


# ── W215, W216: copies of one record, and names as a record prints them ────

def _check_source_copies(registry: Registry, findings: list[Finding],
                         alias_map: dict[str, str]) -> None:
    """W215: a source's `copy_of:` (SPEC Appendix A.6) the tools cannot use.

    What the owner would lose: two copies of Ethel's birth card count as one
    record only while the link names the other copy. A link to a source
    that is not there, to the source itself, or to words instead of an id
    joins nothing, so the two cards would still be counted as two records
    that agree. A merged-away id is read as the source it was merged into
    (SPEC §9). The link is read both ways, so links that lead back to where
    they started (A names B and B names A) are written on one side only;
    that is reported once per loop."""
    edges: dict[str, list[str]] = {}
    for sid, meta in sorted(registry.source_meta.items()):
        if not isinstance(meta, dict) or meta.get('copy_of') in (None, '', []):
            continue
        path = registry.source_paths.get(sid)
        ids, not_ids = source_copy_of(meta)
        for text in not_ids:
            findings.append(Finding('W', 'W215', path,
                f'Source {sid}: `copy_of:` holds "{text}", which is not a source id. Write the '
                "other copy's id, like `copy_of: s-4n8r2t6w0y` (find it with `fha find`)."))
        for other in ids:
            target = other if other in registry.source_paths else (
                _retired_source_holder(other, alias_map, registry))
            if target == sid:
                findings.append(Finding('W', 'W215', path,
                    f'Source {sid}: `copy_of:` names the source itself. Name the other copy '
                    "of the record instead, or remove the line."))
            elif target is None:
                findings.append(Finding('W', 'W215', path,
                    f'Source {sid}: `copy_of:` names {other}, and no source has that id. Check '
                    'it with `fha find`, or remove it from the line.'))
            else:
                edges.setdefault(sid, []).append(target)
    reported: set[frozenset] = set()
    for start in sorted(edges):
        # Walk every path from `start`; one that comes back to it is a loop.
        stack: list[tuple[str, list[str]]] = [(start, [start])]
        while stack:
            node, trail = stack.pop()
            for nxt in edges.get(node, ()):
                if nxt == start and len(trail) > 1:
                    loop = frozenset(trail)
                    if loop not in reported:
                        reported.add(loop)
                        names = ', '.join(sorted(trail))
                        findings.append(Finding('W', 'W215', registry.source_paths.get(start),
                            f'Sources {names} each name the next in `copy_of:` and lead back '
                            'to the first. The link is read both ways, so write it on one '
                            'side only: keep `copy_of:` on one copy and take it off the '
                            'others.'))
                elif nxt not in trail:
                    stack.append((nxt, trail + [nxt]))


def _check_named_as(registry: Registry, findings: list[Finding],
                    alias_map: dict[str, str]) -> None:
    """W216: a source's `named_as:` (SPEC §14) the tools cannot use.

    What the owner would lose: "printed as T. E. Hartley, Clerk. Identified
    by initials and place" shows beside the person it is about, so an entry
    whose person has no record, or is not one the source links (in `people:`
    or a claim's `persons:`), shows for nobody, and one with no printed name
    has nothing to show. Also reported: a value that is not a list of
    entries, a key the tools do not read, two entries for one person, and an
    `identified_by:` word spelled another way than SPEC §14's (`initial` for
    `initials`). A word of his own is fine and not reported."""
    for sid, meta in sorted(registry.source_meta.items()):
        if not isinstance(meta, dict) or meta.get('named_as') is None:
            continue
        path = registry.source_paths.get(sid)
        entries, problems = source_named_as(meta)
        for problem in problems:
            findings.append(Finding('W', 'W216', path, f'Source {sid}: {problem}.'))
        on_source = {pid for ref in (registry.source_links.get(sid) or {}).get('people', [])
                     if (pid := _resolve_person_ref(ref, alias_map))}
        for claim in registry.source_claims.get(sid) or []:
            on_source.update(_claim_person_ids(claim, alias_map))
        seen: set[str] = set()
        for entry in entries:
            ref = entry['person']
            pid = _resolve_person_ref(ref, alias_map)
            if pid is None or not registry.has_person(pid):
                findings.append(Finding('W', 'W216', path,
                    f'Source {sid}: `named_as:` is about {ref}, who has no record in the '
                    'archive. Link the person the way `people:` does, like '
                    '`person: "[[p-de957bcda1|Thomas Edward Hartley]]"` (find them with '
                    '`fha find`).'))
                continue
            if pid in seen:
                findings.append(Finding('W', 'W216', path,
                    f'Source {sid}: `named_as:` names {pid} twice. Keep one entry per person.'))
                continue
            seen.add(pid)
            if pid not in on_source:
                findings.append(Finding('W', 'W216', path,
                    f'Source {sid}: `named_as:` is about {pid}, whom this source does not link. '
                    'Add them to `people:` (or to the claim that names them), or remove the '
                    'entry.'))
            for word in entry['identified_by']:
                listed = identified_by_near_miss(word)
                if listed:
                    findings.append(Finding('W', 'W216', path,
                        f'Source {sid}: `identified_by: {word}` is written `{listed}` in the '
                        f'archive, so every record says it one way. Change it to `{listed}`.'))


# ── W217: references to a record the owner set aside (SPEC §9) ────────────

# The record trees whose files can still name a set-aside id after the
# set-aside (its links, lists and claims); place pages are read as well.
_SET_ASIDE_REFERENCE_DIRS = ('people', 'sources', 'events', 'notes')


def _set_aside_label(entry, registry: Registry | None = None) -> str:
    """`Edwin Pryor (p-pk4bz9swq7)`, or the bare id when the manifest gives
    no name. A claim says whose it is: `c-… (a claim from Pryor family
    notes, s-…)`, the title read from the source if it stays, else from
    the set-aside record."""
    rid = fmt_id_display(entry.id)
    if entry.name:
        return f'{entry.name} ({rid})'
    if entry.source and id_type_of(entry.id) == 'C':
        title = ''
        if registry is not None:
            meta = registry.source_meta.get(entry.source) or {}
            title = str(meta.get('title') or '').strip()
            gone = registry.set_aside.get(entry.source)
            if not title and gone is not None:
                title = gone.name
        sid = fmt_id_display(entry.source)
        return f'{rid} (a claim from {title}, {sid})' if title else f'{rid} (a claim from {sid})'
    return rid


def _set_aside_finding(path, entry, where: str, *, plural: bool = False,
                       fix: str = '', registry: Registry | None = None) -> Finding:
    """The one W217 sentence: what still names the set-aside record, where it
    went and when, and what to do. A warning: nothing is lost (the record is
    in its folder), and it is never an unknown-reference error (SPEC §9)."""
    fix = fix or ('Take the reference out, or write the plain name; the record '
                  'itself is kept in that folder.')
    return Finding('W', 'W217', path,
        f'{where} still {"name" if plural else "names"} {_set_aside_label(entry, registry)}, '
        f'which was {set_aside_words(entry)}. {fix}')


def _check_unfinished_set_aside(archive_root: Path, findings: list[Finding]) -> None:
    """E022: a `fha set-aside --apply` (or `--undo --apply`) run that was
    cut off part way (a power cut, the window closed) left its journal: some of its changes are
    made and others not, until `fha set-aside --resume-undo` puts them back.
    One finding per folder, the first lint says."""
    for folder in unfinished_set_asides(archive_root):
        findings.append(Finding('E', 'E022', folder / 'UNFINISHED.json',
                                unfinished_set_aside_text(archive_root, [folder])))


def _check_set_aside_references(registry: Registry, findings: list[Finding]) -> None:
    """W217: a record that still names someone or something the owner set
    aside: a link, a `people:` entry, a claim's `persons:`, `roles:` or
    `corroborates:`, an event's `subjects:`, a `relationships:` entry, a
    question's `refs:`. One warning per file and id, with its lines. Read
    only when something has been set aside.

    The text of each record is searched for the ids themselves, so every way
    a record can name one is found without each check knowing about set-aside
    folders; `all_known_ids` and `has_person` count the ids, so none of those
    checks reports one as unknown (E004/E005) and `--mint-stubs` mints
    nothing for them. What counts as naming one is `_lib.id_mentions`: in
    running text only a link does (a bare id in a research-log line is his
    history, not a reference). A generated view is left out: the next `fha
    views refresh` rewrites it."""
    if not registry.set_aside:
        return
    # A set-aside cut off part way is E022's: its references are put back by
    # `--resume-undo`, not taken out by hand.
    cut_off = {f'set-aside/{f.name}' for f in unfinished_set_asides(registry.archive_root)}
    gone = {rid: e for rid, e in registry.set_aside.items() if e.folder not in cut_off}
    if not gone:
        return
    pattern = ids_re(gone)
    root = registry.archive_root
    paths: list[Path] = []
    for top in _SET_ASIDE_REFERENCE_DIRS:
        paths += sorted(walk_files(root / top, suffix='.md'))
    paths += [p for p in place_page_files(root) if p not in paths]
    for path in paths:
        if is_template_file(path) or not registry.reports_on(path):
            continue
        text = read_text_or_report(path)
        if text is None or not pattern.search(text) or is_generated_text(text):
            continue
        for rid, at in sorted(id_mentions(text, pattern)[0].items()):
            shown = ', '.join(str(n) for n in at[:5]) + (' and more' if len(at) > 5 else '')
            where = f'Line{"s" if len(at) > 1 else ""} {shown}'
            findings.append(_set_aside_finding(path, registry.set_aside[rid], where,
                                               plural=len(at) > 1, registry=registry))


# ── W203: the optional sections a person's page turns on (SPEC §9) ────────

def _check_page_sections(registry: Registry, findings: list[Finding]) -> None:
    """W203: a person's `page_sections:` holds a word that is not a section
    the site knows (a misspelt `maps`), or is not one line or a list. The
    site ignores what it does not know, so the map or panel the owner asked
    for would simply not appear with nothing said. Report only."""
    known = ', '.join(PAGE_SECTIONS)
    for pid, meta in sorted(registry.person_meta.items()):
        if not isinstance(meta, dict) or 'page_sections' not in meta:
            continue
        _on, unknown, malformed = read_page_sections(meta.get('page_sections'))
        path = (registry.person_profile_paths.get(pid) or [None])[0]
        if malformed:
            findings.append(Finding('W', 'W203', path,
                f'Person {pid}: `page_sections:` should be the sections to show, on one line '
                f'and separated by commas, like `page_sections: map, roles`. The sections '
                f'are: {known}.'))
        for word in unknown:
            findings.append(Finding('W', 'W203', path,
                f'Person {pid}: `page_sections:` names {word!r}, which is not a section a '
                f'person page has, so the site leaves it out. The sections are: {known}. '
                'Check the spelling.'))


# ── W200: the homepage text's links to sections that moved ────────────────

def _check_home_links(registry, findings: list) -> None:
    """W200 `notes/home.md` links to a part of the homepage that is now a
    page of its own (`[family tree](#tree)`, `#people`, `#sources`): the link
    goes nowhere on the built site. Names each link and the page it should
    open. The words are the owner's, so nothing is rewritten. Report only."""
    path = registry.archive_root / 'notes' / 'home.md'
    if not path.is_file():
        return
    moved = home_moved_section_links(_read_text_quietly(path))
    if moved:
        findings.append(Finding('W', 'W200', path, home_moved_section_message(moved)))


# ── W220-W222: the owner's own pages on the site (SPEC §12.5) ───────────────

def _check_own_site_pages(registry: Registry, findings: list[Finding]) -> None:
    """W220 an entry of `notes/site-pages/pages.yaml` the site cannot use, or a
    field of one; W221 a page marked for the shared site that has the name or
    id of people or records that site keeps private; W222 links that lead
    nowhere on the shared site, from such a page to a record page or from a
    shared story or the home page to a page of his that is not on it. The
    owner hears of it before he sends the site to a cousin. Counts and page
    names only, never who. Report only: the pages are his work."""
    own = site_own_pages.read_registry(registry.archive_root)
    where = registry.archive_root / site_own_pages.REGISTRY_REL
    findings.extend(Finding('W', 'W220', where, words) for words in own.problems)
    findings.extend(Finding('W', 'W222', path, words) for words, path in
                    site_own_pages.dead_story_links(registry.archive_root, own))
    shared = [page for page in own.pages if page.sites == site_own_pages.BOTH]
    if shared:
        guard = _own_pages_guard(registry)
        findings.extend(Finding('W', 'W221', where, words) for words in
                        site_own_pages.private_warnings(shared, guard))
        findings.extend(Finding('W', 'W222', where, words) for words in
                        site_own_pages.link_warnings(shared, guard))


def _own_pages_guard(registry: Registry) -> site_own_pages.Guard:
    """Who and what the shared site keeps private, from the records as they
    are written now, and which records it has a page for, from the site
    itself (`_site_pages`; None, and links are not checked, without an
    index). A merged record's names count with the person it was merged into."""
    survivors = _registry_merge_survivors(registry)
    ids: set[str] = set()
    names: list[tuple[str, str]] = []
    for pid, meta in registry.person_meta.items():
        kept = survivors.get(pid, pid)
        some = person_restricted_names(meta)
        if _private_person(registry.person_meta.get(kept, meta)):
            ids.add(pid)
            some = {meta.get('name'), *some, *(value for _field, value, _mark in
                                               person_other_name_entries(meta))}
        names += [(kept, name) for name in some if name]
    for sid, meta in registry.source_meta.items():
        if _source_kept_off(meta):
            ids.add(sid)
            names += site_own_pages.titles_of([(sid, meta.get('title')), (sid, meta.get('display_title'))])
    return site_own_pages.Guard(ids, names, _site_pages(registry))


# ── W206: a `site:` setting the site build does not read (TOOLING §12) ──────

# What fha.yaml settings hold (SPEC §12.4): settings under them, a list, or
# one value. A `site:` part that takes several forms (`hero:`) is not here.
_CONFIG_GROUPS = ('backup', 'biography', 'promotion', 'site', 'site.home', 'site.home.headings', 'views')
_CONFIG_LISTS = ('photos_ignore', 'inbox_triage_dirs', 'intake_defaults', 'site.albums',
                 'site.home.sections')
_CONFIG_VALUES = (
    'root_person', 'originals_backup', 'capture_staging', 'browser_extensions',
    'photos_filing_folder', 'backup.path', 'biography.style', 'promotion.claims_threshold',
    'views.completeness_line',
    *(f'site.{name}' for name in (
        'archive_name', 'home_person', 'home_pedigree_generations', 'featured_person',
        'ancestry_tree', 'base_path', 'fan_degrees', 'fan_generations', 'picture_workers',
        'completeness_rings', 'calendar', 'calendar_box_years', 'search', 'questions_page',
        'contact_email',
        'surname_pages', 'timeline_record_pictures', 'whats_new', 'statistics', 'photos')),
    *(f'site.home.headings.{name}' for name in HOME_SECTIONS))


def _check_config_shapes(registry, findings: list) -> None:
    """E010: a setting in fha.yaml that holds the wrong kind of thing
    (`site: The Hartleys`), which every tool passes over as if it were not
    there. `roots:` is checked where the file is read
    (`load_fha_yaml`), since nothing can run without it."""
    path = registry.archive_root / 'fha.yaml'
    for wanted, names, fits in (
            ('settings of its own, on indented lines under it', _CONFIG_GROUPS,
             lambda v: isinstance(v, dict)),
            ('a list, one `- ` line for each', _CONFIG_LISTS,
             lambda v: not isinstance(v, (dict, bool))),   # one word is a list of one
            ('one value on the same line', _CONFIG_VALUES,
             lambda v: not isinstance(v, (list, dict)))):
        for name in names:
            value = registry.fha_config
            for key in name.split('.'):
                value = value.get(key) if isinstance(value, dict) else None
            if value is not None and not fits(value):
                findings.append(Finding('E', 'E010', path,
                    f'`{name.replace(".", ": ")}:` in fha.yaml should have {wanted}, but does not, '
                    'so the tools cannot use it. The comments in fha.yaml show how it is written.'))


def _check_site_settings(registry, findings: list) -> None:
    """W206: a name under `site:` in fha.yaml (or under `hero:` or `home:`
    there, or a section `home: sections:` lists) that the
    site build never reads, with the nearest real name when there is one. A
    misspelt setting does nothing, so the owner is told instead of left to
    wonder why the site ignored it. Report only; `fha site set` refuses the
    same names when it writes."""
    site_cfg = registry.fha_config.get('site')
    for name, near in site_setting_unknown_keys(site_cfg):
        hint = site_setting_hint(name, near)
        hint = f' {hint}' if hint else ''
        findings.append(Finding('W', 'W206', registry.archive_root / 'fha.yaml',
            f'fha.yaml `site:` has "{name}", which the site does not read, so it changes '
            f'nothing.{hint} `fha site set --list` shows the settings it does read.'))


# ── W207: a record's `site: hide:` the site does not read (SPEC §9, §14, §15) ─

def _check_site_hide(registry: Registry, findings: list[Finding]) -> None:
    """W207: a person's, source's or place page's `site:` that the site build
    cannot use: not a block, a key other than `hide:`, a `hide:` that is not a
    list of words, or a name that is not a section that kind of page has
    (a misspelt `lifemap`). The page shows the part as usual, so the owner is
    told instead of left to wonder. Report only; `fha site hide` refuses the
    same names when it writes."""
    import site_hide
    sources: list[tuple[str, str, str, Path | None, dict]] = []
    for pid, meta in sorted(registry.person_meta.items()):
        sources.append(('person', 'Person', pid,
                        (registry.person_profile_paths.get(pid) or [None])[0], meta))
    for sid, meta in sorted(registry.source_meta.items()):
        sources.append(('source', 'Source', sid, registry.source_paths.get(sid), meta))
    for path, text in registry.place_pages:
        sources.append(('place', 'Place', place_page_id(path) or path.stem, path,
                        parse_frontmatter_strict(text) or {}))
    for page, noun, rid, path, meta in sources:
        if not isinstance(meta, dict) or 'site' not in meta:
            continue
        found = site_hide.read_hide(meta.get('site'), page)
        for problem in found.problems:
            findings.append(Finding('W', 'W207', path, f'{noun} {rid}: {problem}'))
        for name in found.workbench:
            findings.append(Finding('W', 'W207', path,
                f'{noun} {rid}: `site: hide:` names "{name}". '
                f'{site_hide.workbench_words(name, page)}'))
        for name in found.unknown:
            findings.append(Finding('W', 'W207', path,
                f'{noun} {rid}: `site: hide:` names "{name}", which is not a part of a {page} '
                f'page, so the site shows the page as usual.{site_hide.unknown_hint(name, page)} '
                f'The parts are: {site_hide.valid_words(page)}.'))


# ── W208: a rule in the owner's own style files that matches nothing ────────

def _check_own_style_rules(registry: Registry, findings: list[Finding]) -> None:
    """W208: a rule in `.fha/design/custom.css` (below the dials) or a file in
    `.fha/design/css/` whose class or id names nothing the site writes, as
    when an update renames a part of a page and the owner's rule is left
    talking about the old name; or one that still uses a part's old class,
    kept for one release. The page just ignores the rule, so the owner is
    told which one and what the part is called now. Report only
    (`site_css_check`, TOOLING 12 "Section names")."""
    import site_css_check
    for found in site_css_check.check_archive(registry.archive_root):
        findings.append(Finding('W', 'W208', found.path, found.plain()))


# ── W202: a place kind that is not on the list (SPEC §15) ───────────────────

def _check_place_kinds(registry, findings: list) -> None:
    """W202: a place's `kind:` that is not one of the place kinds (the
    built-in `PLACE_KINDS` plus the owner's `place_kinds:` in fha.yaml,
    compared without case), or is not a single word of text; and a
    `place_kinds:` in fha.yaml that is not a list of words. A place with no
    kind is fine. The word is the owner's: nothing rewrites it, and the site
    shows it as written. Report only."""
    words, warning = place_kind_words(registry.fha_config)
    if warning:
        findings.append(Finding('W', 'W202', registry.archive_root / 'fha.yaml', warning))
    allowed = set(words)
    listed = ', '.join(words)
    places_path = registry.archive_root / 'places' / 'places.yaml'
    for pid, row in sorted(registry.place_rows.items()):
        raw = row.get('kind')
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        name = str(row.get('name') or '').strip()
        label = f'{pid} ({name})' if name else pid
        key = place_kind_key(raw)
        if key is None:
            findings.append(Finding('W', 'W202', places_path,
                f'Place {label} has kind: {raw!r}, which is not a single word. Give it one '
                f'word from the list of place kinds: {listed}. Or leave kind: out.'))
            continue
        if key in allowed:
            continue
        findings.append(Finding('W', 'W202', places_path,
            f'Place {label} has kind: {raw.strip()}, which is not on the list of place '
            f'kinds. Change it to one of these: {listed}. Or, to keep "{key}" as a kind '
            f'of your own, add it to fha.yaml as a line reading place_kinds: [{key}] '
            '(add it to that list if the line is already there).'))


# ── W201: a hand edit inside a GENERATED region (SPEC §2 principle 6) ────────

def _check_hand_edited_regions(registry, findings: list) -> None:
    """W201: the owner typed inside a profile's or place page's generated
    list, which the next `fha views refresh` rewrites from the records. One
    finding per region, saying where the change belongs instead - the same
    words the refresh prints (`_lib.generated_region_edit_message`). Only
    files the tools have stamped are read (`_lib.GeneratedRegionStamps`); a
    region never stamped, or a wiped .cache/, gives nothing. Report only.

    A working copy (WORKING_COPY, kept in step by git) is skipped: the stamps
    are this machine's, so a list another machine refreshed and this copy
    pulled would read as a hand edit. Telling those apart would mean
    rebuilding every list from the records here, which lint cannot do."""
    if registry.is_working_copy:
        return
    root = registry.archive_root
    stamps = GeneratedRegionStamps(root)
    for path in stamps.paths():
        if not path.is_file():
            continue
        text = _read_text_quietly(path)
        if not text:
            continue
        for name in stamps.edited(path, text):
            findings.append(Finding('W', 'W201', path,
                generated_region_edit_message(None, name, written=False)))


# ── W194-W197: photos marked for the family site (SPEC §20 rule 9, §21) ─────
#
# A photo marked `PUBLISH: Family Site` with nowhere to live never reaches
# the site, and the owner who marked it would not know why. These read the
# photo catalog only when it exists, read-only, like W137: lint never needs
# `fha photoindex` to have run.

def _check_site_photo_marks(registry: Registry, findings: list[Finding]) -> None:
    """W194 a photo marked for the family site with no home on it (not a
    source, nobody tagged in it, no `RELATED:` record, no listed album);
    W195 a `site: albums:` name no published photo carries; W196 a
    `RELATED:` keyword that names no person, event or place in the archive;
    W197 a hand-picked photo that shows or is tied to a living or private
    person, or comes from a record kept off the site."""
    db = registry.archive_root / '.cache' / 'photos.sqlite'
    if not db.is_file():
        # No catalog: what lint can still see without one is a hand-placed
        # `s-` code or file of a record the site keeps off (W197).
        _check_hand_picked_related(registry, findings, [], [], [])
        return
    _mode, albums, _warnings = site_photo_settings(registry.fha_config)
    listed = {album_name_key(a): a for a in albums}
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
        try:
            photo_rows = conn.execute(
                "SELECT path, group_id, source_id FROM photos WHERE path NOT LIKE 'MISSING:%' "
                'ORDER BY path').fetchall()
            keyword_rows = conn.execute('SELECT path, keyword FROM photo_keywords').fetchall()
            people_refs = conn.execute(
                'SELECT DISTINCT path, person_ref FROM photo_people').fetchall()
            people_rows = sorted({(path,) for path, _ref in people_refs})
            try:
                face_rows = conn.execute(
                    'SELECT path, name FROM photo_face_regions').fetchall()
            except sqlite3.Error:   # a catalog from before face regions
                face_rows = []
        finally:
            conn.close()
    except sqlite3.Error:
        return
    known = set(registry.all_known_ids())
    # A person merged away keeps its id in the survivor's `aliases:` (SPEC
    # §9): a RELATED: code naming it is the survivor's, not unknown.
    for meta in registry.person_meta.values():
        aliases = meta.get('aliases') if isinstance(meta, dict) else None
        for alias in aliases if isinstance(aliases, list) else []:
            if _id_like(str(alias)):
                known.add(normalize_id(str(alias)))
    # A photo a source record lists in `files:` is a source photo even when
    # the file never got its SOURCE: keyword, as the site reads it.
    owned = _w137_owned_paths(registry)
    group_of: dict[str, str] = {}
    groups: dict[str, dict] = {}
    for path, group_id, source_id in photo_rows:
        key = group_id or path
        group_of[path] = key
        g = groups.setdefault(key, {'paths': [], 'source': False, 'publish': False,
                                    'people': False, 'home_related': False, 'albums': set(),
                                    'related': set()})
        g['paths'].append(path)
        if source_id or _w137_key(path) in owned:
            g['source'] = True
    for (path,) in people_rows:
        if path in group_of:
            groups[group_of[path]]['people'] = True
    reported_bad: set[tuple[str, str]] = set()
    for path, keyword in keyword_rows:
        if path not in group_of:
            continue
        g = groups[group_of[path]]
        if is_publish_keyword(keyword):
            g['publish'] = True
        name = album_keyword_name(keyword)
        if name is not None:
            g['albums'].add(album_name_key(name))
        if is_related_keyword(keyword):
            target = related_keyword_target(keyword)
            if target and target in registry.set_aside:
                if (path, keyword) not in reported_bad:
                    reported_bad.add((path, keyword))
                    findings.append(_set_aside_finding(
                        _photo_finding_path(registry, path), registry.set_aside[target],
                        f'The photo {path}\'s `{keyword}`'))
            elif target and target in known:
                g['related'].add(target)
            elif (path, keyword) not in reported_bad:
                reported_bad.add((path, keyword))
                old_code = keyword.split(':', 1)[1].strip()
                findings.append(Finding('W', 'W196', _photo_finding_path(registry, path),
                    f'The photo {path} carries `{keyword}`, which names no person, event or '
                    f'place in the archive. Check the code with `fha find`, then fix it with '
                    f'`fha photoindex publish {path} --remove --related "{old_code}"` '
                    f'and `fha photoindex publish {path} --related <right code>`.'))
    # A RELATED: record is a home only when the shared site builds its page
    # (a living or private person has none). Asked only for a marked photo that
    # has no other place, and the site's own build only then (`_site_pages`).
    needs = [g for g in groups.values()
             if g['publish'] and not g['source'] and not g['people'] and g['related']]
    if needs:
        pages = _site_pages(registry)
        private = {pid for pid, meta in registry.person_meta.items() if _private_person(meta)}
        events = {normalize_id(str(e.id)): e for e in registry.events if getattr(e, 'id', None)}
        for g in needs:
            g['home_related'] = any(_related_has_page(registry, t, pages, private, events)
                                    for t in g['related'])
    used_albums: set[str] = set()
    for key, g in sorted(groups.items()):
        if g['publish'] or g['source']:
            used_albums |= g['albums']
        # A listed album is a place on the site: the album's own gallery.
        if (not g['publish'] or g['source'] or g['people'] or g['home_related']
                or g['albums'] & set(listed)):
            continue
        path = sorted(g['paths'])[0]
        findings.append(Finding('W', 'W194', _photo_finding_path(registry, path),
            f'The photo {path} is marked for the family site but has no place on it: nobody '
            'is tagged in it, and it is not tied to a listed album or to a person, event or place '
            'whose page the shared site builds (someone living or private has none). '
            'Give it one with `fha photoindex tag-person`, `fha photoindex publish '
            '--related <code>` or `--album <name>` (an album the site shows is listed in '
            'fha.yaml under `site: albums:`), or take the mark off with '
            '`fha photoindex publish --remove`.'))
    # Every group the site may ship, as `_group_may_ship` reads it: marked,
    # a source photo, or anything with a place when `site: photos: all`.
    shipping = {key for key, g in groups.items()
                if g['publish'] or g['source'] or _mode == 'all'}
    _check_hand_picked_related(registry, findings, photo_rows, keyword_rows, people_refs,
                               face_rows=face_rows,
                               shipping_groups=shipping)
    fha_yaml = registry.archive_root / 'fha.yaml'
    for key, name in sorted(listed.items()):
        if key not in used_albums:
            findings.append(Finding('W', 'W195', fha_yaml,
                f'fha.yaml lists the album "{name}" under `site: albums:`, and no photo marked '
                'for the family site carries `ALBUM: ' + name + '`, so the site has no '
                'gallery for it. Check the spelling '
                'against the album keyword on the photos, or mark them with '
                f'`fha photoindex publish <photos> --album "{name}"`.'))


_EMBED_RE = re.compile(r'!\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]')


def _published_sections(text: str, headings, *, place_page: bool = False) -> str:
    """The sections the shared site prints from a page, joined, with private
    fences and unaccepted drafts cut; '' when a damaged marker withholds them."""
    sections = public_prose_sections(text, headings, place_page=place_page)
    return '\n\n'.join(sections.values()) if sections else ''


def _related_has_page(registry: Registry, target: str, pages, private: set[str],
                      events: dict) -> bool:
    """Does the shared site build the page a `RELATED:` code would put a
    photo on? The site's own decisions when it has been asked (`pages`),
    else read from the records the same way."""
    target = normalize_id(target)
    if target.startswith('p-'):
        # A merged-away id is its survivor's (`merged_into`, or the
        # survivor's `aliases:`).
        pid, seen = target, set()
        while pid not in seen:
            seen.add(pid)
            meta = registry.person_meta.get(pid)
            if isinstance(meta, dict) and meta.get('merged_into'):
                pid = normalize_id(str(meta['merged_into']))
                continue
            if meta is None:
                owner = next((p for p, m in registry.person_meta.items() if isinstance(m, dict)
                              and target in {normalize_id(str(a)) for a in name_items(m.get('aliases'))
                                             if _id_like(str(a))}), None)
                if owner and owner not in seen:
                    pid = owner
                    continue
            break
        if pages is not None:
            return pid in pages['persons']
        meta = registry.person_meta.get(pid)
        return (isinstance(meta, dict)
                and not meta.get('merged_into') and not _private_person(meta))
    if target.startswith('e-'):
        if pages is not None:
            return target in pages['events']
        event = events.get(target)
        if event is None or getattr(event, 'is_restricted', False):
            return False
        return not any(normalize_id(str(r)) in private
                       for r in _plain_refs(getattr(event, 'subjects', None)))
    if target.startswith('l-'):
        if pages is not None:
            return target in pages['places']
        row = registry.place_rows.get(target) if isinstance(registry.place_rows, dict) else None
        return isinstance(row, dict) and row.get('restricted') in (None, False, 'false', '')
    return False


def _site_pages(registry: Registry) -> dict | None:
    """`_ask_site_pages`, asked once in a lint run: two checks need it, and
    on a large archive the site takes a while to get ready."""
    if not hasattr(registry, '_shared_site_pages'):
        registry._shared_site_pages = _ask_site_pages(registry)
    return registry._shared_site_pages


def _ask_site_pages(registry: Registry) -> dict | None:
    """Which person, source, place and event pages the shared site builds,
    decided by the site itself (`fha site`'s own `_SiteBuilder.prepare`, read
    from the index): W197 must speak about exactly the pictures the site
    ships. None when there is no index to ask, and lint falls back to
    reading the records."""
    db = registry.archive_root / '.cache' / 'index.sqlite'
    if not db.is_file():
        return None
    try:
        site_mod = load_site_module()
        conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
        conn.row_factory = sqlite3.Row
    except Exception:  # noqa: BLE001 - lint never needs the site to run
        return None
    builder = None
    try:
        builder = site_mod._SiteBuilder(conn, registry.archive_root, registry.fha_config,
                                        registry.archive_root / '.cache' / 'lint-site',
                                        linked=False, picture_pool=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            builder.prepare()
        return {'persons': {normalize_id(p) for p in builder.person_pages},
                'sources': {normalize_id(s) for s in builder.source_pages},
                'places': {normalize_id(p) for p in builder.place_pages},
                'events': {normalize_id(e) for e in builder.event_views}}
    except Exception:  # noqa: BLE001 - an index the site cannot read: fall back
        return None
    finally:
        if builder is not None:
            try:
                builder.close()
            except Exception:  # noqa: BLE001
                pass
        conn.close()


def _plain_refs(value) -> list[str]:
    """The ids in a `people:`/`subjects:` value as written: a list of
    `[[p-…]]` links or bare ids, or one of them."""
    items = value if isinstance(value, (list, tuple)) else ([value] if value else [])
    out = []
    for item in items:
        m = re.search(r'[pP]-[0-9a-hjkmnp-tv-zA-HJKMNP-TV-Z]{10}', str(item))
        if m:
            out.append(m.group(0))
    return out


def _private_person(meta) -> bool:
    """Living, unknown (or never said) or restricted: the people a shared
    site never names (SPEC §21)."""
    if not isinstance(meta, dict):
        return False
    living = normalize_living(meta.get('living'))
    restricted = meta.get('restricted')
    return living != 'false' or (restricted not in (None, False, 'false', ''))


def _source_kept_off(meta) -> bool:
    """A source the shared site never gives a page: restricted, DNA, or
    `rights: publication_ok: false` (SPEC §21). The site holds back more
    (a source whose claims name a living person); lint names the plain cases."""
    if not isinstance(meta, dict):
        return False
    if meta.get('restricted') not in (None, False, 'false', ''):
        return True
    if str(meta.get('source_type') or '').lower() == 'dna':
        return True
    return publication_marker(meta) is False


def _check_hand_picked_related(registry: Registry, findings: list[Finding],
                               photo_rows, keyword_rows, people_refs,
                               shipping_groups=frozenset(), face_rows=()) -> None:
    """W197: a photo the owner placed by hand (an embed in writing, a
    `profile_photo:`, `site.hero`) shows a living, unknown or private person,
    is marked `RELATED:` to one, or comes from a record the shared site keeps
    off. The site still shows it where it was placed (owner decision on
    #622: "Hand picked photos should show no matter what"); this warning is
    how the owner hears about it. It never names the person."""
    by_path = {path: (group_id or path, source_id) for path, group_id, source_id in photo_rows}
    private = {pid for pid, meta in registry.person_meta.items() if _private_person(meta)}
    asked = {pid for pid, meta in registry.person_meta.items()
             if isinstance(meta, dict) and str(meta.get('restricted') or '').strip().lower()
             == 'by-request'}
    reasons: dict[str, set[str]] = {}
    for path, keyword in keyword_rows:
        target = related_keyword_target(keyword)
        if path in by_path and target in private:
            reasons.setdefault(by_path[path][0], set()).add(
                'is marked RELATED: to a person who asked to be left out' if target in asked
                else 'is marked RELATED: to someone living, whose status is unknown, or who '
                     'is kept private')
    for path, pid in people_refs:
        pid = normalize_id(str(pid or ''))
        if path in by_path and pid in private:
            reasons.setdefault(by_path[path][0], set()).add(
                'shows a person who asked to be left out' if pid in asked
                else 'shows someone living, whose status is unknown, or who is kept private')
    # A face whose name may be someone private holds the photo on the site
    # (SPEC §20 rule 8): a person's `face_tags:` settles the name, else the
    # people of that name; a `p-` keyword on the photo narrows a shared one.
    if face_rows:
        tags: dict[str, set[str]] = {}
        names: dict[str, set[str]] = {}
        for pid, meta in registry.person_meta.items():
            if not isinstance(meta, dict):
                continue
            for tag in name_items(meta.get('face_tags')):
                if isinstance(tag, str) and tag.strip():
                    tags.setdefault(tag.strip(), set()).add(pid)
            spelled = [meta.get('name')] + name_items(meta.get('name_variants'))
            for v in spelled:
                v = v.get('value') if isinstance(v, dict) else v
                if isinstance(v, str) and v.strip():
                    names.setdefault(v.strip(), set()).add(pid)
        keyed: dict[str, set[str]] = {}
        for path, pid in people_refs:
            if path in by_path:
                keyed.setdefault(by_path[path][0], set()).add(normalize_id(str(pid or '')))
        for path, name in face_rows:
            if path not in by_path or not name:
                continue
            group = by_path[path][0]
            who = tags.get(name) or names.get(name, set())
            if len(who) > 1 and who & keyed.get(group, set()):
                who = who & keyed[group]
            if who & private:
                reasons.setdefault(group, set()).add(
                    'has a face whose name may be someone living or kept private')
    kept_off_reason = 'comes from a record kept off the shared site'
    dna_reason = 'is DNA evidence'
    # The sources the records alone keep off the site (restricted, DNA,
    # publication refused). The site also withholds a source for naming a
    # living person, which only its own build decides (`_site_pages`); that
    # build is asked lazily, only for a hand-placed picture it could change.
    kept_off_sids = {sid for sid, meta in registry.source_meta.items() if _source_kept_off(meta)}

    def files_of(sids) -> set[str]:
        out: set[str] = set()
        for sid in sids:
            for entry in registry.source_meta[sid].get('files') or []:
                alias = entry.get('file') if isinstance(entry, dict) else entry
                if alias:
                    out.add(_w137_key(alias))
        return out

    kept_off_files = files_of(kept_off_sids)
    dna_sids = {sid for sid in kept_off_sids
                if str(registry.source_meta[sid].get('source_type') or '').lower() == 'dna'}
    dna_files = files_of(dna_sids)
    for path, (group, sid) in by_path.items():
        if (sid and normalize_id(sid) in dna_sids) or _w137_key(path) in dna_files:
            reasons.setdefault(group, set()).add(dna_reason)
        elif ((sid and normalize_id(sid) in kept_off_sids)
                or _w137_key(path) in kept_off_files):
            reasons.setdefault(group, set()).add(kept_off_reason)
    # Sources the site may yet withhold for naming someone private: only
    # these send a picture to the site's own decision.
    claim_people: dict[str, set[str]] = {}
    for sid, claims in registry.source_claims.items():
        for claim in claims or []:
            if isinstance(claim, dict):
                claim_people.setdefault(sid, set()).update(
                    normalize_id(str(r)) for r in _plain_refs(claim.get('persons')))
    maybe_sids = {sid for sid, meta in registry.source_meta.items()
                  if sid not in kept_off_sids
                  and ((claim_people.get(sid, set())
                        | {normalize_id(str(r)) for r in _plain_refs(
                            meta.get('people') if isinstance(meta, dict) else None)})
                       & private)}
    maybe_files = files_of(maybe_sids)
    if not reasons and not kept_off_sids and not maybe_sids:
        return

    def groups_for(ref: str) -> set[str]:
        ref = ref.strip().replace('\\', '/')
        if _id_like(ref) and ref.lower().startswith('s-'):
            # As the site resolves a code (`_resolve_photo_ref`, then
            # `_resolve_sid_image`): the photos carrying its SOURCE: keyword,
            # and the files its record lists, keyword or not.
            sid = normalize_id(ref)
            listed = files_of([sid]) if sid in registry.source_meta else set()
            return {g for p_, (g, src) in by_path.items()
                    if (src and normalize_id(src) == sid) or _w137_key(p_) in listed}
        # As the site resolves it (`_resolve_photo_ref`): the exact path
        # first; only when no photo has it, the photos with that file name.
        exact = {g for path, (g, _src) in by_path.items() if path == ref}
        if exact:
            return exact
        base = ref.rsplit('/', 1)[-1].lower()
        return {g for path, (g, _src) in by_path.items()
                if path.rsplit('/', 1)[-1].lower() == base}

    site_state: dict = {}

    def site_pages():
        """The site's own decisions, asked once and only when needed."""
        if 'pages' not in site_state:
            site_state['pages'] = _site_pages(registry)
        return site_state['pages']

    # Only writing on a page the shared site builds: the site's own rules
    # when it has been asked, else read from the records (a living,
    # unknown, restricted or merged-away person has no page, stub or curated; nor
    # a restricted event or one about a private person, or a restricted place).
    def person_has_page(pid: str, pages) -> bool:
        if pages is not None:
            return normalize_id(pid) in pages['persons']
        meta = registry.person_meta.get(pid)
        return (isinstance(meta, dict)
                and not meta.get('merged_into') and not _private_person(meta))

    def event_has_page(event, pages) -> bool:
        if pages is not None:
            return normalize_id(str(getattr(event, 'id', '') or '')) in pages['events']
        if getattr(event, 'is_restricted', False):
            return False
        subjects = [normalize_id(str(r)) for r in _plain_refs(getattr(event, 'subjects', None))]
        return not any(pid in private for pid in subjects)

    def place_has_page(lid: str, pages) -> bool:
        if pages is not None:
            return normalize_id(lid) in pages['places']
        row = registry.place_rows.get(lid) if isinstance(registry.place_rows, dict) else None
        restricted = row.get('restricted') if isinstance(row, dict) else None
        return restricted in (None, False, 'false', '')

    # Every hand-placed use, with the page it sits on: (ref, where, what,
    # page check). A page check is asked only for a use that would warn.
    uses: list[tuple[str, Path | str, str, object]] = []
    site_cfg = registry.fha_config.get('site') if isinstance(registry.fha_config.get('site'), dict) else {}
    hero = site_cfg.get('hero')
    if isinstance(hero, dict):
        hero = hero.get('image')
    if isinstance(hero, str) and hero.strip():
        uses.append((hero, registry.archive_root / 'fha.yaml', 'the homepage banner (`site: hero`)',
                     None))
    for pid, meta in sorted(registry.person_meta.items()):
        ref = meta.get('profile_photo') if isinstance(meta, dict) else None
        if isinstance(ref, str) and ref.strip():
            where = (registry.person_profile_paths.get(pid) or [registry.archive_root])[0]
            uses.append((ref, where, f'the portrait of {pid} (`profile_photo:`)',
                         lambda pages, pid=pid: person_has_page(pid, pages)))
    # Only the writing the shared site prints: a picture inside a private
    # fence or an unaccepted AI draft never ships, and a person's Research
    # Notes stay home (`_lib.public_prose`, `public_prose_sections`, the
    # readers the site uses). A shared source page prints none of a source
    # record's own writing, so source bodies are not read.
    texts: list[tuple[Path | str, str, object]] = []
    for pid, body in registry.person_bodies.items():
        if '![[' in (body or ''):
            texts.append(((registry.person_profile_paths.get(pid) or [pid])[0],
                          _published_sections(body, ('Biography', 'Stories')),
                          lambda pages, pid=pid: person_has_page(pid, pages)))
    for path, lid in registry.place_pages:
        if Path(path).is_file():
            text = _read_text_quietly(Path(path))
            if '![[' in text:
                texts.append((path, _published_sections(
                    text, ('Description', 'Biography', 'Stories'), place_page=True),
                    lambda pages, lid=normalize_id(str(lid)): place_has_page(lid, pages)))
    for event in registry.events:
        if Path(event.path).is_file():
            text = _read_text_quietly(Path(event.path))
            if '![[' in text:
                texts.append((event.path, _published_sections(text, ('Story',)),
                               lambda pages, event=event: event_has_page(event, pages)))
    for path in narrative_paths(registry.archive_root):
        story = read_narrative(path)
        if story.get('share') is True and not narrative_is_restricted(story):
            texts.append((path, public_prose(_read_text_quietly(Path(path))) or '', None))
    for extra in [registry.archive_root / 'notes' / 'home.md',
                  registry.archive_root / 'notes' / 'discoveries.md',
                  *sorted((registry.archive_root / 'notes' / 'surnames').glob('*.md'))]:
        if Path(extra).is_file():
            texts.append((extra, public_prose(_read_text_quietly(Path(extra))) or '', None))
    for where, text, check in texts:
        for m in _EMBED_RE.finditer(text or ''):
            uses.append((m.group(1), where, 'a picture placed in the writing', check))

    def direct_reasons(ref: str) -> set[str]:
        # Read from the source records, with or without the catalog: an
        # `s-` code of a withheld record, or a file one of them lists.
        ref = ref.strip().replace('\\', '/')
        if _id_like(ref) and ref.lower().startswith('s-'):
            sid = normalize_id(ref)
            if sid in dna_sids:
                return {dna_reason}
            return {kept_off_reason} if sid in kept_off_sids else set()
        # A path a withheld record lists, never a file name alone (owner
        # decision on #622); a bare name reaches its photo through the
        # catalog (`groups_for`), as the site resolves it.
        key = _w137_key(ref)
        if key in dna_files:
            return {dna_reason}
        if key in kept_off_files:
            return {kept_off_reason}
        return set()

    def maybe_held_sources(ref: str, groups: set[str]) -> set[str]:
        """The sources behind this picture that only the site's build can
        say it withholds (they name someone private)."""
        ref = ref.strip().replace('\\', '/')
        out: set[str] = set()
        if _id_like(ref) and ref.lower().startswith('s-'):
            if normalize_id(ref) in maybe_sids:
                out.add(normalize_id(ref))
        else:
            key = _w137_key(ref)
            if key in maybe_files:
                out |= {sid for sid in maybe_sids if key in files_of([sid])}
        for path, (g, sid) in by_path.items():
            if g in groups and sid and normalize_id(sid) in maybe_sids:
                out.add(normalize_id(sid))
        return out

    seen: set[tuple[str, str]] = set()
    for ref, where, what, page_check in uses:
        groups = groups_for(ref)
        why = set().union(direct_reasons(ref), *(reasons.get(g, set()) for g in groups))
        maybe = maybe_held_sources(ref, groups)
        if not why and not maybe:
            continue
        # Now, and only now, the site's own decisions may matter.
        pages = site_pages() if (maybe or page_check is not None) else None
        if page_check is not None and not page_check(pages):
            continue
        if maybe and pages is not None and any(sid not in pages['sources'] for sid in maybe):
            why = why | {kept_off_reason}
        if why and (ref, str(where)) not in seen:
            seen.add((ref, str(where)))
            findings.append(Finding('W', 'W197', where,
                f'{what} uses the photo {ref}, which ' + ' and '.join(sorted(why)) + '. '
                'The shared site shows it there anyway, because you placed it by hand. '
                'If it should stay private, use another photo.'))

    # W199: a photo the shared site may publish shares its file name with a
    # file a withheld record lists that is not on disk. A name alone never
    # makes it that record's photo (owner decision on #622), so it ships; it
    # may be that record's photo, moved, so the owner is asked to check.
    missing_names: set[str] = set()
    for sid in kept_off_sids:
        for entry in registry.source_meta[sid].get('files') or []:
            alias = entry.get('file') if isinstance(entry, dict) else entry
            if not alias:
                continue
            try:
                on_disk = resolve_path(str(alias), registry.fha_config,
                                       registry.archive_root).exists()
            except Exception:  # noqa: BLE001 - an unresolvable entry is not on disk
                on_disk = False
            if not on_disk:
                missing_names.add(_w137_key(alias).rsplit('/', 1)[-1])
    if not missing_names:
        return
    candidates: dict[str, Path | str] = {}
    for path, (group, _sid) in by_path.items():
        held = reasons.get(group, set()) & {kept_off_reason, dna_reason}
        if (group in shipping_groups and not held
                and _w137_key(path).rsplit('/', 1)[-1] in missing_names):
            candidates.setdefault(path, _photo_finding_path(registry, path))
    for ref, where, _what, _check in uses:
        if _id_like(ref.strip()):
            continue
        groups = groups_for(ref)
        hits = [path for path, (g, _s) in by_path.items() if g in groups]
        if not hits and _w137_key(ref).rsplit('/', 1)[-1] in missing_names:
            candidates.setdefault(ref, where)
        for path in hits:
            if _w137_key(path).rsplit('/', 1)[-1] in missing_names:
                candidates.setdefault(path, _photo_finding_path(registry, path))
    for photo, where in sorted(candidates.items(), key=lambda kv: kv[0]):
        findings.append(Finding('W', 'W199', where,
            f'The photo {photo} can go on the shared site, and a private record lists a '
            'file with the same name that cannot be found. It may be that record\'s photo, '
            'moved. Check it; if it is, fix the record\'s `file:` line (or run '
            '`fha reconcile` to see same-named candidates).'))

def _photo_finding_path(registry: Registry, alias: str) -> Path | str:
    """Where a photo finding points: the file on disk when its alias
    resolves, else the catalog's alias form."""
    try:
        return resolve_path(alias, registry.fha_config, registry.archive_root)
    except Exception:  # noqa: BLE001 - an unresolvable alias still names the photo
        return alias


# ── W183, W184: documents out of their source's folder (SPEC §12.1) ─────────
#
# Someone opening the documents folder in a file browser should see where one
# record ends and the next begins. These two say when the drive no longer
# shows that, and both name the one fix, `fha reorganize`. They read the same
# rule `fha reorganize` moves by (`_lib.source_documents_layout`) from the
# `files:` lines lint already holds, so a source is named here exactly when
# reorganize would move one of its files, and nothing on disk is opened.

# Sources named in each summary warning; the rest are counted.
_SOURCE_FOLDER_EXAMPLES = 3


def _source_folder_drift(
    registry: Registry,
) -> dict[str, list[tuple[Path | None, str, list[tuple[str, str]]]]]:
    """Which sources `fha reorganize` would move files for, by warning code.

    Returns `{'W183': [...], 'W184': [...]}`, each a list of
    `(record_path, record_stem, [(alias, target_alias), ...])`, sorted by
    record stem. W183 holds a multi-file source's files loose in its own type
    folder (or at the documents root) instead of in its own folder; W184 a
    file left in another type's folder after the record's type changed, or a
    single-file source's file loose at the documents root. A source can be in
    both."""
    # Every readable record counts toward which files are shared (an id-less
    # note or a copied record listing the same scan makes it shared, and
    # reorganize then leaves it flat); only records with a usable id are named.
    records = []
    paths: dict[str, Path | None] = {
        p.stem: p for p in registry.source_paths.values()}
    for path, meta in registry.source_file_lists:
        records.append((path.stem, str(meta.get('source_type') or 'other').strip() or 'other',
                        meta.get('files') or []))
    drift: dict[str, list[tuple[Path | None, str, list[tuple[str, str]]]]] = {
        'W183': [], 'W184': []}
    for stem, layout in sorted(source_documents_layout(records).items()):
        if not layout.moves or stem not in paths:
            continue
        own_type = layout.type_folder.split('/', 1)[1]
        by_code: dict[str, list[tuple[str, str]]] = {}
        for alias, target in layout.moves:
            parts = posixpath.normpath(alias).split('/')[1:-1]
            if parts and parts[0] in DOCUMENTS_TYPE_FOLDERS and parts[0] != own_type:
                code = 'W184'     # left behind in another type's folder
            elif layout.source_folder:
                code = 'W183'     # loose beside other records' files
            else:
                code = 'W184'     # a single file loose at the documents root
            by_code.setdefault(code, []).append((alias, target))
        for code, moves in by_code.items():
            drift[code].append((paths.get(stem), stem, moves))
    return drift


def _check_source_folders(registry: Registry, findings: list[Finding]) -> None:
    """W183, W184: a source's documents are not where SPEC §12.1 files them.

    For the owner: a five-page booklet whose pages sit loose among two
    hundred other people's draft cards, or a record retyped from `other` to
    `census` whose scans stayed in `documents/other/`, is hard to find in a
    file browser. ONE warning per code, with a count and a few examples: an
    archive filed under the older flat rule can have thousands of such
    sources, and a line each would bury every other finding. Both name
    `fha reorganize`, which shows the moves before making any.
    """
    drift = _source_folder_drift(registry)
    try:
        where = resolve_path('documents', registry.fha_config, registry.archive_root)
    except Exception:
        where = registry.archive_root / 'documents'

    def examples(entries) -> str:
        shown = []
        for _path, stem, moves in entries[:_SOURCE_FOLDER_EXAMPLES]:
            alias, target = moves[0]
            more = f' and {len(moves) - 1} more' if len(moves) > 1 else ''
            shown.append(f'{stem} ({alias} -> {target}{more})')
        rest = len(entries) - len(shown)
        return '; '.join(shown) + (f'; and {rest} more source(s)' if rest > 0 else '')

    fix = ('Run `fha reorganize` to see every move it would make, then '
           '`fha reorganize --apply` to make them: only the files and the `files:` '
           'lines in those records change, and a file whose new place is taken is '
           'left alone and named.')
    entries = drift['W183']
    if entries:
        files = sum(len(m) for _p, _s, m in entries)
        findings.append(Finding('W', 'W183', where,
            f'{len(entries)} source(s) with two or more files of their own keep '
            f'{files} of them loose beside other records\' files, instead of '
            'together in a folder of their own (`documents/{type}/{slug}_{s-id}/`, '
            'SPEC §12.1), so in a file browser one record runs into the next. '
            f'For example: {examples(entries)}. {fix}'))
    entries = drift['W184']
    if entries:
        files = sum(len(m) for _p, _s, m in entries)
        findings.append(Finding('W', 'W184', where,
            f'{len(entries)} source(s) have {files} file(s) outside their record\'s '
            'type folder, usually because the record\'s source_type was changed '
            'after filing and its files stayed in the old folder (SPEC §12.1), so '
            'they are not where the record\'s type says to look. '
            f'For example: {examples(entries)}. {fix}'))


def _check_same_record_two_sites(registry: Registry, findings: list[Finding],
                                 image_unsaved: dict[str, bool]) -> None:
    """W162: two sources that are one record saved from two sites.

    The same record set often sits on Ancestry and FamilySearch under different
    collection numbers (the 1850 US census is Ancestry 8054 and FamilySearch
    1401638), and the batch downloads save a person's sources from both. Two
    copies of one record are one piece of evidence (SPEC §7): kept as two
    sources, every claim is counted twice and the copies drift apart.

    The rule: two sources from different sites whose collections are one set
    in record_collections.json (WikiTree Sourcer's map, `_lib`), whose saved
    site data shares a subject (`source_record_subjects`: whose entries they
    are, by name and, when both records give one, age, so a wife's entry
    beside her husband's, one twin's beside the other's, or a son's beside
    the father he is named for is never paired, while a source holding a
    whole page's entries pairs with a copy of any one of them), that name at least one person in common (by ID),
    with dates that agree (`_lib.one_record_two_sites`, all but the person). A source with no subject in its
    site data is never paired: a missed copy costs less than a wrong merge.
    Two sources from one site are never paired. `fha process` puts the entries
    of one page into the source that has the page (`same_image_as`), so such a
    source has several subjects and pairs with the other site's copy of any of
    them; entries the owner keeps apart (`attach_to: none`) are his choice, and
    no finding asks him to join them. A source's collection comes from the structured data it
    carries (Ancestry's record address, FamilySearch's saved site data), never
    from its title. A warning, never a fix: which copy to keep is the owner's
    call, and `fha source merge` does the folding.

    One source's site data is held at a time. `image_unsaved` is filled with
    what W124 asks of each file read (`_lib.site_data_reader`).
    """
    index = record_collection_index()
    if not index:
        return
    by_group: dict[str, list] = {}
    for sid, meta in sorted(registry.source_meta.items()):
        read = site_data_reader(registry.archive_root, registry.fha_config, image_unsaved)
        record = source_site_record(meta, read, index)
        if record is None:
            continue
        listed = meta.get('people')
        people = {
            fmt_id_display(m.group(0)) for p in (listed if isinstance(listed, list) else [listed])
            for m in ID_RE.finditer(str(p)) if m.group(1).upper() == 'P'}
        if people:
            by_group.setdefault(record.group[0], []).append((sid, record, people))
    for members in by_group.values():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if not (a[2] & b[2]) or not one_record_two_sites(a[1], b[1]):
                    continue
                title = a[1].group[1]
                first, second = sorted((a, b), key=lambda m: m[0])
                path = registry.source_paths.get(second[0], registry.archive_root / str(second[0]))
                shared = len(a[2] & b[2])
                findings.append(Finding('W', 'W162', path, (
                    f'{fmt_id_display(first[0])} ({RECORD_SITE_NAMES[first[1].site]} collection {first[1].collection}) and '
                    f'{fmt_id_display(second[0])} ({RECORD_SITE_NAMES[second[1].site]} collection {second[1].collection}) look like one '
                    f'record saved from two sites: both are the "{title}" entry for the same person (or page), '
                    f'they name {shared} {"person" if shared == 1 else "people"} in common, and their dates '
                    'agree. Compare the two. If they are one record, fold one into the other: '
                    f'`fha source merge {fmt_id_display(first[0])} {fmt_id_display(second[0])} --dry-run` '
                    'keeps the first (swap the two ids to keep the other; keep the one with the '
                    'record\'s image), then run it again without --dry-run.')))


def _check_split_volumes(registry: Registry, findings: list[Finding]) -> None:
    """W223: one volume of one book filed as several sources.

    A book is often saved a page at a time, and each page filed by itself
    counts its one author again (SPEC §14, Books; §8.5). The records of a
    volume are matched by `_lib.split_book_volumes`: the same scanned item, or
    the same title, volume and year. A warning, never a fix: only the owner
    knows whether two are one volume."""
    for group in split_book_volumes(registry.source_meta):
        meta = registry.source_meta[group[0]]
        shown = [fmt_id_display(sid) for sid in group]
        listed = ', '.join(shown[:6]) + (f' and {len(shown) - 6} more' if len(shown) > 6 else '')
        paths = [registry.source_paths.get(sid, registry.archive_root / str(sid)) for sid in group]
        # `--changed` keeps a finding by its file: the one just filed, if any.
        path = next((p for p in paths if registry.reports_on(p)), paths[0])
        findings.append(Finding('W', 'W223', path, (
            f'{len(group)} sources look like one book volume, "{without_page(str(meta.get("title") or ""))}": '
            f'{listed}. One volume is one source, or its author counts more than once. If they are '
            f'one volume, fold them together one at a time: `{fha_launcher()} source merge '
            f'{shown[0]} {shown[1]} --same-book --dry-run`, then run it again without --dry-run.')))


def _check_untranscribed_evidence(
    registry: Registry, findings: list[Finding], known_unsaved: dict[str, bool],
) -> None:
    """W124: accepted claims resting on evidence nobody has written out (#46).

    A source can be processed, have claims drafted from its pictures, reviewed
    and accepted - and the archive still holds no text of what the document
    says. The pictures are the only copy. Every later reader then reads the
    claim values instead, inheriting whatever the first pass misread, and a text
    search over the archive answers for what some earlier pass chose to write
    down while looking exactly like a search of the evidence.

    That second effect is why this is a lint rule and not just a nicety. A null
    text search on such an archive is a statement about coverage, not about the
    family, and it has already been read the other way: a surname was searched
    for, found only in one claim's value, judged invented, and struck - while it
    sat in plain handwriting on a chart in a 22-page image-only scan. The
    archive where that happened held 43 such sources carrying 135 accepted
    claims and had no way to say so.

    Read entirely from the record's own `files:` roles, never from the files
    themselves: lint does not open a PDF to ask whether it has a text layer (it
    would need an optional dependency and every source's worth of reading to
    answer a warning). A source with no files listed is not flagged - there is
    nothing to transcribe. Warning, not error: an untranscribed source is a
    normal state of research, and the fix is work, not a correction.

    A family tree exported as a GEDCOM (`.ged`) is the evidence's own words and
    never trips this (SPEC §6, #316), and neither does a source whose files are
    only saved web pages (with or without the site's data): the search reads
    the page and there is no picture to transcribe. A page or data file beside
    a record image does not clear it, and site data alone does not either -
    it is the site's reading, not a transcript - but the message names those
    files for what they are rather than calling every file a scan.

    `known_unsaved` holds the answers for site data already opened this run.
    """
    image_unsaved = unsaved_image_checker(
        registry.archive_root, registry.fha_config, known_unsaved)
    for sid, meta in sorted(registry.source_meta.items()):
        raw_files = meta.get('files') or []
        entries = [
            (str(f.get('role', '')), str(f.get('file', '')))
            for f in raw_files if isinstance(f, dict)
        ]
        if not entries or files_carry_searchable_text(entries, image_unsaved):
            continue

        accepted = [
            c for c in registry.source_claims.get(sid, [])
            if isinstance(c, dict) and str(c.get('status', '')) == 'accepted'
        ]
        if not accepted:
            continue

        path = registry.source_paths.get(sid, registry.archive_root / str(sid))
        display = fmt_id_display(sid)
        copies = sum(1 for role, f in entries if file_entry_is_searched_copy(role, f))
        if copies == len(entries) and any(
                file_entry_is_page_copy(role, f) for role, f in entries):
            # A page and its data, flagged only because the data says the
            # record's image was not saved (files_carry_searchable_text).
            kind = (f'the record\'s image was not saved when {display} was '
                    'captured, so the archive holds only the website\'s page '
                    'and its data, not the record itself. ')
            fix = ('Download the image from the site and drop it into the '
                   'capture panel, or attach it with `fha process <one of its '
                   'files> --more <the-image-file> record`; then read it and '
                   'attach what it says with `--more <your-transcript.md> '
                   'transcript`. ')
        elif copies == len(entries):
            # Only a site's data (a source with a saved page and no picture is
            # not flagged at all): the search reads it, so "scan, photograph,
            # PDF or recording" would be wrong about it.
            kind = (f'the only files of {display} are a website\'s data about '
                    'the record, with no transcript beside them. A search reads '
                    'that data, but it is the website\'s reading of the record, '
                    'not the record\'s own words. ')
            fix = ('Open the record and type out what it says, then attach it '
                   'with `fha process <one of its files> --more '
                   '<your-transcript.md> transcript`. ')
        else:
            also = (' (its saved web page or site data is searched, but it is '
                    'the website\'s copy, not a transcript)') if copies else ''
            kind = (f'the evidence of {display} is a scan, photograph, PDF or '
                    f'recording with no transcript beside it{also}. A search of '
                    'your archive cannot look inside it, so anything written in '
                    'this document reads as though it were not there. ')
            fix = ('If it is a PDF that carries its own text layer, run '
                   f'`fha source extract {display}`; otherwise read the file and '
                   'type out what it says, then attach it with `fha process '
                   '<one of its files> --more <your-transcript.md> transcript`. ')
        findings.append(Finding('W', 'W124', path,
            f'{len(accepted)} accepted claim(s) rest on evidence this archive '
            f'holds no words for: {kind}{fix}Then run `fha index` so the words '
            'become searchable.'))


# ── W209: a transcript's draft marker the site reads as damaged (#818) ──────
#
# A transcript carrying `<!-- AI-DRAFT ... -->` words the site cannot read as a
# marker is left off the record's page whole, and the only thing that said so
# was the site build, at publish time. In one archive that hid nineteen
# transcripts. The judge is `_lib.check_transcript_markers`, the one function
# the site and `fha process --more` use too, so the three cannot disagree.

def _check_transcript_markers(registry: Registry, findings: list[Finding]) -> None:
    """W209: read the files a source page prints the words of (the same ones
    the site reads: `_lib.source_text_files`) and report each whose draft
    marker is damaged, with the file and the line. W210 too: a broken
    private fence in a transcript, read the same way as in a record. W211:
    working notes outside the `## Transcriber's notes` heading."""
    records = {_path_key(p) for p in registry.source_paths.values()}
    for sid, meta in sorted(registry.source_meta.items()):
        rows = [{'path': str(f.get('file', '')), 'role': str(f.get('role', '') or '')}
                for f in (meta.get('files') or []) if isinstance(f, dict) and f.get('file')]
        for rel in source_text_files(rows).values():
            try:
                text = resolve_path(rel, registry.fha_config, registry.archive_root).read_text(
                    encoding='utf-8')
            except (OSError, UnicodeDecodeError, ValueError):
                continue     # missing or unreadable is E011's to say, not this check's
            path = resolve_path(rel, registry.fha_config, registry.archive_root)
            marks = check_transcript_markers(text)
            if marks.problem is not None:
                findings.append(Finding('W', 'W209', path,
                    f'{fmt_id_display(sid)}, {marks.problem}'))
            notes = _transcript_notes_outside_heading(text, sid)
            if notes is not None:
                findings.append(Finding('W', 'W211', path, f'{fmt_id_display(sid)}, {notes}'))
            if _path_key(path) not in records:
                records.add(_path_key(path))     # one report for a file two sources list
                _check_private_fences(text, path, findings)


# ── W211: working notes the family site would print as the record's words ───
#
# A "Transcriber's notes" heading ends a transcript's printed words (SPEC 16c,
# `_lib.split_transcript_notes`), but files written before that rule end their
# notes under other headings, and the site prints them. This points at plain
# signs, kept narrow so a record's own words are rarely named:
#   - the LAST heading of the printed words names notes about the work
#     ("Research notes", "Working notes", "Notes on the transcription"), or is
#     a bare "Notes", "Corrections" or "Editor's note" over a section holding
#     an archive id or archive-workflow words ("the archive", "agent",
#     "reviewed", "TODO", "check against", "re-read"): a document's own footnotes or a newspaper's
#     corrections box has neither, and would otherwise be named every run;
#   - an archive id (`c-`, `p-` or `s-` and ten characters) stands in the
#     printed words, other than the source's own id (a transcript's title line
#     carries it);
#   - the notes heading is not at the end: nothing of the record comes before
#     it, or a page label or page heading comes after it. The site then prints
#     little or none of the transcript (it cuts from the heading down, failing
#     closed), so lint says to move the notes.
# Text the shared copies already cut (a private fence) is not read.

_W211_HEADING_RE = re.compile(r'^[ ]{0,3}(#{1,6})[ \t]+(.*?)[ \t]*$', re.M)
_W211_NOTES_ALWAYS_RE = re.compile(
    r'(?:research|working|transcript)\s+notes?|notes?\s+on\s+the\s+transcri(?:pt|ption)')
_W211_NOTES_BARE_RE = re.compile(r'notes?|corrections?|editors?\s+notes?')
_W211_ID_RE = re.compile(r'(?<![\w-])[cps]-[0-9a-hjkmnp-tv-z]{10}(?![\w-])', re.I)
_W211_RESEARCH_WORDS_RE = re.compile(
    r'\b(?:the archive|(?:reviewed|drafted|checked|read) by (?:the |an )?agent|agent[- ]drafted|ai[- ]draft|todo|check against|re-?read)\b', re.I)
# What starts the record's words again after a misplaced notes heading: a page
# label ("[Page 2]", "[Front]") or a page heading ("## Page 2").
_W211_PAGE_START_RE = re.compile(
    r'^[ ]{0,3}(?:\[(?:page|front|back)\b[^\]\n]*\]|#{1,6}[ \t]+page\b.*)[ \t]*$', re.I | re.M)


def _transcript_notes_outside_heading(text: str, sid: str = '') -> str | None:
    """W211's sentence for a transcript, or None: `line N: ...` naming the
    first sign (a misplaced notes heading, a notes-like last section, an
    archive id) and the fix (`## Transcriber's notes`, as the last section)."""
    words, notes = split_transcript_notes(text)
    fix = ('Everything from a "## Transcriber\'s notes" heading to the end of the file stays '
           'off the family site and every shared copy, so put working notes under that '
           'heading, as the last section. If these are the record\'s own words, leave them.')
    if notes:
        at = words.count('\n') + 1
        after = _W211_PAGE_START_RE.search(notes, notes.find('\n') + 1 if '\n' in notes else len(notes))
        before = re.sub(r'<!--.*?-->', '', words, flags=re.S)
        before = _W211_HEADING_RE.sub('', before).strip()
        if after is not None or not before:
            where = (f'the record\'s words go on after it (line {at + notes.count(chr(10), 0, after.start())})'
                     if after is not None else 'nothing of the record comes before it')
            return (f'line {at}: the transcriber\'s notes heading is not at the end of the file: {where}. '
                    'The family site leaves out everything from that heading down, so it prints '
                    'little or none of this transcript. Move the notes to the end of the file.')
    fenced = private_fence_spans(words) if '<!--' in words else []

    def shown(pos: int) -> bool:
        return not any(start <= pos < end for start, end in fenced)

    def line_of(pos: int) -> int:
        return words.count('\n', 0, pos) + 1

    own = sid.lower()
    headings = [h for h in _W211_HEADING_RE.finditer(words) if shown(h.start())]
    if headings:
        last = headings[-1]
        title = last.group(2).rstrip('#').strip().rstrip(':').strip()
        plain = re.sub(r'\s+', ' ', re.sub(r"['\u2019]", '', title).lower())
        section = words[last.end():]
        evidence = (any(m.group(0).lower() != own for m in _W211_ID_RE.finditer(section))
                    or _W211_RESEARCH_WORDS_RE.search(section))
        if (_W211_NOTES_ALWAYS_RE.fullmatch(plain)
                or (_W211_NOTES_BARE_RE.fullmatch(plain) and evidence)):
            return (f'line {line_of(last.start())}: the last section, "{title}", reads like working '
                    "notes about the transcription, and the family site prints it as part of the "
                    f"record's words. {fix}")
    for found in _W211_ID_RE.finditer(words):
        if shown(found.start()) and found.group(0).lower() != own:
            return (f'line {line_of(found.start())}: an archive ID ({found.group(0)}) stands in the '
                    'words the family site prints from this transcript, which reads like a working '
                    f'note. {fix}')
    return None
# ── W212: a source dated the first year of the range in its title (#835) ────
#
# "U.S., School Catalogs, 1765-1935" filed with `source_date: 1765` is dated
# the first year of the years in its title, so the man it is about shows a record from 1765. The
# capture recipes no longer take that year (capture_recipes._common
# harvest_date, whose `_HARVEST_RANGE_RE` reads the same shapes); this finds the ones
# already filed.

_TITLE_RANGE_RE = re.compile(
    r'\b(\d{4})s?(?:\s*[-\u2013\u2014/]\s*(?:current\b|present\b|\d{4}s?\b|(?:1[3-9]|[2-9]\d)(?![\d-]))'
    r'|\s+to\s+(?:current|present|\d{4}s?)\b)', re.I)


def _check_range_start_dates(registry: Registry, findings: list[Finding]) -> None:
    """W212: `source_date` is exactly the first year of a year range in the
    source's own title. A full date ("1765-03-02") is specific and not reported;
    nor is a range in parentheses ("Birth certificate, Thomas Hartley (1850-1920)"),
    which is a life span, not the years the record covers."""
    for sid, meta in sorted(registry.source_meta.items()):
        date = str(meta.get('source_date') or '').strip().rstrip('~?%').strip()
        if not re.fullmatch(r'\d{4}', date):
            continue
        title = str(meta.get('title') or '')
        for m in _TITLE_RANGE_RE.finditer(title):
            if m.group(1) != date:
                continue
            if title[:m.start()].rstrip().endswith('(') and title[m.end():].lstrip().startswith(')'):
                continue
            # The span as EDTF, from the title's own end year: "1765-1935" ->
            # 1765/1935, "1942-45" -> 1942/1945, "1900-present" -> [1900..]
            tail = re.findall(r'\d+', m.group(0)[4:])
            end = tail[-1] if tail else ''
            if len(end) == 2:  # "1898-14" ends in 1914, "1765-35" in 1835
                end = str(int(date[:2] + end) + (100 if end < date[2:] else 0))
            span = (f'{date}/{end}' if len(end) == 4 else
                    f'[{date}..]')
            findings.append(Finding('W', 'W212', registry.source_paths.get(sid, Path(sid)),
                f'{fmt_id_display(sid)} is dated {date}, the first year of the years in its '
                f'title ("{title}"). If the record covers all those years, write the span '
                f'in `source_date:` (`{span}`). If it was made on '
                'one date of its own, put that date there.'))
            break


# ── W213: a newspaper citation without the paper, date or page (#858) ───────
#
# The citation is the one string a relative copies. A clipping captured as
# "J. Hartley Clerk, 1853. Newspapers.com. https://..." names none of what the
# capture knew: the paper (`newspaper:`), the date (`source_date:`) and the page
# its Notes record ("Page 3"). Report only: the citation is the owner's text.

# The printed page, as the capture writes it into the Notes: right after the
# date ("December 20, 1883, Page 3, via Newspapers.com"). A "page N" anywhere
# else is something else (the image's own number, "Newspapers.com page
# 5550001", another book), so it is not read.
_NOTES_PAGE_RE = re.compile(r'\b\d{4},?\s+(?:page|pg\.|p\.)\s*(\d+)\b', re.I)
_CITE_PAGE_RE = re.compile(
    r'\b(?:pages?|pp?|pg)\b\.?:?\s*(?:no\.?\s*)?\d+|(?<![\d:])\d{1,3}:\d{1,2}(?![\d:])', re.I)
_FENCED_RE = re.compile(r'```.*?```', re.S)


def _lead_the_off(name: str) -> str:
    """A paper's name for comparing: lower case, one space, no leading "The "."""
    text = ' '.join(name.split()).casefold()
    return text[4:] if text.startswith('the ') else text


def _check_newspaper_citations(registry: Registry, findings: list[Finding]) -> None:
    """W213: a `source_type: newspaper` source with a `citation:` that does not
    name its `newspaper:`, does not carry the year of its `source_date:`, or
    lacks the page its Notes give ("Page 3"). A source with no citation at all
    is not reported here; neither is one with no `newspaper:`."""
    for sid, meta in sorted(registry.source_meta.items()):
        if str(meta.get('source_type') or '').strip().lower() != 'newspaper':
            continue
        citation = ' '.join(str(meta.get('citation') or '').split())
        if not citation:
            continue
        missing: list[str] = []
        paper = newspaper_name(meta.get('newspaper'))
        if paper and _lead_the_off(paper) not in _lead_the_off(citation):
            missing.append(f'the paper ({paper})')
        year = re.match(r'\d{4}', str(meta.get('source_date') or '').strip())
        if year and year.group(0) not in citation:
            missing.append('the date')
        page = _NOTES_PAGE_RE.search(_FENCED_RE.sub('', registry.source_bodies.get(sid, '')))
        if page and not _CITE_PAGE_RE.search(citation):
            missing.append(f'the page (p. {page.group(1)}, from its Notes)')
        if missing:
            findings.append(Finding('W', 'W213', registry.source_paths.get(sid, Path(sid)),
                f'{fmt_id_display(sid)} is a newspaper clipping whose citation leaves out '
                f'{", ".join(missing)}. Write it as "Clip title," Paper, date, p. N; '
                'Newspapers.com (URL : accessed date), so what a relative copies names them.'))


# ── W137: evidence pointed at by folder path, not by its source ID (#249) ────
#
# A claim can rest on a photograph that is not a source: the interview reads
# out the inscription on the back of a print, the mining pass cites the
# interview, and the photo itself turns up later in the library - scanned,
# never processed - and its path gets pasted into the claim's notes. That path
# breaks silently the day the library is reorganised (`fha reconcile` heals
# `files:` entries, not prose), the photo's own page never connects to the
# claim, and the inscription has no record to keep its transcript or citation
# in. SPEC §8.4: evidence a claim rests on is a source, cited as [[S-…]].

# The file kinds the archive files as evidence: images, scans, PDFs, camera
# RAW, video and audio. A fixed list, not "any .xyz": research prose is full
# of dotted words that are not files - "Ancestry.com", "findagrave.com",
# "12.05.1911", "$3.25" (#253 review) - and an extension outside this list is
# never a photo or a scan this warning could help with.
_W137_EXTENSIONS = (
    *sorted(ext[1:] for ext in PHOTO_EXTENSIONS), 'pdf',
    'cr3', 'crw', 'nrw', 'srf', 'sr2', 'raf', 'pef', 'srw', 'x3f', 'raw',
    'mp4', 'm4v', 'mov', 'avi', 'mkv', 'mpg', 'mpeg', 'wmv', '3gp', 'mts', 'm2ts',
    'mp3', 'm4a', 'wav', 'flac', 'aac', 'ogg', 'oga', 'opus', 'wma', 'aif', 'aiff',
)
_W137_EXT_RE = re.compile(
    r'\.(?:' + '|'.join(_W137_EXTENSIONS) + r')(?![A-Za-z0-9])', re.I)
# Where a written path certainly ends: a line break, a colon, a quote, or a
# character no filename may hold. Spaces, commas, apostrophes, brackets and
# parentheses are all allowed - `Ada's 16th birthday.jpg`, `[1911] Ada back.jpg`.
_W137_STOP_RE = re.compile(r'[\n\r:"`<>|*?]')
_W137_MAX_TAIL = 260
# A processed documents-root file carries its S-id in its own name (SPEC §13).
_W137_SID_IN_NAME_RE = re.compile(r'_S-[0-9a-hjkmnp-tv-z]{10}\.[A-Za-z0-9]+$', re.I)
_W137_URL_RE = re.compile(r'\b[a-z][a-z0-9+.\-]*://\S+', re.I)


def _w137_key(alias_path: str) -> str:
    """One spelling for a root-relative path: forward slashes, no doubles,
    case-folded (Windows and macOS treat `Photos/A.jpg` and `photos/a.jpg` as
    one file, and a human types whichever he sees)."""
    return re.sub(r'/+', '/', str(alias_path).replace('\\', '/')).strip().strip('/').casefold()


def _w137_patterns(registry: Registry) -> list[tuple[str, re.Pattern]]:
    """One regex per asset root, matching both ways a human writes a path into
    it: root-relative (`photos/1911/ada.jpg`, the form `files:` uses) and the
    absolute folder `fha.yaml` maps it to (`D:/Family Photos/1911/ada.jpg`),
    either slash. The root-relative form needs a word boundary before it, so
    the `/photos/` inside a web address or a longer path is not read as one."""
    out = []
    for alias in ('photos', 'documents'):
        root = resolve_path(alias, registry.fha_config, registry.archive_root)
        try:
            root = root.resolve()
        except (OSError, RuntimeError):
            pass
        parts = [re.escape(part) for part in str(root).replace('\\', '/').rstrip('/').split('/')]
        absolute = r'[\\/]+'.join(parts)
        out.append((alias, re.compile(
            rf'(?:{absolute}|(?<![A-Za-z0-9_.\-/\\]){re.escape(alias)})[\\/]+(?=[^\s:"`<>|*?])',
            re.I)))
    return out


def _w137_owned_paths(registry: Registry) -> set[str]:
    """Every root-relative path some source owns: each `files:` entry, plus
    the name a renamed document had before processing (`original_filename`,
    so a note written before the rename is not reported as unowned)."""
    owned: set[str] = set()
    for meta in registry.source_meta.values():
        for entry in meta.get('files') or []:
            alias = entry.get('file') if isinstance(entry, dict) else entry
            if not alias:
                continue
            key = _w137_key(alias)
            owned.add(key)
            if isinstance(entry, dict) and entry.get('original_filename'):
                folder = key.rsplit('/', 1)[0] if '/' in key else ''
                owned.add(_w137_key(f'{folder}/{entry["original_filename"]}'))
    return owned


def _photos_with_a_source(registry: Registry) -> dict[str, str]:
    """{photo: source id} of the photos the photo catalog says carry a
    `SOURCE:` keyword; empty when there is no catalog, for lint never needs
    `fha photoindex` to have run."""
    db = registry.archive_root / '.cache' / 'photos.sqlite'
    if not db.is_file():
        return {}
    try:
        conn = sqlite3.connect(sqlite_readonly_uri(db), uri=True)
        try:
            rows = conn.execute(
                "SELECT path, source_id FROM photos WHERE source_id IS NOT NULL AND source_id != ''"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {path: normalize_id(sid) for path, sid in rows if path}


def _w137_keyworded_photos(registry: Registry) -> set[str]:
    """Photos the photo index says already carry a `SOURCE:` keyword.

    Only read when lint has found a photos-root path no `files:` entry owns.
    A photo carrying the keyword IS processed (a record that is missing is a
    different finding, W218), so it is not this warning's business.
    """
    return {_w137_key(path) for path in _photos_with_a_source(registry)}


def _check_evidence_paths(registry: Registry, findings: list[Finding]) -> None:
    """W137 (#249): a claim's `value:`/`notes:`, or a source's or person's
    prose, points at a file in the photos or documents root by its folder
    path, the file is really there, and no source owns it.

    A candidate counts only if it ends in a real media or document extension
    (`_W137_EXTENSIONS`) and - outside working-copy mode - names a file that
    exists: research prose is full of things that look like paths and are not
    ("photos/letters are scanned on Ancestry.com"), and only an existing,
    unowned file is one `fha process` can fix (#253 review).

    One pass over text already in memory: the owned-paths set is built once
    from every record's `files:` list; the only disk access is one `stat` per
    matched candidate, never a walk. "Owned" means a `files:` entry (or the pre-rename name of one),
    a documents-root filename carrying an `_S-…` ID, or - for a photo - a
    `SOURCE:` keyword the photo index has already seen. `[[S-…]]` links and
    web addresses are not paths and never match.

    Warning, not error: the claim is still a claim. The fix is to make the
    file a source - `fha process <path> --type photo` for a photo (a front
    and its back become one source) - and cite it as `[[S-…]]`.
    """
    patterns = _w137_patterns(registry)
    owned = _w137_owned_paths(registry)
    keyworded: set[str] | None = None
    reported: set[tuple[str, str, str]] = set()

    def owned_key(alias: str, key: str) -> bool:
        nonlocal keyworded
        if key in owned or _W137_SID_IN_NAME_RE.search(key):
            return True
        if alias == 'photos':
            if keyworded is None:
                keyworded = _w137_keyworded_photos(registry)
            return key in keyworded
        return False

    def scan(text, record_path: Path, where: str) -> None:
        if not text:
            return
        text = _W137_URL_RE.sub(' ', str(text))
        for alias, pattern in patterns:
            for m in pattern.finditer(text):
                rest = text[m.end():]
                stop = _W137_STOP_RE.search(rest)
                span = (rest[:stop.start()] if stop else rest)[:_W137_MAX_TAIL]
                # Every place the run could end in a real extension, shortest
                # first: `Ada.scan.jpg` reads through to `.jpg`, and `ada.jpg
                # copy.jpg` is tried as `ada.jpg` and then as the longer name.
                chosen = None
                for end_m in _W137_EXT_RE.finditer(span):
                    tail = span[:end_m.end()].strip()
                    key = _w137_key(f'{alias}/{tail}')
                    if owned_key(alias, key):
                        chosen = None
                        break
                    target = resolve_path(f'{alias}/{tail.replace(chr(92), "/")}',
                                          registry.fha_config, registry.archive_root)
                    # Only a file that is really there is one `fha process`
                    # can fix; a path to nothing is not this warning's
                    # business (#253 review). One stat per candidate - never
                    # a walk. A working copy has no originals to look at, so
                    # there the extension alone decides.
                    if registry.is_working_copy or target.is_file():
                        chosen = (tail, key, target)
                        break
                if chosen is None:
                    continue
                tail, key, target = chosen
                if (str(record_path), where, key) in reported:
                    continue
                reported.add((str(record_path), where, key))
                shown = (m.group(0) + tail).strip()
                type_flag = ' --type photo' if alias == 'photos' else ''
                findings.append(Finding('W', 'W137', record_path,
                    f'{where} points at {shown} by its folder path, but no source '
                    'record owns that file - so it is not evidence the archive can '
                    'cite, and the path breaks silently if the folder is ever '
                    f'reorganised. Make it a source: `fha process "{target}"'
                    f'{type_flag}`, then cite it here as [[S-…]] instead of the path.'))

    for sid, claims in sorted(registry.source_claims.items()):
        record_path = registry.source_paths.get(sid, registry.archive_root / str(sid))
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            cid = fmt_id_display(normalize_id(str(claim.get('id', '')))) if claim.get('id') else 'A claim'
            for field in ('value', 'notes'):
                scan(claim.get(field), record_path, f'Claim {cid} (its {field}:)')
    for sid, body in sorted(registry.source_bodies.items()):
        record_path = registry.source_paths.get(sid, registry.archive_root / str(sid))
        scan(CLAIMS_RE.sub('', body or ''), record_path, 'The source record\'s prose')
    for pid, body in sorted(registry.person_bodies.items()):
        paths = registry.person_profile_paths.get(pid) or []
        if paths:
            scan(body, paths[0], 'The person record\'s prose')


def _check_unreadable_dirs(registry: Registry, findings: list[Finding]) -> None:
    """W123: name every record folder this lint could not open.

    Without it, `fha lint` answers "0 errors" for an archive whose `people/`
    or `sources/` subtree it never listed - the most confident possible way to
    say nothing at all. The finding is a warning rather than an error because
    the archive itself is very probably fine: what failed is this machine's
    access to it, and calling a permissions change a spec violation would be
    both wrong and unfixable by editing a record. But it does move lint off
    exit 0, which is the whole point - a clean bill of health must not be
    issued over records nobody read.

    Worded for someone who has never seen a permission bit: what was skipped,
    what it means for the answer above, the two ordinary causes, and the one
    command to run afterwards.
    """
    for path in registry.unreadable_dirs:
        try:
            shown = path.relative_to(registry.archive_root).as_posix()
        except ValueError:
            shown = str(path).replace('\\', '/')
        findings.append(Finding(
            'W', 'W123', path,
            f'This folder could not be opened, so nothing filed in {shown} was '
            'checked - the rest of this report says nothing about it either way. '
            'Usually a folder whose permissions changed, or a drive or network '
            'share that is not connected. Reconnect it (or restore your access '
            'to the folder), then run `fha lint` again.'))


def _check_undecodable_files(registry: Registry, findings: list[Finding]) -> None:
    """W128: name every file this lint tried to read but could not decode as UTF-8 (#68).

    W123's twin one level down. A folder that lists fine can still hold a
    file saved in another encoding - cp1252 is what a Windows editor writes by
    default, and the accented names a genealogy archive is full of (Krakow,
    Muller, nee) are exactly the bytes that differ from UTF-8.
    `UnicodeDecodeError` is a ValueError, not an OSError, so the
    `except OSError` guard every read site in this file used to rely on never
    caught it - the read raised straight out of whichever check was running,
    and `fha lint` crashed instead of answering. Since lint is the command
    every other workflow points at to diagnose a broken archive, that left the
    human with no working diagnostic at all (the whole reason this is filed as
    #68 rather than folded quietly into whichever check hit it first).

    Every read `fha lint` performs now survives it. The plain reads go through
    `_lib.read_text_or_report`; every person and source RECORD goes through
    `_lib.read_record`, which reports the decode the same way and hands back
    `undecodable: True` so the walk skips the record instead of linting an
    empty one; and the `--format-write` / `--fix-*` write paths, which read
    exactly through `_lib.read_text_exact`, skip the file rather than
    rewriting bytes they never decoded. Each treats a bad decode as a skip -
    like a missing file always was - and records the path here (via
    `_lib.undecodable_file_recorder`, shared by every site so one file touched
    by more than one pass earns exactly one warning) instead of crashing.

    This function turns that list into the same kind of report W123 gives a
    folder: report-only, warning severity (the file is almost certainly fine -
    what is wrong is its encoding, not its content, and that is not a spec
    violation), naming what was skipped and why, and the exact fix. It never
    reads or rewrites the file itself.

    Called more than once per run, and additively (`undecodable_reported`):
    once inside `_run_lint_core`, so no caller of the core pass can lose the
    finding by not knowing to ask - `fha report` reads those findings as its
    verdict and would otherwise certify an archive clean over a file nobody
    read - and once more in `run_lint`, after `--format-check` reaches files
    the core pass never opens.

    Do NOT point the human at `fha lint` here for anything other than
    re-running it after the fix - before this fix landed, lint's own reads
    were exactly the ones that crashed, so naming lint as the way to check
    THIS problem would have sent him at a second crash (the same reasoning
    `index.py`'s parallel #66 fix used to route its own warning through a
    different channel).
    """
    for path in registry.undecodable_files:
        if path in registry.undecodable_reported:
            # Already named by an earlier call in this same run (the core pass
            # reports before `--format-check` adds to the list). One file, one
            # warning - the same contract `undecodable_file_recorder`'s
            # de-duplication keeps for one file read by two passes.
            continue
        registry.undecodable_reported.add(path)
        try:
            shown = path.relative_to(registry.archive_root).as_posix()
        except ValueError:
            shown = str(path).replace('\\', '/')
        findings.append(Finding(
            'W', 'W128', path,
            f'This file is not saved as UTF-8 text, so nothing in this report '
            f'checked {shown} - it was skipped rather than crashing the run. '
            'If it is a person or source record, anything the rest of the '
            'archive says about it may be reported as out of date here (a '
            "couple folder's bracket list, a link to this record) until it can "
            'be read. The file itself is fine and nothing about it was changed '
            '- it is only saved in an older encoding (a Windows editor '
            'defaults to one, commonly cp1252). Open it and save it again '
            'choosing UTF-8 (in Notepad: Save As, then pick UTF-8 from the '
            'Encoding menu), then run `fha lint` again.'))


def _left_by_exiftool(path: Path) -> Finding | None:
    """W219: what exiftool left beside a photo or document when it was stopped;
    None for any other file. It carries the same id, and is no page of anything."""
    photo = photo_of_exiftool_tmp(path)
    return photo and Finding('W', 'W219', path, leftover_words(photo, ''))


def _check_reverse_inventory(
    registry: Registry,
    findings: list[Finding],
    with_exif: bool,
) -> None:
    """Detect files carrying known S-ids that are absent from source inventories,
    and those carrying the S-id of a source that is not there (W218)."""
    of_no_source: dict[str, dict[str, Path]] = {}
    documents_root = _mapped_root('documents', registry)
    if documents_root.exists():
        # A set-aside source's files sit in `_set-aside/` (SPEC §12.1): not
        # the archive's documents, never an inventory finding. Only what is
        # found is kept and put in the files' order afterwards, not a list of
        # every document in the archive.
        found: list[tuple[Path, Finding]] = []
        sourceless: list[tuple[Path, str, str]] = []
        for file_path in walk_documents(documents_root):
            if not file_path.is_file():
                continue
            if left := _left_by_exiftool(file_path):
                found.append((file_path, left))
                continue
            parsed = parse_filename(file_path)
            if not parsed or parsed.get('id_type') != 'S':
                continue
            sid = normalize_id(parsed['id_str'])
            source_path = registry.source_paths.get(sid)
            alias_path = _path_to_alias(file_path, 'documents', registry)
            if not source_path:
                if alias_path and not is_template_file(file_path):
                    sourceless.append((file_path, sid, alias_path))
                continue
            if alias_path and alias_path not in registry.source_inventory.get(sid, set()):
                found.append((file_path, Finding('E', 'E011', source_path,
                    f'On-disk document carries {sid} but is absent from files: {alias_path!r}')))
        found.sort(key=lambda item: item[0])
        findings += [finding for _path, finding in found]
        for file_path, sid, alias_path in sorted(sourceless):
            of_no_source.setdefault(sid, {})[alias_path] = file_path

    _check_files_of_no_source(registry, findings, of_no_source)

    if with_exif:
        _check_embedded_source_keywords(registry, findings)


def _check_files_of_no_source(
    registry: Registry, findings: list[Finding], carried: dict[str, dict[str, Path]],
) -> None:
    """W218: a file that carries the id of a source that is not there.

    A filing that was cut short leaves one, and so does a lost record. It is in
    no list and on no page, so he thinks it was filed. `carried` holds the
    documents, by their names; the photos come from the photo catalog, so no
    photo folder is walked and no photo is read for this. An id that some record
    holds in any way, or that was set aside, is none of this check's business
    (`_lib.source_id_held`; what the registry knows of already keeps that quick).
    """
    try:
        is_ignored = photos_ignore_matcher(photos_ignore_patterns(registry.fha_config))
    except RuntimeError:
        return      # `fha photoindex` says what is wrong with that setting
    for alias, sid in _photos_with_a_source(registry).items():
        if (sid not in registry.source_paths and sid not in registry.set_aside
                and not photo_alias_is_ignored(alias, is_ignored) and not is_template_file(alias)):
            carried.setdefault(sid, {})[alias] = Path(_photo_finding_path(registry, alias))
    for sid, files in sorted(carried.items()):
        files = {alias: path for alias, path in files.items() if path.is_file()}
        if (files and sid not in registry.set_aside
                and not _retired_source_holder(sid, registry.alias_map, registry)
                and not source_id_held(registry.archive_root, sid)):
            findings.append(Finding('W', 'W218', files[min(files)], lost_source_words(sid, files)))


def _files_to_keyword_scan(alias: str, root: Path, registry: Registry):
    """Files under one asset root that E012's exiftool pass should read.

    The photos root honours `photos_ignore:` (#35) exactly as the catalog scan
    does. Without it this check reads every file in the bulk photo-service
    export the setting exists to exclude - on the motivating archive that is
    63,156 files handed to exiftool for keywords nobody filed. An ignored
    subtree is pruned unwalked rather than filtered afterwards, so the cost
    goes away rather than moving; `documents` has no such setting and walks
    whole. A malformed `photos_ignore:` prunes nothing here rather than
    guessing, and `fha photoindex` is where the human sees the parse error.
    """
    if alias == 'documents':
        # The set-aside files' keywords name the set-aside source, rightly.
        yield from (p for p in walk_documents(root) if p.is_file())
        return
    if alias != 'photos':
        yield from (p for p in root.rglob('*') if p.is_file())
        return
    try:
        patterns = photos_ignore_patterns(registry.fha_config)
    except RuntimeError:
        patterns = []
    if not patterns:
        yield from (p for p in root.rglob('*') if p.is_file())
        return
    is_ignored = photos_ignore_matcher(patterns)
    for dirpath, dirnames, filenames in os.walk(root):
        here = Path(dirpath)
        dirnames[:] = [
            d for d in dirnames
            if not is_ignored((here / d).relative_to(root).as_posix())
        ]
        for name in filenames:
            p = here / name
            if not is_ignored(p.relative_to(root).as_posix()):
                yield p


def _check_embedded_source_keywords(registry: Registry, findings: list[Finding]) -> None:
    """E012 and photo-side E011 checks using exiftool keyword reads; also runs
    W131 (documents-root stray person keyword, #112) off the SAME exiftool
    pass - `--with-exif` is already documented as slow, so a second scan
    doubling that cost to check a second thing in the same field data would
    be its own bug."""
    scan_paths: set[Path] = set()
    path_aliases: dict[Path, str] = {}
    documents_paths: set[Path] = set()

    for alias in ('documents', 'photos'):
        root = _mapped_root(alias, registry)
        if root.exists():
            for file_path in _files_to_keyword_scan(alias, root, registry):
                if left := _left_by_exiftool(file_path):
                    if alias == 'photos':       # `_check_reverse_inventory` named those of the documents
                        findings.append(left)
                    continue
                resolved = file_path.resolve()
                scan_paths.add(resolved)
                alias_path = _path_to_alias(file_path, alias, registry)
                if alias_path:
                    path_aliases[resolved] = alias_path
                if alias == 'documents':
                    documents_paths.add(resolved)

    if not scan_paths:
        return

    try:
        keyword_map, raw_keywords = _read_exif_keywords(sorted(scan_paths), documents_paths)
    except RuntimeError as e:
        findings.append(Finding('E', 'E012', registry.archive_root, str(e)))
        return

    inventory_by_alias: dict[str, str] = {}
    for sid, paths in registry.source_inventory.items():
        for alias_path in paths:
            inventory_by_alias[alias_path] = sid

    for disk_path, keyword_sids in keyword_map.items():
        if not keyword_sids:
            continue
        alias_path = path_aliases.get(disk_path)
        inventory_sid = inventory_by_alias.get(alias_path or '')
        for keyword_sid in keyword_sids:
            source_path = registry.source_paths.get(keyword_sid, registry.archive_root)
            if keyword_sid in registry.set_aside and keyword_sid not in registry.source_paths:
                # Its source was set aside (SPEC §9) and the file stayed: a
                # photo never moves, and a file a staying record lists stays.
                # Its keyword naming that source is expected, not a finding
                # (the photo catalog already ties it to nobody).
                continue
            if inventory_sid and inventory_sid != keyword_sid:
                findings.append(Finding('E', 'E012', source_path,
                    f'Embedded SOURCE {keyword_sid} disagrees with inventory source '
                    f'{inventory_sid} for {alias_path or disk_path}'))
            elif not inventory_sid and keyword_sid in registry.source_paths:
                findings.append(Finding('E', 'E011', registry.source_paths[keyword_sid],
                    f'File carries embedded SOURCE {keyword_sid} but is absent from files: '
                    f'{alias_path or disk_path}'))

    _check_stray_person_keywords(registry, findings, raw_keywords, path_aliases)


# One exiftool keyword-read invocation covers at most this many
# files - an argv-length safety limit (unrelated to the memory concern
# _read_exif_keywords fixes below), matched to the batch size this check has
# always used.
_KEYWORD_BATCH_SIZE = 50


def _run_exiftool_keyword_rows(paths: list[Path]) -> list[dict]:
    """The keywords of this BATCH of files, by one exiftool run (`_lib.read_keyword_rows`).

    A monkeypatchable seam (tests substitute canned JSON rows so `--with-exif`
    is exercised with no real exiftool binary on PATH). Batching across a whole
    scan is the CALLER's job (`_read_exif_keywords`, immediately below), which
    keeps `paths` at or under `_KEYWORD_BATCH_SIZE`. Raises RuntimeError when
    exiftool is missing or gave no answer, which `_check_embedded_source_keywords`
    turns into one E012 finding rather than crashing the whole lint run.
    """
    return read_keyword_rows(paths, command='fha lint --with-exif')


def _source_ids_in_keywords(values: list[str]) -> set[str]:
    """The `SOURCE: S-id` ids embedded among one file's raw keyword values."""
    return {
        normalize_id(m.group(1))
        for value in values
        for m in [_SOURCE_KEYWORD_RE.match(value.strip())]
        if m
    }


def _read_exif_keywords(
    paths: list[Path], documents_paths: set[Path],
) -> tuple[dict[Path, set[str]], dict[Path, list[str]]]:
    """One batched exiftool pass, reduced batch-by-batch - not accumulated
    across the whole scan before reducing (#147 review finding).

    Returns `(source_keyword_map, raw_keyword_map)`:
      - `source_keyword_map` covers EVERY scanned file (documents and photos
        alike) - just the cheap `SOURCE: S-id` extraction E011/E012 need.
      - `raw_keyword_map` covers ONLY files in `documents_paths` and keeps
        their full raw Keywords/Subject values - `_check_stray_person_keywords`
        (W131)'s own scope, and the sole reason a full value list is ever kept
        at all.

    Before this, the read (`_read_raw_keywords`) called `_run_exiftool_
    keyword_rows` ONCE over the entire scan, which itself accumulated every
    batch's JSON rows into one list before returning - so a full Keywords/
    Subject value list for every scanned file, photos included, sat in
    memory for the whole scan. On an archive with tens of thousands of
    heavily-tagged photos (the photos root has no such cap; `documents` is
    typically a small fraction of a real archive's asset count) that list can
    run to hundreds of MB, or get the process killed outright, even though a
    photo's raw keyword text is NEVER read for anything - only its SOURCE: id
    is. Batching AND reducing here, one `_KEYWORD_BATCH_SIZE`-file group at a
    time, means at most one batch's raw JSON is ever alive at once; a file
    exiftool has nothing to say about (unreadable/unsupported format) simply
    gets no entry in either map, the same tolerance the original reader had
    for a per-file exiftool error.
    """
    source_keywords: dict[Path, set[str]] = {}
    raw_keywords: dict[Path, list[str]] = {}
    for start in range(0, len(paths), _KEYWORD_BATCH_SIZE):
        batch = paths[start:start + _KEYWORD_BATCH_SIZE]
        for row in _run_exiftool_keyword_rows(batch):
            source_file = row.get('SourceFile')
            if not source_file:
                continue
            path = Path(source_file).resolve()
            values = keyword_values_from_row(row)
            sids = _source_ids_in_keywords(values)
            if sids:
                source_keywords[path] = sids
            if path in documents_paths:
                raw_keywords[path] = values
    return source_keywords, raw_keywords


def _read_source_keywords(paths: list[Path]) -> dict[Path, set[str]]:
    """Read SOURCE: S-id keywords from files using exiftool JSON output.

    Kept as its own entry point for API stability - it is the one exiftool-
    backed function this module has always exposed by this name. No file's
    raw keyword values are ever retained here (`documents_paths=frozenset()`)
    - this entry point has only ever returned the reduced SOURCE:-id view."""
    source_keywords, _raw = _read_exif_keywords(paths, frozenset())
    return source_keywords


def _check_stray_person_keywords(
    registry: Registry,
    findings: list[Finding],
    raw_keywords: dict[Path, list[str]],
    path_aliases: dict[Path, str],
) -> None:
    """W131 (#112): a documents-root asset carries an embedded keyword that
    names a KNOWN archive person absent from that source's own `people:` list.

    The motivating case: a documents-root TIFF turned up carrying an embedded
    `dc:subject` (XMP) keyword naming a person with no connection to the
    document at all - a leftover from an earlier, unrelated cataloguing pass
    (Lightroom) before the file ever entered the archive. A keyword is a
    person-association in this project (`fha photoindex` reads embedded
    keywords the same way for photos), so a stray one silently ties the
    asset to the wrong person and pollutes any desktop/photo-tool search over
    the file - and nothing in this lint ever looked, because embedded
    metadata on a documents-root file was invisible here before `--with-exif`
    grew the E011/E012 SOURCE: check this shares its one exiftool pass with.

    Scope is documents-root only (#112's own scope, and deliberately not
    widened here): a photo's person association is already a settled, richer
    system of its own - bare `P-id` keywords, `face_tags:`, `tag-person`'s
    resolution flow (SPEC §20 rule 4) - and a second, cruder "does this name
    a known person" check over the same field would either duplicate that
    machinery or disagree with it. Whether photos need an equivalent
    stray-keyword check is a real question, left for a human rather than
    folded in here silently (see the PR notes).

    A keyword only becomes a finding when it actually RESOLVES to a known
    archive person through the SAME alias map every claim `persons:`
    reference already resolves through (E004/E005, `registry.alias_map`) -
    an ordinary caption word ("farm", "reunion", a place name) resolves to
    nothing and is silently ignored, exactly like an unresolved plain-name
    reference is inert elsewhere in this linter. Only a keyword that
    unambiguously names someone in the archive, and is not itself that
    source's own `SOURCE:` marker, is compared against the source's
    `people:` list - and that list is resolved through the identical map, so
    a name-form entry (`people: ["[[Ken Smith]]"]`) and an ID-form one
    (`people: [P-...]`) are treated the same way. This compares the SAME two
    things E005 already validated on the `people:` side, not a stricter
    reading of it.

    Read entirely from the archive's own records plus the raw keyword values
    the shared exiftool pass already collected - no second read of any file.
    `raw_keywords` is already narrowed to documents-root paths by the caller
    (`_read_exif_keywords`'s `documents_paths` filter, #147 review - a
    photos-root file's raw keyword values are never retained at all, so there
    is nothing left here to accidentally scope-leak into). The alias-prefix
    check below stays anyway as a belt-and-braces guard, the same instinct as
    `claims_edit_problem`'s regression check elsewhere in this codebase.
    """
    for disk_path, keywords in raw_keywords.items():
        alias_path = path_aliases.get(disk_path)
        if not alias_path or not alias_path.startswith('documents/'):
            continue   # scope: documents-root only, see docstring

        parsed = parse_filename(disk_path)
        if not parsed or parsed.get('id_type') != 'S':
            continue   # not a processed, S-id-named document - nothing to check against
        sid = normalize_id(parsed['id_str'])
        if sid not in registry.source_paths:
            continue

        expected: set[str] = set()
        for ref in registry.source_links.get(sid, {}).get('people', []):
            resolved_ref = resolve_ref(ref, registry.alias_map)
            if resolved_ref and id_type_of(resolved_ref) == 'P':
                expected.add(resolved_ref)

        already_flagged: set[str] = set()
        for value in keywords:
            text = value.strip()
            if not text or _SOURCE_KEYWORD_RE.match(text):
                continue   # this source's own identity carrier, not a person tag
            resolved = resolve_ref(text, registry.alias_map)
            if not resolved or id_type_of(resolved) != 'P':
                continue   # not a resolvable person - ordinary caption/tag text
            if resolved in expected or resolved in already_flagged:
                continue
            already_flagged.add(resolved)
            source_path = registry.source_paths[sid]
            findings.append(Finding('W', 'W131', source_path,
                f'{alias_path} carries the embedded keyword {text!r}, which names '
                f"{_person_label(registry, resolved)} - but {fmt_id_display(sid)}'s "
                f'people: list does not include them. This usually means a leftover '
                f'tag from before the file entered the archive (a photo-cataloguing '
                f'pass, often), silently tying the document to someone it has nothing '
                f'to do with - and any photo or desktop search over the file inherits '
                f'the same wrong association. If the tag is wrong, clear it with '
                f'`{fha_launcher()} source clear-keyword {fmt_id_display(sid)} --keyword '
                f'{shell_quote(text)}`; if the person genuinely belongs on this '
                f'source, add them to its people: list instead.'))


def _question_blocks(text: str) -> list[str]:
    """Split markdown into per-heading blocks, keeping each heading with its content."""
    return re.split(r'(?=^##\s)', text, flags=re.M) if text else []


def _has_question_for(cid1: str, cid2: str, registry: Registry) -> bool:
    """
    Return True if a question block exists that references both cid1 and cid2
    within the same block. Checks questions.md and person research files.
    Requiring co-occurrence within one block avoids false passes where the two
    IDs happen to appear in separate, unrelated questions.

    The blocks are split and lowercased once per run and kept on the
    registry: re-splitting every research file for each contradicting claim
    cost tens of seconds on a large archive. The files are read in Pass 1 and
    do not change while the checks run.
    """
    all_blocks = getattr(registry, '_question_blocks_lower', None)
    if all_blocks is None:
        all_blocks = [block.lower() for block in _question_blocks(registry.questions_content)]
        for content in registry.research_content.values():
            all_blocks.extend(block.lower() for block in _question_blocks(content))
        registry._question_blocks_lower = all_blocks

    return any(cid1 in block and cid2 in block for block in all_blocks)


def _get_person_accepted_claims(pid: str, registry: Registry) -> list[dict]:
    """
    Return all accepted claims that name pid in their persons: list.

    Injects a synthetic '_source_id' key into each claim dict so that callers
    (E013 summary checks, W101 vitals checks) can identify which source a claim
    came from without a second lookup.  Claims don't carry source_id in their
    own YAML dict - it lives on the source record that contains them.
    Persons resolve via registry.alias_map, so a claim naming this person by
    `[[Name]]` counts toward their vitals/summary exactly like a bare P-id -
    and through `merged_into` (SPEC §9), so a claim still naming a record
    merged into this person counts for them too, as it does on the timeline
    the index builds; otherwise W101 would ask for a birth the survivor's
    own timeline already shows.

    The answer for every person is worked out in one pass over the claims and
    kept on the registry: E013 and W101 ask once per curated person, and a
    fresh walk of every claim for each of them was a large share of a long
    lint. Pass 2 only calls this once the alias map is built, and the claims
    do not change after Pass 1, so the kept answer stays right for the run.
    """
    by_person: dict[str, list[tuple[str, dict]]] | None = getattr(
        registry, '_accepted_claims_by_person', None)
    if by_person is None:
        survivors = _registry_merge_survivors(registry)
        by_person = {}
        for sid, claims in registry.source_claims.items():
            for claim in claims:
                if not isinstance(claim, dict) or str(claim.get('status', '')) != 'accepted':
                    continue
                named = {survivors.get(q, q) for q in _claim_person_ids(claim, registry.alias_map)}
                entry = (sid, claim)
                for q in named:
                    by_person.setdefault(q, []).append(entry)
        registry._accepted_claims_by_person = by_person
    return [{**claim, '_source_id': sid} for sid, claim in by_person.get(pid, [])]


def _check_summary_line(
    label: str,
    text: str,
    p_ids: list[str],
    s_ids: list[str],
    person_claims: list[dict],
    registry: Registry,
    profile_path: Path,
    findings: list[Finding],
    profile_pid: str = '',
    children_of: dict[str, set[str]] | None = None,
) -> None:
    """
    Verify one summary-block label segment against accepted claims (E013 / W104).
    Each [S-id] citation must have a matching accepted claim of the right type for
    this person; each [P-id] cross-link must resolve to a known person record.
    For Parents/Children, each [P-id] must also be supported by an accepted
    parent/child edge (E013), not merely exist as a record - the same derived
    edges the pedigree walks (`_build_child_edges`), so a `birth` claim whose
    `roles:` map names a child and a parent backs the line and a `negated: true`
    claim backs nothing.
    """
    # Which accepted claim types can back each summary label. Parents/Children
    # accept `birth` alongside `relationship` for the same reason the pedigree
    # does (#71): a birth register naming a child and a parent IS the parentage
    # evidence, and citing that source on the Parents line is right, not a gap.
    label_to_types = {
        'Born': ['birth', 'baptism'],
        'Died': ['death', 'burial'],
        'Married': ['marriage'],
        'Parents': ['relationship', 'birth'],
        'Children': ['relationship', 'birth'],
    }
    expected_types = label_to_types.get(label, [])

    for sid in s_ids:
        # Check that this source has an accepted claim of the right type for this person
        matching = [
            c for c in person_claims
            if normalize_id(str(c.get('_source_id', ''))) == normalize_id(sid)
            and str(c.get('type', '')) in expected_types
        ]
        if label in ('Born', 'Died', 'Married'):
            # A claim citing the right source and the right type can still be
            # a RELATIVE's vital, not this person's own (#126 reopened, #136):
            # a death claim also names the widow, a birth claim the parents,
            # and a claim naming 2+ people with no roles: map at all has not
            # said whose vital it is either. Only a claim `_lib.vital_subjects`
            # actually resolves to profile_pid backs the line - the same rule
            # `claim_is_own_vital` applies for the site/GEDCOM/WikiTree/chart
            # consumers, so a profile's own summary block can no longer accept
            # a citation those exporters would themselves reject. (Parents/
            # Children are deliberately NOT filtered here - that is a
            # parentage question, not a vital-subject one, and E013 below
            # already scopes it through `_build_children_of`.)
            matching = [
                c for c in matching
                if (subjects := _claim_vital_subjects(c, registry.alias_map)) is None
                or profile_pid in subjects
            ]
        if not matching and expected_types:
            findings.append(Finding('W', 'W104', profile_path,
                f'Summary **{label}:** cites [S-{sid.split("-", 1)[-1]}] but no accepted '
                f'{"|".join(expected_types)} claim found for that source and person'))

    # Check P-id cross-links resolve (p_ids are already normalized by _parse_summary_block)
    for ref_pid in p_ids:
        if not registry.has_person(ref_pid):
            findings.append(Finding('E', 'E004', profile_path,
                f'Summary block {label} references unknown person {ref_pid}'))

    # E013: Parents/Children cross-links must match an accepted child-of relationship
    # claim (TOOLING §E013), not merely resolve to a person record.
    if label in ('Parents', 'Children') and children_of is not None and profile_pid:
        for ref_pid in p_ids:
            if not registry.has_person(ref_pid):
                continue   # already reported as E004 above
            if label == 'Parents':
                supported = profile_pid in children_of.get(ref_pid, set())
            else:  # Children
                supported = ref_pid in children_of.get(profile_pid, set())
            if not supported:
                findings.append(Finding('E', 'E013', profile_path,
                    f'Summary **{label}:** lists {ref_pid} but no accepted parent/child '
                    f'relationship claim links them to {profile_pid}'))


def _check_generated_headers(archive_root: Path, findings: list[Finding],
                             on_decode_error=None) -> None:
    """W105: detect hand-edits below a GENERATED header.

    `on_decode_error` (see `_lib.read_text_or_report`) is the caller's
    W128 recorder: a file this rglob cannot decode as UTF-8 is skipped here
    exactly like a missing file always was, and reported once, aggregated,
    rather than crashing this sweep (#68).

    Skips people/, sources/, and notes/ (audit finding): Pass 1
    (`_walk_archive`) already reads every file in those three trees moments
    earlier in the same `_run_lint_core` call, and this function's own body
    is a deferred no-op (`pass` below - W105 has never yet actually fired),
    so re-reading them here bought nothing but doubling the archive's total
    I/O on every `fha lint`/`fha doctor` run. Everywhere else (root-level
    docs, a stray .md) is still Pass 1's blind spot, so this keeps scanning
    there.
    """
    gen_header = re.compile(r'^<!-- GENERATED', re.M)
    already_walked = (archive_root / 'people', archive_root / 'sources', archive_root / 'notes')
    for path in archive_root.rglob('*.md'):
        if '.cache' in path.parts:
            continue
        if any(path.is_relative_to(tree) for tree in already_walked):
            continue
        text = read_text_or_report(path, on_decode_error=on_decode_error)
        if text is None:
            continue
        if gen_header.search(text):
            # Existence of the header is noted; we'd need mtime vs generation
            # to detect actual hand-edits. Flag the presence for now only
            # if content after header appears to have been manually changed.
            # (Full detection requires comparing against a known-good generated state.)
            pass   # deferred: W105 requires mtime tracking


def _check_readme_age(archive_root: Path, findings: list[Finding]) -> None:
    """W108: README.md older than SPEC.md."""
    readme = archive_root / 'README.md'
    spec = archive_root / 'SPEC.md'
    if readme.exists() and spec.exists():
        if readme.stat().st_mtime < spec.stat().st_mtime:
            findings.append(Finding('W', 'W108', readme,
                'README.md older than SPEC.md - may need updating (the README rule)'))


# ── E018: agent-instruction drift ────────────────────────────────────────────

_DEPRECATED_COMMANDS = ['fha promote']

def _check_agent_drift(archive_root: Path, findings: list[Finding],
                       on_decode_error=None) -> None:
    """E018: check AGENTS.md and skills for deprecated commands.

    `on_decode_error` (see `_lib.read_text_or_report`) is the caller's W128
    recorder: an AGENTS.md that will not decode as UTF-8 is skipped exactly
    like a missing one always was (silently - E018 simply has nothing to
    check this run), and reported once, aggregated, rather than crashing
    every other lint check that runs after this one (#68).
    """
    agents_path = archive_root / 'AGENTS.md'
    if not agents_path.exists():
        return
    text = read_text_or_report(agents_path, on_decode_error=on_decode_error)
    if text is None:
        return

    for cmd in _DEPRECATED_COMMANDS:
        if cmd in text:
            findings.append(Finding('E', 'E018', agents_path,
                f'AGENTS.md references deprecated command: {cmd!r}'))

    # Check for photo-rename instructions (locked rule)
    if re.search(r'rename.*photo|photo.*rename', text, re.I):
        # Only flag if it says to rename (not the prohibition)
        pass   # too ambiguous to check textually


def _check_roots_change(archive_root: Path, fha_config: dict, findings: list[Finding]) -> None:
    """W121: a `roots:` value changed and orphaned already-filed assets (#36).

    The E011s that follow such a change name each orphan individually and
    suggest `fha reconcile`, which cannot help - nothing moved. This one
    finding names the cause (the changed value, and what it was), sits on
    fha.yaml where the fix lives, and appears at the top of the report ahead
    of the per-record fallout. Sticky until reverted or re-pointed (see
    `_lib.roots_change_orphans` for the stamp semantics).
    """
    # record=False: lint reads and reports, it does not seed the stamp - a
    # linter pointed at a fixture or a read-only checkout must not create
    # files there. `fha index` / `fha doctor` own the recording.
    for item in roots_change_orphans(archive_root, fha_config, record=False):
        findings.append(Finding('W', 'W121', archive_root / 'fha.yaml',
                                format_roots_orphan_warning(item, archive_root)))


# ── Format check ─────────────────────────────────────────────────────────────

# The formatter (SPEC Part IV "Formatter", TOOLING §3): conservative
# normalization so thousands of records read alike - the same key order, IDs
# in lowercase, `value` leading every claim, sections in their usual order,
# no stray blank lines, one final newline. It works on the text line by line
# (a YAML round-trip would drop every comment a human wrote in a header), and
# it never rewrites a word of prose: it only moves whole lines, whole keys and
# whole sections, and drops extra blank lines. Each rewritten header or
# claims block is parsed again and compared with the original; when the two
# do not read as the same data the change is abandoned and the file is left
# as it was.

# SPEC §9: the person frontmatter key order, then the Appendix A extensions.
_FRONTMATTER_KEY_ORDER_PERSONS = list(PERSON_FRONTMATTER_KEY_ORDER)
# SPEC §14: the source frontmatter key order, then the Appendix A extensions.
_FRONTMATTER_KEY_ORDER_SOURCES = list(SOURCE_FRONTMATTER_KEY_ORDER)
# SPEC §14: each `files:` entry's keys.
_FILES_KEY_ORDER = ['file', 'role', 'copy', 'is_primary', 'original_filename']
# SPEC §8.4: `value` first in every claim; the rest keep their order.
_CLAIM_KEY_ORDER = ['value']
# Frontmatter / claim fields that hold IDs (SPEC §10: written lowercase). Free
# text - titles, citations, notes, values - is never touched.
_FM_ID_FIELDS = {'id', 'aliases', 'people', 'places', 'merged_into'}
_RELATIONSHIP_ID_SUBKEYS = ('to', 'claims', 'source', 'hypothesis')
_CLAIM_ID_FIELDS = {'id', 'persons', 'roles', 'place', 'corroborates',
                    'contradicts', 'hypothesis'}
# SPEC §14 / §16: the usual `##` section order.
_SOURCE_SECTION_ORDER = ['Claims', 'Stories', 'Notes']
_PERSON_SECTION_ORDER = ['Sources', 'Biography', 'Stories', 'Research Notes',
                         'Open Questions', 'Friends & Family']

_FMT_KEY_RE = re.compile(r'([A-Za-z_][\w-]*)\s*:(?:\s|$)')
_FMT_FENCE_RE = re.compile(r'^\s*(```|~~~)')
_FMT_YAML_FENCE_RE = re.compile(r'^\s*```\s*ya?ml\s*$')
_FMT_POINTING_RE = re.compile(r'\b(above|below)\b', re.I)


def _fmt_lower_ids(line: str) -> str:
    return ID_RE.sub(lambda m: m.group(0).lower(), line)


def _fmt_segment(lines: list[str], col: int):
    """Split a block mapping whose keys sit at column `col` into
    `(entries, trailing)`: each entry is `[key, lines]` - the comment lines
    just above the key, the key line and its value lines. Blank lines between
    keys are dropped. Returns None when the text is not plainly that shape
    (a key in a form this reads by line cannot place), so nothing is moved."""
    entries: list[list] = []
    pending: list[str] = []
    cur = None
    for ln in lines:
        if not ln.strip():
            if cur is not None:
                cur[1].append(ln)
            continue
        ind = len(ln) - len(ln.lstrip(' '))
        if ind < col:
            return None
        if ind > col:
            if cur is None:
                return None
            cur[1].append(ln)
            continue
        rest = ln[col:]
        if rest.startswith('#'):
            if cur is not None:
                _fmt_strip_trailing_blanks(cur[1])
            pending.append(ln)
            cur = None
            continue
        if rest.startswith('- ') or rest == '-':
            if cur is None or pending:
                return None
            cur[1].append(ln)
            continue
        m = _FMT_KEY_RE.match(rest)
        if not m:
            return None
        if cur is not None:
            _fmt_strip_trailing_blanks(cur[1])
        cur = [m.group(1), pending + [ln]]
        pending = []
        entries.append(cur)
    if cur is not None:
        _fmt_strip_trailing_blanks(cur[1])
    keys = [e[0] for e in entries]
    if len(keys) != len(set(keys)):
        return None                       # a repeated key: YAML keeps the last
    return entries, pending


def _fmt_strip_trailing_blanks(lines: list[str]) -> None:
    while lines and not lines[-1].strip():
        lines.pop()


def _fmt_order(entries: list[list], order: list[str]) -> list[list]:
    """Known keys in `order`, then unknown keys in their own order."""
    rank = {k: i for i, k in enumerate(order)}
    known = sorted((e for e in entries if e[0] in rank), key=lambda e: rank[e[0]])
    return known + [e for e in entries if e[0] not in rank]


def _fmt_items(lines: list[str]):
    """Split a block sequence's lines into items: `(lead, items)` where each
    item is the lines from one `- ` at the sequence's column up to the next.
    Returns None when the lines do not open with an item."""
    first = next((ln for ln in lines if ln.strip()), None)
    if first is None:
        return None
    m = re.match(r'^(\s*)-(\s+|$)', first)
    if not m:
        return None
    col = len(m.group(1))
    lead: list[str] = []
    items: list[list[str]] = []
    for ln in lines:
        ind = len(ln) - len(ln.lstrip(' '))
        if ln.strip() and ind == col and re.match(r'-(\s|$)', ln[col:]):
            items.append([ln])
        elif items:
            items[-1].append(ln)
        else:
            lead.append(ln)
    return lead, items


def _fmt_reorder_item(item: list[str], order: list[str]) -> list[str] | None:
    """One sequence item (a mapping) with its keys put in `order`. None when
    it already is, or holds a comment or an inner blank line this cannot
    carry along safely."""
    trailing: list[str] = []
    body = list(item)
    while body and not body[-1].strip():
        trailing.insert(0, body.pop())
    m = re.match(r'^(\s*-\s+)(\S.*)$', body[0]) if body else None
    if not m or not _FMT_KEY_RE.match(m.group(2)):
        return None
    if any(not ln.strip() or ln.lstrip().startswith('#') for ln in body):
        return None
    dash = m.group(1)
    col = len(dash)
    seg = _fmt_segment([' ' * col + body[0][col:]] + body[1:], col)
    if seg is None or seg[1]:
        return None
    entries = seg[0]
    ordered = _fmt_order(entries, order)
    if [e[0] for e in ordered] == [e[0] for e in entries]:
        return None
    out = [ln for e in ordered for ln in e[1]]
    out[0] = dash + out[0][col:]
    return out + trailing


def _fmt_canon(value, id_fields: set[str], top: bool = True):
    """A parsed header or claims block, with the IDs of the ID fields
    lowercased - what a reformatted copy must still read as."""
    def lower(v):
        if isinstance(v, str):
            return _fmt_lower_ids(v)
        if isinstance(v, list):
            return [lower(x) for x in v]
        if isinstance(v, dict):
            return {k: lower(x) for k, x in v.items()}
        return v

    def rel(v):
        if isinstance(v, list):
            return [{k: (lower(x) if k in _RELATIONSHIP_ID_SUBKEYS else x)
                     for k, x in e.items()} if isinstance(e, dict) else e for e in v]
        return v

    if isinstance(value, list):
        return [_fmt_canon(v, id_fields, False) for v in value]
    if isinstance(value, dict):
        return {k: (lower(v) if k in id_fields else rel(v) if k == 'relationships' else v)
                for k, v in value.items()}
    return value


def _fmt_load(text: str):
    """Parse for the before/after comparison. Both sides go through the same
    parser, so libyaml's speed is safe to take directly here (the few spots
    where it reads differently from PyYAML would read the same way on both
    sides); without libyaml, or on any libyaml failure, PyYAML decides."""
    loader = getattr(yaml, 'CSafeLoader', None)
    if loader is not None:
        try:
            return yaml.load(text, Loader=loader)
        except Exception:
            pass
    return safe_load_yaml(text)


def _fmt_same_data(before: str, after: str, id_fields: set[str]) -> bool:
    try:
        a = _fmt_load(before)
        b = _fmt_load(after)
    except Exception:
        return False
    return _fmt_canon(a, id_fields) == _fmt_canon(b, id_fields)


def _fmt_frontmatter(fm: list[str], kind: str, fixes: list[str]) -> list[str]:
    """Key order, `files:` entry order and ID case in one header."""
    order = _FRONTMATTER_KEY_ORDER_SOURCES if kind == 'source' else _FRONTMATTER_KEY_ORDER_PERSONS
    seg = _fmt_segment(fm, 0)
    if seg is None:
        return fm
    entries, trailing = seg
    notes: list[str] = []
    for e in entries:
        key, lines = e
        if key in _FM_ID_FIELDS:
            new = [_fmt_lower_ids(ln) if not ln.lstrip().startswith('#') else ln for ln in lines]
        elif key == 'relationships':
            sub = re.compile(r'^\s*(?:-\s+)?(?:' + '|'.join(_RELATIONSHIP_ID_SUBKEYS) + r')\s*:')
            new = [_fmt_lower_ids(ln) if sub.match(ln) else ln for ln in lines]
        else:
            new = lines
        if new != lines:
            e[1] = new
            if 'IDs' not in notes:
                notes.append('IDs')
        if key == 'files' and kind == 'source':
            head_at = next(i for i, ln in enumerate(e[1]) if _FMT_KEY_RE.match(ln))
            parts = _fmt_items(e[1][head_at + 1:])
            if parts:
                lead, items = parts
                changed = False
                for i, item in enumerate(items):
                    reordered = _fmt_reorder_item(item, _FILES_KEY_ORDER)
                    if reordered is not None:
                        items[i] = reordered
                        changed = True
                if changed:
                    e[1] = e[1][:head_at + 1] + lead + [ln for it in items for ln in it]
                    notes.append('files')
    ordered = _fmt_order(entries, order)
    if [e[0] for e in ordered] != [e[0] for e in entries]:
        notes.append('order')
    out = [ln for e in ordered for ln in e[1]] + [ln for ln in trailing if ln.strip()]
    if out == fm:
        return fm
    if not _fmt_same_data('\n'.join(fm), '\n'.join(out), _FM_ID_FIELDS):
        return fm
    if 'order' in notes:
        fixes.append('frontmatter keys are not in the standard order')
    if 'files' in notes:
        fixes.append('files: entries do not list their keys in the standard order')
    if 'IDs' in notes:
        fixes.append('IDs in the frontmatter are written in capitals (the tools write them lowercase)')
    if not notes:
        fixes.append('blank lines inside the frontmatter')
    return out


def _fmt_claims_block(block: list[str], fixes: list[str], manual: list[str]) -> list[str]:
    """`value` first and lowercase IDs in one fenced claims block."""
    parts = _fmt_items(block)
    if parts is None:
        if any(ln.strip() for ln in block):
            manual.append('the claims block does not open with a claim (a comment or other '
                          'line comes first), so the formatter skipped it')
        return block
    lead, items = parts
    moved = ids = stuck = False
    new_items: list[list[str]] = []
    for item in items:
        reordered = _fmt_reorder_item(item, _CLAIM_KEY_ORDER)
        if reordered is not None:
            item = reordered
            moved = True
        else:
            first = re.match(r'^\s*-\s+(\S.*)$', item[0])
            if first and not first.group(1).startswith('value') and any(
                    re.match(r'^\s*value\s*:', ln) for ln in item[1:]):
                stuck = True
        m = re.match(r'^(\s*-\s+)', item[0])
        col = len(m.group(1)) if m else 2
        # Each line belongs to the claim key above it at the item's own key
        # column (a block scalar's text sits deeper, so `notes:` owns it);
        # only the lines of an ID field have their IDs lowercased.
        owner = None
        lowered = []
        for idx, ln in enumerate(item):
            ind = len(ln) - len(ln.lstrip(' '))
            if idx == 0 or (ln.strip() and ind <= col):
                km = _FMT_KEY_RE.match(ln[col:]) if ind <= col or idx == 0 else None
                owner = km.group(1) if km else None
            lowered.append(_fmt_lower_ids(ln) if owner in _CLAIM_ID_FIELDS
                           and not ln.lstrip().startswith('#') else ln)
        if lowered != item:
            ids = True
            item = lowered
        new_items.append(item)
    out = lead + [ln for it in new_items for ln in it]
    if out != block and not _fmt_same_data('\n'.join(block), '\n'.join(out), _CLAIM_ID_FIELDS):
        return block
    if moved:
        fixes.append('a claim does not open with its value: line')
    if ids and out != block:
        fixes.append('IDs in the claims are written in capitals (the tools write them lowercase)')
    if stuck:
        manual.append('a claim does not open with its value: line, and it holds a comment or '
                      'blank line, so the formatter leaves it for you to move by hand')
    return out


def _fmt_fence(ln: str, fence):
    """The fence state after line `ln`: None outside a fenced block, else
    (char, length) of the fence that opened it. A fence closes only on the
    same character, at least as long, with nothing after it (CommonMark), so
    a ```` block can hold ``` lines."""
    m = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', ln)
    if fence is None:
        if m and not (m.group(1)[0] == '`' and '`' in m.group(2)):
            return (m.group(1)[0], len(m.group(1)))
        return None
    if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= fence[1] and not m.group(2).strip():
        return None
    return fence


def _fmt_sections(body: list[str]):
    """Split a body into (preamble, sections) at `## ` headings outside
    fenced blocks. Each section is `[name, lines]`."""
    pre: list[str] = []
    sections: list[list] = []
    in_fence = None
    for ln in body:
        was = in_fence
        in_fence = _fmt_fence(ln, in_fence)
        if was is None and in_fence is None and ln.startswith('## '):
            sections.append([ln[3:].strip(), [ln]])
            continue
        (sections[-1][1] if sections else pre).append(ln)
    return pre, sections


def _fmt_balanced(lines: list[str]) -> bool:
    text = '\n'.join(lines)
    return (text.count('<!--') == text.count('-->')
            and text.count('<!-- private -->') == text.count('<!-- /private -->'))


def _fmt_section_order(body: list[str], kind: str, fixes: list[str],
                       manual: list[str]) -> list[str]:
    order = _SOURCE_SECTION_ORDER if kind == 'source' else _PERSON_SECTION_ORDER
    pre, sections = _fmt_sections(body)
    names = [s[0] for s in sections]
    known = [n for n in names if n in order]
    rank = {k: i for i, k in enumerate(order)}
    if known == sorted(known, key=rank.get):
        return body
    label = ', '.join(order)
    # Whole sections move only when nothing is in doubt: every heading is
    # one of the usual ones, or one of the owner's own that already sits
    # after all of them (it stays there, in its place at the end); no heading
    # repeats; no comment or private fence opens in one section and closes
    # in another; and no prose points "above" or "below", which a move
    # would quietly make wrong ("see Research Notes above").
    last_known = max(i for i, n in enumerate(names) if n in rank)
    safe = (len(set(names)) == len(names)
            and all(n in rank for n in names[:last_known + 1])
            and _fmt_balanced(pre) and all(_fmt_balanced(s[1]) for s in sections)
            and not any(ln.startswith('# ') for s in sections for ln in s[1])
            and not any(_FMT_POINTING_RE.search(ln) for s in sections for ln in s[1]))
    if not safe:
        manual.append(f'the ## sections are not in the usual order ({label}); the '
                      'formatter leaves them for you to move by hand, because a section '
                      'of your own among them, a repeated heading, an open comment or '
                      'a "see above/below" in the text makes moving them unsafe')
        return body
    ordered = (sorted(sections[:last_known + 1], key=lambda s: rank[s[0]])
               + sections[last_known + 1:])
    out = list(pre)
    for i, sec in enumerate(ordered):
        lines = list(sec[1])
        _fmt_strip_trailing_blanks(lines)
        if out and out[-1].strip():
            out.append('')
        out += lines
    fixes.append(f'the ## sections are not in the usual order ({label})')
    return out


def _fmt_blank_lines(body: list[str], fixes: list[str]) -> list[str]:
    """Collapse runs of blank lines to one - but only between paragraphs.
    Blank lines are content inside a fenced block, an HTML comment (an
    AI-DRAFT note, a GENERATED region and what lies between its markers) and
    indented code, so those are left exactly as written."""
    out: list[str] = []
    fence = None
    comment = False
    generated = False
    blank = 0
    changed = False
    last_text = ''
    for ln in body:
        protected = fence is not None or comment or generated
        if not ln.strip():
            blank += 1
            if (blank > 1 and not protected
                    and not last_text.startswith(('    ', '\t'))):
                changed = True
                continue
            out.append(ln)
            continue
        blank = 0
        last_text = ln
        out.append(ln)
        was_fence = fence
        fence = _fmt_fence(ln, fence)
        if was_fence is None and fence is None:
            if '<!-- GENERATED-BEGIN' in ln:
                generated = True
            if '<!-- GENERATED-END' in ln:
                generated = False
            if ln.rfind('<!--') > ln.rfind('-->'):
                comment = True
            elif comment and '-->' in ln:
                comment = False
    if changed:
        fixes.append('extra blank lines between paragraphs or sections')
    return out


def format_record_text(text: str, kind: str) -> tuple[str, list[str], list[str]]:
    """Format one record's text (LF line endings). `kind` is 'source',
    'person' (a profile) or anything else (left alone apart from the final
    newline). Returns `(new_text, fixes, manual)`: what `--format-write`
    changes, and what it reports but leaves for a human."""
    fixes: list[str] = []
    manual: list[str] = []
    if kind not in ('source', 'person'):
        return text, fixes, manual
    original = text
    bom = text.startswith('\ufeff')     # kept, the way the readers tolerate it
    if bom:
        text = text[1:]
    lines = text.split('\n')
    final_nl = text.endswith('\n')
    if final_nl:
        lines.pop()
    body_start = 0
    if lines and lines[0].rstrip() == '---':
        close = next((k for k in range(1, len(lines)) if lines[k] == '---'), None)
        header_ok = lines[0] == '---' and close is not None
        if header_ok:
            try:
                meta = _fmt_load('\n'.join(lines[1:close]))
                header_ok = meta is None or isinstance(meta, dict)
            except Exception:
                header_ok = False
        if not header_ok:
            # The tools cannot read this header, so nothing in the file is
            # touched: what looks like body may be the header's own text.
            manual.append('the frontmatter is not opened and closed by lines holding only '
                          '---, or does not read as YAML, so the formatter left this file '
                          'alone; fix the header by hand, then run --format-check again')
            return original, [], manual
        if close is not None:
            fm = lines[1:close]
            new_fm = _fmt_frontmatter(fm, kind, fixes)
            lines = ['---'] + new_fm + lines[close:]
            body_start = len(new_fm) + 2
    head, body = lines[:body_start], lines[body_start:]
    if kind == 'source':
        pre, sections = _fmt_sections(body)
        for sec in sections:
            if sec[0] != 'Claims':
                continue
            sl = sec[1]
            start = next((i for i, ln in enumerate(sl) if _FMT_YAML_FENCE_RE.match(ln)), None)
            if start is None:
                break
            end = next((i for i in range(start + 1, len(sl))
                        if re.match(r'^\s*```\s*$', sl[i])), None)
            if end is None:
                break
            sec[1] = sl[:start + 1] + _fmt_claims_block(sl[start + 1:end], fixes, manual) + sl[end:]
            break
        body = pre + [ln for s in sections for ln in s[1]]
    body = _fmt_section_order(body, kind, fixes, manual)
    body = _fmt_blank_lines(body, fixes)
    while body and not body[-1].strip():
        body.pop()
        if 'extra blank lines at the end of the file' not in fixes:
            fixes.append('extra blank lines at the end of the file')
    out = '\n'.join(head + body) + ('\n' if (final_nl or head or body) else '')
    return ('\ufeff' + out if bom else out), fixes, manual


def _fmt_kind(path: Path, archive_root: Path | None) -> str:
    """'source' for a source record, 'person' for a person profile, else ''."""
    parts = path.parts
    if archive_root is not None:
        try:
            parts = path.relative_to(archive_root).parts
        except ValueError:
            return ''
    if not parts or parts[0] not in ('sources', 'people') or is_template_file(path):
        return ''
    parsed = parse_filename(path)
    if not parsed:
        return ''
    if parts[0] == 'sources' and parsed.get('id_type') == 'S':
        return 'source'
    if parts[0] == 'people' and parsed.get('id_type') == 'P' and not parsed.get('is_companion'):
        return 'person'
    return ''


def _check_format(path: Path, findings: list[Finding], on_decode_error=None,
                  archive_root: Path | None = None) -> None:
    """Report what `--format-write` would change in one file (read-only).

    `on_decode_error` (see `_lib.read_text_or_report`) is the caller's W128
    recorder: a file `--format-check`/`--format-write` cannot decode as UTF-8
    is skipped here exactly like a missing file always was - it is simply not
    checked this run - rather than crashing the whole format pass (#68).
    """
    text = read_text_or_report(path, on_decode_error=on_decode_error)
    if text is None:
        return

    # Check final newline
    if text and not text.endswith('\n'):
        findings.append(Finding('W', 'W109', path, 'File missing final newline'))

    # Check for Windows line endings (CRLF)
    if '\r\n' in text:
        findings.append(Finding('W', 'W109', path, 'File uses CRLF line endings'))

    kind = _fmt_kind(path, archive_root)
    if kind:
        _new, fixes, manual = format_record_text(text.replace('\r\n', '\n'), kind)
        for what in fixes:
            findings.append(Finding('W', 'W109', path,
                                    f'Formatting: {what} - `fha lint --format-write` tidies it'))
        for what in manual:
            findings.append(Finding('W', 'W109', path, f'Formatting: {what}'))


def _fix_format(
    path: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
    archive_root: Path | None = None,
) -> None:
    """Apply the formatter to one file: CRLF→LF, a final newline, and - for a
    source record or person profile - `format_record_text`.

    Per the structured-result contract (run_* does not print), the per-file
    progress line goes into `progress` for `_cmd_lint` to render, and a real
    write is recorded in `changed`.  The file write itself is a side effect that
    stays here in the compute layer.
    """
    try:
        # Exact IO, not `Path.read_text`. The default read translates CRLF to LF
        # before this function ever sees it, so `.replace('\r\n', '\n')` below
        # found nothing and the CRLF half of the fix only worked by accident -
        # via the default WRITE translating back to os.linesep, which happens to
        # be LF on Linux and CRLF on Windows. That means the fix for W109 "File
        # uses CRLF line endings" did nothing on a CRLF file that already ended
        # in a newline, and on Windows converted a clean LF archive TO CRLF.
        # Reading and writing exactly makes the code do what its docstring says
        # on every platform.
        text = read_text_exact(path)
    except OSError:
        return
    except UnicodeDecodeError:
        # `--format-write` runs this immediately after `_check_format` skipped
        # the same file for the same reason (#68). Guarding only the read half
        # left `fha lint --format-write` crashing on the very file the report
        # had just learned to describe. Nothing to fix here anyway: a final
        # newline and CRLF endings are properties of text this pass cannot
        # read, and re-writing bytes it never decoded is the one thing a
        # format fixer must never do. W128 already names the file (the
        # `_check_format` call in the same loop recorded it).
        return
    fixed = text.replace('\r\n', '\n')
    kind = _fmt_kind(path, archive_root)
    if kind:
        fixed, _fixes, _manual = format_record_text(fixed, kind)
    if fixed and not fixed.endswith('\n'):
        fixed += '\n'
    if fixed != text:
        if dry_run:
            progress.append(f'Would fix formatting: {path.name}')
        else:
            write_text_exact_atomic(path, fixed)
            progress.append(f'Fixed formatting: {path.name}')
            changed.append(str(path))


# ── Main lint entry point ─────────────────────────────────────────────────────

_EVENT_SUBJECT_WORDS = {
    'birth': 'who was born', 'baptism': 'who was baptized', 'death': 'who died',
    'burial': 'who was buried', 'marriage': 'which two married',
    'divorce': 'which two divorced',
}
_EVENT_ROLE_EXAMPLE = {
    'birth': '`child: p-…` and `parent: [p-…, p-…]`',
    'baptism': '`child: p-…` and `parent: [p-…, p-…]`',
    'death': '`deceased: p-…` and, for the others, `spouse:`, `child:`, `informant:`',
    'burial': '`deceased: p-…` and, for the others, `spouse:`, `child:`, `informant:`',
    'marriage': '`spouse: [p-…, p-…]` and, for the others, `parent:` or `witness:`',
    'divorce': '`spouse: [p-…, p-…]`',
}
# The event types whose own person is `child:` or `deceased:`, where W198
# reports a `subject:` written in that person's place.
_SUBJECT_SLIP_TYPES = frozenset({'birth', 'baptism', 'death', 'burial'})
_TITLED_EVENT_WORDS = re.compile(r'obituar|death|funeral|cemetery|grave|burial|burie', re.I)


def _check_event_roles(registry: 'Registry', findings: list[Finding]) -> set[str]:
    """E021 / W147: an event claim naming two or more people must say whose
    event it is (SPEC §8.3, `_lib.event_role_gaps`); W148: a source titled
    after someone its death or burial record is not about.

    A son's death read as his father's, a bride's father read as her husband,
    a mother's obituary filed under her son's name: each is one record put on
    the wrong person, and each starts with a claim or a title that never said
    who the record is about. E021 is an error on an ACCEPTED claim - the
    archive treats it as fact; W147 is the same gap on a suggested claim,
    fixed before it is accepted (`fha claim` refuses to accept it).

    Returns the claim ids reported, so the narrower older warnings about the
    same claims (W125, W126, W132) can be folded into this one (in a narrowed
    `--changed` run, only those on the sources the report keeps)."""
    alias_map = registry.alias_map
    reported: set[str] = set()
    for sid, claims in registry.source_claims.items():
        src_path = registry.source_paths.get(sid, Path(sid))
        if not registry.reports_on(src_path):
            continue    # every finding here is on the claim's own source
        deceased_here: set[str] = set()
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            ctype = str(claim.get('type', '')).strip().lower()
            status = claim_status(claim)
            if status not in ('accepted', 'suggested'):
                continue
            pairs = resolve_claim_persons_with_roles(claim, alias_map)
            if ctype in ('death', 'burial'):
                subjects = vital_subjects(ctype, pairs)
                if subjects is None:   # one person, no roles: that person died
                    subjects = list(roles_by_person(pairs))
                deceased_here.update(subjects)
            if ctype in _SUBJECT_SLIP_TYPES:
                # W198: `subject:`, or (when nobody carries the event's own
                # role) a word outside SPEC §8.3's list such as `newborn:`,
                # on a birth, baptism, death or burial. The tools read them as
                # the event's own person (failing closed for privacy), but the
                # record should say so in the event's role. Only when everyone
                # on the claim has a role: a person left unroled is the
                # event's own by the older convention (a grandfather's burial
                # naming his granddaughter `grandchild:`), and the word on
                # someone else is then their real part, not a slip. Lint asks
                # who the event is about rather than naming a replacement.
                right = VITAL_SUBJECT_ROLES[ctype]
                by_person = roles_by_person(pairs)
                all_roled = all(by_person.values())
                nobody_own = not any(
                    right in r or any(role_near_miss(w) == right for w in r)
                    for r in by_person.values())
                slips: list[tuple[str, str]] = []
                for p, r in by_person.items():
                    word = 'subject' if 'subject' in r else next(
                        (w for w in r if nobody_own and w not in CLAIM_ROLE_WORDS
                         and role_near_miss(w) in (None, 'sibling')), None)
                    if word and not any(w in CLAIM_ROLE_WORDS for w in r if w != word):
                        slips.append((p, word))
                if slips and not nobody_own:
                    # Someone already carries the event's own role: the
                    # `subject:` beside them is extra, and asking for the role
                    # again would leave the warning standing after the fix.
                    holders = ', '.join(fmt_id_display(p) for p, r in by_person.items()
                                        if right in r)
                    extra = ', '.join(fmt_id_display(p) for p, _w in slips)
                    findings.append(Finding('W', 'W198', src_path,
                        f'Claim {claim.get("id", "?")} (type: {ctype}) already names '
                        f'{holders} as `{right}:`, and also names {extra} as `subject:`, '
                        f'the role for facts that are not events. Remove that `subject:` '
                        f'line, or replace it with the part they played on the record '
                        f'(`parent:`, `informant:`, `witness:`, ...). Until then the tools '
                        f'treat them as the one the {ctype} is about too, so a living '
                        'person\'s own date stays off shared copies.'))
                elif slips and all_roled:
                    named = ', '.join(f'{fmt_id_display(p)} as `{w}:`' for p, w in slips)
                    findings.append(Finding('W', 'W198', src_path,
                        f'Claim {claim.get("id", "?")} (type: {ctype}) names {named}, '
                        f'and nobody as `{right}:`, so it does not say whose {ctype} it '
                        f'is. Open the claim and mark the person the {ctype} is about '
                        f'with `{right}:` in its roles, keeping everyone else\'s part. '
                        'Until then the tools treat everyone named that way as the one '
                        'the record is about, so a living person\'s own date stays off '
                        'shared copies.'))
            gaps = event_role_gaps(ctype, pairs)
            if gaps is None:
                # W149: any other claim naming two or more people gives each a
                # part too (SPEC §8.3) - a warning, never a block: these make no
                # one born, dead or married, but an unroled son on his father's
                # occupation still reads as the son's job on his timeline.
                by_person = roles_by_person(pairs)
                unroled = [p for p, r in by_person.items() if not r]
                if (ctype not in VITAL_SUBJECT_ROLES and ctype != 'relationship'
                        and len(by_person) >= 2 and unroled):
                    findings.append(Finding('W', 'W149', src_path,
                        f'Claim {claim.get("id", "?")} (type: {ctype or "?"}) names '
                        f'{len(by_person)} people but gives no part to '
                        f'{", ".join(fmt_id_display(p) for p in unroled)}, so it shows on '
                        'each of their timelines as their own. Add `roles:` naming whose '
                        'fact it is as `subject: [p-…]` - everyone, if nobody is primary (a party '
                        'they all attended) - or `head:` / `household_member:` on a census, and '
                        'the others by their part.'))
                continue
            unroled, has_subject = gaps
            if not unroled and has_subject:
                continue
            cid = str(claim.get('id', '?'))
            reported.add(normalize_id(cid))
            names = ', '.join(fmt_id_display(p) for p in unroled)
            problem = (f'gives no part to {names}' if unroled else
                       f'names no one as the {VITAL_SUBJECT_ROLES[ctype]}')
            accepted = status == 'accepted'
            if accepted:
                until = ''
            elif (ctype in ('marriage', 'divorce') and len(roles_by_person(pairs)) == 2
                    and all(r in ((), ('spouse',)) for r in roles_by_person(pairs).values())):
                until = ('. Accepting it with `fha claim` records the two as the couple, unless '
                         'the archive already has them as parent and child, or brother and '
                         'sister')
            else:
                until = ', and `fha claim` will not accept it until it says'
            findings.append(Finding(
                'E' if accepted else 'W', 'E021' if accepted else 'W147', src_path,
                f'Claim {cid} (type: {ctype}) names {len(roles_by_person(pairs))} people '
                f'but {problem}, so it does not say {_EVENT_SUBJECT_WORDS[ctype]} - '
                f'this is how a record ends up on the wrong person{until}'
                '. Give everyone on it a part: `roles:` then one indented line per part, '
                f'e.g. {_EVENT_ROLE_EXAMPLE[ctype]}. '
                f'`fha claim {cid} --role {VITAL_SUBJECT_ROLES[ctype]}:p-…`, with a --role for '
                'each other part, writes it.'))
        # W148: titled after someone the record is not about.
        title = str((registry.source_meta.get(sid) or {}).get('title') or '')
        head = re.match(r'^\s*(.+?)\s+-\s+', title)
        if not (head and deceased_here and _TITLED_EVENT_WORDS.search(title)):
            continue
        titled = head.group(1).strip().lower()
        if any(str((registry.person_meta.get(d) or {}).get('name') or '').strip().lower()
               == titled for d in deceased_here):
            continue   # a father and son of one name: the title names the deceased
        people = _claim_person_ids(
            {'persons': (registry.source_meta.get(sid) or {}).get('people') or []}, alias_map)
        for pid in people:
            meta = registry.person_meta.get(pid) or {}
            if str(meta.get('name') or '').strip().lower() != titled or pid in deceased_here:
                continue
            about = ', '.join(
                str((registry.person_meta.get(d) or {}).get('name') or fmt_id_display(d))
                for d in sorted(deceased_here))
            findings.append(Finding('W', 'W148', src_path,
                f'Source {sid} is titled after {meta.get("name")}, but the death or burial '
                f'it records is {about}\'s - a reader taking the title at its word would '
                f'think {meta.get("name")} died. Index collections often file an obituary '
                f'under every name in it; title the source after the person it is about, '
                f'e.g. "{about} - obituary (indexed under {meta.get("name")})".'))
            break
    return reported


def _run_lint_core(
    archive_root: Path,
    fha_config: dict,
    with_exif: bool = False,
    scope_for=None,
    unchanged_records: '_UnchangedRecords | None' = None,
) -> tuple[list[Finding], 'Registry']:
    """Run the three core lint passes and return (findings, registry).

    Shared by run_lint (which then adds format/fix passes and prints output)
    and run_lint_silent (which just counts findings for fha doctor).  Keeping
    both entry points in sync automatically: any new core pass added here is
    reflected in both.

    `scope_for` (`--changed` only) takes the registry once the walk has read
    every record and returns the files the report will keep; the checks after
    the walk then skip the records outside it (`Registry.reports_on`). The
    caller still filters the findings to that scope, so a check that skips
    nothing is never wrong, only slower. `unchanged_records` (also
    `--changed` only) hands the walk the records of files unchanged since
    the ref instead of reading them again.
    """
    findings: list[Finding] = []
    registry = Registry(archive_root, fha_config)
    if scope_for is not None:
        registry.record_texts = {}
        registry.deferred_checks = []
    registry.unchanged_records = unchanged_records
    # E022: a set-aside cut off part way, said before anything else
    _check_unfinished_set_aside(archive_root, findings)
    _check_roots_change(archive_root, fha_config, findings)
    registry.lap('asset folder settings')
    _walk_archive(archive_root, registry, findings)
    if unchanged_records is not None:
        unchanged_records.save()
        registry.unchanged_records = None
    registry.lap('reading records (one-file checks)')
    if scope_for is not None:
        registry.report_scope = scope_for(registry)
        registry.record_texts = None
        registry.lap('finding what changed')
        # The walk's slow one-file checks, now only on the files the report
        # keeps, in the order the walk met them.
        for path, check in registry.deferred_checks:
            if registry.reports_on(path):
                check()
        registry.deferred_checks = None
        registry.lap('reading records (one-file checks)')
    _check_inbox_notes(archive_root, fha_config, findings)
    registry.lap('inbox notes files')
    _cross_file_checks(registry, findings, with_exif=with_exif)
    registry.lap('unreadable folders')
    # E021/W147 say the rule a claim breaks; W125/W126/W132, where they also
    # fire, say what that costs (an edge missing from the tree, a vital no one
    # owns). Both stay: fixing the roles clears them together.
    _check_event_roles(registry, findings)
    registry.lap('event roles')
    _check_agent_drift(archive_root, findings,
                       on_decode_error=registry.note_undecodable)
    registry.lap('AGENTS.md commands')
    # W128 (#68) is raised here, over every read the CORE pass made, so no
    # caller of `_run_lint_core` can lose it by forgetting to ask: `fha
    # report` (report.py) and `fha doctor` (`run_lint_silent`) both consume
    # these findings as their verdict, and an archive holding a file nobody
    # could read must not come back from either of them looking clean.
    # `run_lint` calls the emitter a SECOND time after its `--format-check`
    # pass, which reads more files than this function does; the emitter only
    # reports paths it has not reported yet, so that costs nothing here.
    _check_undecodable_files(registry, findings)
    registry.lap('unreadable files')
    return findings, registry


def whole_check(
    archive_root: Path, fha_config: dict, with_exif: bool = False,
) -> tuple[list[Finding], 'Registry', last_check.LastCheck]:
    """`_run_lint_core` over the whole archive, kept for the next `fha report`
    and `fha doctor` (`last_check`, TOOLING §3 "The kept check").

    `fha lint` and a check those two run themselves all come through here, so
    the kept check is always the newest one there is. What `--with-exif` adds
    (E012, W131) is not kept: the report would call those problems solved the
    next time it ran a check without them."""
    files = last_check.files_now(archive_root)
    start = time.perf_counter()
    findings, registry = _run_lint_core(archive_root, fha_config, with_exif=with_exif)
    seconds = time.perf_counter() - start
    check = last_check.made(archive_root, seconds,
                            [f for f in findings if f.code not in ('E012', 'W131')], registry)
    problem = last_check.save(archive_root, check, files)
    if problem:
        print(f'WARNING: what this check found could not be kept ({problem}), so `fha report` '
              'may show an earlier one. Close other fha commands and run `fha lint` again.',
              file=sys.stderr)
    return findings, registry, check


# What --changed runs. Its report must be what a full lint filtered to the
# same scope would print, finding for finding. It reads every record (the
# registry has to be whole), then works out the scope (`_changed_scope`) and
# skips only work whose every finding the filter would drop:
#   - one-file checks the walk defers (`_defer_or_run`): W151, W156, W157;
#   - checks whose findings all sit on the record they look at, asked only of
#     the records the report keeps (`Registry.reports_on`): the claim loop in
#     `_cross_file_checks` (E004, E005, E009, W109, W118, W125, W126, W132,
#     W133, W135, W159), event roles (E021, W147, W148, W149, W198), W172,
#     the curated-profile checks (E004/E013/W104 summary lines, W101, W130),
#     W155, W160, W161, W173, and W107 on claims naming a merged person;
#   - W115 for kept people only, and W116 for every block naming one.
# Everything else runs in full: checks that weigh the whole archive at once
# (duplicate IDs, which file is seen first; name clashes; the first three
# sites of a broken link; the date and family rules in `_lib`; corroboration
# clusters; numbering, brackets and stubs on the direct line), and every
# finding `_ALWAYS_KEPT_WITH_CHANGED` names. Person and source files git
# says are unchanged since the ref are not read again (`_UnchangedRecords`).
# The final filter still runs, so a check that skips nothing is never wrong.
# tests/test_lint_changed_equivalence.py holds the two reports equal.

# Findings `--changed` always keeps, whatever changed. Each one depends on
# something git cannot see as changed, so no edited file would bring it in:
#   W123, W128  lint could not read a folder or a file; a narrowed report
#               must still say so, or it reads as clean over unread records.
#   E011        a `files:` entry against the scans and photos on disk, which
#               an archive keeps out of git (a deleted or moved scan).
#   E012, W131  keywords embedded in those files (`--with-exif`).
#   W137        prose naming a file that is really on disk and unowned.
# And the three about the owner's own site pages (W220-W222), which any change
# can cause: a page's HTML, its entry in pages.yaml, or a record somewhere
# else marked private. There are few of them, and he has to hear of a private
# name on a shared page from the check he runs after editing it.
_ALWAYS_KEPT_WITH_CHANGED = frozenset(
    {'W123', 'W128', 'E011', 'E012', 'W131', 'W137', 'W204', 'W205', 'W220', 'W221', 'W222'})

# Files that hold no record but that records anywhere depend on: a change to
# one can change findings on records git does not see as changed (a mistyped
# roots: path, a place taken out of the registry), so `--changed` reports the
# whole archive when one of them changed.
_WHOLE_ARCHIVE_FILES = (
    ('fha.yaml', 'a settings change can affect every record'),
    ('places/places.yaml', 'records anywhere can name its places'),
)


def _git_changed_files(
    archive_root: Path, ref: str,
) -> tuple[list[Path] | None, str, dict[Path, str]]:
    """The files under the archive that differ from git `ref`, plus new ones.

    Returns (paths, '', old texts) or, when git cannot answer, (None, a
    one-line note saying why and that the whole archive was checked instead,
    {}). "Changed" means anything `git diff REF` lists (staged or not,
    deleted files included, since a deleted record can break links elsewhere)
    and every untracked file git does not ignore. Renames count as a delete
    and an add, so both names are checked. Paths come back absolute.

    The old texts are each changed record file as it stood at `ref`
    (`_texts_at_ref`), so the scope can follow the IDs an edit removed: a
    deleted question block leaves its contradiction unrecorded, and the
    claims it named are where that shows.

    A ref that starts with `-` is refused rather than handed to git, where it
    would read as an option."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(['git', '-C', str(archive_root), *args],
                              capture_output=True, text=True,
                              encoding='utf-8', errors='replace')

    full = 'This run checked the whole archive instead.'
    try:
        top = git('rev-parse', '--show-toplevel')
    except OSError:
        return None, f'--changed needs git, which is not installed here. {full}', {}
    if top.returncode != 0:
        return None, (f'--changed needs git, and this archive is not kept in a git '
                      f'repository. {full}'), {}
    if ref.startswith('-') or git('rev-parse', '--verify', '--quiet',
                                   f'{ref}^{{commit}}').returncode != 0:
        return None, (f'git has no commit called {ref!r} (check the spelling, or '
                      f'make a first commit). {full}'), {}
    # .cache/ is the tools' own scratch space (the index, the heavy-run lock
    # this very run holds), never a record, even where .gitignore misses it.
    own = ':(exclude).cache'
    diff = git('diff', '--name-only', '--no-renames', '-z', ref, '--', '.', own)
    new = git('ls-files', '--others', '--exclude-standard', '--full-name', '-z', '--', '.', own)
    if diff.returncode != 0 or new.returncode != 0:
        return None, f'git could not list the changed files. {full}', {}
    toplevel = Path(top.stdout.strip())
    tracked = [n for n in diff.stdout.split('\0') if n]
    names = tracked + [n for n in new.stdout.split('\0') if n]
    old = _texts_at_ref(archive_root, ref, tracked)
    return ([toplevel / n for n in dict.fromkeys(names)], '',
            {toplevel / n: text for n, text in old.items()})


def _texts_at_ref(archive_root: Path, ref: str, names: list[str]) -> dict[str, str]:
    """The text each named record file had at `ref`, read in one git call.

    Only `.md` and `.yaml` files are asked for (the files that carry IDs),
    through a single `git cat-file --batch`, so following removed IDs costs
    one process however many files changed. A file new since `ref` has no
    old text and is left out. Names are relative to the repository's top
    folder, as `git diff` gives them. Any git trouble gives an empty answer:
    the scope then follows the current text only, as it did before."""
    wanted = [n for n in names
              if n.lower().endswith(('.md', '.yaml', '.yml')) and '\n' not in n]
    if not wanted:
        return {}
    request = ''.join(f'{ref}:{n}\n' for n in wanted).encode('utf-8')
    try:
        proc = subprocess.run(['git', '-C', str(archive_root), 'cat-file', '--batch'],
                              input=request, capture_output=True)
    except OSError:
        return {}
    if proc.returncode != 0:
        return {}
    out, pos, texts = proc.stdout, 0, {}
    try:
        for name in wanted:
            end = out.index(b'\n', pos)
            header = out[pos:end].split()
            pos = end + 1
            if len(header) == 3 and header[1] == b'blob':
                size = int(header[2])
                texts[name] = out[pos:pos + size].decode('utf-8', errors='replace')
                pos += size + 1
    except (ValueError, IndexError):
        return texts
    return texts


class _UnchangedRecords:
    """The records `--changed` need not read again: each person or source
    file git says is unchanged since the ref, kept as it was read once.

    A narrowed run still needs every record in the registry (the checks that
    look across records must see them all), but reading and parsing 12,000
    files is most of what a lint costs. A file git says is unchanged since the
    ref holds the text of its blob at the ref, so its record is kept in
    `.cache/lint-unchanged-records.bin` under (path, blob id), with the
    file's size and modification time when it was read, and reused only
    while all four match. The size and time catch what git does not report:
    a file edited while the run read it, or one git was told not to watch
    (`git update-index --assume-unchanged`, skip-worktree). A file that
    changed, is new or is not in git is always read from disk, and so is one
    that did not read cleanly: a record with any parse error (a file a virus
    scanner or a sync tool held locked reads as empty, with an E010) or one
    that would not decode (its W128 needs the read) is never kept.

    Entries for texts no longer at the ref are kept until they are a quarter
    of the file, so an edit, or a run with nothing new to keep, does not
    write the file again (on a synced archive folder that is 100 MB uploaded
    for nothing); a commit, which changes blobs, does. A temporary file left
    by a run stopped part-way through saving is removed by a later save once
    it is an hour old.

    The cache holds the records as `marshal` bytes (plain values only, and
    loading it runs no code); a record holding anything else (a date as a
    mapping key, say) is read from disk every time. Any trouble reading or
    writing the cache file only means reading the records from disk."""

    FILE = '.cache/lint-unchanged-records.bin'
    _VERSION = 2
    _STALE_SHARE = 0.25          # rewrite once this share of entries is unused
    _TEMP_AGE_SECONDS = 3600     # a temp file older than this was left behind

    def __init__(self, archive_root: Path, ref: str, changed_files: list[Path]):
        self.path = archive_root / self.FILE
        self.blobs = _git_blobs_at(archive_root, ref)
        for p in changed_files:
            self.blobs.pop(_path_key(p), None)
        # key -> (size, mtime_ns, marshal bytes of the record)
        self.old: dict[str, tuple[int, int, bytes]] = {}
        self.used: set[str] = set()
        self.added: dict[str, tuple[int, int, bytes]] = {}
        if not self.blobs:
            return
        try:
            with open(self.path, 'rb') as fh:
                stored = marshal.load(fh)
            if (isinstance(stored, tuple) and len(stored) == 2
                    and stored[0] == (self._VERSION, sys.version_info[:2])
                    and isinstance(stored[1], dict)):
                self.old = stored[1]
        except (OSError, EOFError, ValueError, TypeError):
            self.old = {}

    @staticmethod
    def _stamp(path: Path) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    def read(self, path: Path, on_decode_error) -> dict:
        """`read_record(path)`, from the cache when the file is unchanged."""
        blob = self.blobs.get(_path_key(path))
        key = f'{blob}\0{path}' if blob else None
        stamp = self._stamp(path) if key is not None else None
        if stamp is not None:
            entry = self.old.get(key)
            if (isinstance(entry, tuple) and len(entry) == 3
                    and (entry[0], entry[1]) == stamp):
                try:
                    rec = marshal.loads(entry[2])
                except (EOFError, ValueError, TypeError):
                    rec = None
                if isinstance(rec, dict):
                    self.used.add(key)
                    return rec
        rec = read_record(path, on_decode_error=on_decode_error)
        if (stamp is not None and not rec.get('undecodable') and not rec.get('parse_errors')
                and self._stamp(path) == stamp):
            try:
                self.added[key] = (*stamp, marshal.dumps(rec))
            except ValueError:
                pass    # holds a value marshal cannot keep: read it each time
        return rec

    def save(self) -> None:
        """Keep this run's records for the next run. Nothing is written when
        nothing new was read cleanly; entries this run did not use are kept
        until they are a quarter of the file."""
        if not self.path.parent.is_dir():
            return
        self._remove_left_temp_files()
        if not self.added:
            return
        unused = [k for k in self.old if k not in self.used and k not in self.added]
        total = len(self.old) + len(self.added)
        kept = dict(self.old)
        if len(unused) > self._STALE_SHARE * total:
            for k in unused:
                del kept[k]
        kept.update(self.added)
        tmp = self.path.with_name(self.path.name + f'.{os.getpid()}.tmp')
        try:
            with open(tmp, 'wb') as fh:
                marshal.dump(((self._VERSION, sys.version_info[:2]), kept), fh)
            os.replace(tmp, self.path)
        except OSError:
            with contextlib.suppress(OSError):
                tmp.unlink()

    def _remove_left_temp_files(self) -> None:
        """A run stopped while saving leaves its temporary file behind
        (about as big as the cache). Remove any over an hour old: a save
        takes seconds, so none of those is still being written."""
        cutoff = time.time() - self._TEMP_AGE_SECONDS
        for left in self.path.parent.glob(self.path.name + '.*.tmp'):
            with contextlib.suppress(OSError):
                if left.stat().st_mtime < cutoff:
                    left.unlink()


def _git_blobs_at(archive_root: Path, ref: str) -> dict[str, str]:
    """{`_path_key` of each person and source file at `ref`: its blob id},
    from one `git ls-tree`. Empty on any trouble, so nothing is reused."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(['git', '-C', str(archive_root), *args],
                              capture_output=True, text=True,
                              encoding='utf-8', errors='replace')
    try:
        top = git('rev-parse', '--show-toplevel')
        listing = git('ls-tree', '-r', '-z', '--full-name', ref, '--', 'people', 'sources')
    except OSError:
        return {}
    if top.returncode != 0 or listing.returncode != 0:
        return {}
    toplevel = Path(top.stdout.strip())
    blobs: dict[str, str] = {}
    for entry in listing.stdout.split('\0'):
        head, _tab, name = entry.partition('\t')
        parts = head.split()
        # A plain file only: a symbolic link's blob is the link, not the
        # text read through it.
        if (len(parts) == 3 and parts[0] in ('100644', '100755') and parts[1] == 'blob'
                and name.lower().endswith('.md')):
            blobs[_path_key(toplevel / name)] = parts[2]
    return blobs


def _path_key(path: Path | str) -> str:
    """One spelling of a path for comparing: absolute, and case-folded where
    the file system ignores case (Windows)."""
    return os.path.normcase(os.path.abspath(str(path)))


def _changed_scope(archive_root: Path, registry: Registry,
                   changed_files: list[Path],
                   old_texts: dict[Path, str] | None = None) -> set[str]:
    """The files `--changed` reports on, as `_path_key` spellings.

    That is the changed files themselves, the files of every record their text
    names by ID (a person a changed source's claim names, say), and every
    record file whose text names a record the changed files hold (the sources
    whose claims name a changed person, say). A deleted file's ID is read
    from its name, so the records still linking to it are reported. An ID the
    edit removed (in `old_texts`, the files as they stood at the ref, but no
    longer in them) is followed both ways too: deleting a question block
    brings in the claims it named, and deleting a claim brings in the records
    still naming it. Links are
    found by ID; a link written only as a name (`[[Ada Hartley]]`) is not
    followed, which is one reason a full lint stays the check before a
    release.

    The reverse search looks through every record's text. When the walk kept
    the texts it read (`Registry.record_texts`, a narrowed run) they are used
    instead of reading each file again, and a file is tested with one search
    for the held IDs rather than by listing every ID in it."""
    scope = {_path_key(p) for p in changed_files}
    kept = registry.record_texts or {}

    def text_of(path: Path) -> tuple[str, ...]:
        # The walk's frontmatter and body hold every ID the whole file does:
        # the fence lines between them hold none, and an ID cannot run
        # across them, so searching the parts finds what searching the file
        # finds. A file the walk did not read (a template, one that would
        # not decode) is read here as before.
        parts = kept.get(str(path))
        if parts is not None:
            return parts
        try:
            return (path.read_text(encoding='utf-8', errors='replace'),)
        except OSError:
            return ()

    def ids_in(path: Path) -> set[str]:
        return {normalize_id(m.group(0)) for text in text_of(path)
                for m in ID_RE.finditer(text)}

    # Records the changed files hold.
    held: set[str] = set()
    for path in changed_files:
        parsed = parse_filename(path)
        if parsed:
            held.add(normalize_id(parsed['id_str']))
    for table in (registry.person_profile_paths, registry.person_companion_paths):
        for pid, paths in table.items():
            if any(_path_key(p) in scope for p in paths):
                held.add(pid)
    for sid, path in registry.source_paths.items():
        if _path_key(path) in scope:
            held.add(sid)
            for claim in registry.source_claims.get(sid, []):
                if isinstance(claim, dict) and claim.get('id'):
                    held.add(normalize_id(str(claim['id'])))

    # Records the changed files name, now or (for an ID the edit removed)
    # at the ref: add the files that hold them.
    named: set[str] = set()
    for path in changed_files:
        now = ids_in(path) if path.is_file() else set()
        named |= now
        old = (old_texts or {}).get(path)
        if old:
            removed = {normalize_id(m.group(0)) for m in ID_RE.finditer(old)} - now
            named |= removed
            held |= removed
    places_path = archive_root / 'places' / 'places.yaml'
    for rid in named:
        for p in (registry.person_profile_paths.get(rid, [])
                  + registry.person_companion_paths.get(rid, [])):
            scope.add(_path_key(p))
        sid = registry.claim_ids.get(rid, rid)
        if sid in registry.source_paths:
            scope.add(_path_key(registry.source_paths[sid]))
        if rid in registry.place_ids:
            scope.add(_path_key(places_path))

    # Record files that name what the changed files hold.
    # Only an ID written the way ID_RE reads one can be found in a text, so
    # the search is for those of the held IDs. It is a quick first look for
    # a dash and one of their ten-character tails (a search that starts at a
    # plain `-` runs many times faster than one for the whole ID): a file it
    # finds is confirmed with ID_RE itself, as before.
    findable = sorted({h[2:] for h in held if ID_RE.fullmatch(h)})
    if findable:
        names_held = re.compile('-(?:' + '|'.join(map(re.escape, findable)) + ')', re.I)
        on_error = unreadable_dir_recorder([])
        for folder in ('people', 'sources', 'notes'):
            root = archive_root / folder
            if not root.is_dir():
                continue
            for path in walk_files(root, suffix='.md', on_error=on_error):
                if (any(names_held.search(text) for text in text_of(path))
                        and ids_in(path) & held):
                    scope.add(_path_key(path))
    return scope


def _in_changed_scope(path: Path | str, archive_root: Path, scope: set[str]) -> bool:
    """Whether `--changed` keeps a finding on `path`.

    A finding on a record file is kept when the file is in scope, and one on
    a folder of records (a couple folder's bracket list, say) when the folder
    holds a file in scope. Findings about the archive as a whole (fha.yaml,
    places.yaml, AGENTS.md) are always kept: there are few of them and any
    change can cause one."""
    key = _path_key(path)
    for folder in ('people', 'sources', 'notes'):
        top = _path_key(archive_root / folder)
        if key == top or key.startswith(top + os.sep):
            if key in scope:
                return True
            return any(k.startswith(key + os.sep) for k in scope)
    return True


def run_lint(
    archive_root: Path,
    fha_config: dict,
    with_exif: bool = False,
    format_check: bool = False,
    format_write: bool = False,
    dry_run: bool = False,
    mint_stubs: bool = False,
    spawn_questions: bool = False,
    fix_claims_fence: bool = False,
    fix_ids: bool = False,
    fix_reciprocal: bool = False,
    fix_applied: bool = False,
    fix_duplicates: bool = False,
    fix_surnames: bool = False,
    fix_aliases: bool = False,
    spec_root: Path | None = None,  # TODO: use for TOOLING §3 spec-drift checks (E018 expansion)
    changed_ref: str | None = None,
    narrow_checks: bool = True,
) -> Result:
    """
    Run all lint checks against archive_root and return a structured `Result`.

    With `changed_ref` (`--changed`), every record is still read, because the
    cross-record checks need every record to be right, but the report keeps
    only the findings on files changed since that git ref (plus new files)
    and on the records those files link to or are linked from
    (`_changed_scope`), plus every finding about the scans and photos on disk
    that git does not track (`_ALWAYS_KEPT_WITH_CHANGED`). The slow checks
    skip the records outside that scope (see "What --changed runs" above
    `_git_changed_files`); `narrow_checks=False` runs every check in full and
    only filters, the reference the equivalence tests compare against. The
    needs-sourcing worklist, which is about the whole archive, is left out.
    When fha.yaml or places.yaml changed (`_WHOLE_ARCHIVE_FILES`), outside a
    git repository, or for a ref git does not know, the full report is
    returned with a note saying why.

    The reference implementation of the structured-result contract (_lib.py): this
    function computes findings and performs the mutating fix modes (their file
    writes are side effects that belong in the compute layer), but it does NOT
    print the human report - `_cmd_lint` renders that from the returned Result.
    Report-only by default; mutating fix modes require explicit flags and respect
    --dry-run. Never modifies original source files or photos.

    The Result carries:
      - messages: every finding, folded into Message form (severity → level).
      - data.n_errors / data.n_warnings: the counts the summary line needs.
      - data.progress: the per-operation lines fix modes emit, in order, for
        `_cmd_lint` to print ahead of the findings report.
      - data.config_missing: set when there is no fha.yaml (a special early case
        whose output `_cmd_lint` renders differently - compact JSON, absolute path).
      - changed: files actually created/written by the fix modes (empty on dry-run).
      - data.timings: [(check family, seconds)] in the order they ran, for
        `--timings`.
      - data.changed_note: the one line `--changed` prints above the report
        (what it checked, or why it checked everything); None without it.
    """
    # Check that archive root looks right
    if not (archive_root / 'fha.yaml').exists():
        msg = f'No fha.yaml found at {archive_root} - is this an archive root?'
        result = Result(
            ok=False,
            exit_code=EXIT_ERRORS,
            data={'config_missing': True, 'message': msg,
                  'n_errors': 1, 'n_warnings': 0, 'progress': []},
        )
        result.add('error', msg, code='E010', path=archive_root)
        return result

    # --changed: what changed is asked of git before any check runs, so the
    # checks can skip the records the report will not keep. Only a plain
    # report narrows them: a fix mode works on the whole archive from what
    # the checks collected, and a format pass reads every file anyway.
    changed_files: list[Path] | None = None
    why_not, old_texts, whole = '', {}, None
    if changed_ref is not None:
        changed_files, why_not, old_texts = _git_changed_files(archive_root, changed_ref)
        changed_keys = {_path_key(p) for p in changed_files or []}
        whole = next(((name, why) for name, why in _WHOLE_ARCHIVE_FILES
                      if _path_key(archive_root / name) in changed_keys), None)
    fixing = (format_check or format_write or mint_stubs or spawn_questions
              or fix_claims_fence or fix_ids or fix_reciprocal or fix_applied
              or fix_duplicates or fix_surnames or fix_aliases)
    scope: set[str] | None = None

    def scope_for(reg: Registry) -> set[str]:
        nonlocal scope
        scope = _changed_scope(archive_root, reg, changed_files, old_texts)
        return scope

    narrowing = (changed_files is not None and not whole and narrow_checks
                 and not fixing)
    if narrowing or dry_run:   # part of a check, or a run that writes nothing
        findings, registry = _run_lint_core(
            archive_root, fha_config, with_exif=with_exif,
            scope_for=scope_for if narrowing else None,
            unchanged_records=(_UnchangedRecords(archive_root, changed_ref, changed_files)
                               if narrowing else None))
    else:
        findings, registry, _check = whole_check(archive_root, fha_config, with_exif)

    progress: list[str] = []
    changed: list[str] = []
    wc_note: str | None = None
    if registry.is_working_copy:
        n_inventoried = sum(len(v) for v in registry.source_inventory.values())
        wc_note = (
            f'[working copy] {n_inventoried} asset file(s) assumed present on the main'
            ' machine - E011/E012 asset-on-disk checks skipped'
        )

    # Format checks / fixes
    if format_check or format_write:
        on_decode_error = registry.note_undecodable
        set_aside_dir = archive_root / SET_ASIDE_DIR
        for path in archive_root.rglob('*.md'):
            # `set-aside/` holds records the owner set aside (SPEC §9): kept
            # exactly as they left, so neither --format-check nor
            # --format-write reads them.
            if path.is_relative_to(set_aside_dir) or DOCUMENTS_SET_ASIDE_DIR in path.parts:
                continue
            if '.cache' not in path.parts and not is_template_file(path):
                _check_format(path, findings, on_decode_error=on_decode_error,
                              archive_root=archive_root)
                if format_write:
                    _fix_format(path, progress, changed, dry_run=dry_run,
                                archive_root=archive_root)
        registry.lap('formatting')

    # Fix modes (each respects --dry-run via its own parameter)
    if mint_stubs:
        _fix_mint_stubs(registry, archive_root, progress, changed, dry_run=dry_run)
    if spawn_questions:
        _fix_spawn_questions(registry, findings, archive_root, progress, changed, dry_run=dry_run)
    if fix_claims_fence:
        _fix_claims_fence(registry, archive_root, progress, changed, dry_run=dry_run)
    if fix_ids:
        # Records first, then their claims: an id-less source's claims never
        # reached the registry (Pass 1 stops before parsing them without an
        # S-id), so the claim half re-reads the just-completed files.
        minted_sources = _fix_mint_ids(registry, archive_root, progress, changed, dry_run=dry_run)
        _fix_mint_claim_ids(registry, archive_root, progress, changed, dry_run=dry_run,
                            extra_source_paths=minted_sources)
    if fix_reciprocal:
        _fix_reciprocal(registry, archive_root, progress, changed, dry_run=dry_run)
    if fix_applied:
        # After --fix-reciprocal: a mirror it just wrote that is also a
        # missing entry here reads as already there, not as a second entry.
        _fix_applied(registry, archive_root, progress, changed, dry_run=dry_run)
    if fix_duplicates:
        _fix_duplicates(registry, archive_root, progress, changed, dry_run=dry_run)
    if fix_surnames:
        _fix_surnames(registry, archive_root, progress, changed, dry_run=dry_run)
    if fix_aliases:
        _fix_aliases(registry, archive_root, progress, changed, dry_run=dry_run)
    if (mint_stubs or spawn_questions or fix_claims_fence or fix_ids or fix_reciprocal
            or fix_applied or fix_duplicates or fix_surnames or fix_aliases):
        registry.lap('fixes')

    # W128: files this run could not decode as UTF-8 (#68). `_run_lint_core`
    # already reported the ones ITS passes hit; this second call picks up the
    # files only `--format-check`/`--format-write` above reached, which read
    # more of the tree than the core pass does. The emitter tracks what it has
    # already named, so nothing is reported twice. Last of the two "read less
    # than the archive holds" caveats (see W123 above).
    _check_undecodable_files(registry, findings)
    registry.lap('unreadable files')

    # --changed: keep the findings about what changed and its neighbours.
    changed_note: str | None = None
    scoped = False
    idless_records = registry.idless_records
    if changed_ref is not None:
        if fixing:
            # A fix or format pass may have just written files: ask git again,
            # so they count as changed.
            changed_files, why_not, old_texts = _git_changed_files(archive_root, changed_ref)
            changed_keys = {_path_key(p) for p in changed_files or []}
            whole = next(((name, why) for name, why in _WHOLE_ARCHIVE_FILES
                          if _path_key(archive_root / name) in changed_keys), None)
        if changed_files is None:
            changed_note = why_not
        elif whole:
            changed_note = (f'{whole[0]} has changed since {changed_ref}, and {whole[1]}, '
                            'so this run reports the whole archive.')
        else:
            scoped = True
            if scope is None:
                scope = _changed_scope(archive_root, registry, changed_files, old_texts)
            findings = [f for f in findings
                        if f.code in _ALWAYS_KEPT_WITH_CHANGED
                        or _in_changed_scope(f.path, archive_root, scope)]
            idless_records = [(p, k) for p, k in idless_records
                              if _in_changed_scope(p, archive_root, scope)]
            if changed_files:
                what = (f'Reporting on the {len(changed_files)} file(s) changed since '
                        f'{changed_ref} and the records they link to, plus every '
                        'finding about scans and photos on disk, which git does not '
                        'track.')
            elif findings:
                what = (f'No record has changed since {changed_ref}; the findings below '
                        'are about scans and photos on disk, which git does not track, '
                        'or about the archive as a whole.')
            else:
                what = f'No file has changed since {changed_ref}.'
            changed_note = (f'{what} Before a release or after `fha update-tools`, '
                            'run `fha lint` without --changed.')
        registry.lap('finding what changed')

    # W204: the shared site left out of date by quick (`--changed`) builds,
    # about the archive as a whole, so `--changed` keeps it too.
    site_findings, site_notes = pending_site_rebuilds(archive_root)
    findings.extend(site_findings)
    # W205: the same for the index, after quick updates (#699).
    index_findings, index_notes = pending_index_rebuilds(archive_root)
    findings.extend(index_findings)

    # Sort findings by severity then path
    findings.sort(key=lambda f: (f.code, f.path))

    n_errors = sum(1 for f in findings if f.severity == 'E')
    n_warnings = sum(1 for f in findings if f.severity == 'W')
    if n_errors:
        exit_code = EXIT_ERRORS
    elif n_warnings:
        exit_code = EXIT_WARNINGS
    else:
        exit_code = EXIT_CLEAN

    # Informational needs-sourcing worklist - deliberately NOT a finding, so it
    # never moves the exit code off its documented level (it is a worklist, like
    # the suggested-claim backlog, not a gate). It is about the whole archive,
    # so `--changed` leaves it out.
    backlog = [] if scoped else _needs_sourcing_backlog(registry)
    registry.lap('needs-sourcing list')

    # Leads to check: things worth a look that a correct record can carry, so
    # they are neither findings nor errors. Same rules as the backlog above:
    # never move the exit code, left out of `--changed`.
    leads = [] if scoped else _leads_to_check(registry)
    registry.lap('leads to check')
    needs_details = [] if scoped else sources_needing_details(registry)

    # Hand-authored id-less records: reported as auto-mintable (not E002/E010), so
    # a human's pre-machine record is surfaced and completable, never silently lost.
    # A record still carrying the template's placeholder id gets its own wording -
    # "no ID yet" would read as a lie next to a visible `id: P-__________` line.
    mintable = []
    for path, _kind in idless_records:
        rel = path.relative_to(archive_root)
        if path in registry.placeholder_id_paths:
            mintable.append(
                f'{rel}: id is still the template placeholder - run '
                '`fha lint --fix-ids` to replace it with a real code (the old '
                'filename is kept as an alias, so existing [[links]] keep working).')
        else:
            mintable.append(
                f'{rel}: no ID yet (hand-authored) - run '
                '`fha lint --fix-ids` to add one (the old filename is kept as an alias, '
                'so existing [[links]] keep working).')

    return Result(
        ok=(n_errors == 0),
        exit_code=exit_code,
        data={'n_errors': n_errors, 'n_warnings': n_warnings, 'progress': progress,
              'wc_note': wc_note, 'backlog': backlog, 'leads': leads,
              'needs_details': needs_details, 'mintable': mintable,
              'site_notes': site_notes, 'index_notes': index_notes,
              'changed_note': changed_note, 'timings': list(registry.timings.items())},
        messages=[finding_to_message(f) for f in findings],
        changed=changed,
    )


def _cmd_lint(result: Result, archive_root: Path, use_json: bool = False,
              show_timings: bool = False) -> int:
    """Render a lint Result to stdout and return the process exit code.

    The only layer that prints lint's report.  Reproduces the historical output
    byte-for-byte: progress lines first (fix-mode operations, both modes), then
    either the indented `--json` payload or the relative-path findings list plus
    the summary line.  The no-fha.yaml case keeps its distinct format (compact
    JSON, absolute path, "Summary: 1 error(s)"). `show_timings` adds the
    seconds per group of checks on stderr at the very end (`--timings`).
    """
    data = result.data

    if data.get('config_missing'):
        msg = data['message']
        if use_json:
            print(json.dumps([{'severity': 'E', 'code': 'E010',
                               'path': str(archive_root), 'message': msg}]))
        else:
            print(f'E E010 {archive_root}: {msg}')
            print('Summary: 1 error(s)')
        return result.exit_code

    # Fix-mode progress prints ahead of the report, regardless of --json.
    for line in data.get('progress', []):
        print(line)

    # Working-copy mode note prints before findings (not a finding itself).
    # Suppressed under --json so stdout stays a valid JSON document.
    if data.get('wc_note') and not use_json:
        print(data['wc_note'])
    # What --changed checked (or why it checked everything): above the
    # report, on stderr under --json so stdout stays one JSON document.
    if data.get('changed_note'):
        print(data['changed_note'], file=sys.stderr if use_json else sys.stdout)

    messages = result.messages

    if use_json:
        payload = [
            {
                'severity': LEVEL_TO_SEVERITY.get(m.level, m.level),
                'code': m.code,
                'path': m.path,
                'message': m.text,
            }
            for m in messages
        ]
        print(json.dumps(payload, indent=2))
    else:
        for m in messages:
            severity = LEVEL_TO_SEVERITY.get(m.level, m.level)
            # Make paths relative for readability
            try:
                rel = Path(m.path).relative_to(archive_root)
                line = f'{severity} {m.code} {rel}: {m.text}'
            except ValueError:
                line = f'{severity} {m.code} {m.path}: {m.text}'
            print(line)

        if not messages:
            if not data.get('wc_note'):
                print('✓ No issues found.')
        else:
            parts = []
            if data.get('n_errors'):
                parts.append(f'{data["n_errors"]} error(s)')
            if data.get('n_warnings'):
                parts.append(f'{data["n_warnings"]} warning(s)')
            print(f'Summary: {", ".join(parts)}')

        # Informational worklists, printed after the findings/summary so they
        # never read as part of the pass/fail report (no effect on exit code).
        mintable = data.get('mintable') or []
        if mintable:
            print('\nAuto-mintable records (no ID yet - not errors):')
            for line in mintable:
                print(f'  - {line}')
        backlog = data.get('backlog') or []
        if backlog:
            print('\nNeeds sourcing (worklist - informational, not errors):')
            for line in backlog:
                print(f'  - {line}')
        leads = data.get('leads') or []
        if leads:
            print('\nLeads to check (informational, not errors):')
            for line in leads:
                print(f'  - {line}')
        needs_details = data.get('needs_details') or []
        if needs_details:
            print('\nSources needing details (informational, not errors):')
            for line in needs_details:
                print(f'  - {line}')
            print(f'  {NEEDS_DETAILS_HINT}')
        site_notes = data.get('site_notes') or []
        if site_notes:
            print('\nThe family site (informational, not errors):')
            for line in site_notes:
                print(f'  - {line}')
        index_notes = data.get('index_notes') or []
        if index_notes:
            print('\nThe search index (informational, not errors):')
            for line in index_notes:
                print(f'  - {line}')

    # --timings: once, after everything, on stderr so it never mixes into
    # the report or the JSON document.
    if show_timings:
        timings = data.get('timings') or []
        print('\nSeconds per group of checks:', file=sys.stderr)
        for family, seconds in timings:
            print(f'  {seconds:7.2f}  {family}', file=sys.stderr)
        print(f'  {sum(s for _f, s in timings):7.2f}  total', file=sys.stderr)

    return result.exit_code


# A marker inside a code span (`(TODO: import source)`) is the scaffold's own
# instruction telling the owner how to mark a passage, not a passage waiting
# for a source - counting it listed every new person as needing sourcing.
_TODO_SOURCE_RE = re.compile(r'(?<!`)\(TODO:\s*import source\)(?!`)', re.I)


def _friendly_to(to_raw: object) -> str:
    """A readable label for a relationships entry's `to:` target - the display
    name after a `|` when present, else the bare stripped target."""
    s = str(to_raw or '').strip()
    m = re.search(r'\|([^\]]+)', s)
    if m:
        return m.group(1).strip()
    return strip_link_wrapper(s)


def _accepted_vital_pids(registry: Registry) -> set[tuple[str, str]]:
    """{(P-id, 'birth'|'death')} for every accepted vital claim naming a person
    AS ITS OWN SUBJECT.

    A sourced, accepted vital claim SUPERSEDES the provisional `birth:`/`death:`
    field, so the needs-sourcing backlog stops listing that field once one exists.

    Negated claims do NOT supersede: a `--negated` birth ("not born in 1900")
    is a confirmed absence, not the settled date the provisional field records,
    so it must not silence the needs-sourcing reminder for a real provisional
    date. Same polarity rule as the W101 vitals-gap check above.

    Scoped through `_claim_vital_subjects` (`_lib.vital_subjects`), the same
    rule W101 and `_check_summary_line`'s W104 check apply: a claim naming
    pid only as a parent/witness/informant on a RELATIVE's birth/death record
    must not supersede pid's own provisional date, and (#126 reopened) a
    claim naming 2+ people with no `roles:` map at all has not said whose
    birth/death it is either - crediting either shape here left the backlog
    silently agreeing with a claim `claim_is_own_vital` already rejects
    everywhere else (#136)."""
    out: set[tuple[str, str]] = set()
    for claims in registry.source_claims.values():
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            ctype = str(claim.get('type', ''))
            if (ctype in PROVISIONAL_VITAL_FIELDS
                    and str(claim.get('status', '')) == 'accepted'
                    and claim.get('negated') not in (True, 'true')):
                subjects = _claim_vital_subjects(claim, registry.alias_map)
                for ppid in _claim_person_ids(claim, registry.alias_map):
                    if subjects is not None and ppid not in subjects:
                        continue   # named on the claim but not its actual subject (#126/#136)
                    out.add((ppid, ctype))
    return out


# A first name has to be shared by at least this many people with a recorded sex
# before the archive's own people say anything about it.
SEX_FROM_NAME_MIN_PEOPLE = 5
SEX_FROM_NAME_MIN_SHARE = 0.95


def _sex_from_name_leads(registry: Registry) -> list[tuple[str, str]]:
    """Leads (sort name, line) for people with no `sex:` recorded.

    For a 75-year-old genealogist: an unsexed person leaves the tree numbering
    guessing which side of a couple they sit on. When his own archive has 40
    women named Margaret and no men, that is worth a look, so the lead says so
    and sends him to find a record that states her sex. It never picks one for
    him: SPEC §9 has `sex:` as birth-assigned where a record states it, not
    taken from name statistics, so the only data read is his own people and
    the write is `fha person set-sex`, run by him.
    """
    def key_of(meta: dict) -> str:
        name = str(meta.get('name') or '').strip()
        key = fold_accents(bracket_given_name(name)).lower() if name else ''
        if len(key) < 2 or ' ' in key or '.' in key:
            return ''   # "Mrs. Doe": no given name to count
        return key

    counts: dict[str, dict[str, int]] = {}
    for meta in registry.person_meta.values():
        if is_merged_meta(meta):
            continue
        sex = str(meta.get('sex') or '').strip()
        key = key_of(meta)
        if key and sex in ('M', 'F'):
            counts.setdefault(key, {'M': 0, 'F': 0})[sex] += 1

    out: list[tuple[str, str]] = []
    for pid, meta in registry.person_meta.items():
        # Only an absent or blank `sex:`: a value written as a word (`male`,
        # `f`) is a sex he stated in the wrong spelling, which W141 asks him
        # to fix; calling it "no sex recorded" could steer him the other way.
        if is_merged_meta(meta) or str(meta.get('sex') or '').strip():
            continue
        tally = counts.get(key_of(meta))
        if not tally:
            continue
        total = tally['M'] + tally['F']
        top = 'F' if tally['F'] >= tally['M'] else 'M'
        if total < SEX_FROM_NAME_MIN_PEOPLE or tally[top] < SEX_FROM_NAME_MIN_SHARE * total:
            continue
        name = str(meta.get('name') or '').strip()
        kind = 'women' if top == 'F' else 'men'
        stated = 'female' if top == 'F' else 'male'
        if _is_restricted(meta.get('restricted')):
            # A restricted person is never named, not even by first name, on
            # a list he might paste into an email: the id is enough to act on.
            who = fmt_id_display(pid)
            sharing = 'people sharing that first name'
            sort_key = fmt_id_display(pid)
        else:
            who = name
            sharing = f'people named {bracket_given_name(name)}'
            sort_key = name.lower()
        out.append((sort_key, (
            f'{who} has no sex: recorded. In this archive {tally[top]} of {total} '
            f'{sharing} are {kind}, which is only a hint. Find a record '
            f'that states it (a birth or baptism entry, a census line); if it says '
            f'{stated}, run `fha person set-sex {fmt_id_display(pid)} {top}` '
            f'(it also settles which side of the tree they sit on).')))
    return out


def pending_site_rebuilds(archive_root: Path) -> tuple[list[Finding], list[str]]:
    """W204: what quick builds (plain `fha site`) of the shared site left
    for a full build, read from the small pending-rebuild logs
    (`_lib.pending_rebuild_*`), never the site's build record. Only the
    shared (standalone) site: the linked preview is the owner's own.

    Returns (findings, notes). A privacy change waiting is always a warning:
    the site must not be shared until a full build. Otherwise the count sets
    the level: fewer than `PENDING_REBUILD_WARN_AT` records is a note that
    leaves the exit code alone; from there a warning; from
    `PENDING_REBUILD_URGENT_AT` (or `*`, every page) a warning to rebuild
    now. No log, no word."""
    findings: list[Finding] = []
    notes: list[str] = []
    for path in pending_rebuild_logs(archive_root, 'site'):
        header, entries = pending_rebuild_read(path)
        if not entries or header.get('mode', 'standalone') != 'standalone':
            continue
        out = header.get('out') or 'the site folder'
        n = len({entry for entry, _reason in entries})
        everything = any(entry == '*' for entry, _reason in entries)
        what = 'every page' if everything else f'{n} record{"s" if n != 1 else ""}'
        if header.get(PENDING_REBUILD_DAMAGED):
            findings.append(Finding('W', 'W204', path, (
                'The list of family-site pages waiting for a full build is damaged, so a '
                'privacy change may be waiting: run `fha site --full` now, and before sharing '
                'the site.')))
        elif any(reason == PENDING_REBUILD_PRIVACY for _e, reason in entries):
            findings.append(Finding('W', 'W204', path, (
                'A change to what the shared site may show is waiting: run `fha site --full` '
                f'before sharing the site in {out}. Quick builds left {what} for a full build, and some pages there may '
                'still show what the change keeps private.')))
        elif everything or n >= PENDING_REBUILD_URGENT_AT:
            findings.append(Finding('W', 'W204', path, (
                f'The family site in {out} is well out of date ({what} changed since its last '
                'full build): run `fha site --full` now.')))
        elif n >= PENDING_REBUILD_WARN_AT:
            findings.append(Finding('W', 'W204', path, (
                f'The family site in {out} has {what} changed since its last full build; '
                'run `fha site --full` soon to bring every page up to date.')))
        else:
            notes.append(f'Some pages of the family site in {out} are out of date ({what}); '
                         'run `fha site --full` when convenient, and before sharing it.')
    return findings, notes


# A nightly task set up before `--catch-up` runs `fha index --changed`, which
# never does the full rebuild; this tells its owner how to have it done.
_CATCH_UP_HINT = (' A nightly task that runs `fha index --changed` can run '
                  '`fha index --catch-up` instead, to do this overnight.')


def pending_index_rebuilds(archive_root: Path) -> tuple[list[Finding], list[str]]:
    """W205: what quick index updates (`fha index --changed`, a write
    command's catch-up, `fha report`, the workbench) left for a full
    `fha index`, read from the index's pending-rebuild log
    (`.cache/pending-rebuild-index.txt`, `_lib.pending_rebuild_*`), #699.

    Returns (findings, notes), at W204's levels: fewer than
    `PENDING_REBUILD_WARN_AT` records is a note that leaves the exit code
    alone; from there a warning; from `PENDING_REBUILD_URGENT_AT` (or `*`)
    a warning to rebuild now. A log that exists but cannot be read is a
    warning that it is damaged (FAIL CLOSED: it never reads as "nothing
    waiting"). No log, no word."""
    path = pending_rebuild_path(archive_root, INDEX_PENDING_TARGET)
    header, entries = pending_rebuild_read(path)
    if not entries:
        return [], []
    n = len({entry for entry, _reason in entries})
    everything = any(entry == '*' for entry, _reason in entries)
    what = 'everything' if everything else f'{n} record{"s" if n != 1 else ""} or file{"s" if n != 1 else ""}'
    if header.get(PENDING_REBUILD_DAMAGED):
        return [Finding('W', 'W205', path, (
            'The list of records waiting for a full index rebuild is damaged, so searches, '
            'timelines and reports may be out of date: run `fha index` now.'))], []
    if everything or n >= PENDING_REBUILD_URGENT_AT:
        return [Finding('W', 'W205', path, (
            f'The search index is well out of step with your files ({what} wait for a '
            'full rebuild after quick updates): run `fha index` now.' + _CATCH_UP_HINT))], []
    if n >= PENDING_REBUILD_WARN_AT:
        return [Finding('W', 'W205', path, (
            f'The search index is out of step with your files: {what} wait for a full '
            'rebuild after quick updates. Run `fha index` soon.' + _CATCH_UP_HINT))], []
    return [], [f'{what.capitalize()} wait{"s" if n == 1 else ""} for a full index rebuild '
                'after quick updates; run `fha index` when convenient.' + _CATCH_UP_HINT]


def _leads_to_check(registry: Registry) -> list[str]:
    """INFORMATIONAL leads (never an error or warning, never in `--json`):
    things a correct record can carry, so a warning nobody could clear would
    only teach him to ignore lint. Sorted by kind then person name so the
    output is the same on every run."""
    return [line for _name, line in sorted(_sex_from_name_leads(registry))]


# What to do about a source in the list below; `fha report` prints it too.
NEEDS_DETAILS_HINT = ('A source leaves this list once it has a title of its own (`fha source set-title`) and a date '
                      'or a claim. If its file name says enough, run `fha source clear-needs-info <s-id>`.')


def sources_needing_details(registry: Registry) -> list[str]:
    """One line per source still waiting to be described (SPEC §14
    `needs_info:`), by title. INFORMATIONAL, like the leads above: a photo
    he dropped in and has not described yet is no mistake. `fha report`
    makes the same list from the index."""
    lines = []
    for sid, meta in registry.source_meta.items():
        why = source_needs_details(meta, registry.source_claims.get(sid))
        if why is None:
            continue
        files = meta.get('files') if isinstance(meta.get('files'), list) else []
        lines.append(needs_details_line(
            optional_scalar(meta.get('title')), sid,
            [str(f['file']) for f in files if isinstance(f, dict) and f.get('file')], why))
    return sorted(lines, key=str.casefold)


def needs_details_line(title: str | None, sid: str, files: list[str], why: str) -> str:
    """One source on that list, in the words `fha lint` and `fha report` share."""
    names = [f.replace('\\', '/').rsplit('/', 1)[-1] for f in files]
    shown = f' ({", ".join(names)})' if names else ''
    return f'{title or "no title"}, {fmt_id_display(sid)}{shown}: {why}'


def _needs_sourcing_backlog(registry: Registry) -> list[str]:
    """An INFORMATIONAL worklist (never an error or warning): per person, a
    provisional `birth:`/`death:` not yet backed by an accepted claim, and prose
    marked `(TODO: import source)`. The inverse of the W101 vitals-gap check - it
    flags a present-but-unsourced vital, not a missing one. A provisional date is
    a legitimate starting state, so this nudges toward a source, never blocks.

    Two things are deliberately NOT listed (TOOLING §3: the backlog is for
    RECORDED provisional dates): a present-but-empty key (`death:` alone, the
    shipped template shape) records nothing, and a death entry for a person
    whose `living:` is true or unknown - death is inapplicable while living
    (SPEC §8.2), so nudging for a death source there would be noise."""
    accepted = _accepted_vital_pids(registry)
    lines: list[str] = []
    for pid in sorted(registry.person_meta):
        meta = registry.person_meta[pid]
        if (str(meta.get('status') or '').strip().lower() == 'merged'
                and meta.get('merged_into')):
            continue   # merged away: the person kept has their own line, and no
                       # record he files would ever clear this one
        name = str(meta.get('name') or fmt_id_display(pid))
        living = str(meta.get('living', '')).strip().lower()
        for field in sorted(PROVISIONAL_VITAL_FIELDS):
            raw = meta.get(field)
            # A present-but-empty key (`death:` with nothing after it, as the
            # quickstart people ship) parses to None - nothing is RECORDED, so
            # there is nothing to source. Only a real value belongs here.
            value = '' if raw is None else str(raw).strip()
            if not value or (pid, field) in accepted:
                continue   # absent/empty, or already superseded by an accepted claim
            if field == 'death' and living in ('true', 'unknown'):
                continue   # death is inapplicable while living (SPEC §8.2;
                           # unknown counts as living, same as the privacy rules)
            lines.append(
                f'{name} ({fmt_id_display(pid)}): provisional {field}: {value!r} - '
                f'recorded but not yet backed by a source. Add one when you can '
                f'(e.g. `fha process` the record, then accept a {field} claim).'
            )
        n_todo = len(_TODO_SOURCE_RE.findall(registry.person_bodies.get(pid, '')))
        if n_todo:
            lines.append(
                f'{name} ({fmt_id_display(pid)}): {n_todo} prose passage(s) marked '
                f'"(TODO: import source)" - still to be sourced.'
            )
        # A relationships: entry with no claim:/source: link, or one carrying
        # status: hypothesis, is a known relationship not yet sourced - listed the
        # same way as a provisional date, never a gate. A sourced claim supersedes it.
        # A guess beside a sourced entry for the same tie IS sourced; W155 says so,
        # and listing it here as unsourced would contradict that.
        block = [e for e in (meta.get('relationships') or []) if isinstance(e, dict)]
        resolve = lambda ref: resolve_ref(ref, registry.alias_map or {})  # noqa: E731
        sourced_ties = {relationship_tie_key(e, resolve) for e in block
                        if _entry_is_settled(registry, e, pid, registry.alias_map or {})}
        # A bare entry beside a sourced one for the same tie is W160's: the
        # tie is sourced, and the entry is a duplicate to remove.
        duplicates = {id(block[n]) for n in claimless_duplicate_entries(block, resolve)}
        for entry in block:
            if id(entry) in duplicates:
                continue
            status = str(entry.get('status', '')).strip().lower()
            sourced = bool(relationship_entry_claim_ids(entry) or entry.get('source'))
            if sourced and status != 'hypothesis':
                continue
            if status == 'hypothesis' and relationship_tie_key(entry, resolve) in sourced_ties:
                continue
            role = str(entry.get('type', '')).strip() or 'relationship'
            target = _friendly_to(entry.get('to'))
            link = relationship_entry_hypothesis(entry)
            tail = ((f' (hypothesis, working answer {link})' if link else ' (hypothesis)')
                    if status == 'hypothesis' else '')
            lines.append(
                f'{name} ({fmt_id_display(pid)}): {role} relationship to '
                f'{target or "(unnamed)"}{tail} - recorded but not yet sourced. '
                f'Link its claims:/source: when you find the evidence.'
            )
    return lines


# Byte-preserving IO for the fix modes comes from `_lib`
# (`read_text_exact` / `write_text_exact_atomic`). lint used to keep private
# copies of that pair here while the shared ones were still being added to
# `_lib.py`; they landed, lint was never switched over, and so lint alone
# missed the later upgrade from the truncating writer to the atomic one. The
# lesson is worth the comment: a private copy of shared code does not get the
# shared code's fixes. The fix modes are the wrong place to learn that - they
# rewrite person and source records in bulk and unattended, so nobody is
# watching when one goes wrong.


def _file_newline(text: str) -> str:
    """The newline convention of an exactly-read text: CRLF when any CRLF
    appears, else LF. Inserted lines copy the file's own style so surgery
    never leaves a file with mixed endings."""
    return '\r\n' if '\r\n' in text else '\n'


# A line that would read as a Markdown code fence (``` at any indent). Inside
# an unfenced claims section such a line either is a half-typed fence or is
# quoted evidence inside a claim value - both make the auto-wrap unsafe.
_FENCE_LOOKALIKE_RE = re.compile(r'^\s*```')

# A GENUINE fence delimiter: flush against the left margin (no leading
# whitespace), an optional bare language tag, nothing else on the line. This
# is deliberately stricter than _FENCE_LOOKALIKE_RE above - it is used only
# to recognise the boundary marker(s) a human actually typed (issue #52's
# opening-without-closing / closing-without-opening cases), never content
# quoted inside a claim's `value:` block scalar, which is always indented
# under the list item that owns it and so never matches here.
_FLUSH_FENCE_RE = re.compile(r'^```[a-zA-Z]*\s*$')


def _wrap_unfenced_claims(path: Path) -> tuple[str | None, str | None]:
    """Compute the ```yaml wrap for `path`'s unfenced `## Claims` content.

    Returns (new_text, None) when the wrap is verified sound, (None, reason)
    for a plain-language refusal, and (None, None) when there is nothing to
    wrap. Two guarantees the first version broke:

      - The fenced block must RE-READ to exactly the claims the unfenced
        reader parsed. That reader joins the section's lines and .strip()s
        the result - dedenting the FIRST line - before parsing, so the fence
        must carry that same dedented text: a tab-indented first item fenced
        verbatim was invalid YAML, and the W114 message had told the human
        to run exactly this fix. The wrap is also re-parsed end to end and
        refused on any mismatch, so a bad wrap can never reach disk.
      - No content line is ever deleted. A ``` line anywhere in the section
        (a claim value quoting a code block, or a half-typed fence) would
        terminate the new fence early, so those files are refused with the
        line number instead of the old behavior of silently dropping the
        lines from the human's evidence.

    Issue #52: a file can also arrive here with ONE genuine boundary marker
    already present - an opening ```yaml with the closing ``` accidentally
    deleted, or the reverse. `read_record`'s CLAIMS_RE only recognises a
    complete ```yaml ... ``` pair, so either half-typed case still reads as
    "unfenced" and lands here (the data is not lost - `_read_unfenced_claims`
    already strips a lone fence line and parses the rest) but the OLD wrap
    treated that surviving marker as a lookalike quoted inside a value and
    refused the whole file, naming a repair (`--fix-claims-fence`) that then
    did nothing. Recognise a flush-left marker at the very start and/or very
    end of the section first, drop it, and regenerate a canonical fresh pair
    around whatever remains - the rest of this function (interior safety
    scan, dedent, round-trip verify) is unchanged and applies identically no
    matter how many boundary markers were found (0, 1, or 2 - a bare ``` with
    no `yaml` tag on BOTH ends still fails CLAIMS_RE's `` ```yaml `` opener
    test and reads as unfenced, so two markers is a real, not merely
    hypothetical, shape here too).
    """
    try:
        text = read_text_exact(path)
    except (OSError, UnicodeDecodeError):
        # A file whose bytes will not decode is left exactly alone, like an
        # unreadable one always was (#68) - wrapping a claims section in a
        # fence means rewriting the file, and this pass cannot read it.
        return None, None
    nl = _file_newline(text)
    m = re.search(r'(^##\s+Claims\s*\r?\n)(.*?)(?=^##\s|\Z)', text, re.S | re.M)
    if not m:
        return None, None
    raw_lines = m.group(2).splitlines()

    # Recognise a genuine boundary fence at the section's first and/or last
    # non-blank line and drop it - see the docstring note on #52 above.
    non_blank = [i for i, ln in enumerate(raw_lines) if ln.strip()]
    first_idx = non_blank[0] if non_blank else None
    last_idx = non_blank[-1] if non_blank else None
    drop_idx: set[int] = set()
    if first_idx is not None and _FLUSH_FENCE_RE.match(raw_lines[first_idx]):
        drop_idx.add(first_idx)
    if (last_idx is not None and last_idx not in drop_idx
            and _FLUSH_FENCE_RE.match(raw_lines[last_idx])):
        drop_idx.add(last_idx)
    # Both markers present is NOT unreachable: CLAIMS_RE only recognises a
    # literal ```yaml opener (a bare ``` with no language tag never matches
    # it, whatever the closer looks like), while this boundary scan accepts
    # any-or-no language tag on either end. A hand-typed bare-```-on-both-ends
    # fence (no `yaml` tag at all) therefore reads as unfenced and lands here
    # with both markers flagged. An earlier version special-cased that count
    # as an assumed-unreachable no-op; on the bare-``` file it silently did
    # nothing while W114 kept firing - the exact silent-refusal failure mode
    # #52 was filed over, just with no message at all. Both markers are
    # dropped and a fresh canonical fence generated the same as the
    # one-marker cases below; the round-trip verify at the end of this
    # function is what actually guards correctness, not this count.
    # Keep (original_index, line) pairs so a refusal below can still report
    # the TRUE line number in the file, not an offset into the filtered list.
    kept = [(i, ln) for i, ln in enumerate(raw_lines) if i not in drop_idx]

    for orig_idx, ln in kept:
        if _FENCE_LOOKALIKE_RE.match(ln):
            line_no = text[:m.start(2)].count('\n') + orig_idx + 1
            return None, (
                f'line {line_no} of {path.name} has a ``` line inside the claims '
                f'section (a half-typed fence, or ``` quoted inside a claim '
                f'value). Wrapping automatically would cut the block short there, '
                f'so nothing was changed - add the ```yaml fence by hand: put '
                f'```yaml on the line above the first claim and ``` on the line '
                f'after the last one.')
    # Dedent exactly the way the unfenced reader does (join + strip), so the
    # fenced interior is the very text whose parse produced the W114 claims.
    yaml_text = '\n'.join(ln for _, ln in kept).strip()
    if not yaml_text:
        return None, None
    try:
        expected = safe_load_yaml(yaml_text)
    except yaml.YAMLError:
        expected = None
    tail = text[m.end():]
    sep = nl if tail.startswith('##') else ''
    fenced_body = yaml_text.replace('\n', nl)
    new_text = (text[:m.start()] + m.group(1)
                + f'```yaml{nl}{fenced_body}{nl}```{nl}' + sep + tail)
    # Verify before anyone writes: parse the new text the way read_record
    # will, and demand the identical claim list back.
    fm = FRONT_RE.match(new_text)
    cm = CLAIMS_RE.search(new_text[fm.end():] if fm else new_text)
    reread = None
    if cm is not None:
        try:
            reread = safe_load_yaml(cm.group(1))
        except yaml.YAMLError:
            reread = None
    if not isinstance(reread, list) or not isinstance(expected, list) \
            or reread != expected:
        return None, (
            f'wrapping the claims in {path.name} in a ```yaml fence did not '
            f'read back to the same claims, so nothing was changed - add the '
            f'fence by hand: put ```yaml on the line above the first claim '
            f'and ``` on the line after the last one.')
    return new_text, None


def _fix_claims_fence(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """Wrap every source whose `## Claims` content was read unfenced in a proper
    ```yaml fence. Previewed under --dry-run; never silently rewrites, and a
    file the wrap cannot make round-trip-safe is refused with the by-hand fix
    (in preview and live mode alike - a dry run must predict the refusal too)."""
    for sid, path in sorted(registry.unfenced_claim_sources.items()):
        wrapped, refusal = _wrap_unfenced_claims(path)
        if refusal:
            progress.append(f'--fix-claims-fence: {refusal}')
            continue
        if wrapped is None:
            continue
        rel = path.relative_to(archive_root)
        if dry_run:
            progress.append(f'--fix-claims-fence dry-run: would wrap the claims in {rel} in a ```yaml fence')
        else:
            write_text_exact_atomic(path, wrapped)
            progress.append(f'Wrapped claims fence: {rel}')
            changed.append(str(path))


def _slugify_segment(text: str) -> str:
    """Lowercase hyphen-slug for a source filename / alias (SPEC §13 slug grammar)."""
    s = re.sub(r'[^a-z0-9]+', '-', str(text).lower()).strip('-')
    return s or 'source'


def _person_filename_parts(name: str, fallback_slug: str) -> tuple[str, str]:
    """(surname, given) for the §13 person filename `{surname}__{given}_{P-id}`.

    `--fix-ids` names a hand-made record the way `fha person new` names the
    same person: from `name:` through `_lib.stub_slug_name`, so "Ann Lot 2
    Doe" mints as `doe__ann_lot_2`, a suffix rides at the end of the given
    slot (`dodson__roy_eugene_jr`), accents fold (`wisniewska__halina`), and
    and no name draws W138 the moment it is named. A one-word name ("Cher")
    files as `unknown__cher`: its surname is not known (SPEC §13). With no
    usable name at all, the slots come from the hand filename."""
    words = name_words(fold_accents(str(name or '')))
    if any(person_name_slot(w) for w in words):
        return stub_slug_name(str(name))
    seg = re.sub(r'[^a-z]+', '', fold_accents(fallback_slug).lower())
    return (seg or 'unknown'), 'unknown'


def _insert_id_and_aliases(
    text: str, new_id: str, aliases: list[str], nl: str = '\n',
) -> tuple[str, bool]:
    """Add `id:` and alias entries to a record's frontmatter (creating the
    frontmatter if the hand-author wrote none). Returns (new_text, kept_alias):
    kept_alias is True only when alias entries were actually written, so the
    caller's "(old name kept as an alias)" note can never lie.

    `aliases` carries every string the file used to be known by - the slugified
    stem and, when different, the stem as written - so an existing
    `[[Sam Rivera]]` link keeps resolving after the §13 rename; the new ID
    self-aliases (through the alias line here, or through the record's own
    `id:` field when a block already exists).

    A record copied from a shipped template arrives with the id already PRESENT
    as a placeholder (`id: P-__________`, plus the same token in `aliases:` -
    "paste the same code here too"). For those, the surgery is a same-type token
    rewrite across the frontmatter: the id: value and the placeholder alias both
    become the minted id, everything else on their lines (spacing, the teaching
    comments) survives byte-for-byte. Same-type only, so the person template's
    commented `[[S-…]]` examples are left for their own record's mint; and since
    underscores are not Crockford Base32 characters, no real id can ever match
    the placeholder pattern. Because templates also ship the `aliases:` block,
    an existing block is MERGED into (slug + verbatim stem appended, deduped),
    never skipped - the old skip silently dropped every old-name alias.

    `nl` is the file's own newline convention (from _file_newline): every line
    this surgery writes copies it, so an LF archive edited on Windows stays LF.
    """
    entries = ', '.join([new_id] + [yaml_alias_entry(a) for a in aliases])
    alias_line = f'aliases: [{entries}]'
    fm = FRONT_RE.match(text)
    has_aliases = bool(fm) and re.search(r'^aliases:', fm.group(1), re.M)
    has_id = bool(fm) and re.search(r'^id:', fm.group(1), re.M)
    if fm and has_id:
        # Replace the existing blank `id:` line in-place rather than prepending
        # a duplicate key (last-key-wins in YAML would silently discard the new
        # value). A trailing comment on the blank line survives; so does a CR.
        # FRONT_RE group(1) excludes the final newline before ---, so reassemble.
        inner = re.sub(
            r'^id:[ \t]*((?:#[^\r\n]*)?\r?)$',
            lambda mm: f'id: {new_id}' + ('   ' if mm.group(1).startswith('#') else '') + mm.group(1),
            fm.group(1), flags=re.M)
        placeholder_re = re.compile(
            rf'(?<![A-Za-z0-9_]){re.escape(new_id[0])}-_{{4,}}(?![A-Za-z0-9_])', re.I)
        inner = placeholder_re.sub(new_id, inner)
        if has_aliases:
            inner, added = merge_aliases_into_frontmatter(inner, new_id, aliases, nl)
            kept = bool(added)
        else:
            inner = f'{alias_line}{nl}' + inner
            kept = True
        return f'---{nl}{inner}{nl}---{nl}' + text[fm.end():], kept
    if fm:
        # Frontmatter with no id: key. Insert the id first; aliases merge into
        # an existing block (a hand-author may keep one without any id) or a
        # fresh alias line is added right under the id.
        inner = fm.group(1)
        if has_aliases:
            inner, added = merge_aliases_into_frontmatter(inner, new_id, aliases, nl)
            kept = bool(added)
            inner = f'id: {new_id}{nl}' + inner
        else:
            inner = f'id: {new_id}{nl}{alias_line}{nl}' + inner
            kept = True
        return f'---{nl}{inner}{nl}---{nl}' + text[fm.end():], kept
    return f'---{nl}id: {new_id}{nl}{alias_line}{nl}---{nl}{nl}{text}', True


def _mint_write_problem(new_text: str, new_id: str) -> str | None:
    """Re-parse the frontmatter this surgery just built and confirm it is still
    a sound record before `--fix-ids` writes it. Mirrors the claims-edit re-parse
    guard: a corrupting rewrite must be a refusal that names the file, never a
    silent success. Returns a one-line problem description, or None when the
    result is safe to write. Checks that the frontmatter (a) parses as a YAML
    mapping, (b) carries the minted `id:`, and (c) if `aliases:` is present, that
    it parses as a plain list (an indent slip or a bracket splice inside an
    embedded `[[wikilink]]` turns the block into a scalar/None or raises)."""
    fm = FRONT_RE.match(new_text)
    if not fm:
        return 'the record lost its frontmatter block'
    try:
        parsed = safe_load_yaml(fm.group(1))
    except yaml.YAMLError as exc:
        return f'the rewritten frontmatter no longer parses ({exc.__class__.__name__})'
    if not isinstance(parsed, dict):
        return 'the rewritten frontmatter no longer reads as a mapping'
    if normalize_id(str(parsed.get('id') or '')) != normalize_id(new_id):
        return f'the minted id {new_id} did not land in the frontmatter'
    if 'aliases' in parsed and not isinstance(parsed.get('aliases'), (list, type(None))):
        return 'the aliases block was corrupted into a non-list value'
    return None


def _fix_mint_ids(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> list[Path]:
    """Mint an ID for each hand-authored, id-less record, write it into the
    frontmatter, rename the file to the §13 grammar, and KEEP the old filename as
    an alias - both the slugified form and, when different, the stem exactly as
    written, so a human's existing `[[Sam Rivera]]` links keep resolving after the
    rename. Previewed under --dry-run; never an error, always an explicit, opt-in
    completion.

    Returns the source-record paths it minted (post-rename; the original path
    under --dry-run) so the claim-id half of --fix-ids can revisit them: an
    id-less source's claims never reached the registry (Pass 1 stops before
    claims parsing when there is no S-id), so the claim pass must re-read the
    completed files."""
    remaining: list[tuple[Path, str]] = []
    minted_sources: list[Path] = []
    # (new id, new file stem, old path) for each record renamed, for the
    # links that name it (links: obsidian, SPEC §18).
    renamed: list[tuple[str, str, Path]] = []
    for path, kind in registry.idless_records:
        # _never_mintable is re-checked here as defense in depth: a GENERATED
        # view or README must never gain frontmatter/a rename even if a stale
        # or hand-built registry entry claims otherwise.
        if not path.exists() or _never_mintable(path):
            continue
        new_id = mint_ids(kind, 1, archive_root)[0]
        slug = _slugify_segment(path.stem)
        aliases = [slug]
        if path.stem.lower() != slug:
            aliases.append(path.stem)
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            # Undecodable bytes are as unusable to an id mint as an
            # unopenable file (#68): the record stays on `remaining` and no
            # id is burned on a file this pass could not read.
            remaining.append((path, kind))
            continue
        nl = _file_newline(text)
        if kind == 'P':
            # `.get('name', '')`'s '' default only fires when the key is
            # missing; a blank `name:` line would str()-convert to the
            # literal text 'None' and get split into a surname/given pair
            # by `_person_filename_parts`, minting the file a garbage
            # 'none__none_P-....md' name instead of falling back to the
            # filename-derived split the same as a truly nameless record.
            meta = read_record(path)['meta']
            name = str(meta.get('name') or '')
            recorded = recorded_surname(meta)
            if name.strip() and recorded is not None:
                # A `surname:` line is a hand-set sort name (SPEC §13): file
                # by it, exactly as `fha person new --surname` would.
                surname, given = stub_slug_name(name, surname=recorded)
            else:
                surname, given = _person_filename_parts(name, path.stem)
            new_name = f'{surname}__{given}_{new_id}.md'
            # The person's name and public variants lead the list, ahead of the
            # old file name, as every other person writer orders them (SPEC §9).
            mirrored = person_alias_mirror(meta)
            known = {a.lower() for a in mirrored}
            aliases = mirrored + [a for a in aliases if a.lower() not in known]
        else:
            new_name = f'{slug}_{new_id}.md'
        new_path = path.with_name(new_name)
        rel = path.relative_to(archive_root)
        new_rel = new_path.relative_to(archive_root)
        # A template copy still carries `id: {TYPE}-__________`; say so - "mint"
        # alone would not explain that the visible placeholder line gets rewritten.
        ph_note = (' (replacing the template placeholder id)'
                   if path in registry.placeholder_id_paths else '')
        if dry_run:
            progress.append(
                f'--fix-ids dry-run: would mint {new_id} for {rel}{ph_note}, '
                f'rename → {new_rel}, and keep the old name as an alias')
            if new_path != path and not new_path.exists():
                renamed.append((new_id, new_path.stem, path))
            remaining.append((path, kind))
            if kind == 'S':
                minted_sources.append(path)
            continue
        new_text, kept_alias = _insert_id_and_aliases(text, new_id, aliases, nl)
        problem = _mint_write_problem(new_text, new_id)
        if problem is not None:
            # Refuse rather than write a corrupt record. Name the file and the
            # reason; the human can add the id by hand. The unusable id we minted
            # is simply not used (mint_ids only advances a counter file).
            progress.append(
                f'--fix-ids: refused to mint {new_id} for '
                f'{path.relative_to(archive_root)} - {problem}; '
                'add the id by hand')
            remaining.append((path, kind))
            continue
        write_text_exact_atomic(path, new_text)
        if new_path != path and not new_path.exists():
            path.rename(new_path)
            changed.append(str(new_path))
            final_path = new_path
            renamed.append((new_id, new_path.stem, path))
        else:
            new_rel = rel
            changed.append(str(path))
            final_path = path
        # "(old name kept as an alias)" prints only when alias entries were
        # actually written - an existing block that already carried them (or a
        # merge that had nothing to add) must not be reported as new work.
        alias_note = ' (old name kept as an alias)' if kept_alias else ''
        progress.append(f'Minted {new_id} for {new_rel}{ph_note}{alias_note}')
        if kind == 'S':
            minted_sources.append(final_path)
    registry.idless_records = remaining
    _fix_ids_links(registry, archive_root, renamed, progress, changed, dry_run=dry_run)
    return minted_sources


def _fix_ids_links(
    registry: Registry,
    archive_root: Path,
    renamed: list[tuple[str, str, Path]],
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """With `links: obsidian`, point the links that name a record
    `--fix-ids` just renamed at its new file (SPEC §18).

    Before the fix such a record had no ID, so the only links Obsidian
    followed to it were written by its old file name (`[[grandmas-album]]`).
    Those become `[[grandmas-album_s-…|grandmas-album]]`, the words they
    showed kept as the display. One pass covers every record the run
    renamed, planned the same way under `--dry-run`.

    An old name another `.md` file in the archive also carries (any case)
    is left alone and reported: Obsidian may have followed `[[1880-census]]`
    to that other file, and nothing in the link says which was meant.

    A failed write, or a Ctrl+C, puts every link file back and says how to
    finish; the records keep their new IDs and names by design, and their
    old names stay in `aliases:`, so nothing stops resolving in the tools.
    Silent in `id` mode."""
    if not renamed:
        return
    if link_mode(registry.fha_config) != 'obsidian':
        return
    old_paths = {old for _rid, _new, old in renamed}
    taken: dict[str, int] = {}
    for path in _vault_markdown_files(archive_root):
        if path in old_paths:
            continue
        taken[path.stem.lower()] = taken.get(path.stem.lower(), 0) + 1
    # Two id-less records with one name share it with each other too.
    for _rid, _new, old in renamed:
        taken[old.stem.lower()] = taken.get(old.stem.lower(), 0) + 1
    old_stems: dict[str, str] = {}
    for rid, _new, old in renamed:
        if taken.get(old.stem.lower(), 0) > 1:
            progress.append(
                f'{"--fix-ids dry-run" if dry_run else "--fix-ids"}: links written '
                f'[[{old.stem}]] {"would be" if dry_run else "were"} left as written: another '
                f'file in the archive is also named {old.stem}.md, so they may mean that '
                'file. Point each one at the file it means by hand (pick it from the '
                'list Obsidian shows after [[).')
        else:
            old_stems[old.stem] = rid
    links = rename_link_writer(
        archive_root, registry.fha_config, [rid for rid, _new, _old in renamed],
        stems={rid: new for rid, new, _old in renamed}, old_stems=old_stems)
    edits = plan_rename_links(archive_root, links)
    line = rename_links_message(edits, dry_run=dry_run,
                                target='the new file names')
    if line is None:
        return
    if dry_run:
        progress.append(f'--fix-ids dry-run: {line[0].lower()}{line[1:]}')
        return
    finish = ('The records keep their new IDs and file names, and their old names stay '
              'in aliases:, so every fha tool still finds them. Run '
              '`fha normalize-links --obsidian --write` to point the links at the new '
              'file names.')
    try:
        written = write_rename_links(edits)
    except (KeyboardInterrupt, SystemExit) as e:
        stuck = rename_links_stuck(e)
        print('ERROR: --fix-ids was stopped (Ctrl+C) while it updated the links to the '
              'records it renamed. '
              + ('The link files it had written could not all be put back: '
                 + ', '.join(_rel_posix(p, archive_root) for p in stuck)
                 + ' still hold the new links. ' if stuck else
                 'Every link file it had written was put back. ')
              + finish, file=sys.stderr)
        raise
    except OSError as e:
        stuck = rename_links_stuck(e)
        if stuck:
            progress.append(
                f'--fix-ids: the records were given IDs, but the links to them could not '
                f'be updated ({e}), and these link files could not be put back, so they '
                'already hold the new links: '
                + ', '.join(_rel_posix(p, archive_root) for p in stuck) + '. ' + finish)
        else:
            progress.append(
                f'--fix-ids: the records were given IDs, but the links to them could not '
                f'be updated ({e}); every link file was put back as it was. ' + finish)
        return
    changed.extend(str(p) for p in written)
    progress.append(f'--fix-ids: {line[0].lower()}{line[1:]}')


def _vault_markdown_files(archive_root: Path):
    """Every `.md` file Obsidian would offer as a link target in this
    archive: the whole tree, without folders whose name starts with a dot
    (`.git`, `.obsidian`, `.claude`), which Obsidian does not index."""
    for dirpath, dirnames, filenames in os.walk(archive_root):
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        for name in filenames:
            if name.lower().endswith('.md'):
                yield Path(dirpath) / name


def _rel_posix(path: Path, archive_root: Path) -> str:
    try:
        return Path(path).relative_to(archive_root).as_posix()
    except ValueError:
        return str(path)


def _claim_item_spans(text: str, start: int, end: int) -> list[tuple[int, int]] | None:
    """Split the claims region into one (start, end) span per top-level `- ` item.

    Item lines are recognized by the exact indent of the FIRST `- ` line, which
    cannot collide with anything nested: YAML puts a nested sequence at or below
    its key's indent, and keys sit deeper than the item dash, so every deeper
    `- ` (a roles list, a block-scalar line) is skipped. Returns None when the
    region has no items."""
    seg = text[start:end]
    indent: str | None = None
    starts: list[int] = []
    offset = 0
    for line in seg.splitlines(keepends=True):
        m = re.match(r'^([ \t]*)-([ \t]|\r?\n|$)', line)
        if m:
            if indent is None:
                indent = m.group(1)
            if m.group(1) == indent:
                starts.append(start + offset)
        offset += len(line)
    if not starts:
        return None
    spans = []
    for i, s in enumerate(starts):
        spans.append((s, starts[i + 1] if i + 1 < len(starts) else end))
    return spans


def _claim_id_missing(claim: dict) -> bool:
    """True when a claim has no usable id - absent, blank, or still the template
    placeholder (`C-__________`). The one definition of "mintable claim" shared by
    the E010 path implicitly (via _is_placeholder_id) and both --fix-ids halves,
    so the checks and the fixer can never disagree about which claims need ids."""
    raw = str(claim.get('id') or '').strip()
    return not raw or _is_placeholder_id(raw)


def _fix_mint_claim_ids(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
    extra_source_paths: list[Path] | None = None,
) -> None:
    """The claim half of --fix-ids: mint `id:` into claims that have none, and
    stamp `reviewed:` on the hand-accepted ones among them.

    WHY IT EXISTS: the quickstart kit teaches id-less claims - a legitimate
    by-hand starting state - but each was E010 with nothing minting it, so the
    by-hand → tools graduation dead-ended. This applies the AGENTS.md "linter
    mints on contact" doctrine (a record a human created with no ID yet is
    valid; the linter completes it) to claims. A claim still carrying the
    template's placeholder id (`C-__________`) counts as id-less too - the
    archive-template teaches that exact shape with a "a tool can fill it"
    comment - and its placeholder token is rewritten in place rather than a
    second id: line being inserted.

    WHY THE reviewed: STAMP: an accepted claim must carry a reviewed: date
    (E006), and a hand-written `status: accepted` is a decision the human has
    already made - TOOLING §3b: "the editing method does not matter, only that
    the decision is theirs", and directing the tool "is the human's accept",
    stamped today exactly as `fha claim --status accepted` stamps it. Scoped
    narrowly on purpose: only claims THIS run mints an id into; an accepted
    claim that already has an id keeps its E006 and the `fha claim` workflow.

    SURGERY, NEVER REGENERATION: edits are pure text insertions - `id:` right
    after the item's `- ` marker (the first field moves down one line, its
    bytes untouched), `reviewed:` right after the `status: accepted` line -
    so sibling claims, key order, quoting, and hand comments all survive.
    Anything the text scan cannot line up with the parsed claims (an item
    count mismatch, a one-line `- {...}` flow claim, a bare `-` item, an
    anchor-led `- &c1` item) is refused with a message naming the by-hand
    fix, never guessed at - and the whole rewritten file is re-parsed before
    the write (claims_edit_problem + a minted-ids-landed count), so a bad
    rewrite becomes a refusal instead of a corrupted source.
    """
    candidates: dict[Path, bool] = {}
    for sid in sorted(registry.source_claims):
        claims = registry.source_claims[sid]
        if any(isinstance(c, dict) and _claim_id_missing(c) for c in claims):
            p = registry.source_paths.get(sid)
            if p:
                candidates[p] = True
    for p in (extra_source_paths or []):
        candidates.setdefault(p, True)

    for path in candidates:
        if not path.exists() or _never_mintable(path):
            continue
        _mint_claim_ids_in_file(path, archive_root, progress, changed, dry_run)


def _mint_claim_ids_in_file(
    path: Path,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool,
) -> None:
    """Mint ids (and reviewed: stamps) into one source file's id-less claims.

    Re-reads the file fresh rather than trusting the registry: --fix-ids may
    have just completed and renamed this very file (an id-less source's claims
    never reached the registry at all). See _fix_mint_claim_ids for the
    contract; this function is the per-file surgery.

    GUARDED SURGERY - the rules that keep a text edit off the human's evidence:
      - every scan is anchored to the item's OWN key lines (the mapping column
        claim_item_key_indent derives, or the dash line itself), so a
        `status: accepted` or `id:` LOOKALIKE inside a `value: |` scalar can
        never be stamped or rewritten;
      - a blank `id:` line (the key present, the value empty) is completed IN
        PLACE - inserting a second id: key would make YAML keep the last,
        blank, one: the mint would be silently void, E002 would persist, and
        every rerun would burn another id into the same claim;
      - an anchor-led item (`- &c1`) is refused: a field inserted above the
        anchor detaches it and the whole block stops parsing;
      - reads and writes are exact-newline, so an LF archive edited on Windows
        stays LF outside the edited spans, and inserted lines copy the file's
        own newline style;
      - before anything is written, the FULL rewritten text goes back through
        claims_edit_problem plus a parse-back check that every minted id
        actually landed on a claim. Any doubt is a per-file refusal that names
        the by-hand fix - so the success message can never lie.
    """
    try:
        rel = path.relative_to(archive_root)
    except ValueError:
        rel = path
    rec = read_record(path)
    claims = rec['claims']
    if not any(isinstance(c, dict) and _claim_id_missing(c) for c in claims):
        return
    try:
        text = read_text_exact(path)
    except (OSError, UnicodeDecodeError):
        # Same message either way - "could not read it, so it was left alone"
        # is exactly what happened, and the file's encoding is named by W128
        # in the same report (#68).
        progress.append(f'--fix-ids: could not read {rel}; its claims were left alone.')
        return
    nl = _file_newline(text)

    # Fenced blocks only: the write guard (claims_edit_problem) vets the
    # ```yaml form, and the unfenced W114 state has its own dedicated fixer.
    # Run in the same command, the fence fix lands first (run_lint order), so
    # a combined `--fix-claims-fence --fix-ids` still completes in one pass.
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    cm = CLAIMS_RE.search(text[body_start:])
    if not cm:
        progress.append(
            f'--fix-ids: the claims in {rel} are not inside a ```yaml fence, so '
            f'no ids were minted there - run `fha lint --fix-claims-fence` '
            f'first, then run `fha lint --fix-ids` again.')
        return
    region = (body_start + cm.start(1), body_start + cm.end(1))
    spans = _claim_item_spans(text, *region)
    if not spans or len(spans) != len(claims):
        # The text scan and the parser disagree about the claim entries (an
        # entry that parses to nothing, prose bullets in the section, ...).
        # Refuse the whole file rather than risk inserting into the wrong claim.
        progress.append(
            f"--fix-ids: the claims block in {rel} doesn't line up with what the "
            f'parser reads, so nothing was changed there - add the missing id: '
            f'lines by hand (mint values with `fha id mint C`).')
        return

    # Plan first, mint second: refusals must not consume minted ids. Each plan
    # is an INSERT (`id:` added after the `- ` marker), a PLACEHOLDER rewrite
    # (`id: C-__________` token replaced on its line), or a BLANK completion
    # (`id:` with no value, completed on its existing line).
    base_indent = re.match(r'^[ \t]*', text[spans[0][0]:spans[0][1]]).group(0)
    plans: list[dict] = []
    deferred_notes: list[str] = []   # emitted only after a real, successful write
    today = _today()
    for i, ((span_start, span_end), claim) in enumerate(zip(spans, claims)):
        if not isinstance(claim, dict) or not _claim_id_missing(claim):
            continue
        span_text = text[span_start:span_end]
        key_indent = claim_item_key_indent(span_text.splitlines(), base_indent)
        # The item's OWN key lines: its dash line, or a line at exactly the
        # mapping's key column. Anything deeper is scalar content.
        dash_prefix = rf'{re.escape(base_indent)}-[ \t]+'
        key_prefix = rf'(?:{dash_prefix}|{re.escape(key_indent)})'
        # `str(claim.get('value', ''))[:40] or fallback` looks like it
        # guards a blank `value:` line, but `str()` runs before the `or`:
        # a bare `value:` (YAML null) becomes the STRING 'None' first, and
        # that truthy 4-character text wins over the `entry N` fallback -
        # showing `claim "None"` in the --fix-ids progress line instead of
        # the same fallback an actually-missing value already gets.
        label = str(claim.get('value') or '')[:40] or f'entry {i + 1}'
        plan = {'kind': None, 'insert_at': None, 'continuation': '',
                'replace_span': None, 'snippet_suffix': '',
                'stamp_at': None, 'stamp_text': ''}

        if str(claim.get('id') or '').strip():
            # A template placeholder id (the only non-blank mintable form):
            # rewrite just the token so spacing and teaching comment survive.
            pm = re.compile(
                rf'^{key_prefix}id:[ \t]*(C-_{{4,}})(?![A-Za-z0-9_])',
                re.I | re.M).search(span_text)
            if not pm:
                progress.append(
                    f'--fix-ids: could not find the placeholder id: line for claim '
                    f'"{label}" in {rel} - replace it by hand (`fha id mint C`).')
                continue
            plan['kind'] = 'placeholder'
            plan['replace_span'] = (span_start + pm.start(1), span_start + pm.end(1))
        elif 'id' in claim:
            # The id: key EXISTS but parses blank (`id:` alone, '', ~, null) -
            # the same blank _claim_id_missing sees. Complete that line in place.
            bm = re.compile(
                rf"^{key_prefix}id:(?P<val>[ \t]*(?:''|\"\"|~|[Nn]ull|NULL)?[ \t]*)"
                rf'(?P<tail>(?:#[^\r\n]*)?\r?)$',
                re.M).search(span_text)
            if not bm:
                progress.append(
                    f'--fix-ids: claim "{label}" in {rel} has an id: line written in '
                    f'a form this fix cannot complete safely - paste a code onto it '
                    f'by hand (mint one with `fha id mint C`).')
                continue
            plan['kind'] = 'blank'
            plan['replace_span'] = (span_start + bm.start('val'), span_start + bm.end('val'))
            plan['snippet_suffix'] = ' ' if bm.group('tail').startswith('#') else ''
        else:
            nl_at = span_text.find('\n')
            first_line = span_text[:nl_at if nl_at != -1 else len(span_text)].rstrip('\r')
            dm = re.match(rf'^{re.escape(base_indent)}-[ \t]+', first_line)
            rest = first_line[dm.end():] if dm else ''
            lead = rest.lstrip()[:1]
            if lead in ('&', '*', '!'):
                # A YAML anchor (&c1), alias (*c1) or tag on the dash line: an
                # id: inserted above it detaches the marker from its node and
                # the WHOLE block stops parsing - every claim in the source
                # would vanish. Refuse the item and name the by-hand fix.
                progress.append(
                    f'--fix-ids: claim "{label}" in {rel} starts with a YAML '
                    f'anchor/alias marker ({rest.strip().split()[0]}), which this '
                    f'fix cannot edit safely - mint a code with `fha id mint C` and '
                    f'paste it onto an `id:` line inside that claim by hand.')
                continue
            if not dm or not rest.strip() or rest.lstrip().startswith('{'):
                # A bare `-` item or a one-line `- {...}` flow claim: inserting a
                # block field would corrupt it. Name the claim and the by-hand fix.
                progress.append(
                    f'--fix-ids: claim "{label}" in {rel} is written in a one-line form '
                    f'this fix cannot edit safely - add its id: by hand (`fha id mint C`).')
                continue
            plan['kind'] = 'insert'
            plan['insert_at'] = span_start + dm.end()
            plan['continuation'] = base_indent + ' ' * (dm.end() - len(base_indent))

        if str(claim.get('status', '')) == 'accepted' and not str(claim.get('reviewed') or '').strip():
            sm = re.compile(
                rf'^{key_prefix}status:[ \t]*([\'"]?)accepted\1[ \t]*(#.*)?\r?$',
                re.M).search(span_text)
            if sm:
                stamp_nl = span_text.find('\n', sm.end())
                if stamp_nl != -1:
                    plan['stamp_at'] = span_start + stamp_nl + 1
                    plan['stamp_text'] = f'{key_indent}reviewed: {today}{nl}'
                else:
                    # status: is the last line of the region with no newline of
                    # its own - open a fresh line before stamping.
                    plan['stamp_at'] = span_end
                    plan['stamp_text'] = f'{nl}{key_indent}reviewed: {today}{nl}'
            else:
                deferred_notes.append(
                    f'--fix-ids: could not find the status: accepted line for claim '
                    f'"{label}" in {rel} - its id was minted, but add reviewed: {today} '
                    f'by hand (or run `fha claim <C-id> --status accepted`).')
        plans.append(plan)

    if not plans:
        return
    n_stamped = sum(1 for p in plans if p['stamp_at'] is not None)
    n_placeholder = sum(1 for p in plans if p['kind'] == 'placeholder')
    ph_note = (f' ({n_placeholder} of them replacing template placeholder ids)'
               if n_placeholder else '')
    if dry_run:
        line = f'--fix-ids dry-run: would mint {len(plans)} claim id(s) in {rel}{ph_note}'
        if n_stamped:
            line += (f' and stamp reviewed: {today} on {n_stamped} hand-accepted '
                     f'claim(s) (the accepted status is already your decision on record)')
        progress.append(line)
        return

    new_ids = mint_ids('C', len(plans), archive_root)
    # Edits are (start, end, snippet): an insertion is a zero-width span, a
    # placeholder/blank rewrite replaces exactly its value span. Applied
    # bottom-up so earlier offsets stay valid; spans never overlap (each lives
    # in its own claim item, and a stamp inserts at a line boundary).
    edits: list[tuple[int, int, str]] = []
    for plan, cid in zip(plans, new_ids):
        if plan['kind'] == 'placeholder':
            start, end = plan['replace_span']
            edits.append((start, end, cid))
        elif plan['kind'] == 'blank':
            start, end = plan['replace_span']
            edits.append((start, end, f' {cid}' + plan['snippet_suffix']))
        else:
            edits.append((plan['insert_at'], plan['insert_at'],
                          f'id: {cid}{nl}{plan["continuation"]}'))
        if plan['stamp_at'] is not None:
            edits.append((plan['stamp_at'], plan['stamp_at'], plan['stamp_text']))
    new_text = text
    for start, end, snippet in sorted(edits, key=lambda t: t[0], reverse=True):
        new_text = new_text[:start] + snippet + new_text[end:]

    # The write guard: any doubt about the rewrite = a refusal, never a write.
    # claims_edit_problem re-parses the block the way read_record will; the
    # parse-back count proves each minted id actually sits on a claim, so the
    # "Minted N claim id(s)" line below can never overstate what happened.
    problem = claims_edit_problem(new_text)
    if problem is None:
        fm2 = FRONT_RE.match(new_text)
        cm2 = CLAIMS_RE.search(new_text[fm2.end():] if fm2 else new_text)
        parsed = None
        if cm2 is not None:
            try:
                parsed = safe_load_yaml(cm2.group(1))
            except yaml.YAMLError:
                parsed = None
        landed = {normalize_id(str(c.get('id') or ''))
                  for c in (parsed if isinstance(parsed, list) else [])
                  if isinstance(c, dict)}
        n_landed = sum(1 for cid in new_ids if normalize_id(cid) in landed)
        if n_landed != len(new_ids):
            problem = (f'only {n_landed} of the {len(new_ids)} minted id(s) '
                       f'read back on a claim afterwards')
    if problem is not None:
        progress.append(
            f'--fix-ids: minting claim ids into {rel} was stopped before writing '
            f'anything - {problem}. The file is unchanged; add the id: lines by '
            f'hand instead (mint codes with `fha id mint C`).')
        return

    write_text_exact_atomic(path, new_text)
    changed.append(str(path))
    progress.append(f'Minted {len(plans)} claim id(s) in {rel}{ph_note}')
    if n_stamped:
        progress.append(
            f'Stamped reviewed: {today} on {n_stamped} hand-accepted claim(s) in {rel} '
            f"(a hand-written 'accepted' is your decision; the stamp records when the "
            f'tools met it)')
    progress.extend(deferred_notes)


def _fix_mint_stubs(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """Create missing person stubs (E005 set) in people/stubs/. Respects dry_run.

    Per the structured-result contract, the "Created stub:" / "Would create stub:"
    lines accumulate in `progress` (rendered later by `_cmd_lint`) rather than
    printing here, and each real write is recorded in `changed`.
    """
    stubs_dir = archive_root / 'people' / 'stubs'

    # Collect pids that appear in claims but have no record. Resolution via
    # registry.alias_map keeps this the exact E005 set: wrapped bare IDs
    # unwrap, and an unresolvable NAME is inert (a stub can't be minted for a
    # name here - that is `fha stubs --from-names`, a deliberate human step).
    missing: set[str] = set()
    for sid, claims in registry.source_claims.items():
        for claim in claims:
            for ppid in _claim_person_ids(claim, registry.alias_map):
                if not registry.has_person(ppid):
                    missing.add(ppid)

    for ppid in sorted(missing):
        stub_path = stubs_dir / f'unknown__unknown_{ppid}.md'
        if stub_path.exists():
            continue
        if dry_run:
            progress.append(f'Would create stub: people/stubs/unknown__unknown_{ppid}.md')
        else:
            stubs_dir.mkdir(parents=True, exist_ok=True)
            stub_content = (
                f'---\nid: {ppid}\n'
                f'name: unknown\n'
                f'living: unknown\n'
                f'created: {_today()}\n'
                f'tier: stub\n---\n'
            )
            # Exact + atomic like every other record write: a stub is a real
            # person record from the moment it lands, and this loop creates them
            # in bulk with nobody watching.
            write_text_exact_atomic(stub_path, stub_content)
            progress.append(f'Created stub: {stub_path.relative_to(archive_root)}')
            changed.append(str(stub_path))


# Extracts the two C-ids straight out of an E009 finding's own message text
# ("Claim {cid} contradicts {tid} but no open question...", normalize_id's
# lowercase form) - the message already carries them verbatim (lint writes
# both from the same `cid`/`tid` it detected the contradiction with), so this
# reads them back instead of re-scanning the archive a second way. Anchored
# loosely (case-insensitive, no "Claim " prefix required) so it also matches
# a hand-built Finding in a test.
_E009_MESSAGE_IDS_RE = re.compile(r'(c-[0-9a-z]+)\s+contradicts\s+(c-[0-9a-z]+)', re.I)


def _e009_question_heading(registry: Registry | None, cid: str, tid: str) -> str:
    """A question-phrased `## Q:` heading for one E009 contradiction (#55).

    The old heading was the lint error text itself, instruction and all - a
    question log that told its reader to run the command that had just
    written it. This resolves each side's claim and hands their `value:` text
    to `_lib.contradiction_question_heading`, the wording shared with `fha
    confirm xref --relation contradicts` (that command spawns the identical
    kind of question through its own claim lookup) - two call sites for one
    kind of spawned question stay worded alike instead of drifting the way
    they did before that helper existed. `_claim_by_id` is the SAME lookup
    the E009 check has `claim` for at its own call site (and already uses
    for `tid`) - reused here rather than re-derived, so the heading can
    never disagree with what the check found.

    `registry` may be None (a test exercising the write path alone, or any
    future caller with no archive in hand) and a claim id may not resolve to
    a claim (a dangling reference, or a synthetic finding in a test) - both
    degrade to a plainer heading built from the two ids alone rather than
    raising, because a spawned question with a weaker heading is still far
    better than a crashed --fix run (`contradiction_question_heading` itself
    handles the degradation; this just passes None through when there is no
    registry or no resolved claim).
    """
    claim = _claim_by_id(registry, cid) if registry is not None else None
    target = _claim_by_id(registry, tid) if registry is not None else None
    cval = str(claim.get('value', '')) if claim else None
    tval = str(target.get('value', '')) if target else None
    return contradiction_question_heading(cid, cval, tid, tval)


def _fix_spawn_questions(
    registry: Registry,
    findings: list[Finding],
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """Append templated questions for E009 contradictions. Respects dry_run.

    Like the other fix modes, progress text accumulates in `progress` and the
    written questions.md is recorded in `changed`, leaving `_cmd_lint` the only
    layer that prints.
    """
    questions_path = archive_root / 'notes' / 'questions.md'
    to_spawn = [f for f in findings if f.code == 'E009']
    if not to_spawn:
        return
    if dry_run:
        progress.append(f'Would append {len(to_spawn)} question(s) to notes/questions.md')
        return
    (archive_root / 'notes').mkdir(parents=True, exist_ok=True)
    # Read before append, and REFUSE rather than default to '' when the read
    # fails. This write rewrites questions.md whole, so a failed read that
    # fell through to an empty string would trade every question the human
    # ever logged for the new ones - and it runs unattended under `--fix`.
    # Both failures are real: the file exists but cannot be opened (a lock, a
    # permission change), or its bytes will not decode as UTF-8 (#68 - a
    # question log with an accented place name in it, saved by a Windows
    # editor in cp1252, used to crash `fha lint --fix` outright here).
    if questions_path.exists():
        try:
            existing = read_text_exact(questions_path)
        except (OSError, UnicodeDecodeError):
            progress.append(
                f'--fix: could not read notes/questions.md, so the '
                f'{len(to_spawn)} contradiction question(s) were not added - '
                'appending would have rewritten the file and lost every '
                'question already in it. The questions are listed above as '
                'E009; re-save the file as UTF-8 (or restore access to it) '
                'and run the same command again.')
            return
    else:
        existing = ''
    appended = []
    for f in to_spawn:
        # #55: pull the two C-ids the E009 check itself detected out of its
        # own message, so the question that gets written links to the exact
        # claims the contradiction is about (SPEC §17's refs:) instead of
        # leaving refs: [] and the heading as a copy of the error text. A
        # message that does not carry the expected shape (should not happen
        # from lint's own E009 check - kept as a fallback for a hand-built
        # Finding) keeps the old echo-the-message behavior and empty refs,
        # since there is nothing to link.
        m = _E009_MESSAGE_IDS_RE.search(f.message)
        if m:
            cid, tid = normalize_id(m.group(1)), normalize_id(m.group(2))
            heading = _e009_question_heading(registry, cid, tid)
            refs = f'[{fmt_id_display(cid)}, {fmt_id_display(tid)}]'
        else:
            heading = f'Contradiction: {f.message}'
            refs = '[]'
        appended.append(
            f'\n## Q: {heading}\n'
            f'- origin: tool\n- status: open\n- refs: {refs}\n'
            f'- context:\n  - (tool, {_today()}) Auto-spawned by fha lint E009.\n'
        )
    if appended:
        # The question log is the human's research trail. Appending rewrites it
        # whole, so a torn write would trade every logged question for the new
        # ones - and this runs unattended under --fix.
        write_text_exact_atomic(
            questions_path,
            reapply_newline(existing + '\n'.join(appended), existing))
        progress.append(f'Appended {len(appended)} question(s) to {questions_path.relative_to(archive_root)}')
        changed.append(str(questions_path))


def _header_reads(text: str) -> bool:
    """The record's header still parses as a set of fields - so a refusal can
    tell the owner whether a save would break the header or only change it."""
    fm = FRONT_RE.match(text)
    try:
        return bool(fm) and isinstance(safe_load_yaml(fm.group(1)), dict)
    except Exception:
        return False


def _fix_reciprocal(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """W116 fix: append each missing mirror entry to the other person's
    relationships: block. Additive only (never overwrites human text), previewed
    under --dry-run (which runs the same fold and header check, so it prints
    any refusal a live run would give), and conflict-safe - the W116 pass
    already confirmed the mirror is absent, and a person with no record is
    reported, not invented.

    One mirror entry per person and role (SPEC §9): misses for the same tie
    are written as one entry listing every claim, and the block is collapsed
    after the write so an older entry for the same tie absorbs the new one
    instead of sitting beside it."""
    grouped: dict[tuple[str, str, str, str], dict] = {}
    for m in registry.missing_mirrors:
        key = (m['other_pid'], m['owner_pid'], m['mirror_role'], m['subtype'])
        if key not in grouped:
            grouped[key] = dict(m, claim_ids=list(m['claim_ids']))
        else:
            for cid in m['claim_ids']:
                if cid not in grouped[key]['claim_ids']:
                    grouped[key]['claim_ids'].append(cid)
    for m in grouped.values():
        other_pid = m['other_pid']
        claims_shown = ', '.join(fmt_id_display(c) for c in m['claim_ids'])
        owner_name = str(registry.person_meta.get(m['owner_pid'], {}).get('name')
                         or fmt_id_display(m['owner_pid']))
        paths = registry.person_profile_paths.get(other_pid)
        if not paths:
            progress.append(
                f"--fix-reciprocal: {fmt_id_display(other_pid)} has no person record to hold the "
                f"mirror - run `fha stubs` first; skipped.")
            continue
        path = paths[0]
        rel = path.relative_to(archive_root)
        # A dry run reads, folds and checks the header exactly as a live run
        # does, so the preview shows the refusal a live run would give.
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            # One person record in another encoding costs its own mirror edge,
            # not the whole `--fix-reciprocal` pass (#68).
            progress.append(f"--fix-reciprocal: could not read {rel}; skipped.")
            continue
        item = format_relationship_entry(m['owner_pid'], owner_name, m['mirror_role'],
                                         m['subtype'], m['claim_ids'])
        new_text = append_relationship_entry(text, item)
        if new_text:
            new_text, _merged = collapse_relationship_entries(
                new_text, resolve=lambda ref: resolve_ref(ref, registry.alias_map))
        if not new_text or new_text == text:
            progress.append(
                f"--fix-reciprocal: couldn't safely place the mirror in {rel} "
                f"(its relationships: block isn't a simple list) - add it by hand.")
            continue
        # Text surgery on a hand-written block: never save a header that no
        # longer reads, or one where anything but relationships: changed.
        # The strict parse of the header as it was - what the comparison needs
        # (read_record coerces scalars, so every value would look changed).
        fm = FRONT_RE.match(text)
        try:
            before_meta = (safe_load_yaml(fm.group(1)) if fm else None) or {}
        except Exception:
            before_meta = {}
        problem = frontmatter_edit_problem(
            new_text, before_meta=before_meta, changed_keys={'relationships'})
        if problem is not None:
            harm = ('leave its header unreadable' if not _header_reads(new_text)
                    else 'change other fields in its header')
            progress.append(
                f"--fix-reciprocal: adding the mirror to {rel} would {harm} "
                f"({problem}), so nothing was written - add the "
                f"'{m['mirror_role']}' entry to {owner_name} by hand, then run `fha lint`.")
            continue
        if dry_run:
            progress.append(
                f"--fix-reciprocal dry-run: would add a '{m['mirror_role']}' edge to "
                f"{owner_name} (claim {claims_shown}) in {rel}")
            continue
        # The mirror links in the archive's link form (SPEC §18).
        new_text = convert_written_links(text, new_text, _link_writer_for(registry))
        # A person record, edited in a loop over every missing mirror edge:
        # atomic so one failure costs one skipped edge, not one lost ancestor.
        write_text_exact_atomic(path, reapply_newline(new_text, text))
        changed.append(str(path))
        progress.append(
            f"Added reciprocal '{m['mirror_role']}' edge to {owner_name} "
            f"(claim {claims_shown}) in {rel}")


def _fix_applied(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """W115 fix for an accepted claim an opted-in block leaves out: write the
    entry the claim owes that person, citing it, exactly as `fha claim`
    does when the claim is accepted (`_lib.plan_relationship_entries`, one
    rule for both). An entry already there for the same tie gains the claim
    in its `claims:` list; a guess (`status: hypothesis`) is left as written
    and the sourced entry goes beside it.

    Only the (person, claim) pairs the W115 pass found are touched, so a
    record with no `relationships:` list is never given one. Every edit is
    worked out and checked in memory first (the header must still read, and
    nothing but `relationships:` may change); `--dry-run` prints the same
    lines and refusals a live run gives, and writes nothing. Each record is
    written once, atomically."""
    if not registry.unapplied_claims:
        return
    people = {pid: (paths[0], registry.person_meta.get(pid) or {})
              for pid, paths in registry.person_profile_paths.items() if paths}
    by_cid: dict[str, dict] = {}
    for _pid, cid in sorted(registry.unapplied_claims):
        claim = _claim_by_id(registry, cid)
        if claim is not None:
            by_cid[cid] = claim
    links = _link_writer_for(registry)
    plan = plan_relationship_entries(list(by_cid.values()), people, registry.alias_map,
                                     only=registry.unapplied_claims, links=links)
    # A claim naming only one side of its tie (a child with no parent named)
    # owes no entry anyone can write; say so rather than skip it quietly.
    for pid, cid in sorted(registry.unapplied_claims):
        claim = by_cid.get(cid)
        owed = claim_owed_relationship_entries(claim, registry.alias_map) if claim else []
        if not any(o[0] == pid for o in owed):
            progress.append(
                f"--fix-applied: claim {fmt_id_display(cid)} names "
                f"{_relationship_person_name(registry, pid)} but nobody on the other side of "
                "the tie, so there is no entry to write. Add the other person to the claim's "
                "roles:, or write the entry by hand.")
    prefix = '--fix-applied dry-run: ' if dry_run else ''
    for edit in plan['edits'].values():
        edit['after'] = convert_written_links(edit['before'], edit['after'], links)
    for path, edit in plan['edits'].items():
        if not dry_run:
            try:
                # Atomic: one failed write costs that record's entries, not
                # the record.
                write_text_exact_atomic(path, reapply_newline(edit['after'], edit['before']))
            except OSError as e:
                progress.append(f"--fix-applied: could not write {path.relative_to(archive_root)} "
                                f"({e}); nothing in it was changed.")
                continue
            changed.append(str(path))
        for _level, text, _where in relationship_plan_lines(
                {'edits': {path: edit}}, people, dry_run=dry_run):
            progress.append(f"{prefix}{text} ({path.relative_to(archive_root)})")
    for text in plan['problems']:
        progress.append(f"--fix-applied: {text}")


def _fix_duplicates(
    registry: Registry,
    archive_root: Path,
    progress: list[str],
    changed: list[str],
    dry_run: bool = False,
) -> None:
    """W160 fix: remove each entry that cites no evidence beside a sourced
    entry for the same tie, on the records the W160 pass named.

    Only an entry made of `to:`, `type:` and `subtype:` alone, with no
    comment, is removed (`_lib.drop_claimless_duplicates`): one that holds a
    note, any other line or a comment is the owner's text, and gets a
    "remove by hand" line instead. Each edit is checked in memory first (the
    header must still read, and nothing but `relationships:` may change);
    `--dry-run` prints the same lines and refusals and writes nothing. Each
    record is written once, atomically."""
    resolve = lambda ref: resolve_ref(ref, registry.alias_map)  # noqa: E731
    prefix = '--fix-duplicates dry-run: would remove' if dry_run else 'Removed'
    for pid in sorted(registry.claimless_duplicate_pids):
        paths = registry.person_profile_paths.get(pid)
        if not paths:
            continue
        path = paths[0]
        rel = path.relative_to(archive_root)
        name = _relationship_person_name(registry, pid)
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            progress.append(f"--fix-duplicates: could not read {rel}; skipped.")
            continue
        planned = drop_claimless_duplicates(text, resolve)
        if planned is None:
            progress.append(
                f"--fix-duplicates: {rel} keeps its relationships: list in a form this fix "
                "does not edit; remove the duplicate entry by hand.")
            continue
        new_text, dropped, by_hand = planned
        for _n, entry in by_hand:
            progress.append(
                f"--fix-duplicates: {name}'s {entry.get('type') or 'relationship'} entry for "
                f"{_friendly_to(entry.get('to')) or '(unnamed)'} holds more than the name and "
                f"role, so it was left as written; remove it by hand if it is a duplicate ({rel}).")
        if not dropped:
            continue
        problem = frontmatter_edit_problem(
            new_text, before_meta=_strict_header(text), changed_keys={'relationships'})
        if problem is not None:
            progress.append(
                f"--fix-duplicates: removing the duplicate from {rel} would change more than "
                f"its relationships: list ({problem}), so nothing was written; remove it by hand.")
            continue
        if not dry_run:
            try:
                write_text_exact_atomic(path, reapply_newline(new_text, text))
            except OSError as e:
                progress.append(f"--fix-duplicates: could not write {rel} ({e}); nothing in "
                                "it was changed.")
                continue
            changed.append(str(path))
        for _n, entry in dropped:
            progress.append(
                f"{prefix} the duplicate {entry.get('type') or 'relationship'} entry for "
                f"{_friendly_to(entry.get('to')) or '(unnamed)'} from {name}'s record ({rel})")


def _strict_header(text: str) -> dict:
    """A record's frontmatter as plain YAML reads it, or {} (what
    `frontmatter_edit_problem` compares a rewrite against)."""
    fm = FRONT_RE.match(text)
    try:
        meta = safe_load_yaml(fm.group(1)) if fm else None
    except Exception:
        meta = None
    return meta if isinstance(meta, dict) else {}


def _relationship_person_name(registry: Registry, pid: str) -> str:
    """A person's name for a progress line, or their id."""
    return str((registry.person_meta.get(pid) or {}).get('name') or fmt_id_display(pid))


def _today() -> str:
    return datetime.date.today().isoformat()


def run_lint_silent(
    archive_root: Path,
    fha_config: dict,
) -> tuple[int, int, list[Finding]]:
    """Run lint core passes without output. Returns (n_errors, n_warnings, e018_findings).

    Used by fha doctor to embed a lint summary in the health report.
    Delegates to whole_check, so what it finds is kept and any new core pass
    is automatically reflected here.
    `--format-check` never runs here (doctor asks for a summary, not a format
    pass), so `_run_lint_core`'s own W128 pass (#68) is already the complete
    one for this path - nothing is read after it returns.
    """
    if not (archive_root / 'fha.yaml').exists():
        return (1, 0, [])
    findings, _registry, _check = whole_check(archive_root, fha_config)
    n_errors = sum(1 for f in findings if f.severity == 'E')
    n_warnings = sum(1 for f in findings if f.severity == 'W')
    e018 = [f for f in findings if f.code == 'E018']
    return n_errors, n_warnings, e018


# ── CLI ───────────────────────────────────────────────────────────────────────

# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Check the archive for problems and report them (a spell-check for your data).

  fha lint                Walk and check the archive; report only
  fha check               The same command, plainer name
  fha lint --fix-ids      Give IDs to records you named in plain English
  fha lint --mint-stubs   Create placeholder records for people named but not filed
  fha lint --changed      Quick check before a commit: report only on files
                          changed since the last commit and the records they
                          link to

Catches broken links, missing dates, contradictions, and people referenced but
never filed. Run it any time something feels off. A full `fha lint` (without
--changed) is still the check before a release and after `fha update-tools`.
Exit: 0 clean, 1 warnings, 2 errors, 3 tool failure."""


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'lint',
        aliases=['check'],
        help='Check the archive for problems, and correct those you ask it to (alias: `fha check`)',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH',
                   help='Archive root (overrides auto-detection)')
    p.add_argument('--spec-root', metavar='PATH',
                   help='Spec docs root (when separate from archive root)')
    p.add_argument('--with-exif', action='store_true',
                   help='Also verify embedded SOURCE: keywords and stray '
                        'documents-root person keywords (W131) via exiftool (slow)')
    p.add_argument('--json', action='store_true', dest='use_json',
                   help='Machine-readable JSON output')
    p.add_argument('--changed', nargs='?', const='HEAD', default=None, metavar='REF',
                   help='Report only on files changed since the git commit REF '
                        '(default HEAD, so: since the last commit) and new files, '
                        'plus the records they link to. Every record is still read '
                        'and the report is what a full lint would say about them; '
                        'findings about scans and photos on disk are always shown, '
                        'and a change to fha.yaml or places.yaml reports the '
                        'whole archive. '
                        'Before a release or after `fha update-tools`, run a '
                        'full lint without it')
    p.add_argument('--timings', action='store_true',
                   help='After the report, print how many seconds each group of '
                        'checks took (to stderr)')
    p.add_argument('--format-check', action='store_true',
                   help='Check formatting only (no fixes)')
    p.add_argument('--format-write', action='store_true',
                   help='Apply conservative formatting fixes')
    p.add_argument('--dry-run', action='store_true',
                   help='Preview mutating operations without writing')
    p.add_argument('--mint-stubs', action='store_true',
                   help='Create person stubs for E005 set')
    p.add_argument('--spawn-questions', action='store_true',
                   help='Append questions to notes/questions.md for E009 contradictions')
    p.add_argument('--fix-claims-fence', action='store_true',
                   help='Wrap hand-written claims that forgot the ```yaml fence (with --dry-run to preview)')
    p.add_argument('--fix-ids', action='store_true',
                   help='Mint IDs for hand-authored id-less records (rename, keep the old name '
                        'as an alias) and for id-less claims inside sources (with --dry-run to preview)')
    p.add_argument('--fix-reciprocal', action='store_true',
                   help='Add the missing mirror edge for each W116 (with --dry-run to preview)')
    p.add_argument('--fix-applied', action='store_true',
                   help='Add the relationships: entry each W115 says an accepted claim is '
                        'missing from, citing the claim (with --dry-run to preview)')
    p.add_argument('--fix-duplicates', action='store_true',
                   help='Remove each relationships: entry W160 names, one that cites no '
                        'evidence beside an entry for the same person that does; an entry '
                        'holding a note, another line or a comment is left for you to '
                        'remove by hand (with --dry-run to preview)')
    p.add_argument('--fix-surnames', action='store_true',
                   help='Write the surname: line each W138 file name implies, so the record '
                        'keeps the surname its file name was sorted under (with --dry-run '
                        'to preview)')
    p.add_argument('--fix-aliases', action='store_true',
                   help="Bring each W111 record's aliases: into step: its own ID, and for a "
                        "person their name and other public names (variants, nicknames, "
                        "birth and married names), so typing [[ in Obsidian finds them by "
                        'name (with --dry-run to preview)')
    # NOTE: the real E011 fixer shipped as the standalone `fha reconcile`
    # (reconcile.py, TOOLING §9) - deliberately NOT re-added here as a fix
    # flag: one owner per mutation, and E011's message names the tool.
    # Original note kept below for the history of the removal:
    # --fix-inventory (an E011 documents-inventory fixer) was removed while
    # unimplemented - a flag that only printed a warning taught users flags might
    # be decorative. Re-add it here with the real fixer when it is built.
    add_no_wait_argument(p)
    p.set_defaults(func=_run_lint)


@heavy_command('fha lint')
def _run_lint(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    spec_root = getattr(args, 'spec_root', None)

    changed_ref = getattr(args, 'changed', None)
    fixing = [flag for flag, on in (
        ('--format-write', getattr(args, 'format_write', False)),
        ('--mint-stubs', getattr(args, 'mint_stubs', False)),
        ('--spawn-questions', getattr(args, 'spawn_questions', False)),
        ('--fix-claims-fence', getattr(args, 'fix_claims_fence', False)),
        ('--fix-ids', getattr(args, 'fix_ids', False)),
        ('--fix-reciprocal', getattr(args, 'fix_reciprocal', False)),
        ('--fix-applied', getattr(args, 'fix_applied', False)),
        ('--fix-duplicates', getattr(args, 'fix_duplicates', False)),
        ('--fix-surnames', getattr(args, 'fix_surnames', False)),
    ) if on]
    if changed_ref is not None and fixing:
        # A fix works on the whole archive; pairing it with a report narrowed
        # to the changed files would hide most of what it touched.
        print(f'ERROR: --changed narrows the report and cannot be used with '
              f'{", ".join(fixing)}, which works on the whole archive. Run '
              f'`fha lint {" ".join(fixing)}` on its own.', file=sys.stderr)
        return EXIT_ERRORS

    result = run_lint(
        archive_root=archive_root,
        fha_config=fha_config,
        with_exif=getattr(args, 'with_exif', False),
        format_check=getattr(args, 'format_check', False),
        format_write=getattr(args, 'format_write', False),
        dry_run=getattr(args, 'dry_run', False),
        mint_stubs=getattr(args, 'mint_stubs', False),
        spawn_questions=getattr(args, 'spawn_questions', False),
        fix_claims_fence=getattr(args, 'fix_claims_fence', False),
        fix_ids=getattr(args, 'fix_ids', False),
        fix_reciprocal=getattr(args, 'fix_reciprocal', False),
        fix_applied=getattr(args, 'fix_applied', False),
        fix_duplicates=getattr(args, 'fix_duplicates', False),
        fix_surnames=getattr(args, 'fix_surnames', False),
        fix_aliases=getattr(args, 'fix_aliases', False),
        spec_root=Path(spec_root) if spec_root else None,
        changed_ref=changed_ref,
    )
    return _cmd_lint(result, archive_root, use_json=getattr(args, 'use_json', False),
                     show_timings=getattr(args, 'timings', False))


# ── Standalone ────────────────────────────────────────────────────────────────

def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha lint',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--root', metavar='PATH')
    parser.add_argument('--spec-root', metavar='PATH')
    parser.add_argument('--with-exif', action='store_true')
    parser.add_argument('--json', action='store_true', dest='use_json')
    parser.add_argument('--changed', nargs='?', const='HEAD', default=None, metavar='REF')
    parser.add_argument('--timings', action='store_true')
    parser.add_argument('--format-check', action='store_true')
    parser.add_argument('--format-write', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--mint-stubs', action='store_true')
    parser.add_argument('--spawn-questions', action='store_true')
    parser.add_argument('--fix-claims-fence', action='store_true')
    parser.add_argument('--fix-ids', action='store_true')
    parser.add_argument('--fix-reciprocal', action='store_true')
    parser.add_argument('--fix-applied', action='store_true')
    parser.add_argument('--fix-duplicates', action='store_true')
    parser.add_argument('--fix-surnames', action='store_true')
    parser.add_argument('--fix-aliases', action='store_true')
    add_no_wait_argument(parser)
    args = parser.parse_args(argv)
    return _run_lint(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
