#!/usr/bin/env python3
"""
person.py - fha person: deterministic person-field write-backs (TOOLING §3c).

  fha person new "Full Name" [--sex M|F|intersex|unknown] [--gender TEXT]
                 [--birth DATE] [--death DATE] [--dry-run] [--root PATH]
  fha person promote <p-id> [--into FOLDER] [--dry-run] [--root PATH]
  fha person rename <p-id> "New Name" [--keep-variant] [--surname TEXT]
                     [--dry-run] [--root PATH]
  fha person set-living <p-id> true|false|unknown [--dry-run] [--root PATH]
  fha person set-sex <P-id> M|F|intersex|unknown [--dry-run] [--root PATH]
  fha person set-external-id <P-id> SITE ID [--replace | --duplicate | --remove] [--dry-run] [--root PATH]
  fha person set-external-reviewed <P-id> SITE [--date DATE] [--id ID] [--dry-run] [--root PATH]
  fha person set-external-reviewed --from-file ROWS.csv [--dry-run | --yes] [--root PATH]
  fha person tag <p-id> (--add TAG... | --remove TAG... | --list) [--dry-run] [--root PATH]
  fha person aka <p-id> (--add NAME [--private [MARKER]] | --remove NAME | --list) [--field FIELD] [--dry-run] [--root PATH]
  fha person restrict <p-id> [--off] [--dry-run] [--root PATH]
  fha person relate <p-id> (--parent|--child|--sibling|--spouse) <p-id2>
                     [--subtype WORD] [--reciprocal] [--dry-run]
  fha person relate <p-id> --remove <p-id2> [--dry-run]
  fha person estimate <p-id> [--birth DATE|-] [--death DATE|-] [--dry-run]
  fha person edit <p-id> --section biography|stories|research|questions
                   (--text TEXT | --file PATH) [--append | --first] [--dry-run]
  fha person note <p-id> --section stories|research|questions --text TEXT [--first] [--dry-run]

The `living:` flag is the switch every privacy decision hangs on: `fha site`,
`fha gedcom`, and `fha packet` all redact (or refuse) around it, and `unknown`
is treated as living - the safe default (SPEC §9, §19). Until this tool, the
flag could only be changed by hand-editing a person record's YAML frontmatter.
`fha person set-living` is the safe one-line switch: when someone dies, or a
"person" born in 1850 is obviously not living, the human (or a skill acting on
the human's explicit yes) flips the flag with one command.

This module opens the `fha person` namespace for every deterministic
person-record write-back that used to require a hand edit: `new` (mint a
brand-new person from nothing), `promote` (graduate a stub to curated),
`rename` (correct a name: frontmatter, files, and the couple folder text -
issue #51), `set-living` (the privacy flag), `relate` (an unsourced
relationships: belief), `estimate` (the provisional birth:/death: fields),
and `edit`/`note` (the curated profile's prose sections). The verbs below
`new` share one shape: an engine (`run_*`) that validates, locates the
record by scanning `people/` (never the index), performs surgical text
edits, and returns a `_lib.Result`; a thin `_cmd_*` renders it. `new` is the
one exception to "locate": there is no existing record to find, so it mints
a fresh P-id and writes a brand-new stub instead of editing one - see its
own design-rule bullet below. `promote` is the one verb whose WRITE is a
shared _lib engine (`_lib.promote_person_record`) because `fha views
brackets --fix-promote` batch-applies the identical operation - see its own
bullet too. `rename` is the one verb that touches MULTIPLE files (frontmatter,
the profile filename, the research companion filename, stale generated
companions, and conditionally a folder) - see its own section's module
comment for why each piece is handled the way it is.

DESIGN RULES (why the code looks the way it does)
-------------------------------------------------
- **`new` mints, it never locates.** Every verb below it resolves an EXISTING
  record through `_locate_person`; `new` is the one entry point that creates
  a record from nothing, and it is the parity command behind every "+ add
  person" button (plan 17 BUILD §3.3 option b). It shares
  `_lib.render_stub_content`/`render_person_body_scaffold`/`stub_filename`/
  `mint_ids` with `fha stubs`, so a human deliberately typing a name here and
  an automatic scan finding an unresolved reference in `fha stubs` produce
  byte-identical stub records - this module invents no parallel rendering
  logic. The record's full body (purpose block, `## Sources` placeholder,
  the four hand-written sections) is scaffolded from the start (#75/#76) -
  a stub is no longer frontmatter-only. Every input (name, sex,
  birth/death) is validated BEFORE `mint_ids` draws an ID, so a bad flag
  never burns one; `--dry-run` still draws a real ID via `mint_ids` (the same
  contract `fha stubs --from-names --dry-run` uses) so the preview's filename
  and content match a live run exactly, even though nothing is persisted -
  the ID is simply never referenced by any file, so it is as good as unminted.
- **Locate by scanning, never the index.** Every verb resolves a P-id by
  scanning `people/` for the `_{P-id}.md` filename suffix
  (`_lib.find_person_record_path`), so a stale or absent `.cache/index.sqlite`
  can never block or misdirect a write - the same rule `fha claim` follows.
  The four verbs below set-living (relate/estimate/edit/note) share one
  `_locate_person` prelude for the id-shape check, the scan, and the
  merged-tombstone refusal. `set-living` is the one exception: it predates
  that helper and keeps its OWN inline prelude, because its refusals name the
  flag specifically - the merged-tombstone message points at
  `fha person set-living <survivor> <value>` (pinned by test), and the
  no-frontmatter message says "nowhere safe to write the flag" - wording the
  shared, verb-agnostic `_locate_person` cannot produce. Folding set-living in
  would either lose that wording or push a flag-specific callback into the
  shared helper, so the duplication is kept deliberately here. Stubs and
  curated profiles are both editable; generated companion files are never
  candidates. (`estimate`'s optional "a sourced claim already covers this"
  warning is the one place a verb *reads* the index - and only as a soft,
  best-effort note; a missing or stale index never blocks the write, it just
  means the warning cannot be offered.)
- **The edit is text surgery, not a YAML round-trip.** Only the touched
  line(s) change; key order, hand comments, and every other byte survive.
  Reading and writing go through `read_text_exact`/`write_text_exact_atomic`
  so a CRLF-authored record churns only the edited lines - `set-living`'s
  pattern, reused by every verb below it.
- **Every write lands whole or not at all.** The writer is
  `_lib.write_text_exact_atomic` (temp file, fsync, `os.replace`), never the
  truncating `write_text_exact`. A person record is frequently the archive's
  only copy of that ancestor. The failure that matters here is therefore not
  "the edit did not happen" (every verb below refuses cleanly and says so) but
  a disk that fills, or a process that dies, between the truncate and the last
  byte: a truncating writer leaves a record that is half a file, and the verb
  then reports a refusal over a record it has already destroyed. That is the
  one outcome no message can walk back. With the atomic writer a raise means
  the old bytes are still there, which is what the refusals already promise.
  `relate`'s `--reciprocal` rollback rests on the same guarantee: it puts the
  FIRST file's text back, and can ignore the second because a failed write
  there left nothing behind to undo.
- **Refuse rather than guess.** Before anything is written to frontmatter, the
  rewrite is re-parsed with the shared `_lib.frontmatter_edit_problem`: it
  must still parse, `id` must be unchanged, and no field outside the verb's
  declared `changed_keys` may appear, disappear, or change value. Any
  failure - including a lookalike line the editor cannot own with certainty -
  is a plain refusal with nothing written. Body-section edits (`edit`/`note`)
  have no YAML to re-parse, so their safety comes from construction instead:
  the rewrite is built by slicing `lines[]` around a located span, so bytes
  outside that span are never touched.
- **A merged tombstone is never edited.** Readers resolve through
  `merged_into` (SPEC §9), so writing to either side of a merge would fork the
  truth; `_locate_person` refuses and names the surviving record to edit
  instead. `relate` checks BOTH ends (the target of a new tie can be a
  tombstone too).
- **`promote` is explicit and shares one engine; direct-line people go to a
  couple folder, everyone else can go to `people/connections/` (#80).** SPEC
  §4's stub -> curated graduation is curiosity-driven and human-directed, so
  this verb (and the previewed `fha views brackets --fix-promote`) is the
  ONLY way a record leaves people/stubs/ by tool - the narrow carve-out to
  `fha stubs`' never-moves-a-stub rule. For a direct-line person the
  destination couple folder is DERIVED (never guessed) from root_person via
  `_lib.build_ahnentafel_map`, which makes this the one verb that
  hard-requires a fresh index. A person with NO derived position is not
  stuck: `--into connections/` files them flat in `people/connections/`
  (SPEC §12.3) instead - the same tier flip and body-section backfill, no
  numbering, no couple folder; called with no `--into` at all, a non-direct
  person is refused plainly with that exact command named (their stub is a
  legitimate resting state either way, so nothing is forced). The position is
  still derived even on the connections path - not to pick a folder there (it
  is always the same flat one), but to REFUSE a genuinely direct-line person
  routed into connections/ by mistake (SPEC §12.2 and §12.3 are mutually
  exclusive: direct line numbers into a couple folder, everyone else files
  flat). The writes (tier flip, #76 body-section backfill, move, and carrying
  an EXISTING research companion along if there is one - never scaffolding a
  fresh one) live in `_lib.promote_person_record`, transactional with
  rollback, so the single verb and the batch fix cannot drift - the engine
  itself never cares which kind of folder the destination is. The word
  matters: the DEPRECATED top-level spelling of `fha process` must never be
  written; the subcommand form `fha person promote` is the name.
- **`relate` records a belief, not a claim.** Every entry it writes carries
  `status: hypothesis` - unconditionally, no `--status` flag. A sourced edge
  only ever arrives the way SPEC §9 describes: an accepted `relationship`
  claim, applied to the person record by hand or by `fha lint --fix-reciprocal`
  for the mirror side. Giving this verb a way to write `status: accepted` (or
  omit `status:`) would let an unsourced guess masquerade as a sourced fact -
  the one thing this whole archive exists to prevent. `--remove`
  (`run_unrelate`) keeps to the same line from the other side: it takes away
  only a tie no accepted claim makes, and answers a proven one with its claim. (An
  earlier sketch had an open `--status hypothesis|...` flag; this is a deliberate
  deviation.)
- **`estimate` never contests a sourced claim.** SPEC §9's provisional
  `birth:`/`death:` fields are superseded automatically by a matching claim;
  this verb still writes what is asked (the human is the gate) but warns when
  an accepted claim already exists, so the write is never silently pointless.
- **`edit`/`note` never touch frontmatter or another section.** Each locates
  exactly one `## Heading` span (the heading to the next `## ` heading, or
  EOF) and replaces or extends only that slice. `edit` defaults to replace
  (the curated-writing path: a human or `write-biography` has a finished
  paragraph); `note` is always append (the casual, human-typed-a-thought path)
  and refuses outright - rather than silently misplacing text - when the
  section's existing `<!-- private -->` fencing is unclosed.
- **No stdin mode.** `edit` takes `--text` or `--file`, never a bare stdin
  read: an interactive read blocks forever under a harness that does not
  attach a TTY (a real failure mode on Windows), and there is no way for the
  tool to tell "no --text" apart from "waiting on piped input" without one.
  This departs from the BUILD sketch's assumption of a stdin fallback.
- **No verb here flips `living:` on its own, or re-derives
  `relationships:` from claims.** Those stay human (or reindex) decisions;
  this module only ever performs the one edit it was asked for. (The one
  other writer of `living:` is the human's own accept of a death claim,
  `fha claim … --status accepted` (#246), through the same `_lib` writer.)
- **Success exits 0; a real but non-blocking issue exits `EXIT_WARNINGS`.**
  `set-living`/`relate`/`estimate` fold every non-refusal outcome into 0 (ok,
  already-recorded, dry-run) - a warning-level MESSAGE is not the same as a
  warning EXIT CODE, and none of their soft notes (an unrecognised subtype
  word, a sourced claim that already covers a provisional date) block or
  contest the write, so the exit code stays clean. `edit` is the one
  exception: dropping a human's `<!-- private -->` redaction by replacing a
  section is a privacy-adjacent change the human could easily miss in a
  chained script, so - and only there - a warning message also raises the
  exit code, in both a live write and its `--dry-run` preview.

CODE MAP
--------
  (the living-flag writer lives in _lib since #246, because `fha claim` flips
   the flag too when a death is accepted; these names are aliases of it)
  _normalize_living           - _lib.normalize_living: bool/str/None -> comparable str/None
  _key_line_indexes           - _lib.frontmatter_key_line_indexes: column-0 `key:` lines
  _frontmatter_edit_problem   - _lib.living_edit_problem: the living-specific guard
  run_set_living              - _lib.set_person_living: validate, locate, edit
  run_set_sex                 - same shape for sex:, ends with the brackets nudge
  run_set_external_id         - one key in external_ids: (WikiTree id etc.); refuses an id another
                                 person holds; adds, swaps and removes extra pages
                                 (external_duplicates:, _make_main_page, _set_extra_page)
  _people_external_ids / _external_id_taken - one read of every person's ids, and who holds one
  _external_site_problem / _external_id_problem / _external_block_problem /
  _set_external_entry         - the checks and the one-line edit external_ids: and
                                 external_reviewed: share
  run_set_external_reviewed   - the day someone last looked at a person on a site (external_reviewed:)
  _read_looks_file / run_set_external_reviewed_from_file - the same from a CSV log, all rows or none
  run_person_tags             - add/remove/list `tags:`; reuses the archive's spelling, flags a close one
  run_person_aka              - other names (`also_known_as:` and the rest), `aliases:` kept in step
  run_person_restrict         - `restricted: true` / `--off`; says plainly it is a privacy change
  -- shared prelude for every verb below set-living --
  _refuse_result / _not_found_result - the two non-happy Result shapes every
                                 verb returns, factored so they cannot drift
  _locate_person               - id-shape check + scan lookup + merged-tombstone
                                 refusal; the one prelude relate/estimate/edit/note share
  -- new --
  _normalize_sex_input        - case-fold a --sex value onto its canonical
                                 PERSON_SEX_VALUES spelling ('m' -> 'M')
  run_new                      - validate, mint a P-id, render + write the
                                 stub; the one verb that mints instead of locating
  -- promote --
  _normalize_into_raw          - shared --into value normalization, so the
                                 connections/ interception and the ordinary
                                 folder validator can't disagree on it (#80)
  _validate_into_folder        - the --into FOLDER override's plain-refusal gate
                                 for an ordinary couple-folder override
  run_promote                  - decide (already/non-direct/connections/couple
                                 destination), then apply via the shared
                                 _lib.promote_person_record
  -- rename --
  _fm_top_level_key_span       - locate one top-level frontmatter key's full span
                                 (this file's own copy of confirm.py's _fm_key_span)
  _norm_variant_text           - case/whitespace-insensitive comparison key
  _append_name_variant         - file the OLD name into name_variants: (--keep-variant)
  _split_couple_folder_name    - parse a couple folder's free-form text (prefix,
                                 '+'-joined partner segments, bracket suffix)
  _renamed_couple_folder_name  - REPLACE the one segment matching the old name,
                                 or (None, reason) when 0 or 2+ segments match
  _folder_rename_blocker       - the Windows cwd-inside-folder guard (issue #51)
  run_rename                    - frontmatter -> profile/research file renames ->
                                 delete stale GENERATED companions -> (best-effort)
                                 couple-folder rename; returns a _lib.Result
  -- relate --
  RELATION_TYPES, _RECIPROCAL_RELATION, KIN_SUBTYPES - the closed vocabularies
  _relationship_entry_exists  - idempotency test: same target id + type already there?
  _relationship_item_lines    - the new entry's YAML lines, unindented
  _insert_relationship_entry  - surgical append/create of the relationships: block
  run_relate                  - validate both ends, dedupe, write (+ mirror), Result
  run_unrelate                - take the ties no accepted claim makes off both records, Result
  -- estimate --
  _edtf_gloss                  - plain-language gloss for a normalized EDTF value
  _accepted_vital_claim_exists - soft index read: does an accepted claim already win?
  run_estimate                 - validate dates, locate, edit birth:/death:, Result
  -- edit / note (curated prose sections) --
  SECTION_HEADINGS, _PRIVATE_OPEN/_PRIVATE_CLOSE - section keys and redaction markers
  (the '## Heading' locate/append primitives are the shared _lib helpers:
   section_bounds + lines_end_with_newline + create_section_at_eof +
   append_paragraph_to_section, also used by fha source note)
  _locate_section / _ends_with_newline / _create_section_at_eof / _append_to_section
                                 - thin local wrappers over those _lib helpers
  _replace_section               - swap a section's whole content (replace mode)
  run_edit_note                  - swap ONE append-log entry (workbench per-entry edit;
                                   matched by exact text via replace_paragraph_in_section)
  run_edit                      - replace/append one section; Result
  run_note                      - append-only note; refuses on an unclosed private fence
  -- split --
  _cmd_split                    - `fha person split`: the command line of tools/person_split.py,
                                 which works out the plan and writes nothing
  _emit / _cmd_* / _add_*_arguments / register / _standalone_main
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import dataclasses
import datetime
import difflib
import json
import os
import re
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import yaml

from _lib import (
    FieldEdit,
    PERSON_FRONTMATTER_KEY_ORDER,
    drop_person_aliases,
    person_alias_mirror,
    same_name_key,
    yaml_alias_entry,
    archive_tag_spellings,
    edit_frontmatter_field,
    fha_launcher,
    is_research_status_tag,
    restricted_field_plan,
    restricted_site_note,
    shell_quote,
    tag_slug,
    tag_text,
    index_after_write,
    relationship_nature_word,
    accepted_claims_naming,         # does an accepted claim make this tie
    drop_relationship_entries,      # take entries off a record's relationships: list
    person_alias_map,
    read_person_records,
    relationship_entry_claim_ids,
    relationship_entry_proofs,
    relationship_entry_is_guess,
    relationship_entry_support,
    relationship_entry_target,
    RELATIONSHIP_ENTRY_ROLES,
    page_notes,
    comments_dropped,
    external_page_comments,
    without_main_page_comments,
    fm_key_pattern,
    EXTERNAL_DUPLICATES,  # a person's other pages on a site (SPEC A.7)
    external_id_adds_tree,
    external_pages,
    set_duplicate_page,
    same_external_id,     # an Ancestry bare number and tree/number are one profile
    parse_questions,      # question entries, to check a --working-answer h-id exists
    strip_link_wrapper,
    LIVING_VALUES as _LIB_LIVING_VALUES,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FRONT_RE,
    FhaConfigError,
    INDEX_SCHEMA_VERSION,
    PERSON_SEX_VALUES,
    AmbiguousCoupleFolderError,
    PromotionError,
    Result,
    append_paragraph_to_section,
    ensure_section_in_order,
    prepend_paragraph_to_section,
    build_ahnentafel_map,
    claim_is_own_vital,
    person_section_is_unfilled,
    configure_utf8_stdout,
    duplicate_name_problems,
    duplicate_person_name_message,
    find_people_by_name,
    unreadable_people_note,
    parse_filename,
    couple_folder_dirs,
    couple_folder_for_prefix,
    couple_folder_prefix,
    create_section_at_eof,
    external_reviewed_days,
    extract_bare_ids,
    find_person_record_path,
    fmt_id_display,
    folder_name_text,
    format_edtf_error,
    format_person_sex_error,
    frontmatter_key_line_indexes,
    frontmatter_edit_problem,
    frontmatter_fence_span,
    frontmatter_value_end,
    humanize_edtf,
    id_type_of,
    IdsInUse,
    is_generated_file,
    is_merged_meta,
    is_valid_edtf,
    is_valid_id,
    iso_day,
    lines_end_with_newline,
    living_edit_problem,
    load_fha_yaml,
    mint_ids,
    person_name_key,
    normalize_date,
    normalize_id,
    normalize_living,
    open_index_db,
    promote_person_record,
    read_text_exact,
    reapply_newline,
    relationship_entry_hypothesis,  # an entry's hypothesis: h-... link (SPEC §9)
    relocate_person_in_index,
    render_person_body_scaffold,
    render_stub_content,
    replace_paragraph_in_section,
    replace_section_content,
    research_companion_filename,
    resolve_root_arg,
    resolve_root_generation,
    root_generation_seed_position,
    result_fail,
    resync_person_profile_rows,
    section_bounds,
    sqlite_cache_schema_status,
    stub_filename,
    recorded_surname,
    set_surname_line,
    sync_person_aliases,
    walk_files,
    write_text_exact_atomic,
    convert_written_links,
    link_writer,
    plan_rename_links,
    rename_link_writer,
    rename_links_message,
    write_rename_links,
    rename_links_stuck,
    rename_links_stuck_text,
    yaml_edtf,
    yaml_inline,
    safe_load_yaml,
    scalar_line_comment,
    set_person_living,
)

configure_utf8_stdout()

# The living flag's vocabulary, its line helpers and its writer moved to
# `_lib` (#246: `fha claim` flips the flag too when a death is accepted, and
# tools never import tools). The old names stay, so set-sex/estimate/etc.
# and the tests read exactly what they always did.
LIVING_VALUES = _LIB_LIVING_VALUES
_normalize_living = normalize_living
_key_line_indexes = frontmatter_key_line_indexes
_frontmatter_edit_problem = living_edit_problem


# ── The engine ────────────────────────────────────────────────────────────────

run_set_living = set_person_living


def _replace_scalar_line(line: str, key: str, value: str) -> str:
    """Rewrite one `key:` line to `value` (already rendered, e.g. through
    `yaml_inline`), keeping a real trailing comment.

    Where the old value ends comes from the YAML reader
    (`_lib.scalar_line_comment`), not from the first `#` on the line: a
    quoted `name: 'Mary Lot #2 Smith'` holds its `#`, and taking it for a
    comment left `#2 Smith'` behind on every rename (#367 review)."""
    cr = '\r' if line.endswith('\r') else ''
    body = line[:-1] if cr else line
    if not re.match(rf'^{re.escape(key)}:', body):  # caller matched the key already
        return line
    return f'{key}: {value}{scalar_line_comment(body)}{cr}'


def run_set_profile_photo(
    archive_root: Path, person_id: str, value: str, dry_run: bool = False,
) -> Result:
    """Set one person record's `profile_photo:` field (SPEC.md - the portrait
    shown on their page and as a tree thumbnail); return a Result.

    `value` is written as given - a filename, path, or S-id - and resolved
    leniently at site-generation time, not validated here: an unresolvable
    reference just means no portrait shows, never a write-time refusal,
    matching how the site already treats a missing/broken hero or embed
    reference. `data` is {'status': 'ok'|'already'|'dry-run'|'not-found'|
    'merged'|'refused', 'person_id', 'path', 'old', 'new'}. Same surgical-
    single-line-replace shape as `run_set_living` above.
    """
    result = Result(data={
        'status': None, 'person_id': None, 'path': None, 'old': None, 'new': None,
    })

    def _refuse(status: str, message: str) -> Result:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = status
        result.add('error', message)
        return result

    val = str(value).strip()
    if not val:
        return _refuse('refused', 'give a filename, path, or S-id for the photo. Nothing was changed.')
    result.data['new'] = val

    if not (is_valid_id(person_id) and id_type_of(person_id) == 'P'):
        return _refuse(
            'refused',
            f'{person_id!r} is not a valid person ID. p-ids look like p-2b3c4d5e6f: '
            'a p, a dash and 10 characters from the archive alphabet.')
    pid = normalize_id(person_id)
    result.data['person_id'] = fmt_id_display(pid)

    path = find_person_record_path(archive_root, pid)
    if path is None:
        result.ok = False
        result.exit_code = EXIT_WARNINGS
        result.data['status'] = 'not-found'
        result.add('warning',
                   f'No person record found for {fmt_id_display(pid)} under '
                   f'{archive_root / "people"} - check the id with '
                   f'`fha find {fmt_id_display(pid)}`.',
                   next_step='fha find ' + fmt_id_display(pid))
        return result
    result.data['path'] = str(path)

    try:
        text = read_text_exact(path)
    except OSError as e:
        return _refuse('refused', f'cannot read {path}: {e}. Check the file is '
                       'not open in another program and try again.')

    fm = FRONT_RE.match(text)
    if fm is None:
        return _refuse(
            'refused',
            f'{path.name} has no frontmatter block (the header between --- lines '
            f'at the top of the file), so there is nowhere safe to write the field. '
            f'Open {path} and add the header by hand, then run `fha lint`. '
            'Nothing was written.')
    try:
        before_meta = safe_load_yaml(fm.group(1))
    except yaml.YAMLError:
        before_meta = None
    if not isinstance(before_meta, dict):
        return _refuse(
            'refused',
            f'the header of {path.name} does not read as YAML, so editing it '
            f'automatically could make things worse. Open {path}, fix the header '
            'by hand (run `fha lint` to see the problem line), then retry. '
            'Nothing was written.')

    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    if is_merged_meta(before_meta):
        result.exit_code = EXIT_FAILURE
        result.ok = False
        result.data['status'] = 'merged'
        survivor = normalize_id(str(before_meta.get('merged_into') or ''))
        if survivor and is_valid_id(survivor):
            result.add('error',
                       f'{label} was merged into {fmt_id_display(survivor)} - this record '
                       'is a tombstone that readers resolve through, so the profile photo '
                       'lives on the surviving record. Set it there instead.')
        else:
            result.add('error',
                       f'{label} is a merged tombstone, but its merged_into: pointer is '
                       'missing or malformed, so the surviving record cannot be named. '
                       f'Find it with `fha find {fmt_id_display(pid)}`. Nothing was written.')
        return result

    old = str(before_meta.get('profile_photo') or '').strip() or None
    result.data['old'] = old

    if old == val:
        result.data['status'] = 'already'
        result.add('info', f'{label} already has this profile photo - nothing to change.')
        return result

    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse(
            'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and set profile_photo: {val} by hand, then run '
            '`fha lint`. Nothing was written.')
    start, end = bounds

    key_lines = _key_line_indexes(lines, start + 1, end, 'profile_photo')
    new_lines = list(lines)
    if len(key_lines) > 1:
        return _refuse(
            'refused',
            f'{path.name} has more than one top-level profile_photo: line in its '
            'header, so the right one to edit cannot be chosen safely. Open '
            f'{path} and fix the duplicate by hand, then run `fha lint`. '
            'Nothing was written.')
    if key_lines and 'profile_photo' not in before_meta:
        return _refuse(
            'refused',
            f'{path.name} has a profile_photo: line that belongs to another '
            "field's value, not a real profile_photo field, so it cannot be "
            f'edited safely. Open {path} and add a top-level profile_photo: {val} '
            'line by hand, then run `fha lint`. Nothing was written.')
    # The filename is free text: a ` #` or `: ` in it (`Grandpa #2.jpg`)
    # written bare would truncate as a YAML comment or corrupt the header, so
    # it takes the shared yaml_inline quoting rule like every other free-text
    # frontmatter write.
    val_yaml = yaml_inline(val)
    if key_lines:
        new_lines[key_lines[0]] = _replace_scalar_line(lines[key_lines[0]], 'profile_photo', val_yaml)
    elif 'profile_photo' in before_meta:
        return _refuse(
            'refused',
            f'the profile_photo field in {path.name} is not written as its own '
            f'line, so it cannot be edited safely. Open {path} and set '
            f'profile_photo: {val} by hand, then run `fha lint`. Nothing was written.')
    else:
        cr = '\r' if lines[start].endswith('\r') else ''
        name_lines = _key_line_indexes(lines, start + 1, end, 'name')
        insert_at = (name_lines[0] + 1) if name_lines else end
        new_lines.insert(insert_at, f'profile_photo: {val_yaml}{cr}')

    new_text = '\n'.join(new_lines)
    problem = frontmatter_edit_problem(new_text, before_meta=before_meta,
                                       changed_keys={'profile_photo'})
    if problem is not None:
        return _refuse(
            'refused',
            f'Refusing to change {label}: {problem}, so saving could corrupt the '
            f'record. Nothing was written. Open {path} and set profile_photo: {val} '
            'by hand, then run `fha lint` to check it.')

    old_display = old or '(none)'
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would set {label} profile_photo: {old_display} -> {val}.')
        for dline in difflib.unified_diff(
            text.splitlines(), new_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        write_text_exact_atomic(path, reapply_newline(new_text, text))
    except OSError as e:
        return _refuse(
            'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere and '
            'the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'{label} profile photo is now {val}.', path=path)
    # The workbench rebuilds a stale index itself before rendering, so it needs
    # no instruction; `fha site` does not - it opens the index strictly and
    # stops on "index is stale" - so its half of this line has to name the
    # rebuild first. The portrait itself is read from the record either way.
    # The index line stands alone: the command line drops it once the index
    # has caught up with this write (`index_after_write`).
    result.add('info',
               'Before rebuilding the shared site, run `fha index`: a site build '
               'stops rather than publish from an out-of-date index.',
               next_step='fha index')
    result.add('info',
               'Next: reload the workbench to see it on the page and in the tree '
               '(it refreshes the index itself), or run `fha site` to rebuild the '
               'shared site.')
    return result


def run_set_sex(
    archive_root: Path, person_id: str, value: str, dry_run: bool = False,
) -> Result:
    """Set one person record's `sex:` field (SPEC §9: M | F | intersex |
    unknown); return a Result.

    The one frontmatter fact the Ahnentafel derivation reads: a parent with
    `sex: F` takes the mother/odd slot, anything else the father/even one, and
    a lone linked parent with no usable value is placed by DEFAULT (W120). Until
    this verb existed a correction was a hand edit with nothing to say "the
    folder numbers above this person may have shifted" - so a live change ends
    with that nudge, in the order that actually works: `fha index` first
    (placement is derived from the INDEXED sex:, and this write just made the
    index stale), then `fha views brackets` (`--realign` to apply, which
    refuses on a stale index rather than renaming folders from old data). Same
    surgical-single-line-replace shape as `run_set_living`/`run_set_profile_photo`:
    validate before any read, pre-write guard before any write, the file is
    updated in exactly one line or untouched. `data` is {'status':
    'ok'|'already'|'dry-run'|'not-found'|'merged'|'refused', 'person_id',
    'path', 'old', 'new'}.
    """
    result = Result(data={
        'status': None, 'person_id': None, 'path': None, 'old': None, 'new': None,
    })

    def _refuse(status: str, message: str) -> Result:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = status
        result.add('error', message)
        return result

    val = _normalize_sex_input(value)
    if not val or val not in PERSON_SEX_VALUES:
        return _refuse('refused', format_person_sex_error(value))
    result.data['new'] = val

    if not (is_valid_id(person_id) and id_type_of(person_id) == 'P'):
        return _refuse(
            'refused',
            f'{person_id!r} is not a valid person ID. p-ids look like p-2b3c4d5e6f: '
            'a p, a dash and 10 characters from the archive alphabet.')
    pid = normalize_id(person_id)
    result.data['person_id'] = fmt_id_display(pid)

    path = find_person_record_path(archive_root, pid)
    if path is None:
        result.ok = False
        result.exit_code = EXIT_WARNINGS
        result.data['status'] = 'not-found'
        result.add('warning',
                   f'No person record found for {fmt_id_display(pid)} under '
                   f'{archive_root / "people"} - check the id with '
                   f'`fha find {fmt_id_display(pid)}`.',
                   next_step='fha find ' + fmt_id_display(pid))
        return result
    result.data['path'] = str(path)

    try:
        text = read_text_exact(path)
    except OSError as e:
        return _refuse('refused', f'cannot read {path}: {e}. Check the file is '
                       'not open in another program and try again.')

    fm = FRONT_RE.match(text)
    if fm is None:
        return _refuse(
            'refused',
            f'{path.name} has no frontmatter block (the header between --- lines '
            f'at the top of the file), so there is nowhere safe to write the field. '
            f'Open {path} and add the header by hand, then run `fha lint`. '
            'Nothing was written.')
    try:
        before_meta = safe_load_yaml(fm.group(1))
    except yaml.YAMLError:
        before_meta = None
    if not isinstance(before_meta, dict):
        return _refuse(
            'refused',
            f'the header of {path.name} does not read as YAML, so editing it '
            f'automatically could make things worse. Open {path}, fix the header '
            'by hand (run `fha lint` to see the problem line), then retry. '
            'Nothing was written.')

    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    if is_merged_meta(before_meta):
        result.exit_code = EXIT_FAILURE
        result.ok = False
        result.data['status'] = 'merged'
        survivor = normalize_id(str(before_meta.get('merged_into') or ''))
        if survivor and is_valid_id(survivor):
            result.add('error',
                       f'{label} was merged into {fmt_id_display(survivor)} - this record '
                       'is a tombstone that readers resolve through, so sex: lives on '
                       'the surviving record. Set it there: '
                       f'`fha person set-sex {fmt_id_display(survivor)} {val}`.')
        else:
            result.add('error',
                       f'{label} is a merged tombstone, but its merged_into: pointer is '
                       'missing or malformed, so the surviving record cannot be named. '
                       f'Find it with `fha find {fmt_id_display(pid)}`. Nothing was written.')
        return result

    old_raw = before_meta.get('sex')
    old = str(old_raw).strip() if old_raw is not None and str(old_raw).strip() else None
    result.data['old'] = old

    if 'sex' in before_meta and old == val:
        result.data['status'] = 'already'
        result.add('info', f'{label} is already sex: {val} - nothing to change.')
        return result

    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse(
            'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and set sex: {val} by hand, then run `fha lint`. '
            'Nothing was written.')
    start, end = bounds

    key_lines = _key_line_indexes(lines, start + 1, end, 'sex')
    new_lines = list(lines)
    if len(key_lines) > 1:
        return _refuse(
            'refused',
            f'{path.name} has more than one top-level sex: line in its header, '
            'so the right one to edit cannot be chosen safely. Open '
            f'{path} and fix the duplicate by hand, then run `fha lint`. '
            'Nothing was written.')
    if key_lines and 'sex' not in before_meta:
        return _refuse(
            'refused',
            f'{path.name} has a sex: line that belongs to another field\'s value, '
            'not a real sex field, so it cannot be edited safely. Open '
            f'{path} and add a top-level sex: {val} line by hand, then run '
            '`fha lint`. Nothing was written.')
    if key_lines:
        new_lines[key_lines[0]] = _replace_scalar_line(lines[key_lines[0]], 'sex', val)
    elif 'sex' in before_meta:
        return _refuse(
            'refused',
            f'the sex field in {path.name} is not written as its own line, so it '
            f'cannot be edited safely. Open {path} and set sex: {val} by hand, '
            'then run `fha lint`. Nothing was written.')
    else:
        # Key absent: insert in the person template's field order (SPEC §9 -
        # after name / name_variants / face_tags, before living:), else just
        # before the closing ---.
        cr = '\r' if lines[start].endswith('\r') else ''
        after = [
            i for key in ('name', 'name_variants', 'face_tags')
            for i in _key_line_indexes(lines, start + 1, end, key)
        ]
        if after:
            insert_at = max(after) + 1
            # A multi-line list value (name_variants:) continues on indented
            # lines - skip past them so the new key lands at column 0 between
            # fields, not inside a list.
            while insert_at < end and (lines[insert_at].startswith((' ', '\t', '-'))
                                       or not lines[insert_at].strip()):
                insert_at += 1
        else:
            living_lines = _key_line_indexes(lines, start + 1, end, 'living')
            insert_at = living_lines[0] if living_lines else end
        new_lines.insert(insert_at, f'sex: {val}{cr}')

    new_text = '\n'.join(new_lines)
    problem = frontmatter_edit_problem(new_text, before_meta=before_meta,
                                       changed_keys={'sex'})
    if problem is not None:
        return _refuse(
            'refused',
            f'Refusing to change {label}: {problem}, so saving could corrupt the '
            f'record. Nothing was written. Open {path} and set sex: {val} by hand, '
            'then run `fha lint` to check it.')

    old_display = old if 'sex' in before_meta and old else '(absent)'
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would set {label} sex: {old_display} -> {val}.')
        for dline in difflib.unified_diff(
            text.splitlines(), new_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        write_text_exact_atomic(path, reapply_newline(new_text, text))
    except OSError as e:
        return _refuse(
            'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere and '
            'the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'{label} is now sex: {val} (was {old_display}).', path=path)
    # The nudge this verb exists for: sex decides which Ahnentafel slot a
    # parent takes, so a correction can shift every folder number above them.
    # Order matters here. `fha views brackets` derives placement from the
    # indexed sex: (`_lib.build_ahnentafel_map` reads persons.sex out of
    # .cache/index.sqlite), and this write has just made that index stale - so
    # a bracket check run first reports the OLD placement, and --realign
    # refuses outright rather than renaming folders from stale data. Reindexing
    # is the first step, not an afterthought. On the command line the index
    # usually catches up in the same run (`index_after_write`), which drops
    # the reindex line; the brackets line must read right either way.
    result.add('info',
               'Sex decides Ahnentafel placement (father/even vs mother/odd slot).')
    result.add('info',
               'Next: run `fha index` so the folder numbering is worked out from '
               'the corrected record.',
               next_step='fha index')
    result.add('info',
               'If this person is a direct-line ancestor, run '
               '`fha views brackets` to check the folder numbering - '
               '`fha views brackets --realign` previews and applies any shift. '
               'Brackets reads the index, so while the index is out of date it '
               'still shows the old placement and --realign will not run at all.',
               next_step='fha views brackets')
    return result


# ── tag / restrict (one header line each) ────────────────────────────────────

_NEAR_TAG_CUTOFF = 0.85   # how alike two tag page names must be to be called close


def _launcher_cmd(*parts: str) -> str:
    """A command line the owner can paste: the launcher, then each part
    quoted when it needs it."""
    return ' '.join([fha_launcher()] + [shell_quote(p) for p in parts])


def _tag_items_of(raw: object) -> tuple[list[str], str | None, bool]:
    """A person's `tags:` value as a list of tag texts: (items, problem,
    was_one_line). A plain string is the one tag the site reads it as; an item
    that is not text (a mapping from an unquoted colon, a yes or no) is a
    problem the verb will not rewrite around."""
    if raw is None:
        return [], None, False
    if isinstance(raw, str):
        text = tag_text(raw)
        return ([text] if text else []), None, True
    if not isinstance(raw, list):
        return [], (f'`tags:` reads as {type(raw).__name__}, not a list of tags'), False
    items: list[str] = []
    for item in raw:
        if item is None or (isinstance(item, str) and not item.strip()):
            continue
        text = tag_text(item)
        if text is None:
            return [], f'one tag reads as {item!r}, not text (an unquoted colon does this)', False
        items.append(text)
    return items, None, False


def _tags_words(items: list[str]) -> str:
    """The tags in one line of words: comma-separated, or semicolon-separated
    when a tag holds a comma itself."""
    if not items:
        return '(none)'
    return ('; ' if any(',' in t for t in items) else ', ').join(items)


def _tags_lines(text: str, before_meta: dict, items: list[str]) -> list[str] | None:
    """The new `tags:` lines for `items`, in the style the record already
    uses: a bracketed list stays one line, a block list gets `- item` lines
    (his own item lines kept as written), a missing key starts as a bracketed
    list. None when no tag is left (the key goes)."""
    if not items:
        return None
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    key_lines = (_key_line_indexes(lines, bounds[0] + 1, bounds[1], 'tags')
                 if bounds is not None else [])
    if key_lines:
        head = lines[key_lines[0]].rstrip('\r')
        rest = head.split(':', 1)[1].strip()
        if rest == '' or rest.startswith('#'):          # block style
            last = frontmatter_value_end(lines, key_lines[0], bounds[1])
            span = [ln.rstrip('\r') for ln in lines[key_lines[0] + 1:last]]
            want = {tag_slug(t) for t in items}
            out = [head]
            seen: set[str] = set()
            after_last_item = 1
            indent = '  '
            for ln in span:
                m = re.match(r'^(\s*)-\s+(.*?)\s*$', ln)
                if m:
                    try:
                        tag = tag_text(yaml.safe_load(m.group(2)))
                    except yaml.YAMLError:
                        tag = None
                    if tag is None:
                        raise ValueError(ln.strip())
                    indent = m.group(1)
                    slug = tag_slug(tag)
                    if slug in want and slug not in seen:      # his own line, kept as written
                        out.append(ln)
                        seen.add(slug)
                        after_last_item = len(out)
                elif not ln.strip() or ln.lstrip().startswith('#'):
                    out.append(ln)                              # a comment or blank line stays
                else:
                    raise ValueError(ln.strip())
            fresh = [f'{indent}- {yaml_inline(item)}' for item in items
                     if tag_slug(item) not in seen]
            out[after_last_item:after_last_item] = fresh
            return out
    return [f'tags: {yaml_inline(list(items))}']


def run_person_tags(
    archive_root: Path, person_id: str, *, add: list[str] | None = None,
    remove: list[str] | None = None, list_only: bool = False, dry_run: bool = False,
) -> Result:
    """Add or remove a person's own labels in `tags:` (SPEC §9), or list them;
    return a Result.

    A tag is the owner's label, never a fact: the site shows it under the
    name and gives everyone who carries it one page. That page is only as
    good as the spelling behind it, so an added tag takes the spelling the
    archive already uses when it differs only in capitals, hyphens or spacing
    ("civil-war-veteran" joins "Civil War veteran"), and a new tag that is
    merely CLOSE to one in use is written but flagged, with the command that
    swaps it. A research-status word ("brick-wall", "todo") is refused: those
    belong under ## Research Notes. The list is written the way the record
    already writes it, quoted where YAML needs it, and everything else in the
    header and the whole body stay as they were.

    `data`: {'status': 'ok'|'already'|'dry-run'|'listed'|'not-found'|'merged'|
    'refused', 'person_id', 'path', 'old': [...], 'new': [...], 'added':
    [...], 'removed': [...], 'in_use': [(tag, people), ...] (list mode)}."""
    result = Result(data={'status': None, 'person_id': None, 'path': None,
                          'old': [], 'new': [], 'added': [], 'removed': [], 'in_use': []})
    add = [a for a in (add or [])]
    remove = [r for r in (remove or [])]
    if list_only and (add or remove):
        return _refuse_result(result, 'refused',
                              '--list only shows tags; leave --add and --remove off, or '
                              'drop --list. Nothing was changed.')
    if not (list_only or add or remove):
        return _refuse_result(result, 'refused',
                              'say what to do: --add "Tag", --remove "Tag" or --list.')
    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, text, before_meta, pid = located
    shown = fmt_id_display(pid)
    name = str(before_meta.get('name') or '').strip()
    label = f'{shown} ({name})' if name else shown
    result.data.update(person_id=shown, path=str(path))

    items, problem, one_line = _tag_items_of(before_meta.get('tags'))
    if problem:
        return _refuse_result(
            result, 'refused',
            f'{label}: {problem}, so this verb will not rewrite the line. Open {path}, '
            'put each tag in quotes if it holds a colon, comma or #, then try again. '
            'Nothing was written.')
    result.data['old'] = list(items)
    in_use = archive_tag_spellings(archive_root)

    def display_of(slug: str) -> tuple[str, int]:
        spellings = in_use[slug]
        best = sorted(spellings, key=lambda w: (-spellings[w], w))[0]
        return best, sum(spellings.values())

    if list_only:
        result.data['status'] = 'listed'
        result.add('info', f'{label} tags: ' + _tags_words(items))
        used = sorted(((display_of(slug)) for slug in in_use), key=lambda t: (-t[1], t[0]))
        result.data['in_use'] = used
        if used:
            result.add('info', 'Tags the archive already uses (people carrying each): '
                       + ', '.join(f'{t} ({n})' for t, n in used))
        else:
            result.add('info', 'No tag is in use anywhere in the archive yet.')
        return result

    # What to take off: matched by the name the site gives the tag's page.
    have = {tag_slug(t): t for t in items}
    final = list(items)
    notes: list[tuple[str, str]] = []   # said only once the whole request is sound
    removed: list[str] = []
    for raw_tag in remove:
        want = tag_text(raw_tag)
        hit = have.get(tag_slug(want or ''))
        if hit is None or hit not in final:
            notes.append(('warning', f'{label} does not carry the tag "{raw_tag}", so there '
                                     'is nothing to remove for it.'))
            continue
        final.remove(hit)
        removed.append(hit)
    added: list[str] = []
    for raw_tag in add:
        tag = tag_text(raw_tag)
        if tag is None or not tag_slug(tag):
            return _refuse_result(
                result, 'refused',
                f'{raw_tag!r} is not a tag: give a word or phrase with letters or '
                'digits in it. Nothing was written.')
        if is_research_status_tag(tag):
            return _refuse_result(
                result, 'refused',
                f'"{tag}" reads as a research status, not a label for the person. The site '
                'leaves those off, so a relative would never see it. Put it under '
                '## Research Notes (`fha person note`) instead. Nothing was written.')
        slug = tag_slug(tag)
        if slug in {tag_slug(t) for t in final}:
            notes.append(('info', f'{label} already carries "{have.get(slug, tag)}", so '
                                  f'"{tag}" is not added again.'))
            continue
        if slug in in_use:
            spelled, count = display_of(slug)
            if spelled != tag:
                who = (f'{count} person already carries it' if count == 1
                       else f'{count} people already carry it')
                notes.append(('info', f'Using "{spelled}", the spelling the archive already '
                                      f'has ({who}), instead of "{tag}": they share one '
                                      'page on the site.'))
            tag = spelled
        else:
            near = difflib.get_close_matches(
                slug, list(in_use), n=1, cutoff=_NEAR_TAG_CUTOFF)
            if near:
                spelled, count = display_of(near[0])
                swap = (['--remove', tag] if near[0] in {tag_slug(t) for t in final}
                        else ['--remove', tag, '--add', spelled])
                notes.append(('warning',
                              f'"{tag}" is new to the archive, and close to "{spelled}" '
                              f'({count} {"person" if count == 1 else "people"}). The site '
                              'gives each spelling its own page. If you meant the existing '
                              'one, swap it: '
                              + _launcher_cmd('person', 'tag', shown, *swap)))
        final.append(tag)
        added.append(tag)
    for level, line in notes:
        result.add(level, line)
    result.data.update(new=list(final), added=added, removed=removed)

    if final == items:
        result.data['status'] = 'already'
        result.add('info', f'{label} tags are already: ' + _tags_words(items) + ' - nothing to change.')
        return result

    try:
        new_lines = _tags_lines(text, before_meta, final)
    except ValueError as bad:
        return _refuse_result(
            result, 'refused',
            f'{label}: the line "{bad}" in the `tags:` list is not a plain tag, so this verb '
            f'will not rewrite the list around it. Open {path}, change it by hand, then try '
            'again. Nothing was written.')
    undo_parts: list[str] = []
    for t in added:
        undo_parts += ['--remove', t]
    for t in removed:
        undo_parts += ['--add', t]
    undo = _launcher_cmd('person', 'tag', shown, *undo_parts)
    if one_line:
        result.add('info', f'{label} had `tags:` written as one line of text, which the '
                   'site reads as a single tag. It is now a list holding that one tag.')
    edit = FieldEdit(new_lines, _tags_words(items), _tags_words(final), undo,
                     expected=list(final) or None, expect_as=tag_text)
    edit_frontmatter_field(path, text, before_meta, 'tags', edit,
                           order=PERSON_FRONTMATTER_KEY_ORDER, label=label, noun='tags',
                           dry_run=dry_run, result=result)
    if result.data['status'] == 'ok':
        result.add('info', 'The site picks the tags up the next time it is built (`fha site`).')
        result.add('info', 'Run `fha index` so searches and lists follow.',
                   next_step='fha index')
    return result


# ── aka (other names, with the aliases: mirror) ──────────────────────────────

AKA_FIELDS = ('also_known_as', 'name_variants', 'married_name', 'name_at_birth')
_AKA_SINGLE = ('married_name', 'name_at_birth')   # SPEC §9 writes these as one name
_AKA_WORDS = {
    'also_known_as': 'a nickname or other spelling',
    'name_variants': 'a display variant of the name',
    'married_name': 'a married or later name',
    'name_at_birth': 'the name at birth',
}


def _aka_entries(raw: object) -> tuple[list[tuple[str, object]], str | None]:
    """The names one other-name field holds, as [(name, restricted marker)]
    (marker None for a plain name), or a problem in words when an entry is not
    a name this verb can rewrite around."""
    items = raw if isinstance(raw, list) else ([] if raw is None else [raw])
    out: list[tuple[str, object]] = []
    for item in items:
        if item is None or (isinstance(item, str) and not item.strip()):
            continue
        if isinstance(item, dict):
            extra = set(item) - {'value', 'restricted'}
            value = item.get('value')
            if extra or not isinstance(value, str) or not value.strip():
                return [], f'an entry reading {item!r}, which is not a name'
            marker = item.get('restricted')
            out.append((value.strip(), None if marker in (None, False, '', 'false') else marker))
        elif isinstance(item, str):
            out.append((item.strip(), None))
        else:
            return [], f'an entry reading {item!r}, which is not a name'
    return out, None


def _aka_words(entries: list[tuple[str, object]]) -> str:
    if not entries:
        return '(none)'
    return ', '.join(f'{v} (private)' if m is not None else v for v, m in entries)


def _aka_render(value: str, marker: object, *, flow: bool) -> str:
    """One name as it is written in the record: bare text, or the
    `{value:, restricted: true}` form for a private one."""
    text = yaml_alias_entry(value) if flow else yaml_inline(value)
    if marker is None:
        return text
    return f'{{value: {text}, restricted: {yaml_inline(marker)}}}'


def _aka_pair(item: object) -> tuple[str, bool]:
    """A parsed entry as (name, private?), for the read-back."""
    if isinstance(item, dict):
        marker = item.get('restricted')
        return (str(item.get('value', '')).strip(),
                marker not in (None, False, '', 'false'))
    return str(item).strip(), False


def _aka_lines(text: str, field: str, final: list[tuple[str, object]],
               raw: object) -> list[str] | None:
    """The new lines of `field` for the names in `final`: None when none is
    left (the key goes). One name in a single-name field stays one line; a
    list written as `- item` lines keeps the owner's own lines and comments;
    anything else is one bracketed line."""
    if not final:
        return None
    if field in _AKA_SINGLE and not isinstance(raw, list):
        return [f'{field}: {_aka_render(final[0][0], final[0][1], flow=False)}']
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    key_lines = (_key_line_indexes(lines, bounds[0] + 1, bounds[1], field)
                 if bounds is not None else [])
    if key_lines and lines[key_lines[0]].rstrip('\r').split(':', 1)[1].strip() == '':
        head = lines[key_lines[0]].rstrip('\r')
        last = frontmatter_value_end(lines, key_lines[0], bounds[1])
        span = [ln.rstrip('\r') for ln in lines[key_lines[0] + 1:last]]
        want = {same_name_key(v): (v, m) for v, m in final}
        out = [head]
        seen: set[str] = set()
        after_last_item = 1
        indent = '  '
        for ln in span:
            m = re.match(r'^(\s*)-\s+(.*?)\s*$', ln)
            if m:
                try:
                    parsed, problem = _aka_entries([yaml.safe_load(m.group(2))])
                except yaml.YAMLError:
                    raise ValueError(ln.strip())
                if problem or len(parsed) != 1:
                    raise ValueError(ln.strip())
                indent = m.group(1)
                key = same_name_key(parsed[0][0])
                if (key in want and key not in seen
                        and (parsed[0][1] is None) == (want[key][1] is None)):
                    out.append(ln)                           # his own line, kept as written
                    seen.add(key)
                    after_last_item = len(out)
            elif not ln.strip() or ln.lstrip().startswith('#'):
                out.append(ln)                                 # a comment or blank line stays
            else:
                raise ValueError(ln.strip())
        fresh = [f'{indent}- {_aka_render(v, m, flow=True)}' for v, m in final
                 if same_name_key(v) not in seen]
        out[after_last_item:after_last_item] = fresh
        return out
    return [f'{field}: [' + ', '.join(_aka_render(v, m, flow=True) for v, m in final) + ']']


def _aka_clash(archive_root: Path, pid: str, name: str) -> list[str]:
    """Other people the index already knows by `name` (best effort: no index,
    no answer). The alias-clash check lint makes, offered before the write."""
    db = Path(archive_root) / '.cache' / 'index.sqlite'
    if not db.is_file():
        return []
    key = same_name_key(name)
    try:
        conn = sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True)
        try:
            rows = conn.execute(
                "SELECT a.canonical_id, p.name FROM aliases a "
                "JOIN persons p ON p.id = a.canonical_id "
                "WHERE lower(a.alias) = ? AND a.canonical_id != ? "
                "AND COALESCE(p.status, 'active') != 'merged' "
                "GROUP BY a.canonical_id ORDER BY MIN(a.rowid)",
                (key, normalize_id(pid))).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return []
    return [f'{fmt_id_display(r[0])} ({r[1]})' if r[1] else fmt_id_display(r[0]) for r in rows]


def run_person_aka(
    archive_root: Path, person_id: str, *, add: list[str] | None = None,
    remove: list[str] | None = None, field: str = 'also_known_as',
    private: bool | str = False, list_only: bool = False, dry_run: bool = False,
) -> Result:
    """Add or remove one other name of a person, or list them all; return a
    Result.

    The names live in four fields (SPEC §9): `also_known_as` (nicknames and
    other spellings, the default), `name_variants`, `married_name` and
    `name_at_birth`. Every public one is mirrored into `aliases:` so a
    `[[Peggy]]` link finds her; a private one is written as `{value:,
    restricted: true}` and never copied into `aliases:` (SPEC §19). Both land in
    one atomic write, read back before it replaces the file. A name taken off
    is taken out of `aliases:` too, unless another field still carries it.
    A private name is never made public by this verb: remove it and add it
    again for that.

    `data`: {'status': 'ok'|'already'|'dry-run'|'listed'|'not-found'|'merged'|
    'refused', 'person_id', 'path', 'field', 'old', 'new'}."""
    result = Result(data={'status': None, 'person_id': None, 'path': None,
                          'field': field, 'old': None, 'new': None})
    add = list(add or [])
    remove = list(remove or [])
    if field not in AKA_FIELDS:
        return _refuse_result(result, 'refused',
                              f'{field!r} is not one of the name fields: '
                              + ', '.join(AKA_FIELDS) + '. Nothing was changed.')
    if list_only and (add or remove or private):
        return _refuse_result(result, 'refused',
                              '--list only shows names; leave --add, --remove and --private '
                              'off, or drop --list. Nothing was changed.')
    if private and not add:
        return _refuse_result(result, 'refused',
                              '--private goes with --add: it marks the name you add as one '
                              'to keep off the shared site.')
    if not (list_only or add or remove):
        return _refuse_result(result, 'refused',
                              'say what to do: --add "Name", --remove "Name" or --list.')
    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, text, before_meta, pid = located
    shown = fmt_id_display(pid)
    name = str(before_meta.get('name') or '').strip()
    label = f'{shown} ({name})' if name else shown
    result.data.update(person_id=shown, path=str(path))

    if list_only:
        result.data['status'] = 'listed'
        result.add('info', f'{label} is named: {name or "(no name)"}')
        for fld in AKA_FIELDS:
            entries, problem = _aka_entries(before_meta.get(fld))
            if problem:
                result.add('warning', f'{fld}: {problem}.')
            elif entries:
                result.add('info', f'  {fld}: {_aka_words(entries)}')
        aliases = before_meta.get('aliases')
        if isinstance(aliases, list):
            result.add('info', '  aliases (links that find this person): '
                       + ', '.join(str(a) for a in aliases))
        return result

    raw = before_meta.get(field)
    entries, problem = _aka_entries(raw)
    if problem:
        return _refuse_result(
            result, 'refused',
            f'{label}: `{field}:` has {problem}, so this verb will not rewrite it. Open '
            f'{path}, fix it by hand, then try again. Nothing was written.')
    result.data['old'] = list(entries)
    final = list(entries)
    notes: list[tuple[str, str]] = []
    gone_keys: set[str] = set()      # names that must leave aliases: with this edit
    added: list[tuple[str, object]] = []
    removed: list[tuple[str, object]] = []

    for raw_name in remove:
        want = same_name_key(raw_name)
        hit = next((e for e in final if same_name_key(e[0]) == want), None)
        if hit is None:
            elsewhere = [f for f in AKA_FIELDS if f != field and any(
                same_name_key(v) == want for v, _m in _aka_entries(before_meta.get(f))[0])]
            more = (f' It is under `{elsewhere[0]}`: add `--field {elsewhere[0]}`.'
                    if elsewhere else '')
            notes.append(('warning', f'{label} has no "{raw_name}" under `{field}:`, so there '
                                     f'is nothing to take off.{more}'))
            continue
        if hit[1] is not None:
            public = next((f for f in AKA_FIELDS if f != field and any(
                same_name_key(v) == want and m is None
                for v, m in _aka_entries(before_meta.get(f))[0])), None)
            if public:
                return _refuse_result(
                    result, 'refused',
                    f'{label} also has "{hit[0]}" as a plain name under `{public}:`, so taking '
                    f'the private copy off `{field}:` would leave the name showing. Run '
                    f'`--field {public} --remove "{hit[0]}"` first, then this again. Nothing '
                    'was written.')
        final.remove(hit)
        removed.append(hit)
        gone_keys.add(want)

    for raw_name in add:
        value = ' '.join(str(raw_name).split())
        if not value or same_name_key(value) == 'unknown':
            return _refuse_result(result, 'refused',
                                  f'{raw_name!r} is not a name: give the name as it is written.')
        key = same_name_key(value)
        if key == same_name_key(name):
            notes.append(('info', f'"{value}" is already the name of {label}, so it is not '
                                  'added as another one.'))
            continue
        marker = (private if isinstance(private, str) and private else True) if private else None
        if marker is None:
            hidden = next((f for f in AKA_FIELDS if f != field and any(
                same_name_key(v) == key and m is not None
                for v, m in _aka_entries(before_meta.get(f))[0])), None)
            if hidden:
                return _refuse_result(
                    result, 'refused',
                    f'{label} has "{value}" as a private name under `{hidden}:`, and a plain '
                    f'copy under `{field}:` would make it public. Add it with `--private`, or '
                    f'remove it from `{hidden}:` first. Nothing was written.')
        have = next((e for e in final if same_name_key(e[0]) == key), None)
        if have is not None:
            if have[1] is not None and marker is None:
                return _refuse_result(
                    result, 'refused',
                    f'{label} already has "{have[0]}" under `{field}:` as a private name, and '
                    'this verb never makes a private name public. If that is what you mean, '
                    f'run `--remove "{have[0]}"` first and then `--add "{value}"`. Nothing was '
                    'written.')
            if have[1] is not None or marker is None:
                notes.append(('info', f'{label} already has "{have[0]}" under `{field}:`, so '
                                      f'"{value}" is not added again.'))
                continue
            final[final.index(have)] = (have[0], marker)         # plain -> private
            removed.append(have)
            added.append((have[0], marker))
            gone_keys.add(key)
            continue
        final.append((value, marker))
        added.append((value, marker))
        if marker is None:
            clash = _aka_clash(archive_root, pid, value)
            if clash:
                notes.append(('warning', f'"{value}" is already a name for {", ".join(clash)}, '
                                         f'so a plain [[{value}]] link will be ambiguous (lint '
                                         f'reports it; pin it as [[{shown}|{value}]]).'))

    if field in _AKA_SINGLE and len(final) > 1:
        return _refuse_result(
            result, 'refused',
            f'`{field}:` holds one name ({_aka_words(entries)}), so "{final[-1][0]}" cannot '
            'join it. Take the first off with `--remove` and add this one, or use '
            '`--field also_known_as` for an extra name. Nothing was written.')
    result.data['new'] = list(final)
    for level, line in notes:
        result.add(level, line)
    if final == entries:
        result.data['status'] = 'already'
        result.add('info', f'{label} `{field}:` is already: {_aka_words(entries)} - '
                           'nothing to change.')
        return result

    try:
        new_lines = _aka_lines(text, field, final, raw)
    except ValueError as bad:
        return _refuse_result(
            result, 'refused',
            f'{label}: the line "{bad}" in `{field}:` is not a plain name, so this verb will '
            f'not rewrite the list around it. Open {path}, change it by hand, then try again. '
            'Nothing was written.')

    def same(a: str, others: list[tuple[str, object]]) -> bool:
        return any(same_name_key(a) == same_name_key(o[0]) for o in others)

    upgrades = [v for v, _m in added if same(v, removed)]
    if upgrades:
        undo = ('the name is private now; to make it plain again, remove it and add it back: '
                + _launcher_cmd('person', 'aka', shown, '--field', field, '--remove', upgrades[0])
                + ' then '
                + _launcher_cmd('person', 'aka', shown, '--field', field, '--add', upgrades[0]))
    else:
        undo_parts: list[str] = []
        for v, _m in added:
            undo_parts += ['--remove', v]
        for v, m in removed:
            undo_parts += ['--add', v]
            if m is not None:
                undo_parts += ['--private'] + ([str(m)] if isinstance(m, str) and m != 'true' else [])
        undo = _launcher_cmd('person', 'aka', shown, '--field', field, *undo_parts)

    aliases_seen: list = []

    def follow(new_text: str) -> str:
        """`aliases:` follows the names: a name taken off goes out unless
        another field still carries it, and every public name is in."""
        fm_now = FRONT_RE.match(new_text)
        try:
            meta_now = safe_load_yaml(fm_now.group(1)) if fm_now else None
        except yaml.YAMLError:
            return new_text
        if not isinstance(meta_now, dict):
            return new_text
        keep = {same_name_key(v) for v in person_alias_mirror(meta_now)}
        out = drop_person_aliases(new_text, gone_keys - keep)
        out, _added, _removed = sync_person_aliases(out)
        fm_out = FRONT_RE.match(out)
        try:
            meta_out = safe_load_yaml(fm_out.group(1)) if fm_out else None
        except yaml.YAMLError:
            meta_out = None
        new_al = meta_out.get('aliases') if isinstance(meta_out, dict) else None
        aliases_seen[:] = [list(new_al)] if isinstance(new_al, list) else []
        return out

    if not final:
        expected: object = None
    elif field in _AKA_SINGLE and not isinstance(raw, list):
        expected = ({'value': final[0][0], 'restricted': final[0][1]}
                    if final[0][1] is not None else final[0][0])
    else:
        expected = [(v, m is not None) for v, m in final]
    edit = FieldEdit(new_lines, _aka_words(entries), _aka_words(final), undo,
                     expected=expected,
                     expect_as=_aka_pair if isinstance(expected, list) else None)
    edit_frontmatter_field(path, text, before_meta, field, edit,
                           order=PERSON_FRONTMATTER_KEY_ORDER, label=label,
                           noun=f'name ({_AKA_WORDS[field]})', dry_run=dry_run,
                           result=result, after_text=follow, also_changed=('aliases',))
    if result.data['status'] in ('ok', 'dry-run'):
        if aliases_seen:
            result.add('info', 'aliases: ' + ', '.join(str(a) for a in aliases_seen[0]))
        if any(m is not None for _v, m in added):
            result.add('info', 'A private name is written as {value:, restricted: true}, '
                               'kept out of aliases:, and left off every shared page and export.')
        if result.data['status'] == 'ok':
            result.add('info', 'Run `fha index` so searches and `[[ ]]` links follow.',
                       next_step='fha index')
    return result


def run_person_restrict(
    archive_root: Path, person_id: str, *, off: bool = False, dry_run: bool = False,
) -> Result:
    """Keep one person out of everything shared (`restricted: true`, SPEC
    §9 and §19), or take that off (`--off`); return a Result.

    This is a privacy change and says so: the shared site, packets and
    exports leave them out, and the site built earlier must be rebuilt with
    `fha site --full` before it is shared again. Only the owner's own
    decision: a "hide this page" request is not a reason to run it unasked.
    `--off` lifts a plain `restricted: true` only; a typed marker such as
    `by-request` was set on purpose and comes off by a hand edit.

    `data`: {'status': 'ok'|'already'|'dry-run'|'not-found'|'merged'|
    'refused', 'person_id', 'path', 'old', 'new'}."""
    result = Result(data={'status': None, 'person_id': None, 'path': None,
                          'old': None, 'new': None})
    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, text, before_meta, pid = located
    shown = fmt_id_display(pid)
    name = str(before_meta.get('name') or '').strip()
    label = f'{shown} ({name})' if name else shown
    result.data.update(person_id=shown, path=str(path))
    verb = _launcher_cmd('person', 'restrict', shown)
    kind, plan = restricted_field_plan(
        before_meta, off=off, noun='person', redo_command=verb,
        undo_command=verb if off else f'{verb} --off')
    if kind == 'refused':
        return _refuse_result(result, 'refused', f'{label}: {plan}')
    if kind == 'already':
        result.data['status'] = 'already'
        result.add('info', f'{label} is {plan}')
        return result
    edit_frontmatter_field(path, text, before_meta, 'restricted', plan,
                           order=PERSON_FRONTMATTER_KEY_ORDER, label=label,
                           noun='restricted', dry_run=dry_run, result=result)
    if result.data['status'] in ('ok', 'dry-run'):
        for line in restricted_site_note(off=off, noun='person', dry_run=dry_run):
            result.add('info', line)
    if result.data['status'] == 'ok':
        result.add('info', 'Run `fha index` so searches and lists follow.',
                   next_step='fha index')
    return result


_EXTERNAL_ID_KEY_RE = re.compile(r'^[a-z][a-z0-9_]*$')

# What each known site's own profile id looks like (the same shapes capture
# reads out of an address). A pasted address or a half-typed id would otherwise
# land on the record and make every later match for that person fail quietly.
# A site not listed here is taken as typed.
_EXTERNAL_ID_SHAPES = {
    'wikitree': (re.compile(r'^[^\W\d_][^/?#\s:]*-\d+$'), 'Hartley-6084'),
    'findagrave': (re.compile(r'^\d+$'), '12345678'),
    # An Ancestry tree person: `<tree>/<person>` as capture stores it, or the
    # person's number alone (SPEC A.7).
    'ancestry': (re.compile(r'^(?:\d+/)?\d+$'), '382013742308/192837465'),
    'familysearch': (re.compile(r'^[A-Za-z0-9]{4}-[A-Za-z0-9]{2,4}$'), 'KWCD-4PQ'),
}


def _people_external_ids(
    archive_root: Path,
) -> tuple[list[tuple[str, str, str, dict]], list[Path]]:
    """Every person's pages on other sites, main and extra (`external_ids:` and
    `external_duplicates:`), as (p-id, name, merged-into p-id, {site: ids}),
    and the person files that could not be read. The merged-into p-id is ''
    for a record that is not merged and '?' for a merged one that names nobody.

    Reads the person files, never the index, so a stale index cannot let the
    same profile land on two people."""
    people: list[tuple[str, str, str, dict]] = []
    unreadable: list[Path] = []
    people_dir = archive_root / 'people'
    if not people_dir.is_dir():
        return people, unreadable
    for p in sorted(people_dir.rglob('*.md')):
        parsed = parse_filename(p)
        if parsed is None or parsed['id_type'] != 'P' or parsed['kind'] != 'profile':
            continue
        try:
            m = FRONT_RE.match(read_text_exact(p))
            meta = safe_load_yaml(m.group(1)) if m else None
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            unreadable.append(p)
            continue
        if not isinstance(meta, dict):
            continue
        ids = {site: [p['id'] for p in pages if p['id']]
               for site, pages in external_pages(meta)[0].items()}
        into = ''
        if is_merged_meta(meta):
            into = normalize_id(str(meta.get('merged_into') or '')) or '?'
        people.append((normalize_id(parsed['id_str']), str(meta.get('name') or '').strip(),
                       into, ids))
    return people, unreadable


def _external_id_taken(
    archive_root: Path, pid: str, key: str, value: str, label: str, mentions: list[str],
    scan: tuple[list[tuple[str, str, str, dict]], list[Path]] | None = None,
) -> str | None:
    """Why `key: value` may not go on `pid`, or None when no one else has it.

    One profile is one person, so an id ANOTHER person holds is refused,
    naming them. A person file that could not be read is a refusal too, since
    it may be the one holding this id. Site keys match without case (a
    hand-typed `WikiTree:` is the same site). A record merged away holds
    nothing: only the person it ended up in can. When it still lists the page
    (a merge that could not move it), a line saying so is added to `mentions`,
    for the caller to show. `scan` is `_people_external_ids`'s answer, for a
    caller checking many ids in one run."""
    people, unreadable = scan if scan is not None else _people_external_ids(archive_root)
    by_id = {person[0]: person for person in people}

    def shown(who: str) -> str:
        name = by_id[who][1] if who in by_id else ''
        return f'{fmt_id_display(who)} ({name})' if name else fmt_id_display(who)

    for other, _name, into, ids in people:
        if other == pid:
            continue
        if any(same_external_id(key, held, value) for held in ids.get(key, ())):
            who = shown(other)
            if into:
                seen = {other}
                while into in by_id and by_id[into][2] and into not in seen:
                    seen.add(into)
                    into = by_id[into][2]
                merged = f'merged into {shown(into)}' if into != '?' else 'merged away'
                mentions.append(f'The old record {who}, {merged}, still mentions {key} page '
                                f'{value}. An old record does not count as holding it.')
                continue
            return (f'{key}: {value} already belongs to {who}. One profile is one person: '
                    f'if {who} and {label} are the same person, merge them with '
                    '`fha confirm merge`; if not, check the id. Nothing was written.')
    if unreadable:
        names = ', '.join(u.name for u in unreadable[:3])
        more = f' and {len(unreadable) - 3} more' if len(unreadable) > 3 else ''
        return (f'could not read {names}{more}, so this tool cannot check that no one '
                f'else already has {key}: {value}. Fix or close that file (run '
                '`fha lint`), then run this again. Nothing was written.')
    return None


def _external_site_problem(key: str) -> str | None:
    """Why `key` cannot be a site name under `external_ids:`, or None."""
    if _EXTERNAL_ID_KEY_RE.match(key):
        return None
    return (f'{key!r} is not a usable site name. Use lower-case letters, digits and '
            'underscores, such as wikitree, ancestry or familysearch.')


def _external_id_problem(key: str, value: str) -> str | None:
    """Why `value` cannot be an id on the site `key`, or None."""
    if not value or re.search(r'\s', value):
        return ('The id must be one word with no spaces, as the site shows it '
                '(for example Hartley-6084). Nothing was written.')
    shape = _EXTERNAL_ID_SHAPES.get(key)
    if shape is not None and not shape[0].match(value):
        return (f'{value!r} does not look like a {key} id (they look like '
                f'{shape[1]}). Give just the id, not the whole web address. '
                'Nothing was written.')
    return None


def _external_block_problem(path: Path, meta: dict, field: str, key: str, value: str,
                            label: str) -> str | None:
    """Why `field` (`external_ids` or `external_reviewed`) cannot take
    `key: value` as the record stands, or None."""
    block = meta.get(field)
    if block is not None and not isinstance(block, dict):
        what = {'external_ids': 'id', 'external_reviewed': 'date'}.get(field, 'pages')
        return (f'{field}: in {path.name} is not a list of site: {what} pairs, so it '
                f'cannot be edited safely. Open {path} and add {key}: {value} by hand. '
                'Nothing was written.')
    odd_case = [k for k in (block or {}) if str(k) != key and str(k).casefold() == key]
    if odd_case:
        return (f'{label} already has {odd_case[0]}: {block[odd_case[0]]} (the site name '
                f'written with capitals). Open {path} and change it to {key}: by hand, '
                'then run this again. Nothing was written.')
    return None


def _set_external_entry(path: Path, text: str, field: str, key: str, value: str | None,
                        label: str) -> tuple[str | None, str | None]:
    """`text` with `key: value` set under `field:` (`external_ids` or
    `external_reviewed`), as (new text, None), or (None, why not). `value`
    None takes the line out, for a page that has no last look.

    Only that one line changes, and a comment on it stays. The result is read
    back before it is returned: the entry must read as asked, and every other
    entry and field as it was."""
    before_meta = safe_load_yaml(FRONT_RE.match(text).group(1))
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    by_hand = (f'delete the {key}: line' if value is None else f'add {key}: {value}')
    if bounds is None:
        return None, (
            f'could not locate the frontmatter fences in {path.name} to edit safely. '
            f'Open {path} and {by_hand} under {field}: by hand. '
            'Nothing was written.')
    start, end = bounds
    cr = '\r' if lines[start].endswith('\r') else ''
    # A day is written bare, as `created:` is; an id is quoted where YAML needs it.
    shown = value if field == 'external_reviewed' or value is None else yaml_inline(value)
    rendered = f'{key}: {shown}'
    new_lines = list(lines)
    span = _fm_top_level_key_span(lines, start, end, field)
    if span is None:
        # The two blocks sit together, ids first (SPEC A.7).
        other = _fm_top_level_key_span(
            lines, start, end,
            'external_reviewed' if field == 'external_ids' else 'external_ids')
        at = end if other is None else other[0 if field == 'external_ids' else 1]
        new_lines[at:at] = [f'{field}:{cr}', f'  {rendered}{cr}']
    else:
        key_line, span_end = span
        m = re.match(rf'^{fm_key_pattern(field)}\s*(.*?)\r?$', lines[key_line])
        inline = m.group(1) if m else 'x'
        if inline and not inline.startswith('#'):
            return None, (
                f'{field}: in {path.name} is written on one line, which this '
                f'tool will not rewrite. Open {path} and '
                + (f'put each site there on a line of its own (or delete the {key} date, if you do '
                   'not need it)' if value is None else by_hand) + ' by hand. '
                'Nothing was written.')
        child_indent = '  '
        child_line = None
        for j in range(key_line + 1, span_end):
            if lines[j].strip():
                child_indent = re.match(r'^(\s*)', lines[j]).group(1)
                if re.match(rf'''^(["']?){re.escape(key)}\1\s*:''', lines[j].lstrip()):
                    child_line = j
                    break
        if value is None and len(before_meta.get(field) or {}) == 1:
            del new_lines[key_line:span_end]
        elif value is None and child_line is not None:
            del new_lines[child_line]
        elif child_line is not None:
            new_lines[child_line] = (
                f'{child_indent}{rendered}'
                f'{scalar_line_comment(lines[child_line].rstrip(chr(13)))}{cr}')
        else:
            insert_at = span_end
            while insert_at > key_line + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            new_lines.insert(insert_at, f'{child_indent}{rendered}{cr}')

    new_text = '\n'.join(new_lines)
    problem = frontmatter_edit_problem(new_text, before_meta=before_meta,
                                       changed_keys={field})
    if problem is None:
        fm_after = FRONT_RE.match(new_text)
        try:
            after_meta = safe_load_yaml(fm_after.group(1)) if fm_after else None
        except yaml.YAMLError:
            after_meta = None
        after = (after_meta or {}).get(field)
        after = after if isinstance(after, dict) else {}
        kept = {k: v for k, v in after.items() if k != key}
        had = {k: v for k, v in (before_meta.get(field) or {}).items() if k != key}
        if (key in after) if value is None else str(after.get(key)) != value:
            problem = 'the edit would not have read back as asked'
        elif kept != had:
            what = 'ids' if field == 'external_ids' else 'dates'
            problem = f'the other {what} under {field}: would not have survived the edit'
    if problem is not None:
        return None, (
            f'Refusing to change {label}: {problem}, so saving could corrupt the '
            f'record. Nothing was written. Open {path} and {by_hand} '
            f'under {field}: by hand, then run `fha lint`.')
    return new_text, None


def _write_external_edit(result: Result, path: Path, text: str, new_text: str, said: str,
                         would: str, dry_run: bool, next_line: str,
                         mentions: list[str] | tuple = ()) -> Result:
    """Finish a one-person edit of the pages on other sites: show it (a dry
    run, `would` first) or write it (`said`), then each line of `mentions` and
    any comment of his that goes with the line it was on."""
    gone = comments_dropped(text, new_text)
    if gone:
        mentions = [*mentions, f'A comment beside it goes too: {"; ".join(gone)}']
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] {would}')
        for line in mentions:
            result.add('info', f'[dry-run] {line}')
        for dline in difflib.unified_diff(
            text.splitlines(), new_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        write_text_exact_atomic(path, reapply_newline(new_text, text))
    except OSError as e:
        return _refuse_result(
            result, 'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere and '
            'the folder is writable, then retry.')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', said, path=path)
    for line in mentions:
        result.add('info', line)
    result.add('info', f'Next: run `fha index` so {next_line}.', next_step='fha index')
    return result


def _comments_left(text: str, new_text: str, key: str, held: str | None = None) -> list[str]:
    """The line that tells him a comment above a page taken off stayed in the
    record, since it may be about the whole list; none when there is none."""
    gone = comments_dropped(text, new_text)
    left = [c for _line, _col, c, about_list in external_page_comments(text, key, held)
            if about_list and c not in gone]
    return [f'The comment above it may be about the whole list, so it was left there: '
            f'{"; ".join(left)}'] if left else []


def _set_extra_page(path: Path, text: str, key: str, held: str | None,
                    entry: dict | None) -> tuple[str | None, str | None]:
    """`_lib.set_duplicate_page` as (new text, None) or (None, why not)."""
    try:
        return set_duplicate_page(text, key, held, entry), None
    except ValueError as e:
        return None, (f'could not change {path.name} safely: {e}. Open {path} and edit '
                      f'{EXTERNAL_DUPLICATES}: by hand, then run `fha lint`. Nothing was written.')


def _page_entry(page: dict, **change: str | None) -> dict:
    """An extra page's mapping with `id` or `reviewed` changed; anything else
    the human wrote there stays."""
    entry = {**(page['entry'] or {}), **change}
    return {k: v for k, v in entry.items() if k not in change or v is not None}


def _empty_look_dropped(main: dict | None) -> str:
    """The sentence that a look which found no page (SPEC A.7) is dropped,
    now that there is a page it was never a look at; '' when there was none."""
    if main is None or main['id'] is not None or not main['day']:
        return ''
    return (f' The look on {main["day"]} found no page, so that day is dropped: this page has '
            'not been looked at yet.')


def _unreadable_look(path: Path, key: str, page: dict | None, label: str) -> str | None:
    """Why a page's last look cannot be moved or cleared: it is not a day, and
    what he meant by it is his to say. None when there is no such problem."""
    if page is None or page['written'] is None:
        return None
    return (f'{label}: the day {key}{" page " + page["id"] if page["id"] else ""} was last looked '
            f'at reads {page["written"] or "(nothing)"}, which is not a past day. Open {path} and '
            'correct it by hand, then run this again. Nothing was written.')


def _make_main_page(path: Path, text: str, key: str, main: dict | None, extra: dict,
                    keep_old: bool, label: str,
                    value: str | None = None) -> tuple[str | None, str | None]:
    """`text` with `extra` as the person's main page on `key`, its last look
    with it. The page that was the main one becomes the extra page, or goes
    when `keep_old` is off. `value` is a fuller form of `extra`'s id (an
    Ancestry one with its tree). (None, why not) when it cannot be done.

    What he wrote beside either page, as a `note:` or a `# comment`, is about
    that page alone. It must not end up beside the other one or be lost, so
    with any there he is asked to move it first."""
    problem = _unreadable_look(path, key, main, label) or _unreadable_look(path, key, extra, label)
    for page, held in ((extra, extra['id']), (main, None)):
        if problem is not None or page is None:
            continue
        wrote = [w for w in (page_notes(page), *(
            c[2] for c in external_page_comments(text, key, held))) if w]
        if wrote:
            problem = (f'{label}: you wrote this beside {key} page {page["id"] or "(none found)"}: '
                       f'{"; ".join(wrote)}. It is about that page alone, and this change would '
                       f'lose it or leave it beside another page. Open {path}, move it somewhere '
                       'else (the research notes, for example), then run this again. '
                       'Nothing was written.')
    if problem is not None:
        return None, problem
    new_text, problem = _set_external_entry(
        path, text, 'external_ids', key, value or extra['id'], label)
    if problem is None and (extra['day'] or (main and main['day'])):
        new_text, problem = _set_external_entry(
            path, new_text, 'external_reviewed', key, extra['day'], label)
    if problem is None:
        entry = (_page_entry(extra, id=main['id'], reviewed=main['day'])
                 if keep_old and main and main['id'] else None)
        new_text, problem = _set_extra_page(path, new_text, key, extra['id'], entry)
    return new_text, problem


def run_set_external_id(
    archive_root: Path, person_id: str, key: str, value: str,
    replace: bool = False, dry_run: bool = False,
    duplicate: bool = False, remove: bool = False,
) -> Result:
    """Record which page on another site is this person's (SPEC A.7
    `external_ids:`), so the next capture and the WikiTree export match the
    right person; return a Result.

    The plain form writes or replaces ONE key in the person's `external_ids:`
    mapping and nothing else. A key the person already holds with the same
    value is a no-op; with a different value it asks for `--replace`; a page
    that another person holds is refused, naming that person.

    A person with several pages on one site keeps the others in
    `external_duplicates:`. `duplicate` adds one there. `replace` with one of
    them makes it the main page and keeps the old main page as an extra, each
    with its own last look. `remove` takes a page off once the site has merged
    the two; when that is the main page, the one page left becomes the main.

    `data` is {'status': 'ok'|'already'|'dry-run'|'needs-replace'|'not-there'|
    'not-found'|'merged'|'refused', 'person_id', 'path', 'key', 'old', 'new'},
    'old' and 'new' being the main page before and after."""
    result = Result(data={'status': None, 'person_id': None, 'path': None,
                          'key': None, 'old': None, 'new': None})
    key = (key or '').strip().lower()
    value = (value or '').strip()
    problem = _external_site_problem(key) or _external_id_problem(key, value)
    if problem is None and replace + duplicate + remove > 1:
        problem = ('Give only one of --replace, --duplicate and --remove. Nothing was written.')
    if problem is not None:
        return _refuse_result(result, 'refused', problem)
    if key == 'familysearch':
        value = value.upper()
    result.data.update(key=key, new=value)

    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, text, before_meta, pid = located
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)
    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    for field in ('external_ids', EXTERNAL_DUPLICATES):
        problem = _external_block_problem(path, before_meta, field, key, value, label)
        if problem is not None:
            return _refuse_result(result, 'refused', problem)
    pages = external_pages(before_meta)[0].get(key, [])
    main = next((p for p in pages if p['main']), None)
    extras = [p for p in pages if not p['main']]
    old = main['id'] if main else None
    if old is not None and key == 'familysearch':
        old = old.upper()
    result.data['old'] = old
    extra = next((p for p in extras if same_external_id(key, p['id'], value)), None)
    index_line = 'searches and exports see the new id'
    # The same page as the main one, whatever its capitals or Ancestry form.
    is_main = old is not None and same_external_id(key, old, value)
    adds_tree = is_main and external_id_adds_tree(key, old, value)
    mentions: list[str] = []        # old records that still list the page

    if adds_tree and not remove:
        problem = _external_id_taken(archive_root, pid, key, value, label, mentions)
        if problem is None:
            new_text, problem = _set_external_entry(path, text, 'external_ids', key, value, label)
        said = f'{label}: {key} id {old} is now {value}, the same person with the tree named.'
    elif is_main and not remove and (old == value or not replace):
        result.data['status'] = 'already'
        result.data['new'] = old
        result.add('info', f'{label} already has {key}: {old}'
                   + (', as the main page' if extras or duplicate else '')
                   + ' - nothing to change.')
        return result
    elif duplicate:
        result.data['new'] = old
        if old is None:
            return _refuse_result(
                result, 'refused',
                f'{label} has no {key} page on record yet, so {value} would be the main one, not '
                'a second. Run the same command without --duplicate. Nothing was written.')
        if extra is not None and not external_id_adds_tree(key, extra['id'], value):
            result.data['status'] = 'already'
            result.add('info', f'{label} already has {key} page {extra["id"]} - nothing to change.')
            return result
        problem = _external_id_taken(archive_root, pid, key, value, label, mentions)
        if problem is None:
            new_text, problem = _set_extra_page(
                path, text, key, extra['id'] if extra else None,
                _page_entry(extra, id=value) if extra else {'id': value})
        said = (f'{label} now has {key} page {value} as well as {old}, which stays the main one.')
    elif remove:
        result.data['new'] = old
        # A page typed there twice, in other capitals say, goes by its exact id first.
        repeat = next((row for row in (before_meta.get(EXTERNAL_DUPLICATES) or {}).get(key) or []
                       if isinstance(row, dict) and str(row.get('id')).strip() == value), None)
        if repeat is not None and old != value:
            extra = {'id': value, 'entry': repeat}
        if extra is not None:
            new_text, problem = _set_extra_page(path, text, key, extra['id'], None)
            if problem is None:
                mentions += _comments_left(text, new_text, key, extra['id'])
            left = [p['id'] for p in extras if p['id'] != extra['id']]
            said = (f'{label} no longer has {key} page {extra["id"]}. '
                    + (f'The main page is {old}.' if old else
                       f'Still on record: {", ".join(left)}.' if left else
                       f'No {key} page is left on record.'))
            if page_notes(extra):
                said += f' What was written beside it goes too: {page_notes(extra)}.'
        elif not is_main:
            result.data['status'] = 'not-there'
            return result_fail(
                result, 'not-there',
                f'{label} has no {key} page {value} on record, so there is nothing to remove. '
                + (f'On record: {", ".join(p["id"] for p in pages if p["id"])}.' if pages else ''),
                exit_code=EXIT_WARNINGS, level='warning')
        elif len(extras) != 1:
            return _refuse_result(
                result, 'refused',
                (f'{key} page {old} is the only one {label} has, so there is no second page to '
                 f'clean up. To take it off anyway, open {path} and delete the line by hand. '
                 if not extras else
                 f'{key} page {old} is the main page of {label}, and there are '
                 f'{len(extras)} others ({", ".join(p["id"] for p in extras)}). Say which one is '
                 f'the main page now: `fha person set-external-id {fmt_id_display(pid)} {key} ID '
                 '--replace`, then run this again. ') + 'Nothing was written.')
        else:
            new_text, problem = _make_main_page(path, text, key, main, extras[0], False, label)
            result.data['new'] = extras[0]['id']
            said = f'{label} no longer has {key} page {old}. The main page is now {extras[0]["id"]}.'
    elif extra is not None and (replace or old is None):
        problem, page = None, extra['id']
        if external_id_adds_tree(key, page, value):
            page = value
            problem = _external_id_taken(archive_root, pid, key, value, label, mentions)
        if problem is None:
            new_text, problem = _make_main_page(path, text, key, main, extra, True, label, page)
        result.data['new'] = page
        said = (f'{label}: the main {key} page is now {page}'
                + (f'. {old} is kept as an extra page.' if old else '.')
                + ('' if old else _empty_look_dropped(main)))
    else:
        if old is not None and not replace:
            command = f'`fha person set-external-id {fmt_id_display(pid)} {key} {value}'
            return _refuse_result(
                result, 'needs-replace',
                f'{label} already has {key}: {old}. '
                + (f'{value} is on record as an extra page. To make it the main page, run '
                   f'{command} --replace`; both pages stay on record. ' if extra else
                   f'If {value} is the right one, run {command} --replace`. If both pages are '
                   f'this person, run {command} --duplicate`. ')
                + 'Nothing was written.')
        problem = _external_id_taken(archive_root, pid, key, value, label, mentions)
        if problem is None and not is_main:
            problem = _unreadable_look(path, key, main, label)
        if problem is None:
            # What he typed beside the page this one replaces is not about it.
            new_text, problem = _set_external_entry(
                path, text if is_main else without_main_page_comments(text, key),
                'external_ids', key, value, label)
        said = f'{label} now has {key}: {value} (was {old or "(absent)"}).'
        if problem is None and main and main['day'] and not is_main:
            # A look at the page it replaces, or one that found no page, says
            # nothing about this one.
            new_text, problem = _set_external_entry(
                path, new_text, 'external_reviewed', key, None, label)
            said += (f' The last look on record, {main["day"]}, was at {old}, so it is taken off.'
                     if old else _empty_look_dropped(main))
        if problem is None:
            if not is_main:
                mentions += _comments_left(text, new_text, key)
            return _write_external_edit(
                result, path, text, new_text, said,
                f'Would set {label} {key}: {old or "(absent)"} -> {value}.'
                + said.partition(').')[2], dry_run, index_line, mentions)
    if problem is not None:
        return _refuse_result(result, 'refused', problem)
    return _write_external_edit(result, path, text, new_text, said, said, dry_run, index_line,
                                mentions)


def _look_day(raw: str | None, today: str) -> tuple[str | None, str | None]:
    """The day of a look as (YYYY-MM-DD, None), or (None, why not)."""
    day = iso_day(raw or '')
    if day is None:
        return None, (f'{str(raw or "").strip()!r} is not a date this can use. Write the '
                      f'day you looked as year-month-day, such as {today}.')
    if day > today:
        return None, (f'{day} is still to come (today is {today}). Give the day you '
                      'looked, not a future one.')
    return day, None


def _plan_external_looks(
    archive_root: Path, located: tuple[Path, str, dict, str], looks: list[dict],
    today: str, scan: Callable[[], tuple],
) -> tuple[dict, list[tuple[dict, str, str]]]:
    """Work out one person's new record text from a list of looks, one per
    site: `{'site', 'id' (or None), 'day'}`. Writes nothing.

    Returns ({'path', 'text', 'new_text', 'label', 'pid', 'lines', 'mentions',
    'changes'}, problems), each problem `(look, status, message)`; the plan is only good
    with no problems. A look with the id of an extra page dates that page;
    any other dates the main one, and one with no id on a site with no page on
    record means someone looked and found none. That is never a look at a page
    added later, so an id drops the day. `scan` gives `_people_external_ids`'s
    answer, called only when a look brings a new id, since it reads every
    person."""
    path, text, meta, pid = located
    name = str(meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)
    new_text = text
    given: dict[str, str] = {}      # site -> an id an earlier look here adds
    lines: list[str] = []
    mentions: list[str] = []        # old records that still list a page added here
    changes: list[dict] = []
    problems: list[tuple[dict, str, str]] = []
    for look in looks:
        site, value, day = look['site'], look['id'], look['day']
        if changes and new_text != text:      # an earlier look here may be for the same site
            meta = safe_load_yaml(FRONT_RE.match(new_text).group(1))
        pages = external_pages(meta, today)[0].get(site, [])
        extra = next((p for p in pages if value and not p['main']
                      and same_external_id(site, p['id'], value)), None)
        if extra is not None:
            edited, change, problem = _date_extra_page(
                archive_root, path, new_text, pid, label, site, extra, value, day, today, scan,
                mentions)
            if problem is not None:
                problems.append((look, 'refused', problem))
                continue
            new_text = edited
            lines.append(f'{label}: {change.pop("said")}.')
            changes.append(change)
            continue
        if not value and pages and not pages[0]['main']:
            problems.append((look, 'refused', (
                f'{label} has no main {site} page, only {", ".join(p["id"] for p in pages)}. '
                'Say which one you looked at, by its id. Nothing was written.')))
            continue
        days, bad = external_reviewed_days(meta, today)
        edits: list[tuple[str, str]] = []
        problem = _external_block_problem(path, meta, 'external_reviewed', site, day, label)
        if problem is None and site in bad:
            problem = (f'{label} has {site}: {bad[site] or "(nothing)"} under '
                       f'external_reviewed:, which is not a past day written like {today}. '
                       f'Open {path} and correct it by hand, then run this again. '
                       'Nothing was written.')
        if problem is not None:
            problems.append((look, 'refused', problem))
            continue
        ids = meta.get('external_ids')
        held = str((ids if isinstance(ids, dict) else {}).get(site) or '').strip()
        if value:
            status = 'refused'
            problem = _external_block_problem(path, meta, 'external_ids', site, value, label)
            if problem is None and held and not same_external_id(site, held, value):
                status = 'needs-replace'
                command = f'`fha person set-external-id {fmt_id_display(pid)} {site} {value}'
                problem = (f'this gives {label} a second {site} page, {value}, beside {held}. '
                           f'Give only the main page here, then add the other with {command} '
                           '--duplicate`. Nothing was written.' if site in given else
                           f'{label} already has {site}: {held}, not {value}. If {value} is '
                           f'the right one, run {command} --replace` first. If both pages are '
                           f'this person, run {command} --duplicate` first. '
                           'Nothing was written.')
            # An Ancestry id that names the tree the one on record leaves out.
            if problem is None and (not held or external_id_adds_tree(site, held, value)):
                problem = _external_id_taken(
                    archive_root, pid, site, value, label, mentions, scan())
                edits.append(('external_ids', value))
            if problem is not None:
                problems.append((look, status, problem))
                continue
        old = days.get(site)
        empty_look = old if value and not held else None
        if empty_look:
            old = None
        if old is None or day > old:
            edits.append(('external_reviewed', day))
        for field, new in edits:
            edited, problem = _set_external_entry(path, new_text, field, site, new, label)
            if problem is not None:
                problems.append((look, 'refused', problem))
                break
            new_text = edited
        else:
            said = []
            shown = f'{site} page {held or value}' if len(pages) > 1 else site
            if ('external_ids', value) in edits:
                given.setdefault(site, value)
                said.append(f'{site} id {held} is now {value}, the same person with '
                            'the tree named' if held else f'{site} id {value} added')
            if ('external_reviewed', day) in edits:
                said.append(f'{shown} last looked at {day} '
                            + (f'(before that, {old})' if old else '(the first look on record)')
                            + ('' if held or value else ', no page on record'))
                if empty_look:
                    said.append(f'the look on {empty_look} found no page, so that day is dropped')
            else:
                said.append(f'{shown} stays at {old}, '
                            + ('the same day' if day == old else f'which is newer than {day}'))
            lines.append(f'{label}: {"; ".join(said)}.')
            changes.append({'person_id': fmt_id_display(pid), 'site': site,
                            'ext_id': value or held or None, 'old': old,
                            'new': max(day, old or day),
                            'id_added': value if ('external_ids', value) in edits else None})
    return ({'path': path, 'text': text, 'new_text': new_text, 'label': label, 'pid': pid,
             'lines': lines, 'mentions': mentions, 'changes': changes}, problems)


def _date_extra_page(
    archive_root: Path, path: Path, text: str, pid: str, label: str, site: str, extra: dict,
    value: str, day: str, today: str, scan: Callable[[], tuple], mentions: list[str],
) -> tuple[str | None, dict, str | None]:
    """One look at an extra page (`external_duplicates:`), as (new text, the
    change, None) or (None, {}, why not). The main page's own last look is
    left alone, so a look here never hides that the other was not opened."""
    if extra['written'] is not None:
        return None, {}, (f'{label}: {site} page {extra["id"]} was last looked at '
                          f'{extra["written"] or "(nothing)"}, which is not a past day written '
                          f'like {today}. Open {path} and correct it by hand, then run this '
                          'again. Nothing was written.')
    old, change = extra['day'], {}
    said = []
    if external_id_adds_tree(site, extra['id'], value):
        problem = _external_id_taken(
            archive_root, pid, site, value, label, mentions, scan())
        if problem is not None:
            return None, {}, problem
        change['id'] = value
        said.append(f'{site} id {extra["id"]} is now {value}, the same person with the tree named')
    page = f'{site} page {change.get("id") or extra["id"]}'
    if old is None or day > old:
        change['reviewed'] = day
        said.append(f'{page} last looked at {day} '
                    + (f'(before that, {old})' if old else '(the first look on record)'))
    else:
        said.append(f'{page} stays at {old}, '
                    + ('the same day' if day == old else f'which is newer than {day}'))
    if change:
        text, problem = _set_extra_page(path, text, site, extra['id'], _page_entry(extra, **change))
        if problem is not None:
            return None, {}, problem
    return text, {'person_id': fmt_id_display(pid), 'site': site,
                  'ext_id': change.get('id') or extra['id'], 'old': old,
                  'new': max(day, old or day), 'id_added': change.get('id'),
                  'said': '; '.join(said)}, None


def run_set_external_reviewed(
    archive_root: Path, person_id: str, key: str, day: str | None = None,
    value: str | None = None, dry_run: bool = False,
) -> Result:
    """Record the day someone last looked at a person on another site (SPEC
    A.7 `external_reviewed:`), so the next pass skips a page just read and
    goes back to one not opened for a year; return a Result.

    `day` is today unless given. A newer day replaces an older one; an older
    or equal one changes nothing. `value`, the id of an extra page the person
    has there, dates that page and leaves the main one alone. Any other id is
    added to `external_ids:` when the record has none for the site, and takes
    the place of a look that found no page; one that differs from the id on
    record is refused, never replaced. `data` is {'status':
    'ok'|'already'|'dry-run'|'needs-replace'|'not-found'|'merged'|'refused',
    'person_id', 'path', 'key', 'old', 'new', 'id_added'}."""
    result = Result(data={'status': None, 'person_id': None, 'path': None, 'key': None,
                          'old': None, 'new': None, 'id_added': None})
    today = datetime.date.today().isoformat()
    key = (key or '').strip().lower()
    problem = _external_site_problem(key)
    if problem is None and value is not None:
        value = value.strip()
        problem = _external_id_problem(key, value)
    if problem is None:
        day, problem = _look_day(today if day is None else day, today)
    if problem is not None:
        return _refuse_result(result, 'refused', problem)
    if value and key == 'familysearch':
        value = value.upper()
    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    result.data.update(person_id=fmt_id_display(located[3]), path=str(located[0]), key=key)
    plan, problems = _plan_external_looks(
        archive_root, located, [{'site': key, 'id': value, 'day': day}], today,
        lambda: _people_external_ids(archive_root))
    if problems:
        return _refuse_result(result, problems[0][1], problems[0][2])
    change = plan['changes'][0]
    result.data.update(old=change['old'], new=change['new'], id_added=change['id_added'])
    path, text, new_text = plan['path'], plan['text'], plan['new_text']
    if new_text == text:
        result.data['status'] = 'already'
        result.add('info', plan['lines'][0] + ' Nothing to change.')
        return result
    said = plan['lines'][0]
    return _write_external_edit(result, path, text, new_text, said, said, dry_run,
                                'searches read the changed record', plan['mentions'])


_LOOKS_HEADER = ('person', 'site', 'site_id', 'date')


def _read_looks_file(path: Path, today: str) -> tuple[list[dict], list[str]]:
    """Parse a `--from-file` CSV of looks into rows, or the plain reasons it
    cannot be.

    The first line names the columns, in any order: person, site, date, and
    optionally site_id. Blank lines and lines starting with `#` are skipped.
    Every row's site, id shape and date is checked, so the human sees every bad
    row at once; whether the person exists is the caller's check."""
    want = 'person,site,site_id,date'
    if not path.is_file():
        return [], [f'there is no file at {path}. Check the path.']
    table: list[tuple[int, list[str]]] = []
    try:
        with open(path, encoding='utf-8-sig', newline='') as fh:
            reader = csv.reader(fh, strict=True)
            before = 0
            for cells in reader:
                table.append((before + 1, cells))
                before = reader.line_num
    except UnicodeDecodeError:
        return [], ['the file is not saved as UTF-8 text. Save it again choosing UTF-8 '
                    '(in Excel: Save As, CSV UTF-8).']
    except csv.Error:
        return [], [f'line {before + 1}: a quote (") opens here and does not close '
                    'properly. Remove the stray quote.']
    except OSError as e:
        return [], [f'the file could not be read ({e.__class__.__name__}). Check it is '
                    'not open in another program.']
    table = [(n, [c.strip() for c in cells]) for n, cells in table]
    table = [(n, cells) for n, cells in table if any(cells) and not cells[0].startswith('#')]
    if not table:
        return [], [f'the file is empty. Its first line is {want}, then one look per line.']
    number, header = table[0]
    header = [c.lower() for c in header]
    if (len(set(header)) != len(header) or set(header) - set(_LOOKS_HEADER)
            or {'person', 'site', 'date'} - set(header)):
        return [], [f'line {number}: the first line must name the columns, as {want} '
                    f'(site_id may be left out). It reads: {",".join(table[0][1])}']
    rows: list[dict] = []
    problems: list[str] = []
    for number, cells in table[1:]:
        if len(cells) != len(header):
            problems.append(f'line {number}: {len(cells)} columns where the first line names '
                            f'{len(header)}.')
            continue
        row = dict(zip(header, cells))
        site, value = row['site'].lower(), row.get('site_id') or None
        problem = _external_site_problem(site)
        if problem is None and value is not None:
            problem = _external_id_problem(site, value)
        day = None
        if problem is None:
            day, problem = _look_day(row['date'], today)
        if problem is not None:
            problems.append(f'line {number}: {problem}')
            continue
        if value and site == 'familysearch':
            value = value.upper()
        rows.append({'line': number, 'person': row['person'], 'site': site, 'id': value,
                     'day': day})
    if not rows and not problems:
        problems.append('there is nothing under the first line. Put one look per line: '
                        f'{want}.')
    return rows, problems


def run_set_external_reviewed_from_file(
    archive_root: Path, file_path: str | Path, *, dry_run: bool = False,
    confirm: Callable[[list[str]], bool] | None = None,
) -> Result:
    """Apply a research run's whole log of looks from a CSV file; return a
    Result.

    The rows for one person become one edit of that person's file, the newest
    day winning for each site. Every row is checked before anything is written
    and one bad row refuses the file, naming its line. A row with no id dates
    no page: for a person with a page on that site it is skipped and named, so
    applying a log again changes nothing. `confirm` is shown what
    would change and answers whether to go on (None goes on). A write that
    fails puts back the files already written, and a person file changed by
    someone else since it was read stops the run before the first write.
    `data` is {'status': 'ok'|'already'|'dry-run'|'declined'|'refused',
    'changes': [{'person_id', 'site', 'old', 'new', 'id_added'}], 'skipped':
    [line numbers of the rows that date no page]}."""
    result = Result(data={'status': None, 'changes': [], 'skipped': []})
    file_path = Path(file_path)
    today = datetime.date.today().isoformat()
    rows, problems = _read_looks_file(file_path, today)
    plans: list[dict] = []
    if rows:
        plans, more = _plan_looks_rows(archive_root, rows, today)
        problems += more
    if problems:
        problems.sort(key=lambda p: int(re.match(r'line (\d+)', p).group(1))
                      if re.match(r'line \d+', p) else 0)
        return _refuse_result(
            result, 'refused',
            f'Nothing was written. {file_path.name} has {len(problems)} problem(s):\n  '
            + '\n  '.join(p.removesuffix(' Nothing was written.') for p in problems)
            + '\nCorrect them and run the same command again.')

    result.data['changes'] = [c for plan in plans for c in plan['changes']]
    result.data['skipped'] = [n for plan in plans for n in plan['skipped']]
    preview = [line for plan in plans for line in plan['lines'] + plan['mentions']]
    writes = [plan for plan in plans if plan['new_text'] != plan['text']]
    if not writes:
        result.data['status'] = 'already'
        for line in preview:
            result.add('info', line)
        result.add('info', 'Nothing to change.')
        return result
    n = len(writes)
    preview.append(f'{n} person file{"" if n == 1 else "s"} to change.')
    if dry_run:
        result.data['status'] = 'dry-run'
        for line in preview:
            result.add('info', f'[dry-run] {line}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    if confirm is not None and not confirm(preview):
        result.data['status'] = 'declined'
        result.add('info', 'Nothing was written. Run it again and answer y, or add --yes.')
        return result

    written: list[dict] = []
    try:
        for plan in writes:
            if read_text_exact(plan['path']) != plan['text']:
                raise OSError(f'{plan["path"].name} was changed while this was running')
        for plan in writes:
            written.append(plan)
            write_text_exact_atomic(plan['path'],
                                    reapply_newline(plan['new_text'], plan['text']))
    except BaseException as e:   # Ctrl+C puts the files back too
        left = []
        for plan in written:
            try:
                if read_text_exact(plan['path']) != plan['text']:
                    write_text_exact_atomic(plan['path'], plan['text'])
            except OSError:
                left.append(str(plan['path']))
        if not isinstance(e, OSError):
            raise
        kept = ('Nothing was kept.' if not left else
                'These files could not be put back and keep the new dates: '
                + ', '.join(left) + '.')
        return _refuse_result(
            result, 'refused',
            f'the dates could not be written ({e}). {kept} Check the files are not open '
            'elsewhere, then run the same command again.')
    result.data['status'] = 'ok'
    for plan in writes:
        result.note_changed(plan['path'])
    if confirm is None:
        for line in preview[:-1]:
            result.add('info', line)
    result.add('info', f'Changed {n} person file{"" if n == 1 else "s"}.')
    result.add('info', 'Next: run `fha index` so searches read the changed records.',
               next_step='fha index')
    return result


def _plan_looks_rows(archive_root: Path, rows: list[dict],
                     today: str) -> tuple[list[dict], list[str]]:
    """The per-person plans (`_plan_external_looks`) for a file's rows, and
    every problem as a `line N: …` sentence.

    People are located from one walk of `people/`, and everyone's ids are read
    at most once, so a long log costs one pass over the archive."""
    files_by_id: dict[str, list[Path]] = {}
    people_dir = archive_root / 'people'
    for path in walk_files(people_dir, suffix='.md') if people_dir.is_dir() else ():
        parsed = parse_filename(path)
        if parsed and parsed.get('id_type') == 'P':
            files_by_id.setdefault(normalize_id(parsed['id_str']), []).append(path)
    scanned: list[tuple] = []

    def scan() -> tuple:
        if not scanned:
            scanned.append(_people_external_ids(archive_root))
        return scanned[0]

    problems: list[str] = []
    looks: dict[str, list[dict]] = {}      # person id -> the looks to apply, one per page
    for row in rows:
        mine = looks.setdefault(normalize_id(row['person']), [])
        # The same page again. Rows with no id go together, as do rows with one:
        # which page a row with no id means is only known from the record.
        kept = next((k for k in mine if k['site'] == row['site'] and (
            same_external_id(row['site'], k['id'], row['id']) if k['id'] and row['id']
            else k['id'] == row['id'])), None)
        if kept is None:
            mine.append({**row, 'rows': [(row['line'], row['day'])]})
            continue
        kept['rows'].append((row['line'], row['day']))
        if row['id'] and external_id_adds_tree(row['site'], kept['id'], row['id']):
            kept.update(id=row['id'], line=row['line'])
        kept['day'] = max(kept['day'], row['day'])
    given: dict[str, list[tuple[str, dict]]] = {}   # site -> (person id, look) that give an id
    for pid, mine in looks.items():
        for look in mine:
            if not look['id']:
                continue
            earlier = given.setdefault(look['site'], [])
            problems += [
                f'line {look["line"]}: gives {look["person"]} the {look["site"]} id '
                f'{look["id"]}, which line {other["line"]} gives to {other["person"]}. One '
                'profile is one person.'
                for who, other in earlier
                if who != pid and same_external_id(look['site'], other['id'], look['id'])]
            earlier.append((pid, look))
    plans: list[dict] = []
    for pid, mine in looks.items():
        first = min(look['line'] for look in mine)
        why = Result(data={})
        located = _locate_person(archive_root, mine[0]['person'], why,
                                 files=files_by_id.get(pid, []))
        if located is None:
            problems.append(f'line {first}: {why.messages[-1].text}')
            continue
        # A row with no id is a look that found no page. Once there is a page,
        # it must not turn into a look at it, however often the log is applied.
        paged = {look['site'] for look in mine if look['id']} | {
            site for site, pages in external_pages(located[2], today)[0].items()
            if any(page['id'] for page in pages)}
        dated = [look for look in mine if look['id'] or look['site'] not in paged]
        plan, refused = _plan_external_looks(
            archive_root, located, dated, today, scan)
        skipped = [(line, day, look['site']) for look in mine if look not in dated
                   for line, day in look['rows']]
        plan['skipped'] = [line for line, _day, _site in skipped]
        plan['lines'] += [
            f'line {line}: skipped. {plan["label"]} has a {site} page, and this row does not '
            f'say which page was looked at on {day}: give the page id to date it.'
            for line, day, site in skipped]
        problems += [f'line {look["line"]}: {message}' for look, _status, message in refused]
        if refused:
            continue
        plans.append(plan)
    return plans, problems


# ── Shared prelude for every verb below set-living ─────────────────────────────

def _refuse_result(
    result: Result, status: str, message: str, *, next_step: str | None = None,
) -> Result:
    """Mark `result` a hard refusal (exit 3): nothing was written.

    A thin alias over the shared `_lib.result_fail` (exit 3 / error-level) so
    relate/estimate/edit/note - which each refuse from more than one call
    site - share exactly one builder with confirm/claim/source instead of
    each carrying a near-copy that could drift (AGENTS_TOOLING's symmetry
    rule). `next_step` carries a plain recovery action when there is one.
    """
    return result_fail(result, status, message, next_step=next_step)


def _not_found_result(result: Result, archive_root: Path, pid: str) -> Result:
    """Mark `result` the standard not-found warning (exit 1) with a `fha find`
    next step - the same shape set-living uses, shared here across the four
    verbs below it (delegates to `_lib.result_fail`)."""
    return result_fail(
        result, 'not-found',
        f'No person record found for {fmt_id_display(pid)} under '
        f'{archive_root / "people"} - check the id with '
        f'`fha find {fmt_id_display(pid)}`.',
        exit_code=EXIT_WARNINGS, level='warning',
        next_step='fha find ' + fmt_id_display(pid))


def _locate_person(
    archive_root: Path, person_id: str, result: Result,
    files: list[Path] | None = None,
) -> tuple[Path, str, dict, str] | None:
    """Validate a P-id, locate its record, and refuse a merged tombstone.

    The prelude every verb below set-living needs before it can safely edit
    anything: the ID-shape check, the not-found warning (with the `fha find`
    next step), the exact-bytes read, the frontmatter parse, and the
    merged-tombstone refusal all repeated per verb during the first draft of
    this module, so this is the one place they now live. On success returns
    `(path, text, before_meta, normalized_pid)` - `text` is the exact on-disk
    bytes (`read_text_exact`, CRLF-faithful) and `before_meta` is the STRICT
    `yaml.safe_load` of the frontmatter (no scalar coercion), which is what
    `frontmatter_edit_problem` needs to compare against a rewrite value-for-
    value. On failure, `result` is mutated into the right refusal/warning and
    this returns None - callers just `return result` when they see that.

    `files` is the person files to look in, for a caller that has already
    walked `people/` once and is locating many people.
    """
    if not (is_valid_id(person_id) and id_type_of(person_id) == 'P'):
        _refuse_result(
            result, 'refused',
            f'{person_id!r} is not a valid person ID. p-ids look like p-2b3c4d5e6f: '
            'a p, a dash and 10 characters from the archive alphabet.')
        return None
    pid = normalize_id(person_id)

    path = find_person_record_path(archive_root, pid, files=files)
    if path is None:
        _not_found_result(result, archive_root, pid)
        return None

    try:
        text = read_text_exact(path)
    except OSError as e:
        _refuse_result(
            result, 'refused', f'cannot read {path}: {e}',
            next_step='Check the file is not open in another program and try again.')
        return None

    fm = FRONT_RE.match(text)
    if fm is None:
        _refuse_result(
            result, 'refused',
            f'{path.name} has no frontmatter block (the header between --- lines '
            f'at the top of the file), so there is nowhere safe to write. Open '
            f'{path} and add the header by hand, then run `fha lint`. '
            'Nothing was written.')
        return None
    try:
        before_meta = safe_load_yaml(fm.group(1))
    except yaml.YAMLError:
        before_meta = None
    if not isinstance(before_meta, dict):
        _refuse_result(
            result, 'refused',
            f'the header of {path.name} does not read as YAML, so editing it '
            f'automatically could make things worse. Open {path}, fix the header '
            'by hand (run `fha lint` to see the problem line), then retry. '
            'Nothing was written.')
        return None

    # A merged tombstone is never edited - same rationale as set-living: readers
    # resolve THROUGH merged_into (SPEC §9), so writing here would fork the
    # truth between the tombstone and the record everyone actually reads.
    if is_merged_meta(before_meta):
        name = str(before_meta.get('name') or '').strip()
        label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)
        survivor = normalize_id(str(before_meta.get('merged_into') or ''))
        if survivor and is_valid_id(survivor):
            _refuse_result(
                result, 'merged',
                f'{label} was merged into {fmt_id_display(survivor)} - this record '
                'is a tombstone that readers resolve through, so edit the '
                f'surviving record instead: {fmt_id_display(survivor)}.')
        else:
            _refuse_result(
                result, 'merged',
                f'{label} is a merged tombstone, but its merged_into: pointer is '
                'missing or malformed, so the surviving record cannot be named. '
                f'Find it with `fha find {fmt_id_display(pid)}`, then edit the '
                'survivor. Nothing was written.')
        return None

    return path, text, before_meta, pid


# ── new ──────────────────────────────────────────────────────────────────────

def _normalize_sex_input(value: str | None) -> str | None:
    """Case-fold a --sex value onto its exact PERSON_SEX_VALUES spelling.

    `PERSON_SEX_VALUES` is the small closed set {'M', 'F', 'intersex',
    'unknown'} - a human (or a "+ add person" form) most often reaches for the
    single-letter values in lowercase ('m'/'f'), so this folds any
    case-insensitive match against the whole vocabulary onto its canonical
    spelling ('m' -> 'M', 'Unknown' -> 'unknown'). A value that matches
    NOTHING in the vocabulary (a typo, 'Male', a blank) passes through
    UNCHANGED, so `run_new`'s vocabulary check can quote exactly what the
    human typed in the refusal instead of silently rewriting it into
    something they didn't ask for.
    """
    if value is None:
        return None
    stripped = str(value).strip()
    for canonical in PERSON_SEX_VALUES:
        if stripped.lower() == canonical.lower():
            return canonical
    return stripped


@dataclasses.dataclass
class NewPeople:
    """What `fha claim new --from-file` looks up once for all its new people,
    and where their records go until their facts are checked too."""
    ids: IdsInUse                                   # every id in the archive, and those drawn since
    same_name: Callable[[str], list[dict]]          # who has this name (`find_people_by_name`)
    keep: Callable[[Path, str], None]               # takes the record instead of writing it


def run_new(
    archive_root: Path, name: str, sex: str | None = None, gender: str | None = None,
    birth: str | None = None, death: str | None = None, dry_run: bool = False,
    person_id: str | None = None,
    birth_place: str | None = None, death_place: str | None = None,
    surname: str | None = None, force: bool = False,
    _together: NewPeople | None = None,
) -> Result:
    """Mint one P-id, render its stub, and write it under people/stubs/;
    return a Result.

    `person_id` is NOT a CLI flag - `fha person new` always mints its own id,
    same as before. It exists for a caller (`fha serve`'s person.new verb)
    that already ran this SAME function once as a dry run and is now re-
    running it live: reusing that earlier call's minted id here means the
    apply commits exactly the record the human previewed, instead of
    `mint_ids` drawing a fresh random id on the second call (P2 codex
    finding, round 5, PR #30 - the workbench's two-step preview/apply flow
    otherwise shows one id and creates another). Still collision-checked
    against the whole tree, same as a freshly-minted id would be - a stale
    preview (something else changed the archive in between) is refused, not
    silently reused.

    The one-command mint for a brand-new person - the parity command behind
    every "+ add person" button (plan 17 BUILD §3.3 option b), and the
    deliberate counterpart to `fha stubs`: that tool mints stubs FOR
    references already sitting unresolved in claims or a `--from-names` list;
    this one mints a stub a human is DELIBERATELY starting from nothing, with
    whatever they already know. Both end up calling the exact same
    `_lib.render_stub_content`/`render_person_body_scaffold`/`stub_filename`
    renderers, so a stub reads identically no matter which tool wrote it -
    frontmatter AND the full #75/#76 body (purpose block, `## Sources`
    placeholder, the four hand-written sections), not frontmatter alone.

    Every input is validated BEFORE `mint_ids` is ever called - a bad `--sex`
    or an unreadable date must never burn a freshly-drawn ID on a write that
    was always going to be refused. `--sex` is checked against
    `PERSON_SEX_VALUES` (via `_normalize_sex_input`'s case fold) and
    `--gender` is passed straight through as free text (SPEC §9: "identity,
    free text; omit unless there is something to record") - neither
    `render_stub_content` validation is re-derived here, only relied on.
    `--birth`/`--death` follow `estimate`'s exact date rule: strict EDTF is
    accepted as-is, loose human wording is translated by `normalize_date`
    with a plain gloss of what was recorded, and anything neither reads
    refuses with the two-example date error - nothing is written or minted
    on that path either. The written vitals are PROVISIONAL, unsourced
    estimates (SPEC §9), exactly like a stub `fha stubs` would mint - never
    confused with a sourced claim.

    `data` is {'status': 'ok'|'dry-run'|'refused', 'person_id', 'path',
    'name'}; `changed` names the new file on a live write. `--dry-run` still
    draws a real ID from `mint_ids` (matching the "preview shows a real
    minted-but-unwritten id" contract `fha stubs --from-names --dry-run`
    already uses) so the preview's filename and content are exactly what a
    live run would produce; the ID is simply never written to any file, so it
    is as good as never minted. The never-overwrite guard below `mint_ids` is
    a belt-and-braces check: `mint_ids` collision-scans the whole tree before
    handing back an ID, so reaching an existing file at the fresh ID's target
    path should be next to impossible - but "next to impossible" still gets a
    plain refusal instead of a silent overwrite.

    `surname`, when given, overrides the filename's automatic surname split
    (see `_lib.stub_slug_name`'s `surname` argument) - the escape hatch for
    names no heuristic should be expected to get right (Spanish double
    surnames, particles, surname-first conventions), and independently the
    fix for a suffix the built-in Jr/Sr/II/III/IV/V list gets wrong (issue
    #53). `name:` is written exactly as given either way; only the filename's
    surname slug changes.

    A name the archive already carries is refused with status
    'duplicate-name' (exit 3, nothing minted) unless `force` is set (issue
    #282): `_lib.find_people_by_name` reads the person files on disk (not
    the index), so a stub minted since the last `fha index` still counts, and the
    refusal names each existing record (`data['duplicates']`, a list of
    {'id', 'path', 'name'}) so the workbench can offer "create a separate
    record anyway" instead of failing opaquely. Two people really can share
    a name (a father and son), which is why this is a question with an
    answer (`--force`) rather than a ban. The check runs whether or not
    `person_id` is given: the workbench's claim-reference mint passes the
    P-id its claims already name, and if a record of that name already
    exists, the claims most likely mean that person - the human should see
    that before a second record is filed beside the first. Dry runs refuse
    identically, so the preview never promises a write the apply refuses.

    `_together` is for a run that makes many people at once (`NewPeople`): it
    answers what this looks up, and takes the finished record.
    """
    result = Result(data={'status': None, 'person_id': None, 'path': None, 'name': None,
                          'duplicates': []})

    clean_name = str(name or '').strip()
    if not clean_name:
        return _refuse_result(
            result, 'refused',
            'a name is required to mint a new person - e.g. '
            '`fha person new "Jane Doe"`. Nothing was minted.')
    result.data['name'] = clean_name

    sex_clean = _normalize_sex_input(sex)
    if sex_clean is not None and sex_clean not in PERSON_SEX_VALUES:
        return _refuse_result(result, 'refused', format_person_sex_error(sex))

    fields: dict[str, str] = {}   # field -> target EDTF ('birth'/'death' only ever added)
    gloss: dict[str, str] = {}    # field -> plain-language note (only when normalized)
    for field, raw in (('birth', birth), ('death', death)):
        if raw is None:
            continue
        raw_str = str(raw).strip()
        if not raw_str:
            continue   # a blank flag value is the same as not giving the flag
        if is_valid_edtf(raw_str):
            fields[field] = raw_str
            continue
        normalized = normalize_date(raw_str)
        if normalized is None:
            return _refuse_result(result, 'refused', format_edtf_error(raw_str, field=field))
        fields[field] = normalized
        if normalized != raw_str:
            gloss[field] = _edtf_gloss(normalized)

    stubs_dir = archive_root / 'people' / 'stubs'
    if person_id:
        if not (is_valid_id(person_id) and id_type_of(person_id) == 'P'):
            return _refuse_result(result, 'refused', f'{person_id!r} is not a valid p-id. p-ids look like p-2b3c4d5e6f.')
        pid = normalize_id(person_id)
        # Reuse is refused only when a person RECORD already carries this id -
        # not on any textual mention of it. The workbench's claim-reference
        # mint '+' passes a P-id that by definition already appears in a
        # source record's claims (that is the whole point: the stub resolves
        # those references), so a scan_ids_in_tree() check would refuse every
        # such mint as stale (P2 codex finding, round 1, PR #31). The
        # preview/apply staleness this guard exists for - someone else
        # created the person in between - is exactly "a record file now
        # exists", which is what this checks.
        existing = find_person_record_path(archive_root, pid)
        if existing is not None:
            return _refuse_result(
                result, 'refused',
                f'{fmt_id_display(pid)} already has a person record at '
                f'{existing} - nothing to mint. If this came from a preview, '
                'something else created the record since; review it with '
                f'`fha find {fmt_id_display(pid)}`.')
    # After the id checks (a stale preview's "record already exists" is the
    # more specific answer) and before `mint_ids`, so a refused name never
    # draws an id.
    unreadable: list[str] = []
    if not force:
        duplicates = _together.same_name(clean_name) if _together else find_people_by_name(
            archive_root, [clean_name], unreadable=unreadable).get(clean_name, [])
        if duplicates:
            result.data['duplicates'] = duplicates
            return _refuse_result(
                result, 'duplicate-name',
                duplicate_person_name_message(clean_name, duplicates)
                + ' Nothing was minted.')
    if not person_id:
        pid = mint_ids('P', 1, archive_root, used=_together and _together.ids)[0].lower()
    filename = stub_filename(clean_name, pid, surname=surname)
    path = stubs_dir / filename
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)

    if path.exists():
        return _refuse_result(
            result, 'refused',
            f'{filename} already exists at {path}, and a freshly minted id '
            'should never collide with an existing file. Run '
            f'`fha find {fmt_id_display(pid)}` to see what is there, then '
            'try again. Nothing was written.')

    content = render_stub_content(
        pid, clean_name, sex=sex_clean, gender=gender,
        birth=fields.get('birth'), death=fields.get('death'),
        # A place with no date still records (family knowledge is often
        # "born in Kansas, no idea when") - places are free text, unvalidated.
        birth_place=(str(birth_place).strip() or None) if birth_place else None,
        death_place=(str(death_place).strip() or None) if death_place else None,
        # Recorded so later tools can tell this hand-set slot from a slug the
        # old slugger left (SPEC §13; `gedcom._gedcom_name`).
        surname=surname)
    # #75/#76: every record - stub or curated - gets the full SPEC §16 body
    # from the moment it is minted: the purpose block, the (not-yet-
    # generated) ## Sources placeholder, and the four hand-written sections.
    # A stub is no longer "an ID and a name" on disk; it is the same shape a
    # curated record has, just with everything still to fill in.
    # `render_stub_content` ends in a single '\n' after the closing fence (its
    # own byte-identical contract - tests/test_stubs.py pins this); the extra
    # '\n' here is the blank-line separator `_TEMPLATE.person.md` (and every
    # other scaffolded record) carries between the frontmatter and the H1.
    content += '\n' + render_person_body_scaffold(clean_name)

    def _add_new_messages() -> None:
        if unreadable:
            result.add('warning', unreadable_people_note(unreadable))
        for field, note in gloss.items():
            result.add('info', f'recorded {field} as {fields[field]} - {note}.')
        if fields:
            described = ' and '.join(f'{f}: {fields[f]}' for f in fields)
            result.add('info',
                       f'{described} - recorded as unsourced family knowledge '
                       'until a record backs it up; `fha lint` will keep '
                       'listing it as needing a source until an accepted '
                       'birth/death claim supersedes it.')
        result.add('info',
                   f'Next: `fha person relate {fmt_id_display(pid)} '
                   '--parent|--child|--sibling|--spouse <p-id2>` to tie '
                   f'{clean_name} to family.')
        result.add('info',
                   f'Next: `fha find {fmt_id_display(pid)}` to confirm the new record.',
                   next_step=f'fha find {fmt_id_display(pid)}')

    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info',
                   f'[dry-run] Would create {fmt_id_display(pid)} ({clean_name}) '
                   f'- people/stubs/{filename}.')
        _add_new_messages()
        for dline in difflib.unified_diff(
            [], content.splitlines(), fromfile='(new file)',
            tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    if _together:
        _together.keep(path, content)
        result.data['status'] = 'ok'
        return result

    try:
        stubs_dir.mkdir(parents=True, exist_ok=True)
        # Atomic like every other write in this file, for a second reason: a
        # partial write here cannot truncate an older record (the collision
        # check above proved there is none), but it would leave a half-written
        # stub carrying a freshly minted P-id behind a message that says
        # nothing was created. `fha lint` would then find a malformed record
        # nobody knows they made. os.replace means the file either exists
        # complete or does not exist. It also settles the newline question the
        # same way the rest of the archive does: records are written with no
        # platform translation, so a stub is LF on every machine.
        write_text_exact_atomic(path, content)
    except OSError as e:
        return _refuse_result(
            result, 'refused',
            f'cannot write {path}: {e}. Check the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info',
               f'Created {fmt_id_display(pid)} ({clean_name}) - people/stubs/{filename}.',
               path=path)
    _add_new_messages()
    return result


# The `--from-file` columns, in order. A first row whose first cell is
# literally "name" is a header and is skipped.
_FROM_FILE_COLUMNS = ('name', 'sex', 'surname')


def _first_unbalanced_quote_line(path: Path) -> int | None:
    """The 1-based line of the first cell that opens a quote and does not
    close it on the same line, or None - only to name the line in the
    refusal `_read_people_file` gives for a csv.Error."""
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return None
    for number, line in enumerate(text.splitlines(), start=1):
        for cell in line.split('\t'):
            cell = cell.strip()
            if cell.startswith('"') and (cell.count('"') % 2 == 1 or cell == '"'):
                return number
    return None


def _read_people_file(path: Path) -> tuple[list[dict], list[str]]:
    """Parse a `--from-file` list into rows, or the plain reasons it cannot be.

    One person per line, tab-separated: name, then sex (optional: M, F,
    intersex, unknown, case-insensitive for M/F), then a surname override
    (optional; `-` means "no surname", the same as `--surname ""`). Blank
    lines and lines starting with `#` are skipped, so a list can carry notes.
    Every row is checked before any is accepted, so the human sees every bad
    row at once rather than fixing them one run at a time.
    """
    rows: list[dict] = []
    problems: list[str] = []
    fix = 'one person per line: name, sex, surname, separated by tabs'
    if not path.is_file():
        return [], [f'there is no file at {path} - check the path ({fix}).']
    try:
        with open(path, encoding='utf-8-sig', newline='') as fh:
            # csv, not split('\t'): a spreadsheet saving as TSV quotes a cell
            # holding a quote ("Mary ""Polly"" Smith"), and csv unwraps it.
            # strict: an unterminated quote is an error, not a cell that
            # swallows the following rows (which would merge people).
            lines = list(csv.reader(fh, delimiter='\t', strict=True))
    except UnicodeDecodeError:
        return [], [f'{path} is not saved as UTF-8 text. Save it again choosing '
                    f'UTF-8 (in Excel: Save As, UTF-8), {fix}.']
    except csv.Error:
        # csv names the line it stopped on through the reader, not the
        # error; re-read plainly to find the first unbalanced quote.
        bad = _first_unbalanced_quote_line(path)
        where = f'line {bad}' if bad else 'one line'
        return [], [f'{path}: {where} opens a quote (") that never closes, so the '
                    'rows after it would run together. Remove the stray quote, or '
                    'close it, and run the same command again.']
    except OSError as e:
        return [], [f'{path} could not be read ({e.__class__.__name__}) - check the '
                    f'file is not open in another program and is plain text, {fix}.']
    for number, raw in enumerate(lines, start=1):
        if not raw or not ''.join(raw).strip() or raw[0].lstrip().startswith('#'):
            continue
        if any('\n' in c or '\r' in c for c in raw):
            # A quote closed on a later line: csv accepts it as one cell
            # holding a line break, which would silently merge rows.
            problems.append(f'row {number} has a quote (") that runs onto the next line, '
                            'so the rows after it would run together. Remove the stray '
                            'quote and run the same command again.')
            continue
        cells = [c.strip() for c in raw]
        if not rows and not problems and cells[0].lower() == 'name':
            continue   # header row
        while len(cells) > 1 and cells[-1] == '':
            cells.pop()
        if len(cells) > len(_FROM_FILE_COLUMNS):
            problems.append(
                f'row {number} has {len(cells)} columns; a row is at most name, sex, '
                'surname, separated by tabs (e.g. "Ann Smith<TAB>F<TAB>Smith").')
            continue
        cells += [''] * (len(_FROM_FILE_COLUMNS) - len(cells))
        name, sex, surname = cells
        if not name:
            problems.append(f'row {number} has no name - the first column is the '
                            'person\'s full name, e.g. "Ann Smith".')
            continue
        sex_clean = _normalize_sex_input(sex) if sex else None
        if sex_clean is not None and sex_clean not in PERSON_SEX_VALUES:
            problems.append(f'row {number} ({name}): {format_person_sex_error(sex)}')
            continue
        rows.append({'row': number, 'name': name, 'sex': sex_clean,
                     'surname': '' if surname == '-' else (surname or None)})
    if not rows and not problems:
        problems.append(f'{path} lists nobody - put one person per line: name, sex, '
                        'surname, separated by tabs.')
    return rows, problems


def run_new_from_file(
    archive_root: Path, file_path: str | Path, *, force: bool = False,
    dry_run: bool = False,
) -> Result:
    """Mint one stub per row of a tab-separated list; return a Result.

    The batch form of `run_new` (issue #291): `fha stubs --from-names` mints
    a list in one go but carries no sex, and `fha person new` one at a time
    paid the archive-wide ID scan per person. Here every row is validated
    first (`_read_people_file`) and a bad row refuses the WHOLE file with
    nothing minted; then the #282 duplicate check runs ONCE over all names
    (one walk of people/, not one per row), with names repeated inside the
    file caught too; then `mint_ids` draws every ID in one call - one scan.

    Writes are all-or-nothing: if one stub cannot be written, the ones
    already written in this run are removed again, so a failed run leaves
    the archive as it was. `--dry-run` previews each file. `data` is
    {'status': 'ok'|'dry-run'|'refused'|'duplicate-name', 'people':
    [{'person_id', 'name', 'path'}], 'duplicates': {name: [...]}}.
    """
    result = Result(data={'status': None, 'people': [], 'duplicates': {}})
    path = Path(file_path)
    rows, problems = _read_people_file(path)
    if problems:
        return _refuse_result(
            result, 'refused',
            f'Nothing was minted - {path.name} has {len(problems)} problem(s):\n  '
            + '\n  '.join(problems)
            + '\nFix those rows and run the same command again.')

    unreadable: list[str] = []
    if not force:
        problems_at, existing = duplicate_name_problems(
            archive_root, [r['name'] for r in rows], where='file', unreadable=unreadable)
        result.data['duplicates'] = dict(existing)
        lines = [f"row {rows[i]['row']}: {text}" for i, text in problems_at]
        if lines:
            return _refuse_result(result, 'duplicate-name',
                                  'Nothing was minted:\n  ' + '\n  '.join(lines))

    ids = [i.lower() for i in mint_ids('P', len(rows), archive_root)]
    stubs_dir = archive_root / 'people' / 'stubs'
    planned = []
    for r, pid in zip(rows, ids):
        target = stubs_dir / stub_filename(r['name'], pid, surname=r['surname'])
        content = (render_stub_content(pid, r['name'], sex=r['sex'], surname=r['surname'])
                   + '\n' + render_person_body_scaffold(r['name']))
        planned.append((r, pid, target, content))
        result.data['people'].append(
            {'person_id': fmt_id_display(pid), 'name': r['name'],
             'path': target.relative_to(archive_root).as_posix()})
    if unreadable:
        result.add('warning', unreadable_people_note(unreadable))

    if dry_run:
        result.data['status'] = 'dry-run'
        for r, pid, target, _content in planned:
            result.add('info', f"[dry-run] Would create {fmt_id_display(pid)} ({r['name']}"
                       + (f", sex {r['sex']}" if r['sex'] else '')
                       + f') - people/stubs/{target.name}.')
        result.add('info', f'[dry-run] No file written. Re-run without --dry-run to '
                           f'create these {len(planned)} record(s).')
        return result

    written: list[Path] = []
    try:
        stubs_dir.mkdir(parents=True, exist_ok=True)
        for _r, _pid, target, content in planned:
            if target.exists():
                raise OSError(f'{target.name} already exists')
            write_text_exact_atomic(target, content)
            written.append(target)
    except OSError as e:
        left: list[str] = []
        for done in written:
            try:
                done.unlink()
            except OSError:
                left.append(done.relative_to(archive_root).as_posix())
        result.data['people'] = []
        if left:
            kept = (f'{len(written) - len(left)} of the {len(written)} written before the '
                    f'failure were removed, but {len(left)} could not be removed and are '
                    f'still on disk: {", ".join(left)}. Delete those by hand before '
                    'running the same command again, or they will be minted twice.')
        else:
            kept = (f'Nothing was kept - the {len(written)} written before the failure '
                    'were removed. Check that people/stubs/ is writable, then run the '
                    'same command again.')
        return _refuse_result(result, 'refused', f'cannot write the new records ({e}). {kept}')

    result.data['status'] = 'ok'
    for (r, pid, target, _content) in planned:
        result.note_changed(target)
        result.add('info', f"Created {fmt_id_display(pid)} ({r['name']}) - "
                           f'people/stubs/{target.name}.', path=target)
    # Two lines, so the command line can drop the first once the index has
    # caught up with these records itself (`index_after_write`).
    result.add('info', 'Next: run `fha index` so the new people are in the index.',
               next_step='fha index')
    result.add('info', 'To tie each one to family, run `fha person relate <p-id> '
                       '--parent|--child|--sibling|--spouse <p-id2>`.',
               next_step='fha person relate')
    return result


# ── promote ──────────────────────────────────────────────────────────────────

def _normalize_into_raw(into: str) -> str:
    """Strip/backslash-normalize a `--into FOLDER` value the way every reader
    of it must (`_validate_into_folder` and `run_promote`'s connections/
    interception both call this - see #80's postmortem on why a second,
    hand-rolled copy of this normalization is exactly how the two could
    silently disagree on what '--into connections/' means)."""
    raw = str(into).strip().replace('\\', '/')
    if raw.lower().startswith('people/'):
        raw = raw[len('people/'):]
    return raw.strip('/')


def _validate_into_folder(archive_root: Path, into: str) -> tuple[Path | None, str | None]:
    """Validate a `--into FOLDER` override; return (dest_folder, problem).

    FOLDER names one directory directly under people/ - a bare folder name
    ('040 Thomas Hartley + Margaret Cole') or the people/-prefixed spelling of
    the same. Anything else is refused with a plain message: an absolute path
    or a `..` could land the record outside the archive; a nested path is not
    how couple folders work (SPEC §12.2: one flat level under people/).
    `people/stubs/` is always refused (never a curated home). `--into
    connections/` is NOT handled here - `run_promote` intercepts it earlier,
    where the person's derived Ahnentafel position is already in scope, so
    the mirror-refusal (a direct-line person routed into connections/ by
    mistake, #80) can fire. If that interception is ever bypassed, refusing
    it here too (rather than silently accepting it as an ordinary couple-
    folder name) is the safe failure - a caller that skips the position check
    gets a plain refusal, never an unrouted write.
    """
    raw = _normalize_into_raw(into)
    if not raw:
        return None, '--into needs a folder name, e.g. --into "040 Thomas Hartley + Margaret Cole".'
    if Path(str(into).strip().replace('\\', '/')).is_absolute():
        return None, (f'--into {into!r} is an absolute path - name a folder under '
                      'people/ instead, e.g. --into "040 Thomas Hartley + Margaret Cole".')
    if '/' in raw or raw in ('.', '..'):
        return None, (f'--into {into!r} does not name one folder directly under '
                      'people/ - couple folders sit flat there (SPEC §12.2), '
                      'e.g. --into "040 Thomas Hartley + Margaret Cole".')
    if raw.lower() == 'stubs':
        return None, ('people/stubs/ is the reserved holding folder curated people '
                      'move OUT of, never into - name a couple folder instead, e.g. '
                      '--into "040 Thomas Hartley + Margaret Cole", or --into '
                      'connections/ for a non-direct person (SPEC §12.3).')
    if raw.lower() == 'connections':
        return None, ('--into connections/ needs a derived Ahnentafel position to '
                      'route safely (a direct-line person cannot file there by '
                      'mistake) - this should have been handled before reaching '
                      'here. If you see this message, please report it as a bug.')
    dest = archive_root / 'people' / raw
    # Containment check: a Windows drive-relative spelling ('C:040 Foo') or an
    # NTFS stream-style name survives every string test above yet resolves
    # outside people/ - the one escape the plain checks cannot see. Resolve
    # both sides and require the destination to sit DIRECTLY under people/.
    try:
        contained = dest.resolve().parent == (archive_root / 'people').resolve()
    except OSError:
        contained = False
    if not contained:
        return None, (f'--into {into!r} does not resolve to a folder directly '
                      'under people/ - name a plain couple folder, e.g. '
                      '--into "040 Thomas Hartley + Margaret Cole".')
    return dest, None


def run_promote(
    archive_root: Path, person_id: str, into: str | None = None,
    dry_run: bool = False,
) -> Result:
    """Graduate one stub to curated: flip the tier, backfill any missing
    #76 body sections, file the record in its destination folder, and carry
    along an EXISTING research companion if the stub already had one (never
    scaffolds a fresh one - SPEC §16, #76); return a Result.

    The curiosity-driven graduation SPEC §4 describes, made a single explicit
    command - and the one sanctioned tool move of a record out of
    people/stubs/ (the narrow carve-out to `fha stubs`' placement-is-a-human-
    act rule; TOOLING §5). It is ALWAYS the human's act: this verb, the
    previewed `fha views brackets --fix-promote` batch, or a nudge the human
    answers - never a side effect of accepting a claim.

    TWO DESTINATIONS (#80). A DIRECT-LINE person's destination is derived
    from `root_person` (fha.yaml) by walking accepted genetic relationship
    claims through the index (`_lib.build_ahnentafel_map` - the same
    derivation `fha views brackets` uses, shared through _lib because tools
    never import tools) into their Ahnentafel couple folder (SPEC §12.2).
    `root_generation` (fha.yaml, #72) says which slot root_person occupies -
    #1 by default (`self`), or #2 when `root_generation: children` anchors
    the archive at root_person's own generation instead of a named child's;
    an invalid value refuses outright rather than filing anyone from a
    silently-wrong guess. A person with NO derived position is not stuck:
    `--into connections/` files them flat in `people/connections/` instead
    (SPEC §12.3) - same tier flip and body backfill, no numbering, no couple
    folder. Called with no `--into` at all, a non-direct person is refused
    plainly with that exact command named; their stub stays a legitimate
    resting state until the human chooses. The position is still derived on
    the connections path too - not to pick a folder there (always the same
    flat one), but to refuse the mirror-image mistake: a genuinely
    direct-line person routed into connections/ (SPEC §12.2 and §12.3 are
    mutually exclusive). `--into FOLDER` naming an ordinary couple folder
    still overrides the destination for a DIRECT-LINE person only; it must
    name a folder directly under people/ and never people/stubs/. A record
    already filed anywhere other than people/stubs/ (a couple folder OR
    people/connections/) is never second-guessed by this verb regardless of
    position - promoted in place, the same way a couple-folder mismatch is
    left to lint (W110) rather than silently re-routed here.

    This is the one person verb that HARD-requires the index (strict
    freshness): the write's destination is derived from indexed
    relationships, and moving a file to a stale answer would misfile it. The
    locate itself still scans disk (`_locate_person`), so the index only ever
    decides WHERE, never WHETHER the record exists.

    The write is `_lib.promote_person_record` - transactional (any failure
    rolls back every completed step) and shared verbatim with
    `--fix-promote`, so a batch promotion and this verb cannot drift.
    After a live move the index is updated IN PLACE (`_lib.relocate_person_in_index`:
    every path-keyed row swapped to the new path, the tier flip applied) rather
    than removed - a moved file is invisible to the mtime staleness check, and
    dropping the cache made the next promote in a batch fail (#37). A move
    also hides the body backfill from that same watermark (it lands in the
    same write as the move, so the file's mtime tells the watermark nothing
    new), so `_lib.resync_person_profile_rows` re-syncs the profile's
    `notes_fts` content right after the relocate succeeds - the same
    freshness-neutral trade `views.py` makes for its own in-place `##
    Sources` edit (TOOLING's D9 addendum) - rather than leaving it to the
    ordinary mtime watermark, which cannot see this particular change.

    `data` is {'status': 'ok'|'already'|'dry-run'|'not-found'|'merged'|
    'refused', 'person_id', 'path', 'new_path', 'position', 'folder',
    'research_path'}. Exit codes: 0 ok/already/dry-run · 1 not-found (with
    the `fha find` next step) · 3 every refusal (invalid id, merged
    tombstone, non-direct person, bad --into, missing root_person, missing/
    stale index, engine failure - always with nothing left half-written).
    """
    result = Result(data={
        'status': None, 'person_id': None, 'path': None, 'new_path': None,
        'position': None, 'folder': None, 'research_path': None,
        'body_sections_added': [],
    })

    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, _text, before_meta, pid = located
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)

    name = str(before_meta.get('name') or '').strip()
    label = f'{name} ({fmt_id_display(pid)})' if name else fmt_id_display(pid)

    people_dir = archive_root / 'people'
    parent = path.parent
    # people/connections/ is NOT reserved (#80): once a record is filed
    # there it is a finished, curated home exactly like a couple folder -
    # `promote` never second-guesses an existing filing (same rule a
    # couple-folder mismatch already lives under, W110's job, not this
    # verb's). Only people/stubs/ (and loose-under-people/) still count as
    # "not yet placed."
    in_reserved = (parent.parent == people_dir and parent.name.lower() == 'stubs')
    needs_placement = in_reserved or parent == people_dir

    tier = str(before_meta.get('tier') or 'stub').strip().lower()
    if tier == 'curated' and not needs_placement:
        # Fully promoted already: curated tier AND filed in a real folder.
        # (A curated record still parked in stubs/ is a HALF promotion - the
        # views stub guard refuses it - so that case falls through and the
        # engine finishes the job instead of no-opping.)
        result.data['status'] = 'already'
        result.data['folder'] = parent.name
        # No word about a research file: SPEC §16b - it exists only once
        # something is written in it, so its absence is not a gap.
        result.add('info',
                   f'{label} is already curated - their record lives in '
                   f'people/{parent.name}/. Nothing to do.')
        return result

    # `--into connections/` is intercepted here, before the generic folder
    # validator, because routing it safely needs the derived Ahnentafel
    # position below - the validator has no access to that (#80). Any other
    # spelling of --into (a couple-folder name, or nothing) falls through to
    # the ordinary path unchanged.
    into_connections = into is not None and _normalize_into_raw(into).lower() == 'connections'
    if into is not None and not into_connections:
        dest_override, problem = _validate_into_folder(archive_root, into)
        if problem is not None:
            return _refuse_result(result, 'refused', problem)
    else:
        dest_override = None

    # ── Derive the Ahnentafel position (required either way: to file a
    #    direct-line person in their couple folder, or to refuse routing one
    #    into connections/ by mistake - #80) ──────────────────────────────────
    try:
        fha_cfg = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        return _refuse_result(result, 'refused', str(e))
    root_person_raw = fha_cfg.get('root_person')
    if not root_person_raw:
        return _refuse_result(
            result, 'refused',
            'root_person is not set in fha.yaml, so the direct line (and the '
            'couple-folder number) cannot be derived. Add `root_person: P-…` '
            '- the person whose ancestors the numbered folders follow - to '
            'fha.yaml, run `fha index`, then retry. Nothing was written.')
    root_pid = normalize_id(str(root_person_raw))
    # root_generation (#72) picks which Ahnentafel slot root_person occupies -
    # 'self' (default) is #1, 'children' is #2. A mutating verb refuses
    # outright on an invalid value rather than guessing 'self' and filing a
    # person into the wrong couple folder from a silently-wrong assumption.
    try:
        root_generation = resolve_root_generation(fha_cfg)
    except FhaConfigError as e:
        return _refuse_result(result, 'refused', str(e))
    root_position = root_generation_seed_position(root_generation)

    conn = open_index_db(
        archive_root, ('persons', 'relationships', 'claims'), strict=True)
    if conn is None:
        return _refuse_result(
            result, 'refused',
            'the couple-folder destination is derived from the index, and '
            '.cache/index.sqlite is missing, stale, or unreadable. Run '
            '`fha index`, then retry. Nothing was written.',
            next_step='fha index')
    try:
        if conn.execute('SELECT id FROM persons WHERE id=?', (root_pid,)).fetchone() is None:
            # Distinguish "the index holds no people at all" (a cache that was
            # created empty or never fully built - the fix is `fha index`) from
            # "this person is not in it" (the fix is fha.yaml or a stub). The
            # old single message sent people to edit a correct fha.yaml (#37).
            if conn.execute('SELECT COUNT(*) FROM persons').fetchone()[0] == 0:
                return _refuse_result(
                    result, 'refused',
                    'the search index holds no person records at all - it was '
                    'never fully built, or was recreated empty. Run `fha index`, '
                    'then retry. Nothing was written (fha.yaml is not the '
                    'problem).',
                    next_step='fha index')
            return _refuse_result(
                result, 'refused',
                f'root_person {fmt_id_display(root_pid)} (from fha.yaml) has no '
                'person record in the index, so the direct line cannot be '
                'derived. Fix root_person in fha.yaml or run `fha stubs`, then '
                '`fha index`, and retry. Nothing was written.')
        pid_to_pos = build_ahnentafel_map(conn, root_pid, root_position=root_position)
    finally:
        conn.close()

    pos = pid_to_pos.get(pid)
    result.data['position'] = pos

    if pos is not None and into_connections and needs_placement:
        # The mirror-image mistake (#80): SPEC §12.2 and §12.3 are mutually
        # exclusive - a genuinely direct-line person never files flat in
        # connections/. Refused the same way a bad --into couple-folder name
        # would be, naming the correct command.
        return _refuse_result(
            result, 'refused',
            f'{label} IS on the direct ancestral line - Ahnentafel {pos} - so '
            'people/connections/ is not their home (SPEC §12.2 and §12.3 are '
            'mutually exclusive). Promote them normally: `fha person promote '
            f'{fmt_id_display(pid)}` files them in their derived couple folder.')

    if pos is None and needs_placement and not into_connections:
        return _refuse_result(
            result, 'refused',
            f'{label} is not on the direct ancestral line - no Ahnentafel '
            'position derives from root_person through accepted relationship '
            'claims, so there is no couple folder to file them in. Run `fha '
            f'person promote {fmt_id_display(pid)} --into connections/` to '
            'file them flat in people/connections/ instead (SPEC §12.3), or '
            'leave them as a stub - a legitimate resting state either way. '
            'If they SHOULD be direct '
            f'line, a parent link is missing: review their relationship '
            f'claims with `fha find {fmt_id_display(pid)}`.')

    if into_connections and needs_placement:
        dest_folder = people_dir / 'connections'
    elif dest_override is not None:
        dest_folder = dest_override
    elif not needs_placement:
        # Already filed in a couple folder (or, per the reserved-folder note
        # above, connections/): promote in place. If a direct-line person's
        # folder disagrees with their derived position, that is W110's job -
        # this verb never second-guesses an existing filing.
        dest_folder = parent
    elif pos == 1:
        return _refuse_result(
            result, 'refused',
            f'{label} sits at Ahnentafel position 1 - the root generation, '
            'which has no numbered couple folder of its own (the folders '
            'follow ancestral couples; SPEC §12.2). Name the destination '
            'yourself: `fha person promote ' + fmt_id_display(pid) +
            ' --into "002 …"` files them with their parents\' couple.')
    else:
        prefix = couple_folder_prefix(pos)
        try:
            dest_folder = couple_folder_for_prefix(archive_root, prefix)
        except AmbiguousCoupleFolderError as e:
            return _refuse_result(
                result, 'refused',
                f'{label} belongs in couple folder {e.prefix:03d}, but two '
                f'folders share that number: {" and ".join(e.folders)}. Filing '
                'the record would have to guess which one is the couple\'s '
                'folder, so promotion is refused rather than split the couple. '
                'Rename one so the numeric prefixes are unique (a non-ancestral '
                'marriage takes a letter suffix, e.g. '
                f'"{e.prefix:03d}b …"; SPEC §12.2), then retry. Nothing was written.')
        if dest_folder is None:
            # A name with nothing a folder can hold ("?") reads "unknown",
            # the placeholder a later `fha person rename` knows to replace,
            # instead of a folder named "002 ". A missing name keeps the P-id.
            display = (folder_name_text(name) or 'unknown') if name else fmt_id_display(pid)
            dest_folder = people_dir / f'{str(prefix).zfill(3)} {display}'
    result.data['folder'] = dest_folder.name
    # Plain-words position note for the human-facing messages below - a
    # connections/ record has no Ahnentafel number to report (#80).
    pos_note = f' (Ahnentafel {pos})' if pos is not None else ''

    try:
        plan = promote_person_record(
            archive_root, pid, path, dest_folder, dry_run=True)
    except PromotionError as e:
        return _refuse_result(result, 'refused', str(e))
    result.data['new_path'] = str(plan['new_path'])
    result.data['research_path'] = str(plan['research_path'])
    result.data['body_sections_added'] = plan.get('body_sections_added', [])

    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would promote {label}{pos_note}:')
        for step in plan['steps']:
            result.add('info', f'  - {step}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        applied = promote_person_record(archive_root, pid, path, dest_folder)
    except PromotionError as e:
        return _refuse_result(result, 'refused', str(e))

    result.data['status'] = 'ok'
    result.note_changed(applied['new_path'])
    result.add('info',
               f'{label} is now curated{pos_note} - record filed in '
               f'people/{dest_folder.name}/.', path=applied['new_path'])
    result.data['body_sections_added'] = applied.get('body_sections_added', [])
    if applied.get('body_sections_added'):
        result.add('info',
                   'Added the missing record section(s): '
                   + ', '.join(applied['body_sections_added']) + '.')
    if applied.get('research_move'):
        result.note_changed(applied['research_path'])
        result.add('info',
                   f'Moved the research companion {applied["research_path"].name} '
                   'into the couple folder with the record - your existing '
                   'notes travelled with it, nothing was lost.')
    elif applied['research_path'].exists():
        result.add('info', 'Research companion already exists - left as is.')
    # No research file is created (SPEC §16b: it exists only once something
    # is written in it), and none is suggested.

    # Keep the index correct in place rather than deleting it (#37). A move
    # keeps the record's mtime, so the staleness check cannot see it - the
    # old answer was to drop the cache, which made the NEXT promote fail with
    # a message that read like corruption (or sent the human to fix
    # root_person and run `fha stubs`, when only the cache was absent). The
    # relocation rewrites every path-keyed row and applies the tier flip, so
    # a batch of promotes needs no rebuild between them. `new_research` is
    # always None here now (#76: promotion never creates a fresh research
    # companion) - kept as a call-site argument rather than dropped from
    # `relocate_person_in_index`'s signature, since a hand-created companion
    # that travels via `research_move` is already covered by `moves` below,
    # and the parameter stays available if a future opt-in creation path
    # needs it.
    moves: list[tuple[Path, Path]] = []
    if applied['move']:
        moves.append((applied['old_path'], applied['new_path']))
    if applied.get('research_move'):
        moves.append((applied['research_source_path'], applied['research_path']))
    db_path = archive_root / '.cache' / 'index.sqlite'
    try:
        outcome = relocate_person_in_index(
            archive_root, pid, moves, tier='curated', new_research=None)
        if outcome == 'indexed':
            # `relocate_person_in_index` only swaps path-keyed rows - it
            # never re-reads content. `ensure_person_body_sections` (above)
            # may have just changed this profile's BODY TEXT (a pre-#76
            # stub's backfill: purpose block, ## Sources placeholder, the
            # four hand-written sections) in the same write, and a move
            # keeps the file's mtime out of the staleness watermark's count
            # (#37) - so without this, notes_fts would keep serving the
            # pre-backfill body forever, with nothing ever prompting a
            # reindex to fix it (`fha find --text` would silently miss the
            # newly-added sections). Mirrors `views.py`'s own
            # `resync_person_profile_rows` call after its in-place ##
            # Sources edit (TOOLING's D9 addendum) - the same freshness-
            # neutral trade, extended to this other in-place profile edit.
            outcome = resync_person_profile_rows(archive_root, [applied['new_path']])
    except (sqlite3.Error, OSError) as exc:
        # The record has ALREADY moved on disk - that archive mutation is
        # done and irreversible; only the in-place index update failed (a
        # locked or read-only cache). A move preserves the record's mtime, so
        # the untouched index can pass the freshness check while pointing at
        # the record's OLD path. Report the promotion as done, warn non-zero,
        # name the exact rebuild command; no traceback reaches the user.
        reason = getattr(exc, 'strerror', None) or str(exc)
        return result_fail(
            result, 'ok-index-stale',
            f'{label} was promoted{pos_note} and the record is '
            f'filed in people/{dest_folder.name}/ - that part worked. But '
            f'the search index could not be updated in place ({reason}): '
            f'{db_path}. The record moved, so the index still points at its '
            'old location and can look up to date, which means searches may '
            'quietly go stale until you rebuild it. Run `fha index` to '
            'rebuild it.',
            exit_code=EXIT_WARNINGS, level='warning',
            next_step='fha index')
    if outcome == 'index_error':
        # The move and the body backfill both landed on disk; only the
        # notes_fts content resync failed (a locked or read-only cache) -
        # same shape of partial failure as the exception above, just from a
        # function that reports failure by return value instead of raising.
        return result_fail(
            result, 'ok-index-stale',
            f'{label} was promoted{pos_note} and the record is '
            f'filed in people/{dest_folder.name}/ - that part worked. But '
            'the search index could not fully update in place (the '
            f'backfilled body text could not be re-synced): {db_path}. '
            'Searches may quietly miss the newly-added sections until you '
            'rebuild it. Run `fha index` to rebuild it.',
            exit_code=EXIT_WARNINGS, level='warning',
            next_step='fha index')
    if outcome == 'indexed':
        result.note_changed(db_path)
        result.add('info',
                   'The search index was updated in place - no `fha index` '
                   'needed before the next promote.')
    else:
        result.add('info',
                   'Next: run `fha index` so queries see the promotion '
                   '(no index cache exists yet).',
                   next_step='fha index')
    result.add('info',
               'Then generate their views: '
               f'`fha views timeline {fmt_id_display(pid)}`, '
               f'`fha views sources-index {fmt_id_display(pid)}` (fills in '
               'the ## Sources section on their own page), '
               f'`fha views draft-queue {fmt_id_display(pid)}` '
               '(or `fha views refresh` for everyone).')
    return result


# ── rename ───────────────────────────────────────────────────────────────────
#
# Issue #51: a corrected name used to be seven hand steps (frontmatter name +
# name_variants, the profile/research/timeline/sources-index/draft-queue
# filenames, the couple folder's own text) with nothing checking that all
# seven landed. This verb does the mechanically-derivable ones - frontmatter,
# the profile and research FILE renames, clearing the three stale-named
# GENERATED companions, and (when safe) the couple folder's own text - and
# reports exactly what moved.
#
# WHY THE GENERATED COMPANIONS ARE DELETED, NEVER RE-NAMED HERE: their output
# path is `views.py`'s own `_out_path_for` (strip the profile's `_{P-id}`
# suffix, append `_{kind}_{P-id}`) - `tools/` files never import each other,
# and re-deriving that naming rule a second time here would be the exact
# duplicate-pathway drift AGENTS_TOOLING.md warns against. Every companion
# this verb removes carries the `<!-- GENERATED -->` header (`is_generated_file`
# - verified before any delete, so a look-alike human file is never touched),
# so deleting the stale-named copy loses nothing: `fha views
# timeline|sources-index|draft-queue <P-id>` (or `fha views refresh`) writes
# it straight back out under the correctly-derived new name. This is
# "trigger the existing regeneration machinery through its CLI surface,"
# never a hand-rolled re-implementation of its naming logic.
#
# WHY THE COUPLE FOLDER IS A REPLACE ON THE ONE MATCHING SEGMENT, NEVER A
# FULL REBUILD: SPEC §12.2 is explicit that folder names carry no machine
# meaning and are refreshed by ADDING only (`_lib.spouse_extended_base`'s own
# "only ADD, never rewrite, never guess" rule, for the "+ second spouse"
# gap). Correcting an existing partner's name is a different operation (a
# REPLACE) that no existing tool performs, so this verb parses the folder's
# own free-form text just enough to find the ONE partner-name segment that
# is (case/whitespace-insensitively) the record's OLD name, and rewrites
# only that segment - 0 or 2+ matches are left alone rather than guessed at,
# exactly the same conservatism `spouse_extended_base` already applies to
# its own narrower case. The bracket child-list suffix is never touched -
# any stale name inside IT is `fha views brackets`' job (W103), unaffected
# by (and unrelated to) this verb.


def _fm_top_level_key_span(
    lines: list[str], start: int, end: int, key: str,
) -> tuple[int, int] | None:
    """Locate one top-level frontmatter key; return (key_line, span_end) or None.

    A top-level key sits at column zero; its span is the shared reading of
    where a value ends (`_lib.frontmatter_value_end`: a block list's items,
    also ones whose dashes stand at the margin, a block scalar's
    continuation) and the blank lines after it - the next key, or a human
    comment ahead of it, ends it. This is `fha confirm merge`'s own private
    `_fm_key_span` in every particular; kept as this file's own small copy
    (tools never import tools) rather than promoted to `_lib.py`, matching
    this module's established precedent of deliberately duplicating small
    surgical primitives per-file (see the module docstring's note on
    `set_living`'s own separate prelude) rather than growing a shared helper
    for a single caller on each side.
    """
    pattern = re.compile(fm_key_pattern(key))
    for i in range(start + 1, end):
        if pattern.match(lines[i]):
            j = frontmatter_value_end(lines, i, end)
            while j < end and not lines[j].strip():
                j += 1
            return i, j
    return None


def _norm_variant_text(text: str) -> str:
    """Case/whitespace-insensitive comparison key for a name or name-list text."""
    return ' '.join(text.split()).casefold()


def _append_name_variant(
    lines: list[str], start: int, end: int, old_name: str,
) -> tuple[list[str], bool, str | None]:
    """Append `old_name` to the frontmatter `name_variants:` list (creating the
    key if absent); return (new_lines, added, note).

    Never a REPLACE - `--keep-variant` files the PRIOR name away, it never
    drops an existing variant, mirroring how `fha claim`'s field flags each
    touch only their own key. `added` is False with `note=None` when
    `old_name` is already present - parsed as actual list items (the flow
    `[...]` form or the block `- item` form) and compared exactly
    (case/whitespace-insensitively), never a raw substring test: a substring
    check would wrongly call "Elizabeth Cole" already present just because
    "Elizabeth Cole Hartley" (a married name) sits in the list, silently
    swallowing the very variant `--keep-variant` exists to file away - a
    legitimate no-op only when the old name is a real, whole entry, not a
    problem. `added` is False with a `note` when the field is written in a
    form this text surgery cannot extend safely (anything but an inline
    `[...]` list, a block `- item` list, or entirely absent) - the caller
    downgrades that to a warning rather than refusing the whole rename,
    since the `name:` correction itself does not depend on it.
    """
    rendered = yaml_inline(old_name)
    span = _fm_top_level_key_span(lines, start, end, 'name_variants')
    if span is None:
        # No name_variants: key at all - insert right after name: (SPEC §9's
        # own field order lists name_variants immediately after name).
        name_span = _fm_top_level_key_span(lines, start, end, 'name')
        insert_at = name_span[1] if name_span else end
        new_lines = list(lines)
        new_lines.insert(insert_at, f'name_variants: [{rendered}]')
        return new_lines, True, None

    key_line, span_end = span
    m = re.match(rf'^({fm_key_pattern("name_variants")}\s*)(.*)$', lines[key_line])
    raw_value = m.group(2) if m else ''
    stripped = raw_value.strip()

    # Parse the field's actual items (whichever form it is written in) to
    # test for an EXACT existing entry - see the docstring above for why a
    # substring test over the raw text is not good enough here.
    existing_items: list[str] = []
    try:
        if stripped.startswith('[') and stripped.endswith(']'):
            parsed = safe_load_yaml(stripped)
        elif not stripped:
            parsed = safe_load_yaml('\n'.join(lines[key_line + 1:span_end]))
        else:
            parsed = None
    except yaml.YAMLError:
        parsed = None
    if isinstance(parsed, list):
        existing_items = [str(v) for v in parsed if v is not None]
    norm_old = _norm_variant_text(old_name)
    if any(_norm_variant_text(v) == norm_old for v in existing_items):
        return lines, False, None

    if stripped.startswith('[') and stripped.endswith(']'):
        inner = stripped[1:-1].strip()
        combined = f'{inner}, {rendered}' if inner else rendered
        new_lines = list(lines)
        new_lines[key_line] = f'name_variants: [{combined}]'
        return new_lines, True, None
    if not stripped:
        # Block list form: item indent taken from the first `- ` continuation
        # line, falling back to two spaces (the stub template's convention).
        item_indent = '  '
        for j in range(key_line + 1, span_end):
            mi = re.match(r'^(\s*)-\s', lines[j])
            if mi:
                item_indent = mi.group(1)
                break
        insert_at = span_end
        while insert_at > key_line + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        new_lines = list(lines)
        new_lines[insert_at:insert_at] = [f'{item_indent}- {rendered}']
        return new_lines, True, None
    # Some other written form (a bare scalar, a mapping) this text surgery
    # cannot safely extend - leave it untouched; the caller warns and names
    # the file so the human can add it by hand.
    return lines, False, 'name_variants: is not written as a list this tool can extend automatically'


_COUPLE_FOLDER_PREFIX_RE = re.compile(r'^(\d+[a-z]?)(\s+)(.*)$', re.I)
_COUPLE_FOLDER_BRACKET_RE = re.compile(r'\s(\[[^\[\]]*\])\s*$')


def _split_couple_folder_name(folder_name: str) -> tuple[str, list[str], str]:
    """Parse SPEC §12.2's free-form couple-folder name into (numeric prefix
    with its trailing space, the '+'-joined partner-name segments, the
    bracketed child-list suffix).

    Read-only text parsing to find where a renamed partner's OLD name sits in
    the folder's own text - SPEC §12.2 is explicit that folder names carry NO
    machine meaning otherwise ("scripts never parse them"), and nothing here
    derives who belongs in the folder from this text; `couple_folder_dirs`
    and the Ahnentafel derivation (`fha views brackets`) remain the only
    source of truth for that. Returns ('', [], '') when `folder_name` does
    not start with the expected digit prefix (an unusual hand-named folder -
    the caller leaves it alone rather than guess).
    """
    m = _COUPLE_FOLDER_PREFIX_RE.match(folder_name)
    if not m:
        return '', [], ''
    prefix, sep, rest = m.group(1), m.group(2), m.group(3)
    text, bracket = rest, ''
    bm = _COUPLE_FOLDER_BRACKET_RE.search(rest)
    if bm:
        text = rest[:bm.start()]
        bracket = bm.group(1)
    segments = [s.strip() for s in text.split(' + ')] if text.strip() else []
    return prefix + sep, segments, bracket


def _renamed_couple_folder_name(
    folder_name: str, old_name: str, new_name: str,
) -> tuple[str | None, str | None]:
    """If `old_name` is exactly one whole partner-name segment of a couple
    folder's free-form text, return (new_folder_name, None); otherwise
    (None, reason).

    Deliberately conservative, the same shape as `_lib.spouse_extended_base`'s
    "only ADD, never rewrite, never guess" rule for the folder's missing
    second-spouse half - this is that same conservatism applied to a REPLACE
    instead of an add (a name correction, not filling in a missing partner).
    Zero matches (the folder text does not spell the person's old name - a
    nickname, an already-stale name, a placeholder like "004 unknown") and
    two-or-more matches (both partners happened to share the exact same
    name - which one is ambiguous) are both left alone rather than guessed
    at; the caller reports either as an informational note, never a refusal,
    since the record's own rename does not depend on the folder text at all.
    The bracketed child list is carried through UNCHANGED - a stale name
    inside it is `fha views brackets`' job (W103), not this verb's.
    """
    prefix, segments, bracket = _split_couple_folder_name(folder_name)
    if not segments:
        return None, 'the folder name has no recognisable partner-name text to update'
    # The folder may carry the name as the tools wrote it (`folder_name_text`:
    # `Margaret 'Peggy' Cole` for `Margaret "Peggy" Cole`), so either spelling matches.
    norm_old = {_norm_variant_text(old_name), _norm_variant_text(folder_name_text(old_name))}
    matches = [i for i, seg in enumerate(segments) if _norm_variant_text(seg) in norm_old]
    if not matches:
        return None, f'{old_name!r} does not appear in the folder name as written'
    if len(matches) > 1:
        return None, f'{old_name!r} appears more than once in the folder name - which one is ambiguous'
    if not folder_name_text(new_name):
        return None, f'{new_name!r} has nothing a folder name can hold, so the folder keeps its name'
    new_segments = list(segments)
    new_segments[matches[0]] = folder_name_text(new_name)
    new_base = prefix + ' + '.join(new_segments)
    return (f'{new_base} {bracket}' if bracket else new_base), None


def _folder_rename_blocker(folder: Path) -> str | None:
    """Return a plain-language refusal if renaming `folder` looks unsafe to
    attempt, else None.

    Windows-specific (issue #51's reproduction): a process whose CURRENT
    WORKING DIRECTORY sits inside a folder holds an OS-level handle on it
    that blocks a rename - `Path.rename` then raises a raw `PermissionError`
    or "the process cannot access the file because it is being used by
    another process," neither of which means anything to a non-technical
    reader (AGENTS.md - "who you serve"). The shell running this very
    command is the single most likely holder (`cd` into the folder being
    renamed, then run `fha person rename` from there), so that ONE case is
    checked and named plainly BEFORE the rename is attempted; any other
    holder (an open Explorer window, an editor with the folder as its
    project root) still surfaces as a caught `OSError` at the call site,
    translated the same plain way rather than as a raw traceback - this
    function only shortcuts the one cause that is cheaply detectable and
    exactly matches what the issue's reproduction hit twice.
    """
    try:
        cwd = Path.cwd().resolve()
        target = folder.resolve()
    except OSError:
        return None   # cannot resolve either path; let the rename attempt surface the real error
    if cwd == target or target in cwd.parents:
        return (f'the current folder is inside {folder} - a folder cannot be renamed while a '
                'program (this shell included) is sitting inside it. Run this command from the '
                'archive root, or anywhere outside that folder, then retry.')
    return None


def run_rename(
    archive_root: Path, person_id: str, new_name: str, *,
    keep_variant: bool = False, surname: str | None = None, dry_run: bool = False,
) -> Result:
    """Rename one person: `name:`/`name_variants:`, the profile and research
    FILES, the stale GENERATED companions, and (when unambiguous) the couple
    folder's own text; return a Result.

    Steps, always in this order (a later step never runs after an earlier one
    fails, and only the folder rename is allowed to fail without failing the
    whole call - see below):

      1. Frontmatter: `name:` is replaced; `name_variants:` gains the OLD name
         when `--keep-variant` is given (a genuine append - an existing
         variant is never dropped). `aliases:` gains the new name and keeps
         the old one, so `[[Old Name]]` links keep resolving; nothing is
         removed from it but a restricted variant (SPEC §9).
      2. The profile file is renamed to the SPEC §13 filename the NEW name
         derives (`_lib.stub_filename` - the same deriver `fha person new`
         and `fha stubs` already use, so a renamed record's filename is
         byte-identical to what minting that name fresh would produce).
      3. The research companion (a HAND-AUTHORED file - Research Notes, Open
         Questions, Research Log - never GENERATED) is renamed
         alongside it when one exists, so the human's notes travel with the
         record exactly like `fha person promote` already does for its own
         file move.
      4. Any GENERATED companion still sitting at the OLD filename (timeline,
         draft-queue, and - for a record old enough to still have one, #76 -
         a leftover PER-PERSON sources-index file; a new record's `## Sources`
         is an inline region that travels with the profile rename for free,
         nothing separate to clean up - identified by the shared
         `is_generated_file` header check, never by name-guessing) is
         DELETED, never renamed - see the module comment above this section
         for why regenerating via `fha views …` is the correct fix rather
         than re-deriving `views.py`'s own naming rule here.
      5. If (and only if) the record lives in a couple folder AND the OLD
         name appears as exactly one unambiguous partner-name segment of that
         folder's own free-form text, the folder is renamed too. This is the
         ONE step allowed to be skipped or to fail without failing the whole
         call - SPEC §12.2 folder names carry no machine meaning, so a
         correct record sitting in a stale-named folder is a cosmetic gap,
         not a corruption, and is reported as a warning naming the exact
         `fha person rename` retry (once the blocker - most often a shell
         sitting inside the folder - is cleared) rather than blocking the
         four steps that already succeeded.

    Steps 1-4 are checked as far as possible BEFORE any write (frontmatter
    parses, the target filenames do not already collide with a DIFFERENT
    file) so a doomed rename refuses cleanly with nothing written, matching
    every other verb in this file. Once writing starts, steps 1-3 use the
    same reversible primitives every other verb here does (atomic frontmatter
    write, then a plain filesystem rename) - reversible because both are
    single-file operations on a person's OWN files; on a failure partway,
    completed steps are unwound in reverse (frontmatter text restored, any
    completed rename reversed) so a failed live run leaves the record exactly
    where it started, the same promise `promote_person_record` makes for its
    own multi-step write. Step 4's deletions are NOT unwound on a later
    failure - they are GENERATED, content-free of anything but derived text,
    and regenerate identically from `fha views …` whether or not the rest of
    the rename lands, so there is nothing to lose by deleting them early.

    The same name is 'already' (nothing to do) unless an explicit
    `--surname` changes the recorded `surname:` line or the file name that
    override gives: then the line is written and the files re-filed (steps
    2-4), with `name:` untouched. Nothing else re-files a same-name record:
    readers take the surname from `surname:`/`name:`, never the file name
    (SPEC §13), so an older file name (`winiewska__halina_…`) is only a
    sort handle and costs nothing until the human chooses to rename it.

    `data` is {'status': 'ok'|'ok-folder-unrenamed'|'already'|'dry-run'|
    'not-found'|'merged'|'refused', 'person_id', 'path', 'new_path',
    'old_name', 'new_name', 'folder', 'new_folder', 'deleted_companions'}.
    """
    result = Result(data={
        'status': None, 'person_id': None, 'path': None, 'new_path': None,
        'old_name': None, 'new_name': None, 'folder': None, 'new_folder': None,
        'deleted_companions': [],
    })

    located = _locate_person(archive_root, person_id, result)
    if located is None:
        return result
    path, text, before_meta, pid = located
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)

    clean_new = str(new_name or '').strip()
    if not clean_new:
        return _refuse_result(
            result, 'refused',
            'a new name is required - e.g. `fha person rename <P-id> "Jane Doe"`. '
            'Nothing was changed.')
    result.data['new_name'] = clean_new

    old_name = str(before_meta.get('name') or '').strip()
    result.data['old_name'] = old_name
    label = f'{old_name} ({fmt_id_display(pid)})' if old_name else fmt_id_display(pid)

    # The same name normally means nothing to do - except for a record whose
    # FILE name lost letters to the old slugger (`winiewska__halina_P-…` for
    # "Halina Wiśniewska", issue #279): re-running rename with the same name
    # is the repair path, so it carries on and only the file is renamed.
    #
    # A `surname:` line records that a human set the file name's surname slot
    # by hand (`--surname`, SPEC §13). Without a new --surname it stays the
    # override for the file name; a new --surname replaces it, and is itself
    # a change worth writing.
    recorded = recorded_surname(before_meta)
    same_name = bool(old_name and _norm_variant_text(old_name) == _norm_variant_text(clean_new))
    if surname is None and recorded is not None:
        # Kept whatever the new name: it is the human's sort name until a
        # --surname replaces it (a married name in `name:` still files
        # under the birth surname the line records).
        effective_surname: str | None = recorded
    else:
        effective_surname = surname
    surname_changes = surname is not None and surname.strip() != recorded
    # An explicit --surname is a request about the FILE name, so a same-name
    # rename is not a no-op while the name it gives differs from the one on
    # disk (`Henry Tudor` with --surname "" -> `__henry_tudor_P-…`).
    explicit_refile = surname is not None and (
        stub_filename(clean_new, pid, surname=surname).lower() != path.name.lower())
    refile_only = same_name and (surname_changes or explicit_refile)
    if same_name and not refile_only:
        result.data['status'] = 'already'
        result.add('info', f'{label} is already named {clean_new!r} - nothing to change.')
        return result

    # ── 1. Frontmatter: name: (+ name_variants: under --keep-variant) ────────
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse_result(
            result, 'refused',
            f'could not locate the frontmatter fences in {path.name} to edit safely. '
            f'Open {path} and set name: {clean_new} by hand, then run `fha lint`. '
            'Nothing was written.')
    start, end = bounds

    name_key_lines = _key_line_indexes(lines, start + 1, end, 'name')
    if len(name_key_lines) != 1:
        return _refuse_result(
            result, 'refused',
            f'{path.name} does not have exactly one top-level name: line to edit safely '
            f'(found {len(name_key_lines)}). Open {path} and fix it by hand, then run '
            '`fha lint`. Nothing was written.')
    new_lines = list(lines)
    new_lines[name_key_lines[0]] = _replace_scalar_line(
        lines[name_key_lines[0]], 'name', yaml_inline(clean_new))

    changed_keys = {'name'}
    variant_note = None
    if keep_variant and old_name and not refile_only:
        new_lines, variant_added, variant_note = _append_name_variant(
            new_lines, start, end, old_name)
        if variant_added:
            changed_keys.add('name_variants')

    if surname is not None:
        new_lines, surname_problem = set_surname_line(new_lines, surname.strip())
        if surname_problem:
            return _refuse_result(
                result, 'refused',
                f'{path.name} {surname_problem}. Open {path} and fix it by hand, then '
                'run `fha lint`. Nothing was written.')
        changed_keys.add('surname')

    new_text = '\n'.join(new_lines)
    # aliases: follows the name (SPEC §9): the new name joins it so Obsidian's
    # [[ suggestions offer it, and the old name stays so a [[Old Name]] link
    # written before the rename keeps resolving. Only a restricted variant is
    # ever taken out (the shared privacy rule).
    new_text, aliases_added, aliases_removed = sync_person_aliases(new_text)
    if aliases_added or aliases_removed:
        changed_keys.add('aliases')
    problem = frontmatter_edit_problem(new_text, before_meta=before_meta, changed_keys=changed_keys)
    if problem is not None:
        return _refuse_result(
            result, 'refused',
            f'Refusing to rename {label}: {problem}, so saving could corrupt the record. '
            f'Nothing was written. Open {path} and set name: {clean_new} by hand, then run '
            '`fha lint` to check it.')

    # ── 2/3. Compute the new profile + research filenames, pre-flight collisions ──
    new_filename = stub_filename(clean_new, pid, surname=effective_surname)
    new_path = path.with_name(new_filename)
    renaming_file = new_path != path
    if renaming_file and new_path.exists():
        return _refuse_result(
            result, 'refused',
            f'{new_filename} already exists in {path.parent} - a rename should never '
            f'overwrite another record. Compare the two files (`fha find {fmt_id_display(pid)}`), '
            'resolve the duplicate, then retry. Nothing was written.')
    result.data['new_path'] = str(new_path)

    old_research_name = research_companion_filename(path.name)
    new_research_name = research_companion_filename(new_filename)
    old_research_path = path.parent / old_research_name if old_research_name else None
    new_research_path = path.parent / new_research_name if new_research_name else None
    renaming_research = (
        old_research_path is not None and old_research_path.exists()
        and new_research_path is not None and new_research_path != old_research_path
    )
    if renaming_research and new_research_path.exists():
        return _refuse_result(
            result, 'refused',
            f'{new_research_path.name} already exists in {path.parent} - a rename should '
            f'never overwrite another file. Resolve the duplicate, then retry. '
            'Nothing was written.')

    # ── 4. Stale GENERATED companions still at the OLD filename ──────────────
    # Anything sharing the person's `_{P-id}.md` suffix that is NOT the
    # profile or the research file - checked against the shared
    # is_generated_file header before it is ever a delete candidate, so a
    # look-alike human file is never touched (defense in depth: a companion
    # this verb does not recognise is left exactly alone and reported, never
    # silently skipped without a word).
    stale_companions: list[Path] = []
    skipped_non_generated: list[Path] = []
    # Matched without regard to case (SPEC §10): a companion an older tool
    # named `…_P-…` is this person's as surely as one named `…_p-…`.
    id_suffix = f'_{fmt_id_display(pid)}.md'.lower()
    # The name first: people/stubs/ can hold tens of thousands of files, and only
    # the one or two with this id are worth asking the disk about.
    named_so = [path.parent / name for name in os.listdir(path.parent)
                if name.lower().endswith(id_suffix)]
    for candidate in sorted(p for p in named_so if p.is_file()):
        if candidate in (path, old_research_path):
            continue
        if is_generated_file(candidate):
            stale_companions.append(candidate)
        else:
            skipped_non_generated.append(candidate)

    # ── 5. The couple folder, if this record lives in one ─────────────────────
    in_couple_folder = path.parent in couple_folder_dirs(archive_root)
    new_folder_name = folder_skip_reason = None
    if in_couple_folder and old_name:
        new_folder_name, folder_skip_reason = _renamed_couple_folder_name(
            path.parent.name, old_name, clean_new)
    old_folder = path.parent
    new_folder = old_folder.with_name(new_folder_name) if new_folder_name else None
    if new_folder is not None and new_folder.exists() and new_folder != old_folder:
        # Another folder already has that exact name - leave the folder alone
        # rather than merge two folders' contents by surprise.
        folder_skip_reason = f'a folder named {new_folder_name!r} already exists'
        new_folder_name = None
        new_folder = None

    # ── Links that name the old file (links: obsidian, SPEC §18) ─────────────
    # Planned now, before anything moves, so the preview and the write count
    # the same links. The profile's own links are folded into its one write;
    # every other file is written after the renames, inside the same undo.
    link_edits = []
    if renaming_file:
        link_edits = plan_rename_links(
            archive_root,
            rename_link_writer(archive_root, None, [pid], stems={pid: new_path.stem},
                               names={pid: clean_new}),
            pending={path: new_text})
    for edit in [e for e in link_edits if e.path == path]:
        new_text = edit.after
    moved_files = {path: new_path}
    if renaming_research:
        moved_files[old_research_path] = new_research_path
    other_link_edits = [e._replace(path=moved_files.get(e.path, e.path))
                        for e in link_edits if e.path != path]
    links_line = rename_links_message(link_edits, dry_run=dry_run)

    # ── Plain-words plan (both --dry-run and the live run's messages use it) ──
    # A re-file (a new --surname on the same name) leaves name: as it is.
    steps = ([f're-file under its corrected file name (name: stays {clean_new})']
             if refile_only else [f'set name: {old_name or "(none)"} -> {clean_new}'])
    if surname is not None:
        steps.append(f'record surname: {surname.strip()}' if surname.strip()
                     else 'record no surname (surname: "")')
    if keep_variant:
        if 'name_variants' in changed_keys:
            steps.append(f'add {old_name!r} to name_variants:')
        elif variant_note:
            steps.append(f'--keep-variant: could not add {old_name!r} to name_variants: '
                         f'automatically ({variant_note}) - add it by hand')
        elif old_name:
            steps.append(f'{old_name!r} is already in name_variants: - left as is')
    if aliases_added:
        steps.append('add ' + ', '.join(repr(a) for a in aliases_added) + ' to aliases:')
    if aliases_removed:
        # Counted, never named: these are private names.
        steps.append(f'take {len(aliases_removed)} restricted name(s) out of aliases:')
    # The old name stays in aliases: (a rename never removes one), which keeps
    # [[Old Name]] links working but could later clash with a real person of
    # that name, so the owner is told once, with the hand fix.
    kept_note = None
    if old_name and not refile_only:
        fm_after = FRONT_RE.match(new_text)
        try:
            after_aliases = (safe_load_yaml(fm_after.group(1)) or {}).get('aliases') if fm_after else None
        except yaml.YAMLError:
            after_aliases = None
        if isinstance(after_aliases, list) and old_name.strip().lower() in {
                str(a).strip().lower() for a in after_aliases if a is not None}:
            kept_note = (f'{old_name!r} stays in aliases: so links written under the old name '
                         'keep working; if that name belongs to someone else, remove it from '
                         'aliases: by hand')
            steps.append(kept_note)
    if renaming_file:
        steps.append(f'rename {path.name} -> {new_filename}')
    if renaming_research:
        steps.append(f'rename {old_research_path.name} -> {new_research_path.name}')
    for stale in stale_companions:
        steps.append(f'delete {stale.name} (GENERATED - regenerate with `fha views …`)')
    if new_folder is not None:
        steps.append(f'rename the couple folder {old_folder.name} -> {new_folder.name}')
    elif in_couple_folder and folder_skip_reason:
        steps.append(f'leave the couple folder name as is ({folder_skip_reason})')

    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would rename {label}:')
        for step in steps:
            result.add('info', f'  - {step}')
        if links_line:
            result.add('info', f'[dry-run] {links_line}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    # ── Live apply: frontmatter, then the two file renames, reversible ───────
    wrote_frontmatter = moved_file = moved_research = False

    def _unwind(exc: BaseException) -> list[str]:
        """Undo what completed, in reverse (the promise promote_person_record
        makes for its own multi-step write), and return what could not be
        undone. `profile_path` tracks where the record ACTUALLY is as the
        rollback proceeds: the file-rename-undo only moves it back to `path`
        if that undo itself succeeds, so the frontmatter-undo write targets
        wherever the record really sits, never blindly `path` (writing to an
        absent `path` after a failed move-back would create a SECOND file
        there). Link files `write_rename_links` could not put back are named
        too, so no message claims a clean undo that did not happen."""
        rollback_notes: list[str] = []
        stuck = rename_links_stuck(exc)
        if stuck:
            rollback_notes.append(rename_links_stuck_text(stuck, archive_root))
        profile_path = new_path if moved_file else path
        try:
            if moved_research:
                new_research_path.rename(old_research_path)
        except OSError as undo_err:
            rollback_notes.append(f'could not undo the research rename ({undo_err})')
        try:
            if moved_file:
                new_path.rename(path)
                profile_path = path
        except OSError as undo_err:
            rollback_notes.append(f'could not undo the file rename ({undo_err})')
        try:
            if wrote_frontmatter:
                write_text_exact_atomic(profile_path, text)
        except OSError as undo_err:
            rollback_notes.append(f'could not undo the frontmatter edit ({undo_err})')
        return rollback_notes

    try:
        write_text_exact_atomic(path, reapply_newline(new_text, text))
        wrote_frontmatter = True
        if renaming_file:
            path.rename(new_path)
            moved_file = True
        if renaming_research:
            # old_research_path may itself have just moved if it sits at the
            # SAME name as the profile's own path would (never true in
            # practice: research filenames always differ from the profile's,
            # and the rename targets are computed from the pre-move paths,
            # which stay valid since only the PROFILE file moved above).
            old_research_path.rename(new_research_path)
            moved_research = True
        # Last: on a failure it puts its own files back before raising, so
        # the unwind below finds every other file as this run left it.
        for linked in write_rename_links(other_link_edits):
            result.note_changed(linked)
    except (KeyboardInterrupt, SystemExit) as e:
        # Ctrl+C part-way is put back too: stopped between the file rename
        # and the links, the record would sit under its new name with every
        # link still naming the old one. The exception goes on up, so what
        # was done is said here.
        notes = _unwind(e)
        detail = ('; '.join(notes) + '. Run `fha lint` to check the record'
                  ) if notes else 'every completed step was undone, so nothing changed'
        print(f'ERROR: Renaming {label} was stopped (Ctrl+C); {detail}.', file=sys.stderr)
        raise
    except OSError as e:
        notes = _unwind(e)
        detail = ('; '.join(notes) + '. Run `fha lint` to check the record'
                  ) if notes else 'every completed step was undone'
        return _refuse_result(
            result, 'refused',
            f'Renaming {label} failed partway ({e}); {detail}. Nothing is left half-renamed '
            'unless noted above.')

    final_path = new_path if renaming_file else path
    result.note_changed(final_path)
    result.data['path'] = str(final_path)

    # Companion deletion happens after the renames succeed and is never
    # rolled back on a LATER failure (the folder rename below) - see the
    # docstring: these files are pure GENERATED output and regenerate
    # identically regardless of what else this call did.
    for stale in stale_companions:
        try:
            stale.unlink()
            result.data['deleted_companions'].append(str(stale))
            result.note_changed(stale)
        except OSError as e:
            result.add('warning',
                       f'could not delete the stale companion {stale.name}: {e}. It will be '
                       'overwritten (not corrupted) the next time you regenerate it, or '
                       'delete it by hand.')

    result.data['status'] = 'ok'
    changed_bits = ([f're-filed under its corrected file name (name: unchanged, {clean_new})']
                    if refile_only else [f'name -> {clean_new}'])
    if surname is not None:
        changed_bits.append(f'surname: {surname.strip()}' if surname.strip() else 'no surname')
    if renaming_file:
        changed_bits.append(f'file -> {new_filename}')
    if renaming_research:
        changed_bits.append(f'research -> {new_research_path.name}')
    if stale_companions:
        changed_bits.append(
            f'{len(stale_companions)} stale companion(s) deleted: '
            + ', '.join(s.name for s in stale_companions))
    result.add('info', f'Renamed {fmt_id_display(pid)}: ' + '; '.join(changed_bits), path=final_path)
    if links_line:
        result.add('info', links_line)
    if kept_note:
        result.add('info', kept_note[0].upper() + kept_note[1:] + '.', path=final_path)
    if variant_note and keep_variant:
        result.add('warning',
                   f'--keep-variant: could not add {old_name!r} to name_variants: '
                   f'automatically ({variant_note}). Open {final_path} and add it by hand.')
    if skipped_non_generated:
        result.add('info',
                   'Left untouched (not a GENERATED file this tool recognises, so not safe '
                   'to delete automatically): '
                   + ', '.join(p.name for p in skipped_non_generated))
    if stale_companions:
        result.add('info',
                   'Regenerate the deleted companions under the new name: '
                   f'`fha views timeline {fmt_id_display(pid)}`, '
                   f'`fha views sources-index {fmt_id_display(pid)}` (fills '
                   'in the ## Sources section on their own page), '
                   f'`fha views draft-queue {fmt_id_display(pid)}` '
                   '(or `fha views refresh` for everyone).')

    # ── The couple folder rename - the one step allowed to fail on its own ──
    if new_folder is not None:
        blocker = _folder_rename_blocker(old_folder)
        if blocker is not None:
            result.exit_code = EXIT_WARNINGS
            result.data['status'] = 'ok-folder-unrenamed'
            result.add('warning',
                       f'{label} was renamed, but the couple folder could not be renamed to '
                       f'match ({blocker}) Once that is clear, run '
                       f'`fha person rename {fmt_id_display(pid)} "{clean_new}"` again to '
                       'retry just the folder rename (the name is already correct, so this '
                       'second call will have nothing else to do).')
        else:
            try:
                old_folder.rename(new_folder)
            except OSError as e:
                result.exit_code = EXIT_WARNINGS
                result.data['status'] = 'ok-folder-unrenamed'
                result.add('warning',
                           f'{label} was renamed, but the couple folder could not be renamed '
                           f'to match: {e}. The record itself is fine where it is - rename the '
                           f'folder {old_folder.name!r} -> {new_folder.name!r} by hand, or '
                           're-run this command once whatever is holding the folder is closed.')
            else:
                result.data['folder'] = old_folder.name
                result.data['new_folder'] = new_folder.name
                result.note_changed(new_folder)
                result.add('info',
                           f'Renamed the couple folder to match: {old_folder.name} -> '
                           f'{new_folder.name}.')
    elif in_couple_folder and folder_skip_reason:
        result.add('info',
                   f'Left the couple folder name as is - {folder_skip_reason}. Rename '
                   f'people/{old_folder.name}/ by hand if it should change too.')

    # name: and (usually) the record's path both just changed - both are
    # facts .cache/index.sqlite caches, and `fha site`/`fha packet`/
    # `fha gedcom` all open the index strictly and refuse while it is stale,
    # the same reminder `set-living`/`set-sex`/`set-profile-photo` give for
    # their own single-field writes.
    result.add('info',
               'Next: run `fha index` so search, exports, and site generation '
               'see the new name and file location.',
               next_step='fha index')

    return result


# ── relate ───────────────────────────────────────────────────────────────────

# The four family-tie roles this verb records (SPEC §9's relationships: type).
RELATION_TYPES = ('parent', 'child', 'sibling', 'spouse')

# entry `type` -> the reciprocal `type` the mirror entry uses on the other
# person's record (SPEC §9: "a child edge here implies a parent edge there").
_RECIPROCAL_RELATION = {'parent': 'child', 'child': 'parent',
                        'sibling': 'sibling', 'spouse': 'spouse'}

# SPEC §8.2's kin subtype vocabulary - the natures that make sense on a
# parent/child/sibling/spouse edge. (The non-kin words in §8.2 - enslaver,
# employer, member-of, ... - describe ties this verb does not record; relate
# only writes the four family roles above.) An unrecognised word is still
# written (never rejected - "forgiving, not fussy", AGENTS.md), just flagged.
# `half` is a sibling's nature only (`half-sibling` reads as `half`).
KIN_SUBTYPES = frozenset({
    'biological', 'adoptive', 'step', 'foster', 'guardian',
    'surrogate-gestational', 'surrogate-genetic', 'donor-sperm', 'donor-egg',
    'social', 'half',
})


def _relationship_entry_exists(meta: dict, target_pid: str, relation_type: str) -> bool:
    """True when `meta`'s relationships: list already names target_pid at this type.

    Matches the `to:` field by the P-id it CONTAINS (`extract_bare_ids`), not
    by exact string, so `to: "[[P-xxxx|Name]]"` and a bare `to: P-xxxx` both
    dedupe the same way - the forgiving match the task spec calls for. Subtype
    is deliberately NOT part of the match: two entries naming the same person
    at the same role are "the same tie" for idempotency even if one carries a
    subtype and the other doesn't.
    """
    for entry in (meta.get('relationships') or []):
        if not isinstance(entry, dict):
            continue
        to_ids = extract_bare_ids(str(entry.get('to') or ''))
        entry_type = str(entry.get('type') or '').strip().lower()
        if target_pid in to_ids and entry_type == relation_type:
            return True
    return False


def _relationship_entry_links(meta: dict, target_pid: str, relation_type: str,
                              working_answer: str) -> bool:
    """True when an entry for this person and role already names
    `working_answer` in its `hypothesis:` line - nothing left to add by hand."""
    for entry in (meta.get('relationships') or []):
        if (isinstance(entry, dict)
                and target_pid in extract_bare_ids(str(entry.get('to') or ''))
                and str(entry.get('type') or '').strip().lower() == relation_type
                and relationship_entry_hypothesis(entry) == normalize_id(working_answer)):
            return True
    return False


def _relationship_item_lines(
    target_pid: str, target_name: str, relation_type: str, subtype: str | None,
    working_answer: str | None = None,
) -> list[str]:
    """The new relationships: list item's lines, UNINDENTED.

    `_insert_relationship_entry` applies the block's own indentation (or the
    SPEC default) on top of these, so this function only owns the field
    order and content: a pinned `[[P-id|Name]]` target (readable AND
    resolvable even if the name changes later), the role, the nature when
    given, and `status: hypothesis` - always, per this verb's one job
    (recording a belief, never a sourced fact; see the module docstring).

    `target_name` is an EXISTING person's `name:` field, not a value this
    tool validated - a human can have typed a quote or backslash into it
    (`Anna "Annie" Smith`) long before `relate` ever ran. It is escaped for
    the double-quoted YAML scalar it lands in rather than routed through
    `yaml_inline` (which could pick a different quote style and break the
    plain `- to: "[[...]]"` shape existing records and tests already rely
    on) - the wrapping quotes are fixed, only their content needs escaping.
    `subtype` is free text too (see `warn_subtype` at the call site) and has
    no such fixed-format constraint, so it goes through the shared
    `yaml_inline` quoting rule like every other free-text frontmatter write.
    """
    escaped_name = target_name.replace('\\', '\\\\').replace('"', '\\"')
    lines = [
        f'- to: "[[{fmt_id_display(target_pid)}|{escaped_name}]]"',
        f'  type: {relation_type}',
    ]
    if subtype:
        lines.append(f'  subtype: {yaml_inline(subtype)}')
    lines.append('  status: hypothesis')
    if working_answer:
        # The question entry saying why the guess is believed (SPEC §9, §17a).
        lines.append(f'  hypothesis: {fmt_id_display(working_answer)}')
    return lines


def _insert_relationship_entry(text: str, item_lines: list[str]) -> str | None:
    """Append one relationships: list item to `text`'s frontmatter, creating
    the key if absent. Returns the rewritten text, or None when the field is
    written in a form this cannot safely extend.

    Text surgery on `text.split('\\n')`, the same pattern `run_set_living`
    uses: key order and hand comments outside the touched lines survive
    untouched. `item_lines` are UNINDENTED ('- to: ...', '  type: ...', ...);
    this locates an existing block's own list-item indent (falling back to
    the SPEC default, two spaces) so an append matches whatever a human
    already typed instead of assuming one true indentation. A `relationships:
    [...]` FLOW form is refused (returns None) rather than risk creating a
    second `relationships:` key or corrupting the inline list; the caller
    turns that into a plain refusal.
    """
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return None
    start, end = bounds
    cr = '\r' if lines[start].endswith('\r') else ''
    new_lines = list(lines)

    key_lines = _key_line_indexes(lines, start + 1, end, 'relationships')
    if len(key_lines) > 1:
        return None

    if key_lines:
        idx = key_lines[0]
        rest = lines[idx].split(':', 1)[1].strip()
        empty = re.match(r'^\[\s*\]\s*(#.*)?$', rest.rstrip('\r'))
        if empty:
            # An empty list (`relationships: []`) is still a list the person
            # keeps: it opens into block form.
            new_lines[idx] = ('relationships:'
                              + (f'  {empty.group(1)}' if empty.group(1) else '') + cr)
        elif rest and not rest.startswith('#'):
            return None   # flow/inline form: refuse rather than risk corrupting it
        # The shared reading of where a list ends: past a blank line inside
        # it, never past the next key, with its dashes indented or at the margin.
        block_end = frontmatter_value_end(lines, idx, end)
        indent = '  '
        for ln in lines[idx + 1:block_end]:
            m = re.match(r'^(\s*)-', ln)
            if m:
                indent = m.group(1)
                break
        new_lines[block_end:block_end] = [f'{indent}{ln}{cr}' for ln in item_lines]
    else:
        created_lines = _key_line_indexes(lines, start + 1, end, 'created')
        insert_at = created_lines[0] if created_lines else end
        new_lines[insert_at:insert_at] = (
            [f'relationships:{cr}'] + [f'  {ln}{cr}' for ln in item_lines])

    return '\n'.join(new_lines)


def run_relate(
    archive_root: Path, person_id: str, relation_type: str, target_id: str,
    subtype: str | None = None, reciprocal: bool = False, dry_run: bool = False,
    working_answer: str | None = None,
) -> Result:
    """Record an unsourced family-tie belief on `person_id` (and, with
    `reciprocal`, its mirror on `target_id`); return a Result.

    `working_answer` (an h-id) names the question entry the guess rests on and
    is written as the entry's `hypothesis:` line on both sides (SPEC §9). It
    must be an id some question entry defines - checked before anything is
    written, since a link to nothing is the dangling reference lint W155
    would report the moment it landed. A side whose entry was already there
    is left as written, and the result names the `hypothesis:` line to add
    there by hand.

    `data` is {'status': 'ok'|'already'|'dry-run'|'not-found'|'merged'|
    'refused', 'person_id', 'target_id', 'relation', 'subtype'}; `changed`
    lists every file actually written (0, 1, or 2 depending on what was
    already present). Idempotency and the reciprocal write are each checked
    INDEPENDENTLY per side, so re-running with `--reciprocal` after a
    non-reciprocal call fills in just the missing mirror rather than
    refusing outright or duplicating the forward entry.
    """
    result = Result(data={
        'status': None, 'person_id': None, 'target_id': None,
        'relation': relation_type, 'subtype': subtype or None,
    })

    if relation_type not in RELATION_TYPES:
        return _refuse_result(
            result, 'refused',
            f'{relation_type!r} is not a relation this tool records. Use one '
            'of: ' + ', '.join(RELATION_TYPES) +
            ' - e.g. `fha person relate P-... --parent P-...`.')

    if working_answer is not None:
        wa = strip_link_wrapper(str(working_answer).strip())
        if not (is_valid_id(wa) and id_type_of(wa) == 'H'):
            return _refuse_result(
                result, 'refused',
                f'{working_answer!r} is not a working-answer id. They look like '
                'h-4f20aa91c3: the `- id:` line of a question entry in '
                'notes/questions.md or a research file. Nothing was written.')
        wa = normalize_id(wa)
        defined = {normalize_id(str(info['id'])) for info in parse_questions(archive_root).values()
                   if info.get('id')}
        if wa not in defined:
            return _refuse_result(
                result, 'refused',
                f'No question entry defines {fmt_id_display(wa)}, so the guess would point '
                'at nothing. Write the working answer first (a `## Q:` entry with '
                '`- id:`, `- guess:`, `- basis:` and `- verify:` lines, SPEC §17b), or '
                'leave --working-answer off. Nothing was written.')
        working_answer = wa
        result.data['working_answer'] = fmt_id_display(wa)

    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    owner_path, owner_text, owner_meta, pid = owner
    result.data['person_id'] = fmt_id_display(pid)

    if not (is_valid_id(target_id) and id_type_of(target_id) == 'P'):
        return _refuse_result(
            result, 'refused',
            f'{target_id!r} is not a valid person ID. p-ids look like '
            'p-2b3c4d5e6f: a p, a dash and 10 characters from '
            'the archive alphabet.')
    tid_check = normalize_id(target_id)
    if tid_check == pid:
        return _refuse_result(
            result, 'refused',
            f'{fmt_id_display(pid)} cannot be related to themselves. Pick a '
            f'different person for --{relation_type}.')

    target = _locate_person(archive_root, target_id, result)
    if target is None:
        return result
    target_path, target_text, target_meta, tid = target
    result.data['target_id'] = fmt_id_display(tid)

    owner_name = str(owner_meta.get('name') or '').strip() or fmt_id_display(pid)
    target_name = str(target_meta.get('name') or '').strip() or fmt_id_display(tid)
    subtype_clean = (subtype or '').strip() or None
    nature = relationship_nature_word(subtype_clean)
    warn_subtype = bool(subtype_clean) and (
        nature not in KIN_SUBTYPES or (nature == 'half' and relation_type != 'sibling'))
    mirror_type = _RECIPROCAL_RELATION[relation_type]

    owner_has = _relationship_entry_exists(owner_meta, tid, relation_type)
    target_has = reciprocal and _relationship_entry_exists(target_meta, pid, mirror_type)

    def link_hint(meta: dict, name: str, role: str, other: str, other_name: str) -> str:
        # An entry already there is never rewritten, so a --working-answer
        # this run could not write is said out loud, never silently dropped.
        if not working_answer or _relationship_entry_links(meta, other, role, working_answer):
            return ''
        shown = fmt_id_display(working_answer)
        return (f" {name}'s {role} entry for {other_name} was already there, so it was "
                f'left as written: to tie it to {shown}, add the line '
                f'`hypothesis: {shown}` under that entry.')

    owner_hint = link_hint(owner_meta, owner_name, relation_type, tid, target_name) \
        if owner_has else ''
    target_hint = link_hint(target_meta, target_name, mirror_type, pid, owner_name) \
        if target_has else ''

    if owner_has and (not reciprocal or target_has):
        result.data['status'] = 'already'
        result.add('info',
                   f'{owner_name} already has a {relation_type} entry for '
                   f'{target_name} - nothing to change.{owner_hint}{target_hint}')
        return result

    # (path, old_text, new_text, human-readable description of the write)
    writes: list[tuple[Path, str, str, str]] = []

    if not owner_has:
        item_lines = _relationship_item_lines(tid, target_name, relation_type, subtype_clean,
                                              working_answer)
        new_owner_text = _insert_relationship_entry(owner_text, item_lines)
        if new_owner_text is None:
            return _refuse_result(
                result, 'refused',
                f"{owner_path.name}'s relationships: field isn't written as a "
                'plain list, so a new entry cannot be added safely. Open '
                f'{owner_path} and add it by hand, then run `fha lint`. '
                'Nothing was written.')
        problem = frontmatter_edit_problem(
            new_owner_text, before_meta=owner_meta, changed_keys={'relationships'})
        if problem is not None:
            return _refuse_result(
                result, 'refused',
                f'Refusing to update {owner_path.name}: {problem}, so saving '
                f'could corrupt the record. Nothing was written. Open '
                f'{owner_path} and add the relationships: entry by hand, then '
                'run `fha lint`.')
        writes.append((owner_path, owner_text, new_owner_text,
                       f'{owner_name} -> {relation_type} -> {target_name}'))

    if reciprocal and not target_has:
        item_lines = _relationship_item_lines(pid, owner_name, mirror_type, subtype_clean,
                                              working_answer)
        new_target_text = _insert_relationship_entry(target_text, item_lines)
        if new_target_text is None:
            return _refuse_result(
                result, 'refused',
                f"{target_path.name}'s relationships: field isn't written as a "
                'plain list, so the mirror entry cannot be added safely. Open '
                f'{target_path} and add it by hand, then run `fha lint`. '
                'Nothing was written.')
        problem = frontmatter_edit_problem(
            new_target_text, before_meta=target_meta, changed_keys={'relationships'})
        if problem is not None:
            return _refuse_result(
                result, 'refused',
                f'Refusing to update {target_path.name}: {problem}, so saving '
                f'could corrupt the record. Nothing was written. Open '
                f'{target_path} and add the mirror entry by hand, then run '
                '`fha lint`.')
        writes.append((target_path, target_text, new_target_text,
                       f'{target_name} -> {mirror_type} -> {owner_name}'))

    if not writes:
        result.data['status'] = 'already'
        result.add('info',
                   f'{owner_name} and {target_name} already record this tie - '
                   'nothing to change.')
        return result

    # One side written, the other already there: the side left as written
    # gets its add-by-hand line, so a partial link is never a silent success.
    link_hints = (owner_hint + target_hint).strip()

    if warn_subtype:
        result.add('warning',
                   f'{subtype_clean!r} is not one of the archive\'s kin '
                   'subtypes (SPEC §8.2): biological, adoptive, step, foster, '
                   'guardian, surrogate-gestational, surrogate-genetic, '
                   'donor-sperm, donor-egg, social, and half for a sibling. '
                   'Recorded as written; fix it by hand if it was a typo.')

    # The new entries link people in the archive's link form (SPEC §18).
    links = link_writer(archive_root)
    writes = [(path, old_text, convert_written_links(old_text, new_text, links), label)
              for path, old_text, new_text, label in writes]

    if dry_run:
        result.data['status'] = 'dry-run'
        for path, old_text, new_text, label in writes:
            result.add('info', f'[dry-run] Would record: {label}.')
            for dline in difflib.unified_diff(
                old_text.splitlines(), new_text.splitlines(),
                fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
            ):
                result.add('info', dline)
        if link_hints:
            result.add('warning', link_hints)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    # `--reciprocal` promises BOTH sides land together. If the owner's write
    # succeeds and the target's then fails (locked file, folder went
    # read-only mid-run), leaving the first write in place would silently
    # produce the one-sided relationship the flag exists to prevent - the
    # command would report failure while the archive already changed. Roll
    # any already-completed write in THIS call back to its original text
    # before refusing, so a failure here is all-or-nothing like every other
    # write in this codebase.
    completed: list[tuple[Path, str]] = []
    for path, old_text, new_text, label in writes:
        try:
            write_text_exact_atomic(path, reapply_newline(new_text, old_text))
        except OSError as e:
            for done_path, done_text in completed:
                with contextlib.suppress(OSError):
                    write_text_exact_atomic(done_path, done_text)
            rollback_note = (
                ' The other file was rolled back to how it was - nothing was kept.'
                if completed else ' Nothing was written.'
            )
            return _refuse_result(
                result, 'refused',
                f'cannot write {path}: {e}. Check the file is not open '
                f'elsewhere and the folder is writable, then retry.{rollback_note}')
        completed.append((path, old_text))

    # Only record success once every write in the batch landed - `changed`/
    # the info messages must never name a path whose write was just rolled
    # back above.
    for path, _old_text, _new_text, label in writes:
        result.note_changed(path)
        result.add('info',
                   f'Recorded: {label} (an unsourced belief; a record that shows it '
                   'makes it a fact, once its relationship claim is accepted).', path=path)
    if link_hints:
        result.add('warning', link_hints)

    result.data['status'] = 'ok'
    return result


def run_unrelate(
    archive_root: Path, person_id: str, target_id: str, dry_run: bool = False,
) -> Result:
    """Take away every tie between two people that no accepted claim makes,
    off both their records; return a Result (`fha person relate P --remove P2`).

    An entry on the second person's record is the same belief seen from the
    other side, so it goes too: left behind, it would still draw the tie. A
    guess (`status: hypothesis`) always goes. Any other entry goes only when
    no accepted claim makes that tie: its claim was rejected, or corrected to
    name somebody else, or no reason was ever written down. While one does,
    the entry stays and the claim is named, because that is where the tie is
    corrected.

    `data` is {'status': 'ok'|'dry-run'|'none'|'not-found'|'merged'|'refused',
    'person_id', 'target_id', 'removed': [{'person_id', 'type'}]}."""
    result = Result(data={'status': None, 'person_id': None, 'target_id': None, 'removed': []})
    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    result.data['person_id'] = fmt_id_display(owner[3])
    target = _locate_person(archive_root, target_id, result)
    if target is None:
        return result
    pid, tid = owner[3], target[3]
    result.data['target_id'] = fmt_id_display(tid)
    if pid == tid:
        return _refuse_result(result, 'refused', 'Both ids are the same person. Give the other '
                              'person of the tie to --remove. Nothing was written.')
    names = {p: str(m.get('name') or '').strip() or fmt_id_display(p)
             for p, m in ((pid, owner[2]), (tid, target[2]))}
    alias_map = person_alias_map(read_person_records(archive_root))

    between = [((path, text, meta, me), other,
                [(n, e) for n, e in enumerate(meta['relationships'])
                 if relationship_entry_target(e, alias_map) == other]
                if isinstance(meta.get('relationships'), list) else [])
               for (path, text, meta, me), other in ((owner, tid), (target, pid))]
    listed = [e for _record, _other, found in between for _n, e in found]
    claims = accepted_claims_naming(
        archive_root, [(pid, tid)], alias_map,
        [c for e in listed for c in relationship_entry_claim_ids(e)],
        read_all=not all(map(relationship_entry_is_guess, listed)))

    sides: list[dict] = []
    for (path, text, meta, me), other, found in between:
        going = [(n, e) for n, e in found
                 if relationship_entry_is_guess(e)
                 or not relationship_entry_proofs(e, me, claims, alias_map)]
        if not going:
            continue
        dropped = drop_relationship_entries(text, [n for n, _e in going])
        problem = 'its relationships: list is not written as a plain list'
        if dropped is not None:
            problem = frontmatter_edit_problem(dropped[0], before_meta=meta,
                                               changed_keys={'relationships'})
        if problem is not None:
            return _refuse_result(
                result, 'refused',
                f'{path.name} cannot be changed safely: {problem}. Open {path}, take the entry '
                'out by hand, then run `fha lint`. Nothing was written.')
        sides.append({'pid': me, 'other': other, 'path': path, 'old': text, 'new': dropped[0],
                      'lines': dropped[1], 'entries': [e for _n, e in going]})

    # The claims that tie the two, whether or not a record lists the tie.
    ties = [{'to': tid, 'type': role} for role in (*RELATIONSHIP_ENTRY_ROLES, 'sibling')]
    proof = [fmt_id_display(str(claim.get('id'))) for _sid, claim in claims
             if any(relationship_entry_support(claim, pid, tie, alias_map) for tie in ties)]
    proof += [fmt_id_display(c) for (_p, _t, _m, me), _other, found in between for _n, e in found
              for c in relationship_entry_proofs(e, me, claims, alias_map)
              if fmt_id_display(c) not in proof]
    if not sides:
        pair = f'{names[pid]} and {names[tid]}'
        if proof:
            status_cmd = _launcher_cmd('claim', proof[0], '--status', 'disputed')
            role_cmd = _launcher_cmd('claim', proof[0], '--role')
            return _refuse_result(
                result, 'refused',
                f'The tie between {pair} rests on {", ".join(proof)}, which is accepted, and '
                '--remove never takes away a tie an accepted claim makes. If that record is '
                f'wrong or misread, correct the claim: `{role_cmd} PART:p-id` says who is who, '
                f'and `{status_cmd}` sets it aside. Nothing was written.')
        result.data['status'] = 'none'
        result.add('info', f'No tie is written between {pair} on either record. Nothing to '
                           'remove.')
        return result

    result.data['removed'] = [
        {'person_id': fmt_id_display(s['pid']), 'type': str(e.get('type') or '')}
        for s in sides for e in s['entries']]

    if not dry_run:
        done: list[dict] = []
        for side in sides:
            try:
                write_text_exact_atomic(side['path'], reapply_newline(side['new'], side['old']))
            except OSError as e:
                for prior in done:
                    with contextlib.suppress(OSError):
                        write_text_exact_atomic(prior['path'], prior['old'])
                return _refuse_result(
                    result, 'refused',
                    f'cannot write {side["path"]}: {e}. Check the file is not open elsewhere and '
                    'the folder is writable, then try again. Both records are as they were.')
            done.append(side)

    head = '[dry-run] Would remove' if dry_run else 'Removed'
    for side in sides:
        if not dry_run:
            result.note_changed(side['path'])
        for entry, lines in zip(side['entries'], side['lines']):
            role = ' '.join(str(entry.get(k) or '').strip() for k in ('subtype', 'type')).strip()
            guess = relationship_entry_is_guess(entry)
            result.add('info', f"{head} the {'guess' if guess else 'entry'} on "
                               f"{names[side['pid']]}'s record: {names[side['other']]} as "
                               f"{role or 'a relative'}"
                               + ('.' if guess else ', which no accepted claim says.'),
                       path=side['path'])
            for line in lines if dry_run else ():
                result.add('info', f'  {line}')
    if proof:
        result.add('info', f'What {", ".join(proof)} says about the two stays: it is accepted.')
    answers = sorted({a for s in sides for e in s['entries']
                      for a in [relationship_entry_hypothesis(e)] if a})
    if answers:
        result.add('info', f'The question entry {", ".join(fmt_id_display(a) for a in answers)} '
                           'is not changed. If the guess is ruled out, say so there.')
    if dry_run:
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
    result.data['status'] = 'dry-run' if dry_run else 'ok'
    return result


# ── estimate ─────────────────────────────────────────────────────────────────

def _edtf_gloss(edtf: str) -> str:
    """Plain-language gloss for a canonical EDTF value ('1870~' -> 'about 1870').

    Used only to explain a NORMALIZED date back to the human in the same
    words `fha lint` already uses for its own date-normalization suggestions
    (a small, intentionally duplicated pure function - tools never import
    tools, and this task's scope excludes `_lib.py`, so it lives here too
    rather than being hoisted to the one shared home it would otherwise earn).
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


def _accepted_vital_claim_exists(archive_root: Path, pid: str, field: str) -> bool:
    """True when a FRESH `.cache/index.sqlite` shows an accepted `field`
    (birth/death) claim for this person; False for every other case -
    absent, stale-schema, unreadable, or genuinely no such claim.

    Deliberately a soft, best-effort read: `estimate` must keep working the
    way `fha claim` and `set-living` do, without depending on `fha index`
    having been run recently (SPEC's provisional-estimate flow explicitly
    starts before any source, let alone an index rebuild, exists). When the
    index CAN answer, this lets the write add one honest warning - a
    provisional estimate a sourced claim already supersedes is still fine to
    record (SPEC §8.6: recording what you know before you can prove it is a
    legitimate starting state), but the human should know the claim, not
    this field, is what exports and timelines actually show.

    The claim must be a record OF this person, not merely one that names them
    (`_lib.claim_is_own_vital`, #126). A birth certificate names the baby AND
    both parents, so asking "is there an accepted birth claim mentioning her?"
    told a woman who has no birth record of her own that a claim already
    supersedes her estimate - a warning about a fact that does not exist, on a
    write the tool then performs anyway.
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    status, _ = sqlite_cache_schema_status(
        db_path, INDEX_SCHEMA_VERSION, ('claims', 'claim_persons'))
    if status != 'fresh':
        return False
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return False
    try:
        candidates = conn.execute(
            'SELECT c.id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
            'WHERE cp.person_id = ? AND c.type = ? AND c.status = ? ORDER BY c.id',
            (pid, field, 'accepted'),
        ).fetchall()
        return any(claim_is_own_vital(conn, pid, r[0], field) for r in candidates)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def run_estimate(
    archive_root: Path, person_id: str, birth: str | None = None,
    death: str | None = None, dry_run: bool = False,
    birth_place: str | None = None, death_place: str | None = None,
) -> Result:
    """Write the provisional, unsourced birth:/death: estimates (SPEC §9);
    return a Result.

    `birth`/`death` are None when the flag was not given at all (nothing to
    do for that field), or the literal string `'-'` to CLEAR the field
    (remove the line), or a date string to set - accepted as strict EDTF
    (`is_valid_edtf`) or loose human wording (`normalize_date`, "circa 1870"
    -> "1870~"). At least one field must be given. Both dates are
    validated BEFORE any file is touched, so a bad second date never leaves
    the first one written - `estimate --birth 1870 --death nonsense` writes
    nothing and explains only the date that failed.

    `birth_place`/`death_place` are the same provisional standing for the
    matching place (plan-17 wireframe: birth date + place, death date +
    place asked together): free text, no validation beyond non-blank, `'-'`
    clears, written as `birth_place:`/`death_place:` frontmatter beside the
    dates and shown on the workbench's provisional summary rows.

    `data` is {'status': 'ok'|'already'|'dry-run'|'not-found'|'merged'|
    'refused', 'person_id', 'path', 'birth', 'death'}. A field already
    recording the requested value (or already absent, for a clear) is a
    silent no-op for that field - same idempotence rule as `set-living`.
    """
    result = Result(data={
        'status': None, 'person_id': None, 'path': None, 'birth': None, 'death': None,
    })

    if birth is None and death is None and birth_place is None and death_place is None:
        return _refuse_result(
            result, 'refused',
            'estimate needs at least one field to record - add --birth DATE, '
            '--death DATE, --birth-place/--death-place PLACE, or several. Use '
            '`-` to clear a field instead of a value, e.g. '
            '`fha person estimate P-... --birth -`.')

    fields: dict[str, str | None] = {}   # field -> target value, or None to clear
    gloss: dict[str, str] = {}           # field -> plain-language note (only when normalized)
    for field, raw in (('birth', birth), ('death', death)):
        if raw is None:
            continue
        raw = str(raw).strip()
        if raw == '-':
            fields[field] = None
            continue
        if is_valid_edtf(raw):
            fields[field] = raw
            continue
        normalized = normalize_date(raw)
        if normalized is None:
            return _refuse_result(result, 'refused', format_edtf_error(raw, field=field))
        fields[field] = normalized
        if normalized != raw:
            gloss[field] = _edtf_gloss(normalized)
    for field, raw in (('birth_place', birth_place), ('death_place', death_place)):
        if raw is None:
            continue
        raw = str(raw).strip()
        if not raw:
            continue
        fields[field] = None if raw == '-' else raw

    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    path, text, before_meta, pid = owner
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)
    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    to_write: dict[str, str | None] = {}
    for field, target in fields.items():
        current = before_meta.get(field)
        current_norm = str(current).strip() if current is not None else None
        if target is None:
            if current_norm is None:
                continue   # already absent - nothing to clear
        elif current_norm == target:
            continue       # already recorded
        to_write[field] = target

    if not to_write:
        result.data['status'] = 'already'
        described = ' and '.join(
            f'{f}: {fields[f]}' if fields[f] is not None else f'no {f}' for f in fields)
        result.add('info', f'{label} already records {described} - nothing to change.')
        return result

    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse_result(
            result, 'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and set the date(s) by hand, then run '
            '`fha lint`. Nothing was written.')
    start, end = bounds
    cr = '\r' if lines[start].endswith('\r') else ''
    new_lines = list(lines)
    fresh_insert_at: int | None = None   # shared anchor so birth+death insert in order
    warn_claim_wins: list[str] = []

    for field, target in to_write.items():
        real_lines = _key_line_indexes(new_lines, start + 1, end, field)
        commented = [i for i in range(start + 1, end)
                     if re.match(rf'^#\s*{re.escape(field)}:(?=\s|$)', new_lines[i])]
        if len(real_lines) > 1 or (not real_lines and len(commented) > 1):
            return _refuse_result(
                result, 'refused',
                f'{path.name} has more than one {field}: line in its header, '
                'so the right one to edit cannot be chosen safely. Open '
                f'{path} and fix the duplicate by hand, then run `fha lint`. '
                'Nothing was written.')

        if target is None:
            # Clearing only ever reaches here when a REAL line exists (the
            # idempotence check above already skipped "clear an absent
            # field", and only a real line can make before_meta non-None).
            if real_lines:
                del new_lines[real_lines[0]]
                end -= 1
                if fresh_insert_at is not None and real_lines[0] < fresh_insert_at:
                    fresh_insert_at -= 1
            continue

        # Free-text place values go through yaml_inline (a colon or quote in
        # "Fairview: the old township" must not corrupt the header). Dates go
        # through yaml_edtf: bare as always, but quoted when YAML would
        # misread the bare text - `[..1920]` is a list, `0750` an octal
        # number (#205, #208 audit).
        written_value = yaml_inline(target) if field.endswith('_place') else yaml_edtf(target)
        if real_lines:
            new_lines[real_lines[0]] = f'{field}: {written_value}{cr}'
        elif commented:
            new_lines[commented[0]] = f'{field}: {written_value}{cr}'
        else:
            if fresh_insert_at is None:
                living_lines = _key_line_indexes(new_lines, start + 1, end, 'living')
                fresh_insert_at = (living_lines[0] + 1) if living_lines else end
            new_lines.insert(fresh_insert_at, f'{field}: {written_value}{cr}')
            end += 1
            fresh_insert_at += 1

        if field in ('birth', 'death') and _accepted_vital_claim_exists(archive_root, pid, field):
            warn_claim_wins.append(field)

    new_text = '\n'.join(new_lines)
    problem = frontmatter_edit_problem(
        new_text, before_meta=before_meta, changed_keys=set(to_write.keys()))
    if problem is not None:
        return _refuse_result(
            result, 'refused',
            f'Refusing to update {label}: {problem}, so saving could corrupt '
            f'the record. Nothing was written. Open {path} and set the '
            'date(s) by hand, then run `fha lint` to check it.')

    def _add_field_messages() -> None:
        for field, target in to_write.items():
            shown = target if target is not None else '(cleared)'
            result.add('info', f'{label} {field}: {shown}.')
        for field, note in gloss.items():
            if field in to_write:
                result.add('info', f'{field} recorded as {fields[field]} - {note}.')
        for field in warn_claim_wins:
            result.add('warning',
                       f'{label} already has an accepted {field} claim - the '
                       'sourced claim wins everywhere exports and timelines '
                       'read from; this estimate is kept as a fallback note only.')

    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would update {label}.')
        _add_field_messages()
        for dline in difflib.unified_diff(
            text.splitlines(), new_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        write_text_exact_atomic(path, reapply_newline(new_text, text))
    except OSError as e:
        return _refuse_result(
            result, 'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere '
            'and the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    _add_field_messages()
    # `to_write[f]` and `fields[f]` are always the same value when f was
    # written (to_write is copied straight from fields) - so the effective
    # value is just fields.get(f), and None when that field's flag was never
    # given at all.
    result.data['birth'] = fields.get('birth') if birth is not None else None
    result.data['death'] = fields.get('death') if death is not None else None
    return result


# ── edit / note (curated prose sections) ────────────────────────────────────

# section flag -> the `## Heading` it targets in the curated profile's body
# (the same file `run_set_living` etc. locate; SPEC §16's profile structure,
# extended in practice - and in archive-template/example-archive - with a
# `## Research Notes` section between Stories and Friends & Family).
SECTION_HEADINGS = {
    'biography': 'Biography',
    'stories': 'Stories',
    'research': 'Research Notes',
    'questions': 'Open Questions',
}

# The redaction fence a human wraps around text meant to stay out of shared
# exports (archive-template's own example). `edit`/`note` never interpret
# what's inside it - they only check whether the markers are present/balanced.
_PRIVATE_OPEN = '<!-- private -->'
_PRIVATE_CLOSE = '<!-- /private -->'

# The prose-section locate/append machinery moved to _lib.py (`section_bounds`,
# `lines_end_with_newline`, `create_section_at_eof`, `append_paragraph_to_section`)
# when `fha source note` needed the same CRLF-safe bounded '## Heading' edit and
# had grown its own copy of it. These stay as thin local wrappers so this file's
# own readers, and `_replace_section` below, keep their historic names.

def _locate_section(
    lines: list[str], body_start: int, heading_text: str,
) -> tuple[int, int, int] | None:
    """Thin wrapper over `_lib.section_bounds` (kept for this file's callers)."""
    return section_bounds(lines, body_start, heading_text)


def _ends_with_newline(lines: list[str]) -> bool:
    """Thin wrapper over `_lib.lines_end_with_newline`."""
    return lines_end_with_newline(lines)


def _create_section_at_eof(
    lines: list[str], heading_text: str, body_text: str, cr: str,
) -> list[str]:
    """Thin wrapper over `_lib.create_section_at_eof`."""
    return create_section_at_eof(lines, heading_text, body_text, cr)


def _replace_section(
    lines: list[str], body_start: int, heading_text: str, new_text: str, cr: str,
) -> tuple[list[str], bool, str]:
    """Thin wrapper over `_lib.replace_section_content` (kept for this file's
    callers) - replace mode: `created` is True when the heading did not exist
    and had to be added (appended at EOF, with one blank-line separator from
    whatever came before); otherwise the heading's ENTIRE content span
    (heading to next `## ` heading, or EOF) is replaced with `new_text` - the
    "bounded" edit nothing outside that span is touched by."""
    return replace_section_content(lines, body_start, heading_text, new_text, cr)


def _prepare_questions(
    lines: list[str], body_start: int, section: str, cr: str,
) -> tuple[list[str], bool]:
    """Open Questions is never scaffolded (SPEC §16b) and sits between Research
    Notes and Friends & Family (§9, lint W109 otherwise), so a first write makes
    its heading there rather than at the end of the file."""
    if section != 'questions':
        return lines, False
    return ensure_section_in_order(lines, body_start, SECTION_HEADINGS[section], cr)


def _questions_or_refusal(
    result: Result, path: Path, lines: list[str], body_start: int, section: str, cr: str,
) -> tuple[list[str], bool] | None:
    """`_prepare_questions`, or None after filling `result` with a refusal when the
    heading would land inside an open private fence."""
    try:
        return _prepare_questions(lines, body_start, section, cr)
    except ValueError as why:
        _refuse_result(result, 'refused', f'{path.name}: {why}. Nothing was written.')
        return None


def _prepend_to_section(
    lines: list[str], body_start: int, heading_text: str, new_text: str, cr: str,
) -> tuple[list[str], bool, str]:
    """Thin wrapper over `_lib.prepend_paragraph_to_section`: `new_text` goes
    FIRST under the heading, the owner's own lines below it untouched."""
    return prepend_paragraph_to_section(
        lines, body_start, heading_text, new_text, cr,
        is_placeholder=person_section_is_unfilled)


def _append_to_section(
    lines: list[str], body_start: int, heading_text: str, new_text: str, cr: str,
) -> tuple[list[str], bool, str]:
    """Thin wrapper over `_lib.append_paragraph_to_section` (append mode).

    Adds `new_text` as a new, blank-line-separated paragraph at the END of
    the section, never touching what he wrote there (the contract `note`
    depends on: it is the human-written, nothing-ever-lost path). A section
    holding only the scaffold's own placeholder (`*(none yet)*`, or the
    "what goes here" text `person_section_is_unfilled` knows) is treated as
    empty, so the first note replaces it; the engine creates the heading at
    EOF when absent - see its docstring in `_lib.py`.
    """
    return append_paragraph_to_section(
        lines, body_start, heading_text, new_text, cr,
        is_placeholder=person_section_is_unfilled)


def run_edit(
    archive_root: Path, person_id: str, section: str, text: str | None = None,
    file_path: str | None = None, append: bool = False, dry_run: bool = False,
    first: bool = False,
) -> Result:
    """Replace (default), append to, or (`first`) add at the top of one curated-profile prose section;
    return a Result.

    Exactly one of `text`/`file_path` must be given (no stdin mode - see the
    module docstring). `data` is {'status': 'ok'|'already'|'dry-run'|
    'not-found'|'merged'|'refused', 'person_id', 'path', 'section'}.

    Two soft notes, neither a refusal - "the human is the gate" (module
    docstring): (1) replacing a section whose OLD text had a balanced
    `<!-- private -->`/`<!-- /private -->` fence with NEW text that has none
    still writes, but warns AND raises the exit code to EXIT_WARNINGS (a live
    write or a --dry-run preview both) - dropping someone's redaction is easy
    to miss in a scripted call, so it is the one place this module escalates
    a warning past a plain message. (2) writing prose onto a `tier: stub`
    record (SPEC's frontmatter-only tier) is noted, not warned - a gentle
    status update, since a stub gaining its first prose is normal, expected
    progress, not a problem.
    """
    result = Result(data={'status': None, 'person_id': None, 'path': None, 'section': section})

    if section not in SECTION_HEADINGS:
        return _refuse_result(
            result, 'refused',
            f'{section!r} is not a section this tool edits. Use one of: '
            + ', '.join(SECTION_HEADINGS) + '.')
    if (text is None) == (file_path is None):
        return _refuse_result(
            result, 'refused',
            'give exactly one of --text or --file - the prose to write, or a '
            'file that already holds it. Neither (or both) was given.')
    if first and append:
        return _refuse_result(
            result, 'refused',
            '--first puts the text at the top and --append puts it at the end: '
            'choose one. Nothing was changed.')

    if file_path is not None:
        try:
            new_text = Path(file_path).read_text(encoding='utf-8')
        except OSError as e:
            return _refuse_result(
                result, 'refused',
                f'cannot read {file_path}: {e}. Check the path and try again.')
    else:
        new_text = str(text)

    if not new_text.strip():
        return _refuse_result(
            result, 'refused',
            'there is no text to write - --text/--file was empty. Nothing was changed.')

    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    path, old_text, before_meta, pid = owner
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)
    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    lines = old_text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse_result(
            result, 'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and edit the ## {SECTION_HEADINGS[section]} '
            'section by hand. Nothing was written.')
    _, fence_end = bounds
    cr = '\r' if lines[0].endswith('\r') else ''
    heading_text = SECTION_HEADINGS[section]

    prepared = _questions_or_refusal(result, path, lines, fence_end + 1, section, cr)
    if prepared is None:
        return result
    lines, made_in_order = prepared
    if first:
        new_lines, created, old_content = _prepend_to_section(
            lines, fence_end + 1, heading_text, new_text, cr)
        if old_content.count(_PRIVATE_OPEN) != old_content.count(_PRIVATE_CLOSE):
            return _refuse_result(
                result, 'refused',
                f"{path.name}'s ## {heading_text} has an unclosed <!-- private --> marker, so "
                'adding at the top could land the new text on the wrong side of the redaction '
                f'fence. Open {path}, add the matching <!-- /private --> (or remove the stray '
                'marker), then retry. Nothing was written.')
    elif append:
        new_lines, created, old_content = _append_to_section(
            lines, fence_end + 1, heading_text, new_text, cr)
    else:
        new_lines, created, old_content = _replace_section(
            lines, fence_end + 1, heading_text, new_text, cr)
    created = created or made_in_order
    new_full_text = '\n'.join(new_lines)
    # A link in the text is written in the archive's link form (SPEC §18).
    new_full_text = convert_written_links(old_text, new_full_text, link_writer(archive_root))

    warn_private_dropped = False
    if not append and not first:
        had_private = _PRIVATE_OPEN in old_content and _PRIVATE_CLOSE in old_content
        keeps_private = _PRIVATE_OPEN in new_text and _PRIVATE_CLOSE in new_text
        warn_private_dropped = had_private and not keeps_private

    warn_stub = str(before_meta.get('tier') or '').strip().lower() == 'stub'
    verb = 'add at the top of' if first else ('append to' if append else 'replace')

    # A dropped '[' or ']' turns a `[[S-id|caption]]` wikilink or `![[S-id]]`
    # photo embed into text the renderer can no longer recognize at all -
    # it falls through to literal escaped text instead of a link, and an
    # embed falls through instead of showing the photo (see _EMBED_RE /
    # _INLINE_RE in site.py, both anchored on a literal `]]`). That failure
    # is silent on the page, so it is worth flagging here where the human
    # can still see it and re-check the source text.
    open_brackets = new_text.count('[[')
    close_brackets = new_text.count(']]')
    warn_unbalanced_brackets = open_brackets != close_brackets

    if dry_run:
        result.data['status'] = 'dry-run'
        if created:
            result.add('info',
                       f'[dry-run] Would create ## {heading_text} in {path.name} '
                       'and write the text.')
        else:
            result.add('info', f'[dry-run] Would {verb} ## {heading_text} in {path.name}.')
        for dline in difflib.unified_diff(
            old_text.splitlines(), new_full_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        if warn_private_dropped:
            result.add('warning',
                       f"{label}'s current ## {heading_text} has a "
                       '<!-- private --> section the new text does not '
                       'repeat, so it would be dropped. Include it in '
                       '--text/--file if you want it kept.')
            result.exit_code = EXIT_WARNINGS
        if warn_unbalanced_brackets:
            result.add('warning',
                       f'the new ## {heading_text} has {open_brackets} "[[" but '
                       f'{close_brackets} "]]" - an unbalanced wikilink or photo '
                       'embed renders as raw text instead of a link or photo. '
                       'Check for a missing bracket before applying.')
            result.exit_code = EXIT_WARNINGS
        if warn_stub:
            result.add('info',
                       f'{label} is a stub (frontmatter only, SPEC tier: '
                       'stub) - this write begins its curated prose.')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        write_text_exact_atomic(path, reapply_newline(new_full_text, old_text))
    except OSError as e:
        return _refuse_result(
            result, 'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere '
            'and the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    if created:
        result.add('info',
                   f'Created ## {heading_text} in {label} and wrote the text.', path=path)
    else:
        verb_done = 'Added at the top of' if first else ('Appended to' if append else 'Replaced')
        result.add('info', f'{verb_done} ## {heading_text} in {label}.', path=path)
    if warn_private_dropped:
        result.add('warning',
                   f"{label}'s old ## {heading_text} had a <!-- private --> "
                   'section that is not in the new text, so it is now gone. '
                   'Nothing else was touched.')
        result.exit_code = EXIT_WARNINGS
    if warn_unbalanced_brackets:
        result.add('warning',
                   f'{label}\'s new ## {heading_text} has {open_brackets} "[[" but '
                   f'{close_brackets} "]]" - an unbalanced wikilink or photo embed '
                   'renders as raw text instead of a link or photo. Check for a '
                   'missing bracket and edit again if this was not intended.')
        result.exit_code = EXIT_WARNINGS
    if warn_stub:
        result.add('info',
                   f'{label} was a stub (frontmatter only) - it now carries '
                   'curated prose too.')
    return result


def run_note(
    archive_root: Path, person_id: str, section: str, text: str, dry_run: bool = False,
    first: bool = False,
) -> Result:
    """Append TEXT as a new paragraph at the end of a Stories/Research Notes
    section, creating the section if missing; return a Result.

    Append-only and never a replace - this is the casual, human-typed-a-
    thought path (the module docstring), so there is no --append flag to
    turn off (unlike `edit`). Refuses outright, before writing anything, when
    the section's EXISTING text has an unclosed `<!-- private -->` fence: an
    unequal open/close count means this module cannot tell which side of the
    redaction boundary the new paragraph would land on, and guessing wrong
    would either leak something meant to stay private or bury new text inside
    a fence that was never meant to hold it.
    """
    result = Result(data={'status': None, 'person_id': None, 'path': None, 'section': section})

    if section not in ('stories', 'research', 'questions'):
        return _refuse_result(
            result, 'refused',
            f'{section!r} is not a section note can add to. Use stories, research or questions.')
    if not str(text or '').strip():
        return _refuse_result(
            result, 'refused',
            'there is no text to add - --text was empty. Nothing was changed.')

    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    path, old_text, before_meta, pid = owner
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)
    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    lines = old_text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse_result(
            result, 'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and add the note by hand. Nothing was written.')
    _, fence_end = bounds
    cr = '\r' if lines[0].endswith('\r') else ''
    heading_text = SECTION_HEADINGS[section]

    prepared = _questions_or_refusal(result, path, lines, fence_end + 1, section, cr)
    if prepared is None:
        return result
    lines, made_in_order = prepared
    add_to = _prepend_to_section if first else _append_to_section
    new_lines, created, old_content = add_to(lines, fence_end + 1, heading_text, text, cr)
    created = created or made_in_order

    opens = old_content.count(_PRIVATE_OPEN)
    closes = old_content.count(_PRIVATE_CLOSE)
    if opens != closes:
        return _refuse_result(
            result, 'refused',
            f"{path.name}'s ## {heading_text} has an unclosed <!-- private "
            '--> marker, so appending here could land the new text on the '
            f'wrong side of the redaction fence. Open {path}, add the '
            'matching <!-- /private --> (or remove the stray marker), then '
            'retry. Nothing was written.')

    new_full_text = '\n'.join(new_lines)
    # A link in the text is written in the archive's link form (SPEC §18).
    new_full_text = convert_written_links(old_text, new_full_text, link_writer(archive_root))

    if dry_run:
        result.data['status'] = 'dry-run'
        if created:
            result.add('info',
                       f'[dry-run] Would create ## {heading_text} in {path.name} '
                       'and add the note.')
        else:
            result.add('info',
                       f'[dry-run] Would {"add a paragraph at the top of" if first else "append a paragraph to"} '
                       f'## {heading_text} in {path.name}.')
        for dline in difflib.unified_diff(
            old_text.splitlines(), new_full_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        write_text_exact_atomic(path, reapply_newline(new_full_text, old_text))
    except OSError as e:
        return _refuse_result(
            result, 'refused',
            f'cannot write {path}: {e}. Check the file is not open elsewhere '
            'and the folder is writable, then retry.')

    result.data['status'] = 'ok'
    result.note_changed(path)
    if created:
        result.add('info',
                   f'Created ## {heading_text} in {label} and added the note.', path=path)
    else:
        result.add('info', f'Added a note {"at the top of" if first else "to"} ## {heading_text} in {label}.', path=path)
    return result


def run_edit_note(
    archive_root: Path, person_id: str, section: str, old_text: str, text: str,
    dry_run: bool = False,
) -> Result:
    """Replace ONE existing entry of a Stories/Research Notes append-log;
    return a Result.

    The surgical counterpart of `run_note`: where note only ever adds at the
    end, this swaps a single existing entry (one blank-line-separated
    paragraph run, exactly what one note append wrote) for corrected text -
    the workbench's per-entry edit button. The entry is identified by its
    EXACT current text (`old_text`), not by position: display filters strip
    drafts and private markers, so a rendered entry's index cannot be
    trusted across the render/disk boundary, but its text can. No match, or
    more than one, is a plain refusal and nothing is written (the shared
    matcher: `_lib.replace_paragraph_in_section`).

    Deleting an entry is deliberately NOT this function (an empty --text is
    refused): the archive prefers preserved trails, so removals stay a
    deliberate hand edit to the record file.
    """
    result = Result(data={'status': None, 'person_id': None, 'path': None, 'section': section})

    if section not in ('stories', 'research', 'questions'):
        return _refuse_result(
            result, 'refused',
            f'{section!r} is not a section edit-note can change. Use stories, research or questions.')
    if not str(old_text or '').strip():
        return _refuse_result(
            result, 'refused',
            'no entry was named - --old-text (the entry\'s current text) was empty.')
    if not str(text or '').strip():
        return _refuse_result(
            result, 'refused',
            'the replacement text was empty. To remove an entry entirely, edit the '
            'record file itself - this tool only rewrites entries, never deletes them.')

    owner = _locate_person(archive_root, person_id, result)
    if owner is None:
        return result
    path, full_text, before_meta, pid = owner
    result.data['person_id'] = fmt_id_display(pid)
    result.data['path'] = str(path)
    name = str(before_meta.get('name') or '').strip()
    label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)

    lines = full_text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return _refuse_result(
            result, 'refused',
            f'could not locate the frontmatter fences in {path.name} to edit '
            f'safely. Open {path} and edit the entry by hand. Nothing was written.')
    _, fence_end = bounds
    cr = '\r' if lines[0].endswith('\r') else ''
    heading_text = SECTION_HEADINGS[section]

    new_lines, reason, err = replace_paragraph_in_section(
        lines, fence_end + 1, heading_text, old_text, text, cr,
        noun='entry', file_hint=str(path))
    if new_lines is None:
        result.data['reason'] = reason
        return _refuse_result(result, 'refused', err)
    new_full_text = '\n'.join(new_lines)
    # A link in the text is written in the archive's link form (SPEC §18).
    new_full_text = convert_written_links(full_text, new_full_text, link_writer(archive_root))

    # The same silent-failure guard run_edit carries: an unbalanced wikilink
    # renders as raw text with no error anywhere, so flag it while the human
    # can still see it. And an edit that changes the entry's own
    # <!-- private --> markers can unbalance the section's redaction fence.
    open_brackets = text.count('[[')
    close_brackets = text.count(']]')
    warn_unbalanced_brackets = open_brackets != close_brackets
    warn_private_changed = (
        old_text.count(_PRIVATE_OPEN) != text.count(_PRIVATE_OPEN)
        or old_text.count(_PRIVATE_CLOSE) != text.count(_PRIVATE_CLOSE))

    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', f'[dry-run] Would rewrite one entry of ## {heading_text} '
                           f'in {path.name}; the rest of the log is untouched.')
        for dline in difflib.unified_diff(
            full_text.splitlines(), new_full_text.splitlines(),
            fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
        ):
            result.add('info', dline)
    else:
        try:
            write_text_exact_atomic(path, reapply_newline(new_full_text, full_text))
        except OSError as e:
            return _refuse_result(
                result, 'refused',
                f'cannot write {path}: {e}. Check the file is not open elsewhere '
                'and the folder is writable, then retry.')
        result.data['status'] = 'ok'
        result.note_changed(path)
        result.add('info', f'Rewrote one entry of ## {heading_text} in {label}.', path=path)

    if warn_unbalanced_brackets:
        result.add('warning',
                   f'the new entry has {open_brackets} "[[" but {close_brackets} "]]" - '
                   'an unbalanced wikilink or photo embed renders as raw text instead '
                   'of a link or photo. Check for a missing bracket.')
        result.exit_code = EXIT_WARNINGS
    if warn_private_changed:
        result.add('warning',
                   'this edit changes the entry\'s <!-- private --> markers - make '
                   f'sure ## {heading_text}\'s private fence still opens and closes, '
                   'or private text could publish on a shared export.')
        result.exit_code = EXIT_WARNINGS
    if dry_run:
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
    return result


# ── CLI ───────────────────────────────────────────────────────────────────────

def _emit(result: Result) -> int:
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


def _emit_write(command: str, args: argparse.Namespace, archive_root, result: Result) -> int:
    """Render a write verb's Result after the index catches up with what it
    wrote (#658 write-through, `_lib.index_after_write`)."""
    return _emit(index_after_write(result, archive_root, command=command,
                                   dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_new(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person new')
    if archive_root is None:
        return EXIT_FAILURE
    from_file = getattr(args, 'from_file', None)
    if from_file:
        per_person = [f'--{f.replace("_", "-")}' for f in
                      ('sex', 'gender', 'birth', 'death', 'birth_place', 'death_place', 'surname')
                      if getattr(args, f, None) is not None]
        if args.name or per_person:
            print('ERROR: --from-file takes everyone from the file - give either a '
                  'NAME or --from-file, not both, and put sex and surname in the '
                  "file's columns (name, sex, surname, separated by tabs) instead of "
                  f'{" ".join(per_person) or "a NAME"}.', file=sys.stderr)
            return EXIT_ERRORS
        return _emit_write('fha person new', args, archive_root, run_new_from_file(
            archive_root, from_file, force=bool(getattr(args, 'force', False)),
            dry_run=bool(getattr(args, 'dry_run', False))))
    if not args.name:
        print('ERROR: a name is required - e.g. `fha person new "Jane Doe"`, or '
              '`fha person new --from-file people.tsv` for a list.', file=sys.stderr)
        return EXIT_ERRORS
    return _emit_write('fha person new', args, archive_root, run_new(
        archive_root, name=args.name, sex=args.sex, gender=args.gender,
        birth=args.birth, death=args.death,
        birth_place=getattr(args, 'birth_place', None),
        death_place=getattr(args, 'death_place', None),
        surname=getattr(args, 'surname', None),
        force=bool(getattr(args, 'force', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_set_living(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person set-living')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person set-living', args, archive_root, run_set_living(
        archive_root, person_id=args.person_id, value=args.value,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_set_profile_photo(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person set-profile-photo')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person set-profile-photo', args, archive_root, run_set_profile_photo(
        archive_root, person_id=args.person_id, value=args.value,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_set_sex(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person set-sex')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person set-sex', args, archive_root, run_set_sex(
        archive_root, person_id=args.person_id, value=args.value,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_tag(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person tag')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person tag', args, archive_root, run_person_tags(
        archive_root, person_id=args.person_id, add=getattr(args, 'add', None),
        remove=getattr(args, 'remove', None),
        list_only=bool(getattr(args, 'list_only', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_aka(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person aka')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person aka', args, archive_root, run_person_aka(
        archive_root, person_id=args.person_id, add=getattr(args, 'add', None),
        remove=getattr(args, 'remove', None), field=getattr(args, 'field', 'also_known_as'),
        private=getattr(args, 'private', False) or False,
        list_only=bool(getattr(args, 'list_only', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_restrict(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person restrict')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person restrict', args, archive_root, run_person_restrict(
        archive_root, person_id=args.person_id, off=bool(getattr(args, 'off', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_set_external_id(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person set-external-id')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person set-external-id', args, archive_root, run_set_external_id(
        archive_root, person_id=args.person_id, key=args.key, value=args.value,
        replace=bool(getattr(args, 'replace', False)),
        duplicate=bool(getattr(args, 'duplicate', False)),
        remove=bool(getattr(args, 'remove', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _confirm_looks(preview: list[str], yes: bool) -> bool:
    """Print what the file would change, then ask once. No answer (a closed
    input) is a no, so nothing is written on a missing answer."""
    for line in preview:
        print(line)
    if yes:
        print('\nApplying (--yes given, prompt skipped).')
        return True
    try:
        return input('\nApply? [y/N] ').strip().lower() == 'y'
    except EOFError:
        print()
        return False


def _cmd_set_external_reviewed(args: argparse.Namespace) -> int:
    command = 'fha person set-external-reviewed'
    archive_root = resolve_root_arg(args, command=command)
    if archive_root is None:
        return EXIT_FAILURE
    person_id, key = getattr(args, 'person_id', None), getattr(args, 'key', None)
    day, value = getattr(args, 'date', None), getattr(args, 'external_id', None)
    dry_run = bool(getattr(args, 'dry_run', False))
    from_file = getattr(args, 'from_file', None)
    if from_file:
        if any(x is not None for x in (person_id, key, day, value)):
            print('ERROR: --from-file takes every person, site, id and date from the file. '
                  'Give the file on its own, or one person and site without it.',
                  file=sys.stderr)
            return EXIT_ERRORS
        yes = bool(getattr(args, 'yes', False))
        return _emit_write(command, args, archive_root, run_set_external_reviewed_from_file(
            archive_root, from_file, dry_run=dry_run,
            confirm=lambda preview: _confirm_looks(preview, yes)))
    if person_id is None or key is None:
        print('ERROR: say who and which site, e.g. `fha person set-external-reviewed '
              'p-2b3c4d5e6f wikitree`, or give a list with --from-file looks.csv.',
              file=sys.stderr)
        return EXIT_ERRORS
    return _emit_write(command, args, archive_root, run_set_external_reviewed(
        archive_root, person_id, key, day=day, value=value, dry_run=dry_run))


def _cmd_promote(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person promote')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person promote', args, archive_root, run_promote(
        archive_root, person_id=args.person_id,
        into=getattr(args, 'into', None),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_rename(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person rename')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person rename', args, archive_root, run_rename(
        archive_root, person_id=args.person_id, new_name=args.new_name,
        keep_variant=bool(getattr(args, 'keep_variant', False)),
        surname=getattr(args, 'surname', None),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_relate(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person relate')
    if archive_root is None:
        return EXIT_FAILURE
    if getattr(args, 'remove', None):
        extra = [flag for flag, on in (
            ('--subtype', args.subtype), ('--reciprocal', args.reciprocal),
            ('--working-answer', getattr(args, 'working_answer', None))) if on]
        if extra:
            print(f'ERROR: {" and ".join(extra)} cannot be used with --remove, which takes away '
                  'every tie between the two people that no claim proves, on both records.',
                  file=sys.stderr)
            return EXIT_FAILURE
        return _emit_write('fha person relate', args, archive_root, run_unrelate(
            archive_root, args.person_id, args.remove,
            dry_run=bool(getattr(args, 'dry_run', False))))
    relation_type = target_id = None
    for rel in RELATION_TYPES:
        value = getattr(args, rel, None)
        if value:
            relation_type, target_id = rel, value
            break
    if relation_type is None:
        # argparse's required mutually-exclusive group should make this
        # unreachable; kept as a plain refusal rather than a crash in case a
        # headless caller builds a Namespace by hand.
        print('ERROR: pick exactly one of --parent, --child, --sibling, --spouse, --remove.',
              file=sys.stderr)
        return EXIT_FAILURE
    return _emit_write('fha person relate', args, archive_root, run_relate(
        archive_root, person_id=args.person_id, relation_type=relation_type,
        target_id=target_id, subtype=args.subtype, reciprocal=bool(args.reciprocal),
        dry_run=bool(getattr(args, 'dry_run', False)),
        working_answer=getattr(args, 'working_answer', None)))


def _cmd_split(args: argparse.Namespace) -> int:
    """`fha person split`: print the plan, or what was done, or why not."""
    import person_split  # only here: no other verb needs it
    archive_root = resolve_root_arg(args, command='fha person split')
    if archive_root is None:
        return EXIT_FAILURE

    def ids(given: list[str]) -> list[str]:
        return [word for text in given for word in re.split(r'[,\s]+', text) if word]
    result = person_split.run_split(
        archive_root, args.person_id, as_name=args.as_name, to=args.to, reason=args.reason,
        sources=ids(args.sources), claims=ids(args.claims), confirm_deceased=args.confirm_deceased,
        photos=args.photos, apply=args.apply)
    index_after_write(result, archive_root, command='fha person split', dry_run=not args.apply)
    if args.use_json:
        print(json.dumps(result.as_dict(), indent=2))
        return result.exit_code
    if result.ok:
        print(person_split.render(result.data))
        if result.messages:
            print()
    return _emit(result)


def _cmd_estimate(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person estimate')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person estimate', args, archive_root, run_estimate(
        archive_root, person_id=args.person_id, birth=args.birth, death=args.death,
        birth_place=getattr(args, 'birth_place', None),
        death_place=getattr(args, 'death_place', None),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_edit(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person edit')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person edit', args, archive_root, run_edit(
        archive_root, person_id=args.person_id, section=args.section,
        text=args.text, file_path=args.file, append=bool(args.append),
        dry_run=bool(getattr(args, 'dry_run', False)), first=bool(getattr(args, 'first', False))))


def _cmd_note(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person note')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person note', args, archive_root, run_note(
        archive_root, person_id=args.person_id, section=args.section,
        text=args.text, dry_run=bool(getattr(args, 'dry_run', False)),
        first=bool(getattr(args, 'first', False))))


def _cmd_edit_note(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args, command='fha person edit-note')
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha person edit-note', args, archive_root, run_edit_note(
        archive_root, person_id=args.person_id, section=args.section,
        old_text=args.old_text, text=args.text,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _make_group_help(parser: argparse.ArgumentParser):
    """Bare `fha person` prints the group help and exits 2 (a verb is required)."""
    def _cmd(args: argparse.Namespace) -> int:
        parser.print_help()
        return 2
    return _cmd


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Update a person's record directly, one field or section at a time.

  fha person new "Full Name" [--sex M|F|intersex|unknown] [--gender TEXT]
  fha person promote <p-id> [--into FOLDER]
  fha person rename <p-id> "New Name" [--keep-variant]
  fha person set-living <p-id> true|false|unknown
  fha person set-external-id <p-id> SITE ID [--replace | --duplicate | --remove]
  fha person set-external-reviewed <p-id> SITE [--date DATE] [--id ID]
  fha person tag <p-id> --add TAG | --remove TAG | --list
  fha person aka <p-id> --add NAME [--private [MARKER]] | --remove NAME | --list [--field FIELD]
  fha person restrict <p-id> [--off]
  fha person relate <p-id> --parent|--child|--sibling|--spouse|--remove <p-id2>
  fha person split <p-id> --as "Full Name"|--to <p-id2> --claims c-,...|--sources s-,... --reason TEXT
  fha person estimate <p-id> --birth DATE --death DATE
  fha person edit <p-id> --section biography|stories|research|questions --text TEXT [--first]
  fha person note <p-id> --section stories|research|questions --text TEXT [--first]
  fha person edit-note <p-id> --section stories|research|questions --old-text TEXT --text TEXT

new mints a brand-new person and writes their stub record. promote graduates
a direct-line stub to curated (tier flip, couple-folder filing, research
file). rename corrects a name: filename, research companion, stale generated
companions, and (when unambiguous) the couple folder's own text all follow.
set-living marks a person as living, passed away, or unknown (drives
export privacy). set-external-reviewed notes the day you last looked at
someone on another site. tag adds or removes the labels under a name, aka adds or
removes a nickname or other name (and keeps aliases: in step), and
restrict keeps a person out of what you share (a privacy change). relate jots an unsourced
family-tie belief, or removes one. split shows how a record that
holds two people would come apart, and changes nothing. estimate writes
a provisional, unsourced birth/death date. edit and note add or replace
prose in the curated profile's Biography, Stories, and Research Notes
sections."""

_NEW_DESCRIPTION = """\
Mint a brand-new person in one command.

  fha person new "Jane Doe"
  fha person new "Jane Doe" --sex F --birth 1870 --death 1940
  fha person new "Cortez" --gender "two-spirit"
  fha person new "Maria Garcia Lopez" --surname "Garcia Lopez"

Mints one p-id, writes a stub under people/stubs/, and reports where it
landed. --sex accepts M, F, intersex, or unknown (case-insensitive for M/F).
--gender is free text; omit it unless there is something to record.
--birth/--death record provisional, unsourced estimates: the archive's exact
date form (1870, 1870-06) or plain words ("circa 1870", "before 1940") -
loose wording is translated for you. A generational suffix (Jr, Sr, II, III,
IV, V, Esq) in the name is recognised automatically and never taken as the
surname. --surname overrides the filename's surname split outright, for
names no automatic split can be expected to get right (Spanish double
surnames, particles like "van der", surname-first conventions), and
--surname "" files the person with no surname at all (__henry_tudor_...).
A regnal number VI-XXX in capitals ("Henry VII", "Louis XIV") is read as a
suffix too, not a surname, unless the whole name is in capitals. A surname
that is written in capitals and looks like one ("Jinping XI", "Thi VI")
needs --surname XI to be filed under it. name: is written exactly as given
either way. A name that already has a record (same spelling, ignoring case and accents) is refused so the same person is
never filed twice; add --force when it really is someone else who shares
the name. Use `fha person relate` next to tie the new person to family, and
`fha find` to confirm the record.

  fha person new --from-file people.tsv

mints a whole list at once: one person per line, tab-separated columns name,
sex (optional) and surname override (optional; - for no surname), a header
row "name sex surname" allowed. Every row is checked first, so one bad row
means nothing is minted, and the duplicate-name check covers the whole list."""

_SET_LIVING_DESCRIPTION = """\
Mark one person as living, passed away, or unknown, which decides what exports show.

  fha person set-living p-2b3c4d5e6f false    Passed away: exports may include them
  fha person set-living p-2b3c4d5e6f true     Living: redacted from every export
  fha person set-living p-2b3c4d5e6f unknown  Not sure: treated as living (safe default)

Changes exactly one line of the person's record and touches nothing else.
Preview the change first with --dry-run."""


def _add_new_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the new verb on a group subparser (shared by both mains)."""
    nw = sub.add_parser(
        'new',
        help='Start a record for a new person.',
        description=_NEW_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    nw.add_argument('name', metavar='NAME', nargs='?',
                    help='The person\'s full name, e.g. "Jane Doe". Omit with --from-file.')
    nw.add_argument('--from-file', metavar='PATH', dest='from_file',
                    help='Mint everyone in a tab-separated list instead: one person per '
                         'line, columns name, sex (optional), surname override (optional; '
                         '- for no surname). A bad row refuses the whole file.')
    nw.add_argument('--surname', metavar='TEXT',
                    help='Override the filename\'s surname split, for names no '
                         'automatic split can be expected to get right (Spanish '
                         'double surnames, particles like "van der", surname-first '
                         'conventions). --surname "" means no surname at all (the file '
                         'name leads with __, e.g. __henry_tudor_P-....md). name: is '
                         'written exactly as given either way.')
    # No choices= here (unlike set-living's `value`): an unrecognised sex
    # should refuse with run_new's plain, gender-glossed message
    # (_lib.format_person_sex_error), not argparse's bare "invalid choice" text.
    nw.add_argument('--sex', metavar='M|F|intersex|unknown',
                    help='Birth-assigned sex, if known (case-insensitive for M/F).')
    nw.add_argument('--gender', metavar='TEXT',
                    help='Free-text gender/identity; omit unless there is something to record.')
    nw.add_argument('--birth', metavar='DATE',
                    help='A provisional, unsourced birth date or estimate.')
    nw.add_argument('--birth-place', metavar='PLACE', dest='birth_place',
                    help='A provisional, unsourced birth place (free text).')
    nw.add_argument('--death', metavar='DATE',
                    help='A provisional, unsourced death date or estimate.')
    nw.add_argument('--death-place', metavar='PLACE', dest='death_place',
                    help='A provisional, unsourced death place (free text).')
    nw.add_argument('--force', action='store_true',
                    help='Mint even when this name already has a record, for two '
                         'different people who share a name (a father and son).')
    nw.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    nw.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the new record; write and mint nothing persistent.')
    nw.set_defaults(func=_cmd_new)


def _add_set_living_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the set-living verb on a group subparser (shared by both mains)."""
    sl = sub.add_parser(
        'set-living',
        help="Set a person's living flag (true/false/unknown), which decides export privacy.",
        description=_SET_LIVING_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sl.add_argument('person_id', metavar='p-id',
                    help='The person to update (e.g. p-2b3c4d5e6f).')
    sl.add_argument('value', metavar='true|false|unknown', type=str.lower,
                    choices=LIVING_VALUES,
                    help='The new value. unknown is treated as living (the safe default).')
    sl.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sl.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the one-line change without writing.')
    sl.set_defaults(func=_cmd_set_living)


def _add_set_profile_photo_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the set-profile-photo verb on a group subparser (shared by both mains)."""
    sp = sub.add_parser(
        'set-profile-photo',
        help="Set the portrait shown on a person's page and in the tree.",
        description='Set a person\'s profile_photo: field (a filename, path, or s-id), '
                    'resolved leniently against the photo catalog when the site is built.',
    )
    sp.add_argument('person_id', metavar='p-id',
                    help='The person to update (e.g. p-2b3c4d5e6f).')
    sp.add_argument('value', metavar='PHOTO',
                    help='A filename, path, or s-id identifying the photo.')
    sp.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sp.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the one-line change without writing.')
    sp.set_defaults(func=_cmd_set_profile_photo)


def _add_set_sex_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the set-sex verb on a group subparser (shared by both mains)."""
    sp = sub.add_parser(
        'set-sex',
        help="Set or correct a person's sex: (M | F | intersex | unknown).",
        description='Set a person\'s sex: field. The numbered family-tree folders '
                    '(Ahnentafel numbering) read it to place a parent in the father or mother slot. '
                    'A change ends with the reminder to run `fha views brackets` '
                    '(`--realign` applies any folder-number shift). brackets reads '
                    'the placement out of the index, which this command brings up '
                    'to date itself when it can; when it cannot, it says to run '
                    '`fha index` first.',
    )
    sp.add_argument('person_id', metavar='p-id',
                    help='The person to update (e.g. p-2b3c4d5e6f).')
    sp.add_argument('value', metavar='SEX',
                    help='M, F, intersex, or unknown (case-insensitive).')
    sp.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sp.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the one-line change without writing.')
    sp.set_defaults(func=_cmd_set_sex)


def _add_tag_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the tag verb on a group subparser (shared by both mains)."""
    tg = sub.add_parser(
        'tag',
        help="Add or remove a person's own labels (tags:), or list them.",
        description='Add or remove the labels under a person\'s name on the site (a trade, '
                    'a war, a lodge). A tag you add takes the spelling the archive '
                    'already uses; one that is only close to an existing tag is written '
                    'and flagged. Tags are your labels, never facts, and never a research '
                    'status. --list shows this person\'s tags and the ones already in use.',
    )
    tg.add_argument('person_id', metavar='p-id', help='The person to update (e.g. p-2b3c4d5e6f).')
    tg.add_argument('--add', metavar='TAG', action='append',
                    help='A tag to add; repeat the flag for more.')
    tg.add_argument('--remove', metavar='TAG', action='append',
                    help='A tag to take off; repeat the flag for more.')
    tg.add_argument('--list', action='store_true', dest='list_only',
                    help="Show this person's tags and the tags the archive already uses.")
    tg.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    tg.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the one-line change without writing.')
    tg.set_defaults(func=_cmd_tag)


def _add_aka_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the aka verb on a group subparser (shared by both mains)."""
    ak = sub.add_parser(
        'aka',
        help="Add or remove a nickname or other name of a person, or list them.",
        description='Add or remove one of the other names of a person (a nickname, a married '
                    'name, the name at birth, a spelling variant) and keep the aliases: '
                    'line in step, so a [[Peggy]] link finds her. --private writes the '
                    'name as private: it is left out of aliases: and off every shared '
                    'page and export. This verb never makes a private name public. '
                    '--list shows every name the person carries.',
    )
    ak.add_argument('person_id', metavar='p-id', help='The person to update (e.g. p-2b3c4d5e6f).')
    ak.add_argument('--add', metavar='NAME', action='append',
                    help='A name to add; repeat the flag for more.')
    ak.add_argument('--remove', metavar='NAME', action='append',
                    help='A name to take off; repeat the flag for more.')
    ak.add_argument('--field', default='also_known_as', choices=list(AKA_FIELDS),
                    help='Which kind of name: also_known_as (the default: a nickname or other '
                         'spelling), name_variants, married_name or name_at_birth.')
    ak.add_argument('--private', nargs='?', const=True, default=False, metavar='MARKER',
                    help='With --add: keep this name off the shared site and exports. An '
                         'optional marker (such as by-request) is written as given.')
    ak.add_argument('--list', action='store_true', dest='list_only',
                    help="Show every other name this person carries.")
    ak.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    ak.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    ak.set_defaults(func=_cmd_aka)


def _add_restrict_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the restrict verb on a group subparser (shared by both mains)."""
    rs = sub.add_parser(
        'restrict',
        help='Keep a person out of the shared site, packets and exports (a privacy change).',
        description='Write restricted: true on a person, which keeps them out of the shared '
                    'site, packets and exports. This is a privacy change: the site you built earlier '
                    'still shows them, so run `fha site --full` before you share it again (a '
                    'quick `fha site` marks the folder NOT READY TO SHARE until then). --off takes a plain restricted: true back off; a '
                    'typed marker such as by-request is never lifted by this command.',
    )
    rs.add_argument('person_id', metavar='p-id', help='The person to update (e.g. p-2b3c4d5e6f).')
    rs.add_argument('--off', action='store_true',
                    help='Take the restriction off (the person may be shared again).')
    rs.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    rs.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the one-line change without writing.')
    rs.set_defaults(func=_cmd_restrict)


def _add_set_external_id_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the set-external-id verb on a group subparser (shared by both mains)."""
    sp = sub.add_parser(
        'set-external-id',
        help="Record a person's profile id on another site (WikiTree, Ancestry, ...).",
        description='Record which profile on another site is this person\'s, so the '
                    'next capture and the WikiTree export match the right person.\n\n'
                    '  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-6084\n'
                    '  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --duplicate\n'
                    '  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --replace\n'
                    '  fha person set-external-id p-2b3c4d5e6f wikitree Hartley-7001 --remove\n\n'
                    'Writes or replaces one key in external_ids: and nothing else. '
                    'A key the person already has with a different id needs --replace. '
                    'An id another person already holds is refused, naming them. '
                    'Preview with --dry-run.\n\n'
                    'When someone has two pages on one site, --duplicate notes the second '
                    'under external_duplicates: and the main page stays. --replace with a '
                    'page already noted there swaps the two. --remove takes a page off once '
                    'the site has merged them; if that was the main page, the one left '
                    'becomes the main page. Each page keeps its own last look. '
                    '`fha find --duplicate-pages` lists the people to clean up.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sp.add_argument('person_id', metavar='p-id',
                    help='The person to update (e.g. p-2b3c4d5e6f).')
    sp.add_argument('key', metavar='SITE',
                    help='The site: wikitree, ancestry, familysearch, ...')
    sp.add_argument('value', metavar='ID',
                    help="The id as the site shows it (e.g. Hartley-6084).")
    how = sp.add_mutually_exclusive_group()
    how.add_argument('--replace', action='store_true',
                     help='Replace an id the person already has for this site, or make an '
                          'extra page the main one.')
    how.add_argument('--duplicate', action='store_true',
                     help='Add it as an extra page beside the main one.')
    how.add_argument('--remove', action='store_true',
                     help='Take this page off, once the site has merged the two.')
    sp.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sp.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    sp.set_defaults(func=_cmd_set_external_id)


_SET_EXTERNAL_REVIEWED_DESCRIPTION = """\
Record the day someone last looked at a person on another site.

  fha person set-external-reviewed p-2b3c4d5e6f wikitree
  fha person set-external-reviewed p-2b3c4d5e6f wikitree --date 2026-11-03
  fha person set-external-reviewed p-2b3c4d5e6f familysearch --id KWCD-4PQ
  fha person set-external-reviewed --from-file looks.csv --dry-run

Writes the date (today unless --date says otherwise) under external_reviewed:
in the person's record. A newer date replaces an older one; an older one is
ignored, and the command says so. A date with no id for that site means you
looked and found no page. --id adds the id too when the person has none,
with the checks set-external-id makes. When the person has more than one page
there, --id says which page you looked at; without it the main page is dated.
An id that is on neither is refused. It is your research note: it never
reaches the family site or an export.

--from-file takes a CSV list whose first line is person,site,site_id,date
(site_id may be empty, or the column left out). Every row is checked first,
so one bad row means nothing is written. In a list, a row with no site_id
dates no page: if the person has a page on that site, the row is skipped and
named by its line, so you can apply the same list again safely. It shows what
would change and asks once; --yes answers for you.

`fha find --not-looked-at-since 2026-06-01` lists whom to look at again."""


def _add_set_external_reviewed_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the set-external-reviewed verb on a group subparser (shared by both mains)."""
    sp = sub.add_parser(
        'set-external-reviewed',
        help='Record the day you last looked at a person on another site (WikiTree, ...).',
        description=_SET_EXTERNAL_REVIEWED_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sp.add_argument('person_id', metavar='p-id', nargs='?',
                    help='The person you looked at (e.g. p-2b3c4d5e6f). Omit with --from-file.')
    sp.add_argument('key', metavar='SITE', nargs='?',
                    help='The site: wikitree, ancestry, familysearch, ...')
    sp.add_argument('--date', metavar='DATE',
                    help='The day you looked, as YYYY-MM-DD (default: today).')
    sp.add_argument('--id', metavar='ID', dest='external_id',
                    help="The page you looked at (e.g. Hartley-6084): an extra page on record, "
                         "or the person's id there, to add when the record has none.")
    sp.add_argument('--from-file', metavar='PATH', dest='from_file',
                    help='Take the rows from a CSV file: person,site,site_id,date.')
    sp.add_argument('--yes', action='store_true',
                    help='With --from-file: skip the Apply? question (the preview still prints).')
    sp.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sp.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    sp.set_defaults(func=_cmd_set_external_reviewed)


_PROMOTE_DESCRIPTION = """\
Graduate a stub to a curated person: tier flip and filing in one step.

  fha person promote p-2b3c4d5e6f
  fha person promote p-2b3c4d5e6f --dry-run
  fha person promote p-2b3c4d5e6f --into "040 Thomas Hartley + Margaret Cole"
  fha person promote p-2b3c4d5e6f --into connections/

Flips the record's tier to curated and adds any of the standard profile
sections it is still missing. A direct-line ancestor moves out of people/stubs/ into their
Ahnentafel couple folder (derived from root_person in fha.yaml; the folder is
created if it does not exist yet). Anyone with no derived position (siblings,
in-laws, friends, associates and neighbors) can still be promoted: --into
connections/ files them flat in
people/connections/ instead (SPEC §12.3), no numbering. Call with no --into at
all and a non-direct person is refused plainly, naming that command (their
stub is a legitimate resting state either way). --into overrides the
destination for a direct-line person only, and still names a folder under
people/, never stubs/. An existing research companion travels with the record;
none is ever scaffolded fresh. Requires a fresh index (`fha index`).
Preview everything first with --dry-run; a failed write rolls itself back."""


def _add_promote_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the promote verb on a group subparser (shared by both mains)."""
    pr = sub.add_parser(
        'promote',
        help='Make a full record of a placeholder, in the folder where that person belongs.',
        description=_PROMOTE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    pr.add_argument('person_id', metavar='p-id',
                    help='The stub to promote (e.g. p-2b3c4d5e6f).')
    pr.add_argument('--into', metavar='FOLDER',
                    help='File the record in this folder under people/ instead '
                         'of the derived couple folder: a couple-folder name, '
                         'or "connections/" for a non-direct person (SPEC §12.3).')
    pr.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    pr.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the tier flip, move, and research scaffold without writing.')
    pr.set_defaults(func=_cmd_promote)


_RENAME_DESCRIPTION = """\
Correct a person's name everywhere it is mechanically derivable.

  fha person rename p-2b3c4d5e6f "Betty Marsh Vance"
  fha person rename p-2b3c4d5e6f "Betty Marsh Vance" --keep-variant
  fha person rename p-2b3c4d5e6f "Maria Garcia Lopez" --surname "Garcia Lopez"

Rewrites name: (and, with --keep-variant, files the old name into
name_variants: rather than losing it), and renames the profile and research
files to match (SPEC §13's filename grammar, the same deriver `fha person
new` uses). It deletes any stale-named generated companion (timeline,
draft-queue, and an older per-person sources-index file); regenerate them
with `fha views timeline|sources-index|draft-queue <p-id>` or `fha views
refresh`. A record's ## Sources section is an inline region and travels with
the rename. When the old name appears as exactly one unambiguous
partner-name segment of the couple folder's own text, the couple folder is
renamed to match too.
The couple-folder step is the one part that can fail on its own (a program
sitting inside the folder blocks a Windows rename); everything else has
already landed if it does, and the warning names the exact retry. --surname
overrides the filename's surname split, same escape hatch as `fha person
new --surname`. Preview everything first with --dry-run; a failed live
write (before the folder step) rolls itself back."""


def _add_rename_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the rename verb on a group subparser (shared by both mains)."""
    rn = sub.add_parser(
        'rename',
        help="Correct a person's name, in their record and in the names of their files.",
        description=_RENAME_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rn.add_argument('person_id', metavar='P-id',
                    help='The person to rename (e.g. P-2b3c4d5e6f).')
    rn.add_argument('new_name', metavar='NAME',
                    help='The corrected full name, e.g. "Betty Marsh Vance".')
    rn.add_argument('--keep-variant', action='store_true', dest='keep_variant',
                    help='File the OLD name into name_variants: instead of losing it.')
    rn.add_argument('--surname', metavar='TEXT',
                    help='Override the renamed filename\'s surname split, for names no '
                         'automatic split can be expected to get right (Spanish double '
                         'surnames, particles like "van der", surname-first conventions). '
                         '--surname "" means no surname at all.')
    rn.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    rn.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview every rename without writing.')
    rn.set_defaults(func=_cmd_rename)


_RELATE_DESCRIPTION = """\
Jot an unsourced family-tie belief, always recorded as a hypothesis.

  fha person relate p-2b3c4d5e6f --parent p-de957bcda1
  fha person relate p-2b3c4d5e6f --spouse p-cd795c61e0 --reciprocal
  fha person relate p-2b3c4d5e6f --child p-c4b26bb4bc --subtype adoptive
  fha person relate p-2b3c4d5e6f --parent p-de957bcda1 --working-answer h-4f20aa91c3
  fha person relate p-2b3c4d5e6f --remove p-de957bcda1     Take it away again

Appends one entry to the first person's relationships: list, naming the
second person and the role (parent/child/sibling/spouse). --subtype names
the nature of the bond (biological is the default; SPEC §8.2 also lists
adoptive, step, foster, guardian, and more). --reciprocal also writes the
mirrored entry on the second person (parent<->child flips; sibling/spouse
mirror as themselves). --working-answer names the question entry that says
why the guess is believed and what would settle it. This is always an
unsourced belief; a sourced tie comes from an accepted claim that says who is
who (`fha claim new ... --role`).

--remove takes every guess between the two people off both their records, and
any other entry whose tie no accepted claim makes (the claim was rejected, or
corrected). A tie an accepted claim makes is never removed here: the claim is
named instead, since that is where it is corrected."""


def _add_relate_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the relate verb on a group subparser (shared by both mains)."""
    rl = sub.add_parser(
        'relate',
        help='Write down a family tie that no source shows yet (parent, child, sibling or spouse), or remove one.',
        description=_RELATE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rl.add_argument('person_id', metavar='p-id',
                    help='The person whose relationships: entry gets the new tie.')
    group = rl.add_mutually_exclusive_group(required=True)
    group.add_argument('--parent', metavar='p-id2',
                       help='p-id2 is this person\'s parent.')
    group.add_argument('--child', metavar='p-id2',
                       help='p-id2 is this person\'s child.')
    group.add_argument('--sibling', metavar='p-id2',
                       help='p-id2 is this person\'s sibling.')
    group.add_argument('--spouse', metavar='p-id2',
                       help='p-id2 is this person\'s spouse.')
    group.add_argument('--remove', metavar='p-id2',
                       help='Take the tie to p-id2 off both records: a guess, or one '
                            'no accepted claim makes (never one a claim proves).')
    rl.add_argument('--subtype', metavar='WORD',
                    help='The nature of the bond (SPEC §8.2), e.g. biological '
                         '(default), adoptive, step, foster, guardian.')
    rl.add_argument('--reciprocal', action='store_true',
                    help="Also write the mirrored entry on p-id2's record.")
    rl.add_argument('--working-answer', metavar='h-id', dest='working_answer',
                    help='The working answer this guess rests on (the h- id of its '
                         'question entry); written as the entry\'s hypothesis: line.')
    rl.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    rl.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change(s) without writing.')
    rl.set_defaults(func=_cmd_relate)


_SPLIT_DESCRIPTION = """\
Take apart a record that holds two people: a father and a son of one name, an
aunt and a niece. It shows the whole plan first, and changes nothing.

  fha person split p-de957bcda1 --as "Thomas Hartley" --sources s-7k2m9q4w1e --reason "The 1850 boy is a cousin"
  fha person split p-de957bcda1 --to p-fa7541e871 --claims c-d22ce0ac77,c-1b9d4e7a30 --reason "These are the son's"

You say which facts belong to the second person: --claims names them one by
one, and --sources takes every fact about the first person in those records.
--as makes a new record for the second person (a name already in use is
allowed), and --to gives the facts to somebody who has a record.

It says whether the dates fit: a person born after their own child, married
before being born, living after they died, or with two births that do not
agree. It says so for each of the two as divided, and for the record as it is
now, which can show you which facts to move. Then it sets the two lives side
by side, each fact with its date, place and record.

After that comes what would move: the facts, the names on each record and
event, and the family ties those facts make. Then it lists what stays for you
to look at, such as ties you typed yourself, your estimates, and the lines of
the life story and notes that rest on what moves. With --to it also says which
facts the second person has already from the same record.

No photo is ever changed. --photos says which photos marked with the first person
are likely the second one's, each with the commands that change its mark.

Nothing is changed until you add --apply. Then all of the plan is carried out,
or, if anything goes wrong, none of it, and `fha undo` takes the whole split
back.

Exit codes: 0 nothing to look at, 1 something to look at, 2 mistyped,
3 the split cannot be done as asked, and it says why."""


def _add_split_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the split verb on a group subparser (shared by both mains)."""
    sp = sub.add_parser(
        'split',
        help='Take a record that holds two people apart. Shows the plan first; --apply carries it out.',
        description=_SPLIT_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sp.add_argument('person_id', metavar='p-id', help='The person whose record holds two people.')
    sp.add_argument('--as', metavar='NAME', dest='as_name',
                    help='The second person gets a new record under this name.')
    sp.add_argument('--to', metavar='p-id2', help='The second person has this record already.')
    sp.add_argument('--reason', metavar='TEXT', required=True,
                    help='Why these are two people. It goes on both records.')
    sp.add_argument('--sources', metavar='s-id,...', action='append', default=[],
                    help='Records in which every fact about the first person is the second one\'s.')
    sp.add_argument('--claims', metavar='c-id,...', action='append', default=[],
                    help='Single facts that are the second one\'s.')
    sp.add_argument('--confirm-deceased', action='store_true', dest='confirm_deceased',
                    help='The second person is marked as living, and you confirm that they have died.')
    sp.add_argument('--photos', action='store_true',
                    help='Also say which photos marked with the first person are likely the second one\'s, with the '
                         'commands that change the mark. No photo is changed.')
    sp.add_argument('--apply', action='store_true', help='Carry the plan out.')
    sp.add_argument('--json', action='store_true', dest='use_json', help='The whole plan as JSON.')
    sp.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    sp.set_defaults(func=_cmd_split)


_ESTIMATE_DESCRIPTION = """\
Write a provisional, unsourced birth/death estimate: a starting guess for
the when, the where, or both.

  fha person estimate p-2b3c4d5e6f --birth 1870
  fha person estimate p-2b3c4d5e6f --birth "circa 1870" --death "before 1940"
  fha person estimate p-2b3c4d5e6f --birth-place "Kansas"   Place only, no date needed
  fha person estimate p-2b3c4d5e6f --birth -             Clear the birth estimate

DATE accepts the archive's exact date form (1870, 1870-06, 188X for "the
1880s") or plain words ("circa 1870", "before 1940", "the 1880s"); loose
wording is translated for you. --birth-place/--death-place record the where
as free text ("born in Kansas, no idea when" is real family knowledge), with
or without a date. Use - by itself to clear any field. A sourced birth/death
claim always supersedes this estimate; run `fha claim` once you have a
source. At least one of --birth/--death/--birth-place/--death-place is
required."""


def _add_estimate_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the estimate verb on a group subparser (shared by both mains)."""
    es = sub.add_parser(
        'estimate',
        help='Write down your own estimate of when or where a person was born or died.',
        description=_ESTIMATE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    es.add_argument('person_id', metavar='p-id',
                    help='The person to update (e.g. p-2b3c4d5e6f).')
    es.add_argument('--birth', metavar='DATE',
                    help='A birth date/estimate, or - to clear it.')
    es.add_argument('--birth-place', metavar='PLACE', dest='birth_place',
                    help='A provisional birth place (free text), or - to clear it.')
    es.add_argument('--death', metavar='DATE',
                    help='A death date/estimate, or - to clear it.')
    es.add_argument('--death-place', metavar='PLACE', dest='death_place',
                    help='A provisional death place (free text), or - to clear it.')
    es.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    es.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    es.set_defaults(func=_cmd_estimate)


_EDIT_DESCRIPTION = """\
Replace (or append to) one prose section of a curated profile.

  fha person edit p-2b3c4d5e6f --section biography --text "..."
  fha person edit p-2b3c4d5e6f --section stories --file story.txt --append

--section picks the section: biography (## Biography), stories
(## Stories), or research (## Research Notes). Give the text with --text or
--file (exactly one; no reading from standard input). Replaces the whole
section by default; --append adds the text as a new paragraph at the end
instead. The section is created if it does not exist yet. Frontmatter and
every other section are left byte-for-byte alone."""


def _add_edit_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the edit verb on a group subparser (shared by both mains)."""
    ed = sub.add_parser(
        'edit',
        help="Replace or add to a section of a person's record (Biography, Stories or Research Notes).",
        description=_EDIT_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ed.add_argument('person_id', metavar='p-id',
                    help='The person whose profile gets edited.')
    ed.add_argument('--section', required=True,
                    choices=('biography', 'stories', 'research', 'questions'),
                    help='Which section to edit (questions is the Open Questions list).')
    group = ed.add_mutually_exclusive_group(required=True)
    group.add_argument('--text', metavar='TEXT', help='The prose to write.')
    group.add_argument('--file', metavar='PATH', help='A file already holding the prose.')
    ed.add_argument('--append', action='store_true',
                    help='Add as a new paragraph at the end instead of replacing.')
    ed.add_argument('--first', action='store_true',
                    help='Add at the top, directly under the heading, instead of replacing; '
                         'what is there stays below it untouched.')
    ed.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    ed.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    ed.set_defaults(func=_cmd_edit)


_NOTE_DESCRIPTION = """\
Append a quick note to Stories or Research Notes. Nothing you wrote is replaced.

  fha person note p-2b3c4d5e6f --section research --text "Check the 1880 census."

Adds TEXT as a new paragraph at the end of the section (creating it if
missing). Plain markdown, human-written; text you wrote is never rewritten
or removed. The first note replaces the section's "what goes here"
instructions, if they are still there unchanged. Refuses if the section's
<!-- private --> fencing is left unclosed, since it could not tell which
side of it the new text belongs on."""


def _add_note_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the note verb on a group subparser (shared by both mains)."""
    nt = sub.add_parser(
        'note',
        help='Append a quick note to Stories or Research Notes.',
        description=_NOTE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    nt.add_argument('person_id', metavar='p-id',
                    help='The person whose profile gets the note.')
    nt.add_argument('--section', required=True, choices=('stories', 'research', 'questions'),
                    help='Which section to append to.')
    nt.add_argument('--text', metavar='TEXT', required=True, help='The note to add.')
    nt.add_argument('--first', action='store_true',
                    help='Put the note at the top of the section, directly under the '
                         'heading, instead of at the end.')
    nt.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    nt.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    nt.set_defaults(func=_cmd_note)


_EDIT_NOTE_DESCRIPTION = """\
Rewrite one existing entry of Stories or Research Notes; the rest is untouched.

  fha person edit-note p-2b3c4d5e6f --section research \\
      --old-text "Check the 1880 census." --text "Checked the 1880 census: nothing."

The entry is named by its exact current text (--old-text): give the whole
paragraph, word for word; one sentence of it is not enough. If --old-text is
only part of an entry, is not found, or appears more than once, nothing is
written and the message says which. This command only rewrites; deleting an
entry stays a hand edit to the record file."""


def _add_edit_note_arguments(sub: argparse._SubParsersAction) -> None:
    """Register the edit-note verb on a group subparser (shared by both mains)."""
    en = sub.add_parser(
        'edit-note',
        help='Rewrite one existing Stories/Research Notes entry.',
        description=_EDIT_NOTE_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    en.add_argument('person_id', metavar='p-id',
                    help='The person whose entry is being corrected.')
    en.add_argument('--section', required=True, choices=('stories', 'research', 'questions'),
                    help='Which section the entry lives in.')
    en.add_argument('--old-text', metavar='TEXT', required=True, dest='old_text',
                    help="The entry's current text: the whole paragraph, exactly as it stands.")
    en.add_argument('--text', metavar='TEXT', required=True,
                    help='The corrected entry text.')
    en.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                    help='Archive root (auto-detected if omitted).')
    en.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the change without writing.')
    en.set_defaults(func=_cmd_edit_note)


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'person' onto the main fha parser."""
    p = subs.add_parser(
        'person',
        help='Change a person record: new, promote, rename, set-living, '
             'set-profile-photo, set-sex, set-external-id, set-external-reviewed, tag, restrict, relate, split, estimate, edit, note',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    sub = p.add_subparsers(dest='person_command', metavar='SUBCOMMAND')
    _add_new_arguments(sub)
    _add_promote_arguments(sub)
    _add_rename_arguments(sub)
    _add_set_living_arguments(sub)
    _add_set_profile_photo_arguments(sub)
    _add_set_sex_arguments(sub)
    _add_set_external_id_arguments(sub)
    _add_set_external_reviewed_arguments(sub)
    _add_tag_arguments(sub)
    _add_restrict_arguments(sub)
    _add_aka_arguments(sub)
    _add_relate_arguments(sub)
    _add_split_arguments(sub)
    _add_estimate_arguments(sub)
    _add_edit_arguments(sub)
    _add_note_arguments(sub)
    _add_edit_note_arguments(sub)
    p.set_defaults(func=_make_group_help(p))
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha person',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    sub = parser.add_subparsers(dest='person_command', metavar='SUBCOMMAND')
    _add_new_arguments(sub)
    _add_promote_arguments(sub)
    _add_rename_arguments(sub)
    _add_set_living_arguments(sub)
    _add_set_profile_photo_arguments(sub)
    _add_set_sex_arguments(sub)
    _add_set_external_id_arguments(sub)
    _add_set_external_reviewed_arguments(sub)
    _add_tag_arguments(sub)
    _add_restrict_arguments(sub)
    _add_aka_arguments(sub)
    _add_relate_arguments(sub)
    _add_split_arguments(sub)
    _add_estimate_arguments(sub)
    _add_edit_arguments(sub)
    _add_note_arguments(sub)
    _add_edit_note_arguments(sub)
    parser.set_defaults(func=_make_group_help(parser))
    args = parser.parse_args(argv)
    return args.func(args) or 0


if __name__ == '__main__':
    sys.exit(_standalone_main())
