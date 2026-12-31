#!/usr/bin/env python3
"""
confirm.py - fha confirm: human-directed write-back for detection candidates
and confirmed decisions (AGENTS.md, TOOLING §14a / §14a2 / §14a3 / §15a).

  fha confirm xref      <c-a> <c-b> --as corroborates|contradicts [--dry-run]
  fha confirm cooccur   <p-a> <p-b> --source <s-id> --subtype friend|associate|neighbor
                                    [--accept [--reviewed DATE]] [--dry-run]
  fha confirm dismiss   <P-a> <P-b> [--dry-run]
  fha confirm place     <C-id> [<C-id> …] (--name NAME [--hierarchy H [--keep-spelling]] | --into <L-id>) [--dry-run]
  fha confirm event     <C-id|YYYY-MM-DD> --title T --subjects P-…|none [--kind K]
                                          [--date D] [--place L] [--dry-run]
  fha confirm event     <C-id|YYYY-MM-DD> --dismiss|--undismiss [--dry-run]
  fha confirm discovery "<text>" [--refs S-…,P-…] [--dry-run]
  fha confirm discovery --list | --edit N "<new words>" [--refs S-…] | --remove N [--dry-run]
  fha confirm draft     <P-id|S-id|E-id> [--dry-run]
  fha confirm merge     <p-merged> --into <p-survivor> --reason "<why>" [--dry-run]
  fha confirm unmerge   <p-merged> [--give <c-id|s-id>:<p-id> …] [--dry-run]

The deterministic *detection* tools (`fha xref`, `fha cooccur`, `fha places
candidates`) only ever read - they print candidate pairs/clusters for a human to
judge and explicitly leave every write "to a future skill layer." This is that
layer's deterministic floor: once the human has picked a candidate, the
write-back itself is mechanical, so it lives here as a real CLI any front door
(chat now, a UI later) can drive. Keeping the writes in their own tool preserves
the read-only contract the detection tools advertise (a detector that also wrote
would be two owners for one surface).

One narrow, deliberate exception (#48): `fha cooccur` will migrate a legacy
`.cache/cooccur_dismissed.json` to its durable home the first time it reads it
(`_lib.load_cooccur_dismissed`), same as `dismiss` below does on write. That is
a one-time carry-forward of bytes a human already decided, not a new judgment
`fha cooccur` is making - it does not add a second owner for WHICH pairs get
dismissed, only a second caller of the same idempotent housekeeping move.

THE WRITE-BACKS
---------------
  xref       - confirm an `fha xref` pair: write reciprocal `corroborates:`/
               `contradicts:` claim_links into both claims' source records. A
               contradiction also spawns a templated open question in
               `notes/questions.md` (`origin: tool`, both C-ids referenced) so
               lint E009 ("contradicts: with no open question") stays satisfied,
               worded via the same `_lib.contradiction_question_heading` helper
               `fha lint --spawn-questions` uses for the identical situation.
  cooccur    - confirm an `fha cooccur` person-pair: mint a `relationship` claim
               (`subtype: friend|associate|neighbor`, the confirming source
               cited) into that source's `## Claims` block. Minted `suggested`
               by default - the human's confirm proposes the edge; accepting it
               into a load-bearing graph edge still goes through the normal
               step-05 claim review (`fha claim … --status accepted`), which is
               the only place "the human accepts" lives. `--accept` is the
               escape hatch for a human who is treating this confirm *as* the
               review (it stamps `reviewed:` and `reviewed_by: human` like `fha claim` does).
  dismiss    - record a pair in `notes/cooccur_dismissed.json`: by default as
               not connected (the `pairs` list `fha cooccur` reads to stop
               re-proposing it), with `--not-same-person` as two different
               people (the dated `not_same_person` list the report's possible-
               duplicates section skips). Every other key in the file survives
               a write, and a file that cannot be read is refused.
  undismiss  - take a pair back out of either list (`--not-same-person` picks
               the second), or `--list` every remembered pair with its undo
               command.
               Nothing else writes NEW dismissals to this file; this is its
               writer (though `fha cooccur` may also carry an older archive's
               `.cache/cooccur_dismissed.json` forward to this location on
               read - see #48 above and `_lib.load_cooccur_dismissed`).
  place      - register a place-text cluster: mint a new `L-id` place in
               `places/places.yaml` (or merge into an existing one via `--into`)
               and relink the named claims' `place:` to it, so the cluster stops
               surfacing as an unlinked `fha places candidates` group.
  event      - promote a `fha report` event candidate (one accepted event
               claim naming three or more people, or a day two sources
               share) to an event record through `_lib.write_new_event`, the
               engine `fha event new` uses; or set one aside (`--dismiss`,
               the `not_events` list of notes/cooccur_dismissed.json).
  discovery  - append a dated entry (with `[S-]`/`[P-]` refs) to
               `notes/discoveries.md`, the durable research-wins log
               `fha report` §0 leads with.
  draft      - flip the `<!-- AI-DRAFT … -->` markers in a profile, a source
               or event record's body, or a place page to
               `<!-- AI-ACCEPTED … (accepted DATE) -->` (AGENTS.md: draft prose
               carries the marker until the human accepts it). Provenance is
               preserved, not erased - the original date/model stay in the marker.
  merge      - enact a human-confirmed identity merge (SPEC §9) in one verb:
               tombstone the merged person (`status: merged`, `merged_into:`,
               `merge_reason:`, `merged_date:`; its `tier:` is stripped - a
               tombstone is a redirect, not a profile), rename its file with the
               `MERGED-INTO-p-survivor__` prefix (kept forever, never deleted),
               fold its name variants / external ids / relationships into the
               survivor, delete its GENERATED companion views (timeline /
               sources-index / draft-queue - the survivor's views carry that
               life now), and relink every claim (ALL statuses - lint W107 lists
               claims of every status) plus other records' `relationships:`/`people:`
               references from the merged P-id to the survivor. Prose `[[P-…]]`
               mentions are deliberately left for lint W107's gradual-cleanup
               list (counted and reported). The old record keeps a note of
               every change (`merge_moved:`), so a merge that proves wrong can
               be taken apart. The judgment half (is this really one
               person?) stays with the merge-identities skill and the
               human; this verb only enacts a decision already made, and it may
               WARN on evidence (an existing relationship edge between the two)
               but never refuses on evidence grounds.
  unmerge    - take a wrong merge apart: the merged person gets back his
               claims, his ties and his own record, from the note the merge
               left on it (`merge_moved:`, SPEC §9). What was written since is
               listed and stays with the person who was kept, unless `--give`
               says it is the other's. A noted line he changed since stays as he
               left it, and is shown as it was, as the merge wrote it and as it
               is. Where a later merge stands on this one, or lines read alike
               and nothing tells them apart, it refuses and writes nothing.

Every verb ships `--dry-run` (previews, writes nothing) and returns a `_lib.Result`
whose `changed[]` lists each file written. Source/registry edits are **surgical**
text edits (not a YAML round-trip) so sibling claims, key order, and hand comments
survive - the same discipline as `fha claim` and `fha places geocode`. The `.md`
files are archive truth, so a claim or source counts only where its file
holds it, whatever the index says; the write works even when `.cache/index.sqlite` is stale or absent.
After a write the command line brings the index up to date itself
(`_lib.index_after_write`, #658), places/places.yaml included (#699).

CODE MAP
--------
  Shared edit helpers
    _today
    _EditRefused                  - alias of _lib.ClaimEditRefused (shared with fha claim)
    _find_source_path_by_id       - scan sources/ for one S-id's record
    (person records are located via _lib.find_person_record_path, shared with fha person;
     source records can also be via the newer _lib.find_source_record_path, shared with
     fha claim new - _find_source_path_by_id above predates it and is left as-is)
    _find_claims_block            - alias of _lib._find_claims_block (locate the ## Claims fence)
    (_claim_spans, _split_inline_comment and the claim persons:/roles: relinking are _lib's)
    _own_key_indent / _own_id_key_line - which id: line is an item's OWN key
    _item_span_for                - find the item that owns one C-id (verified)
    _parse_inline_list            - read a `key: [a, b]` inline YAML list
    _guard_claims_rewrite         - alias of _lib.guard_claims_rewrite (pre-write re-parse guard)
    _add_link_to_claim            - append a corroborates/contradicts target
    _set_scalar_on_claim          - set a single scalar key (e.g. place:)
    _append_claim_to_source       - alias of _lib.append_claim_to_source (append a whole new
                                    claim item to the block - shared with fha claim new)

  Merge machinery (confirm merge)
    _fm_key_span                  - locate one top-level frontmatter key
    (fences via the shared _lib.frontmatter_fence_span, the FRONT_RE grammar)
    _render_scalar / _render_variant_item / _render_relationship_entry
    _fold_fm_list, _fold_external_ids, _fold_relationship_entries
    _set_fm_scalar, _remove_fm_key, _replace_fm_inline_list,
    _strip_external_id_keys       - tombstone/survivor frontmatter surgery
    _merge_fm_problem             - post-rewrite guard (_lib.frontmatter_edit_problem
                                    with the merge's intended-keys sets)
    _scan_person_profiles         - pid -> (path, meta) map from people/
    _merged_companion_views       - the tombstone's generated views to delete
    _final_survivor               - follow a merged_into chain to its end
    (_lib.relink_claims_in_source - claim persons:/roles: relink, guarded)
    _relink_people_frontmatter    - source frontmatter people: relink
    _relink_relationship_targets  - profile relationships: to: relink
    _unreadable_merge_refusal     - refuse a merge planned from a partial walk
    _display_dir                  - a folder's name as the human filed it
    _name_key, _name_items,
    _plan_merge_name_folds        - where each merged name lands on the survivor
    _add_name_lines               - the preview/report lines for those names
    _merge_line_places, _merge_named_people,
    _links_changed, _links_found,
    _merge_note_entry, _merge_note,
    _add_merge_note               - the old record's note of what the merge moved

  Taking a merge apart (confirm unmerge)
    _UnmergeRefused               - why it cannot be done, with a status
    _merge_note_of                - the note on a merged record, checked
    _check_list_places            - a line that could go back into two lists
    _put_noted_back               - one file's text as it was before the merge, from
                                    the lines and links the note has
    _Left, _one_part_each         - a noted line he changed since, which stays; a run of
                                    fields and entries taken one by one
    _most_like, _what_stands      - how such a line reads now, or that it is gone
    _since_why                    - why a fact may have been written since the merge
    _spots_in_both                - moved lines of a place that named both people
    _put_lines_back               - the same for an older note, which has no `lines:`;
                                    so are _check_links, _check_ties and _check_parts
    _both_as_noted,
    _check_ties_back              - a claim or list that named both people
    _ties_after_claims            - ties written since from a claim that goes back
    _people_facts                 - who a record names, and as what
    _plan_unmerge                 - every file as it was, or a refusal
    _whose_words, _name_words     - whose name a link shows
    _check_links                  - links the note gives by line number only
    _check_ties                   - family ties: refuse, or name for him to check
    _check_parts                  - parts (roles:) of a claim that goes back
    _index_name_map               - what each name means to the index
    _check_names_since            - a name that would change person, or mean nobody
    _merge_to_take_apart_first    - a later merge that stands on this one
    _records_naming, _written_since - what names the kept person, and may be the other's
    _read_gives, _give            - `--give`: put a fact or a record on the old person
    _left_lines                   - the lines he changed since, in words

  Verbs (each returns a Result)
    run_confirm_xref, run_confirm_cooccur, run_dismiss,
    run_confirm_place, run_add_discovery, run_accept_draft,
    run_confirm_merge, run_confirm_unmerge

  CLI
    _emit, _cmd_*, register, _standalone_main
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import difflib
import io
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Callable, Iterable, NamedTuple

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    index_after_write,
    DOCUMENTS_SET_ASIDE_DIR,
    SET_ASIDE_DIR,
    SOURCE_PERSON_ENTRY_LISTS,      # a source's person fields outside people:
    SOURCE_PERSON_ID_LISTS,
    SOURCE_PERSON_SCALARS,
    generated_region_line_mask,
    is_place_note_path,
    is_template_file,
    place_page_files,
    read_household,
    NARRATIVES_REL,
    narrative_paths,
    claim_status as read_claim_status,
    EXTERNAL_DUPLICATES,
    external_id_adds_tree,
    external_pages,
    page_notes,
    comments_dropped,
    fm_key_pattern,
    pages_to_clean_up,
    load_fha_yaml,
    same_external_id,
    set_duplicate_page,
    event_files,
    claims_on_events,
    LIVING_VALUES,
    link_list_lines,
    record_display_names,
    normalize_living,
    locate_claim_records,
    EXIT_CLEAN,
    EXIT_ERRORS,
    append_research_log_entry,
    is_valid_edtf,
    render_research_log_entry,
    research_log_path,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    ClaimEditRefused,
    Result,
    _TOMBSTONE_KIN_TYPES,
    _WIKI_PARTS_RE,
    _claim_resolved_persons,
    _claim_spans,
    _find_claims_block,
    _person_token_re,
    _resolve_person_item,
    _rewrite_person_list_value,
    _rewrite_ref_item,
    _split_flow_items,
    _split_inline_comment,
    _unquote,
    relink_claims_in_source,
    append_claim_to_source,
    build_alias_map,
    claim_item_key_indent,
    claims_in_text,
    configure_utf8_stdout,
    contradiction_question_heading,
    cooccur_dismissed_paths,
    dismissed_pair_key,
    NOT_SAME_PERSON_KEY,
    find_person_record_path,
    find_source_record_path,
    fmt_id_display,
    frontmatter_edit_problem,
    frontmatter_fence_span,
    frontmatter_value_end,
    guard_claims_rewrite,
    id_type_of,
    is_generated_file,
    is_generated_text,
    is_merged_meta,
    is_valid_id,
    link_field_refs,
    load_cooccur_dismissed,
    load_not_same_person,
    LinkWriter,
    link_mode,
    claim_person_pids,
    claim_relationship_nature,
    relationship_entry_support,
    relationship_entry_target,
    plan_relationship_entries,
    _drop_tool_entries,
    _tie_entry_lines,
    MERGE_NOTE_FIELD,               # merge_moved:, what a merge changed (SPEC §9)
    merge_note_has_lines,
    merge_note_problem,
    _link_line_kinds,
    extract_wikilinks,
    RECIPROCAL_RELATIONSHIP_TYPE,
    ids_in_use,
    mint_ids,
    normalize_id,
    optional_scalar,
    parse_filename,
    parse_frontmatter_strict,
    open_index_db,
    read_dismissed_file,
    read_ahead,
    read_record,
    read_text_exact,
    reapply_newline,
    resolve_root_arg,
    result_fail,
    resolve_typed_ref,
    alias_key_text,
    strip_link_wrapper,
    yaml_list_link_text,
    FRONT_RE,
    PERSON_SOURCES_PLACEHOLDER,
    SUMMARY_REGION,
    strip_generated_region,
    research_template_text,
    strip_purpose_block,
    strip_unfilled_person_sections,
    without_merge_note,
    person_restricted_names,
    PERSON_OTHER_NAME_FIELDS,
    person_other_name_entries,
    sync_person_aliases,
    relationship_entry_claim_ids,   # an entry's claims: list (SPEC §9)
    relationship_claims_value,      # the claims: ["[[c-…]]"] value tools write
    collapse_relationship_entries,  # one entry per person and role after a write
    relationship_entry_hypothesis,  # a guess's hypothesis: h-… link (SPEC §9)
    relationship_entry_is_guess,    # status: hypothesis (SPEC §9)
    unreadable_dir_recorder,
    walk_files,
    write_dismissed_file,
    write_text_exact_atomic,
    convert_written_links,
    link_writer,
    plan_rename_links,
    rename_link_writer,
    rename_links_message,
    fha_launcher,
    shell_quote,
    to_undo,
    scan_person_record_ids,
    yaml_inline,
    safe_load_yaml,
    same_name_key,
    NOT_AN_EVENT_KEY,
    event_candidate_key,
    event_candidates,
    find_event_record_path,
    place_page_path,
    places_registry_edit_problem,
    PlaceLevels,
    read_places_registry,
    load_not_events,
    write_new_event,
)

configure_utf8_stdout()

SOCIAL_SUBTYPES = ('friend', 'associate', 'neighbor')
XREF_RELATIONS = ('corroborates', 'contradicts')

# The SHAPE of a claim's `id:` key line (optionally after the list dash).
# Shape alone is not ownership: a block scalar (`notes: |`) can quote an
# `id: C-...` line verbatim, so every consumer must also check the line sits at
# the item's own key column (`_own_id_key_line`). Mirrors claim.py - KEEP IN SYNC.
_CLAIM_ID_KEY_RE = re.compile(r'^\s*(?:-\s+)?id:\s*(C-[0-9a-hjkmnp-tv-z]{10})\b', re.I)


def _today() -> str:
    return datetime.date.today().isoformat()


# Thin alias: the exception type itself now lives in `_lib.ClaimEditRefused`
# (moved there when `fha claim new` needed the same claims-append machinery
# as `run_confirm_cooccur` - see its docstring for the why). Kept as a
# module-level name here so every existing `except _EditRefused` site in this
# file, and the tests that assert on `confirm._EditRefused`, are unchanged.
_EditRefused = ClaimEditRefused


# ── Locating records on disk (the .md files are truth, never the index) ─────────

def _find_source_path_by_id(archive_root: Path, source_id: str) -> Path | None:
    """Scan `sources/` for the record file whose `_{S-id}.md` suffix matches.

    Thin wrapper over the shared `_lib.find_source_record_path` (the same scan
    `fha source note` and `fha claim new` use). The shared version additionally
    requires the matched file's id_type to be `S`; that is a no-op tightening
    here - `parse_filename` only sets a non-`S` id_type for a differently-typed
    id in the suffix, and the sole caller has already validated `source_id` as
    an S-id - so the semantics are identical for every input this receives.
    """
    return find_source_record_path(archive_root, source_id)


# ── Surgical claim-block editing ───────────────────────────────────────────────
#
# `_find_claims_block` used to be defined here; it moved to `_lib.py` (as the
# same private name, imported directly above) when `fha claim new` needed the
# exact same line-precise fence lookup that `append_claim_to_source` also
# needed - see its docstring in `_lib.py` for the why.

def _own_key_indent(item_lines: list[str], base_indent: str) -> str | None:
    """The exact column of one claim item's OWN mapping keys, or None.

    Sibling of `_lib.claim_item_key_indent`, with one deliberate difference:
    no conventional fallback. The write path wants a best-effort column to
    place a new key at (a wrong guess there is caught by the pre-write
    guard), but *ownership* testing wants certainty - a guessed column could
    bless a look-alike line inside quoted scalar content, which is exactly
    the wrong-claim write this check exists to prevent. So: an inline first
    key on the dash line pins the column; else the first content line after
    the dash does; else the column is unknowable and the item owns nothing.
    Mirrors claim.py - KEEP IN SYNC.
    """
    first = item_lines[0] if item_lines else ''
    m = re.match(r'^' + re.escape(base_indent) + r'(-[ ]+)[^\s#]', first)
    if m:
        return base_indent + ' ' * len(m.group(1))
    for ln in item_lines[1:]:
        stripped = ln.strip()
        if not stripped or stripped.startswith('#'):
            continue
        indent = re.match(r'^(\s*)', ln).group(1)
        if len(indent) > len(base_indent):
            return indent
        break  # content at or above the dash's own column belongs to no key of this item
    return None


def _own_id_key_line(
    lines: list[str], start: int, end: int, base_indent: str,
) -> tuple[int, str] | None:
    """Find one item's OWN `id:` mapping key; return (line_index, C-id) or None.

    `_CLAIM_ID_KEY_RE` describes the shape of an id key line, but a block
    scalar (`notes: |`) may quote such a line verbatim, and quoted lines sit
    DEEPER than the item's real key column (YAML requires it). Only two
    placements are the item's own key: the inline first key on the dash line
    (`- id: C-...` at the item's dash) and a line at exactly the item's key
    column (`_own_key_indent`). Matching on shape alone sent edits to the
    first item whose quoted evidence mentioned the target id.
    Mirrors claim.py - KEEP IN SYNC.
    """
    key_indent = _own_key_indent(lines[start:end], base_indent)
    dash_id_re = re.compile(r'^' + re.escape(base_indent) + r'-\s+id:', re.I)
    key_id_re = None
    if key_indent is not None:
        key_id_re = re.compile(r'^' + re.escape(key_indent) + r'id:', re.I)
    for j in range(start, end):
        m = _CLAIM_ID_KEY_RE.match(lines[j])
        if not m:
            continue
        if j == start:
            if dash_id_re.match(lines[j]):
                return j, m.group(1)
        elif key_id_re is not None and key_id_re.match(lines[j]):
            return j, m.group(1)
    return None


def _item_span_for(
    lines: list[str], block: tuple[int, int], spans: list[tuple[int, int]],
    base_indent: str, claim_id: str,
) -> tuple[int, int] | None:
    """Locate the claim item that OWNS `claim_id`; return its span or None.

    Ownership means the id sits on the item's own `id:` key line
    (`_own_id_key_line`), never merely somewhere in its text. Belt and
    braces: the chosen span is then cross-checked against the parsed block -
    the k-th top-level dash is the k-th parsed list item, so the parsed
    item's `id` must equal the target. A mismatch means the line-level read
    and YAML disagree about which claim this is, so the edit has no safe
    landing place and this raises `_EditRefused` (the callers turn that into
    a refusal with nothing written) rather than risk the wrong claim.
    """
    target = normalize_id(claim_id)
    for k, (start, end) in enumerate(spans):
        own = _own_id_key_line(lines, start, end, base_indent)
        if own is None or normalize_id(own[1]) != target:
            continue
        open_fence, close_fence = block
        try:
            parsed = safe_load_yaml('\n'.join(lines[open_fence + 1:close_fence]))
        except yaml.YAMLError:
            parsed = None
        aligned = (
            isinstance(parsed, list) and len(parsed) == len(spans)
            and isinstance(parsed[k], dict)
            and normalize_id(str(parsed[k].get('id') or '')) == target
        )
        if not aligned:
            raise _EditRefused(
                f'the entry carrying the id line for {fmt_id_display(target)} does not '
                'read back as that claim when the block is parsed, so the edit has no '
                'safe landing place. Open the file, make the change by hand under '
                '## Claims, then run `fha lint` to check it.'
            )
        return start, end
    return None


# Thin alias: the quoting rule itself lives in `_lib.yaml_inline` (shared by
# every surgical claim/frontmatter writer - see its docstring for the why).
# Kept as a module-level name here so existing call sites in this file (and
# any test importing `confirm._yaml_inline`) do not need to change.
_yaml_inline = yaml_inline


def _parse_inline_list(raw: str) -> list[str]:
    """Parse a `key: [a, b]` inline YAML list (or a bare scalar) into a list.

    Raises `_EditRefused` for forms this text-edit can't safely extend - an
    empty value (a block list `- …` likely follows) or a block scalar (`>`/`|`).
    A human edits those by hand rather than risk corrupting the YAML.
    """
    raw = raw.strip()
    if raw == '' or raw[:1] in ('>', '|'):
        raise _EditRefused(
            'the existing link list is empty or a block scalar; add the link by hand.'
        )
    if raw.startswith('[') and raw.endswith(']'):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [item.strip() for item in inner.split(',') if item.strip()]
    return [raw]  # a single bare scalar (e.g. `corroborates: C-x`)


# Thin alias: `guard_claims_rewrite` moved to `_lib.py` (raising the shared
# `ClaimEditRefused`, aliased above as `_EditRefused`) when `fha claim new`
# needed the exact same pre-write guard `append_claim_to_source` uses. Kept
# as a module-level name here so `_add_link_to_claim`/`_set_scalar_on_claim`
# below - and any test calling `confirm._guard_claims_rewrite` - are unchanged.
_guard_claims_rewrite = guard_claims_rewrite


def _add_link_to_claim(
    text: str, claim_id: str, rel: str, target_id: str,
) -> tuple[str, bool, bool]:
    """Append `target_id` to `claim_id`'s `rel:` (corroborates/contradicts) list.

    Returns (new_text, changed, already_present). The link list is rendered as a
    single-line inline YAML list. If the claim has no such key yet, one is
    inserted right after its `status:` line (falling back to the last line of the
    item). Other lines - sibling keys, comments, key order - are untouched.

    Edits land at the item's OWN key column (`claim_item_key_indent`) - a claim
    legally written `-   value: …` keeps its keys at column 4, and writing at the
    conventional column 2 there would break the whole block. Every changed
    rewrite passes through `_guard_claims_rewrite`, so this raises `_EditRefused`
    (nothing to write) rather than ever returning corrupting text.
    """
    target = normalize_id(target_id)
    target_disp = fmt_id_display(target)
    lines = text.splitlines()

    block = _find_claims_block(lines)
    if block is None:
        return text, False, False
    base_indent, spans = _claim_spans(lines, *block)
    span = _item_span_for(lines, block, spans, base_indent, claim_id)
    if span is None:
        return text, False, False
    start, end = span
    key_indent = claim_item_key_indent(lines[start:end], base_indent)
    dash_prefix = base_indent + '-' + ' ' * max(1, len(key_indent) - len(base_indent) - 1)

    dash_re = re.compile(r'^' + re.escape(base_indent) + r'-\s+' + re.escape(rel) + r':\s*(.*)$')
    key_re = re.compile(r'^' + re.escape(key_indent) + re.escape(rel) + r':\s*(.*)$')

    for idx in range(start, end):
        ln = lines[idx]
        m_dash = dash_re.match(ln)
        m_key = m_dash or key_re.match(ln)
        if not m_key:
            continue
        value_part, comment = _split_inline_comment(m_key.group(1))
        items = _parse_inline_list(value_part)
        if target in [normalize_id(x) for x in items]:
            return text, False, True
        items.append(target_disp)
        prefix = dash_prefix if m_dash else key_indent
        suffix = f'  {comment}' if comment else ''
        lines[idx] = f'{prefix}{rel}: [{", ".join(items)}]{suffix}'
        trailing = '\n' if text.endswith('\n') else ''
        return _guard_claims_rewrite('\n'.join(lines) + trailing, claim_id,
                                     before_text=text), True, False

    # No existing rel key - insert one after `status:`, else at end of item.
    status_idx = None
    for idx in range(start, end):
        if re.match(r'^' + re.escape(key_indent) + r'status:', lines[idx]) \
                or re.match(r'^' + re.escape(base_indent) + r'-\s+status:', lines[idx]):
            status_idx = idx
            break
    insert_at = (status_idx + 1) if status_idx is not None else end
    lines.insert(insert_at, f'{key_indent}{rel}: [{target_disp}]')
    trailing = '\n' if text.endswith('\n') else ''
    return _guard_claims_rewrite('\n'.join(lines) + trailing, claim_id,
                                 before_text=text), True, False


def _set_scalar_on_claim(text: str, claim_id: str, key: str, value: str,
                         after_key: str | None = None) -> tuple[str, bool]:
    """Set a single scalar key (e.g. `place: L-id`) on one claim item in place.

    A key the claim does not have yet is inserted after the item's own `id:`
    line - or, when `after_key` names a key the claim has, right after that
    line, so `reviewed:` follows `status:` and `reviewed_by:` follows
    `reviewed:`, the order `fha claim` writes (#304 review).

    The edit lands at the item's OWN key column (`claim_item_key_indent`), not
    an assumed base+2, so a claim written `-   value: …` (keys at column 4)
    stays valid. The rewrite passes through `_guard_claims_rewrite`, so this
    raises `_EditRefused` rather than ever returning text that would break the
    block's YAML.
    """
    lines = text.splitlines()
    block = _find_claims_block(lines)
    if block is None:
        return text, False
    base_indent, spans = _claim_spans(lines, *block)
    span = _item_span_for(lines, block, spans, base_indent, claim_id)
    if span is None:
        return text, False
    start, end = span
    key_indent = claim_item_key_indent(lines[start:end], base_indent)
    dash_prefix = base_indent + '-' + ' ' * max(1, len(key_indent) - len(base_indent) - 1)

    dash_re = re.compile(r'^' + re.escape(base_indent) + r'-\s+' + re.escape(key) + r':')
    key_re = re.compile(r'^' + re.escape(key_indent) + re.escape(key) + r':')
    for idx in range(start, end):
        if dash_re.match(lines[idx]):
            lines[idx] = f'{dash_prefix}{key}: {value}'
            break
        if key_re.match(lines[idx]):
            lines[idx] = f'{key_indent}{key}: {value}'
            break
    else:
        # Insert after the item's OWN id: line (never a shape-alike inside a
        # block scalar - landing there would split the human's quoted
        # evidence). The span was found via that same line, so it exists.
        own = _own_id_key_line(lines, start, end, base_indent)
        anchor_idx = own[0] if own is not None else start
        if after_key is not None:
            after_dash = re.compile(r'^' + re.escape(base_indent) + r'-\s+'
                                    + re.escape(after_key) + r':')
            after_re = re.compile(r'^' + re.escape(key_indent) + re.escape(after_key) + r':')
            for idx in range(start, end):
                if after_dash.match(lines[idx]) or after_re.match(lines[idx]):
                    anchor_idx = idx
                    break
        lines.insert(anchor_idx + 1, f'{key_indent}{key}: {value}')

    trailing = '\n' if text.endswith('\n') else ''
    expect = value if key == 'status' else None
    return _guard_claims_rewrite('\n'.join(lines) + trailing, claim_id,
                                 expect_status=expect, before_text=text), True


# Thin alias: `append_claim_to_source` moved to `_lib.py` (see its docstring)
# when `fha claim new` needed the exact same "mint a claim, append it to an
# existing source's block" step `run_confirm_cooccur` below already does.
# Kept as a module-level name here so `run_confirm_cooccur`'s call site, and
# any test calling `confirm._append_claim_to_source`, are unchanged.
_append_claim_to_source = append_claim_to_source


# ── Verb: confirm xref ──────────────────────────────────────────────────────────

def run_confirm_xref(
    archive_root: Path, *, claim_a: str, claim_b: str, relation: str, dry_run: bool = False,
) -> Result:
    """Write reciprocal corroborates/contradicts links between two claims.

    `data` is {'status', 'claim_a', 'claim_b', 'relation', 'question_spawned'}.
    The link is written on *both* claims (outgoing ↔ incoming symmetry), which
    may touch one or two source files. A contradiction also appends a templated
    open question naming both C-ids, so lint E009 is satisfied immediately.
    """
    result = Result(data={
        'status': None, 'claim_a': None, 'claim_b': None,
        'relation': relation, 'question_spawned': False,
    })

    for label, cid in (('first', claim_a), ('second', claim_b)):
        if not (is_valid_id(cid) and id_type_of(cid) == 'C'):
            return _fail(result, 'invalid-id',
                         f'The {label} argument {cid!r} is not a valid claim ID. '
                         'c-ids look like c-fd0000001a: a c, a dash, then 10 archive-alphabet '
                         'characters.')
    if relation not in XREF_RELATIONS:
        return _fail(result, 'invalid-relation',
                     f'{relation!r} is not a link type. Use one of: {", ".join(XREF_RELATIONS)}.')

    ca, cb = normalize_id(claim_a), normalize_id(claim_b)
    if ca == cb:
        return _fail(result, 'same-claim',
                     'A claim cannot link to itself - pass two different C-ids.')
    result.data['claim_a'] = fmt_id_display(ca)
    result.data['claim_b'] = fmt_id_display(cb)

    located = locate_claim_records(archive_root, [ca, cb])    # one scan for both (#225)
    path_a = located[ca][0] if ca in located else None
    path_b = located[cb][0] if cb in located else None
    for cid, path in ((ca, path_a), (cb, path_b)):
        if path is None:
            return _notfound(result,
                             f'No source record holds claim {fmt_id_display(cid)} under '
                             f'{archive_root / "sources"}.',
                             next_step='fha find ' + fmt_id_display(cid))

    # Group both directed edges by the file they land in (the pair may share a
    # source if a human links two claims in one record).
    edits: dict[Path, list[tuple[str, str]]] = {}
    edits.setdefault(path_a, []).append((ca, cb))
    edits.setdefault(path_b, []).append((cb, ca))

    previews: list[tuple[Path, str, str]] = []   # (path, before, after)
    already_all = True
    for path, pairs in edits.items():
        try:
            before = read_text_exact(path)
        except OSError as e:
            return _fail(result, 'failed', f'cannot read {path}: {e}')
        text = before
        for owner, target in pairs:
            # A refusal (unextendable link list, or a rewrite the pre-write
            # guard rejects) happens here in the planning pass, before any
            # file is written - so "nothing was written" is always true.
            try:
                text, changed, already = _add_link_to_claim(text, owner, relation, target)
            except _EditRefused as e:
                return _fail(result, 'refused',
                             f'{fmt_id_display(owner)} in {path}: {e} Nothing was written.')
            if not changed and not already:
                return _notfound(result,
                                 f'Found {fmt_id_display(owner)} in {path} but could not edit '
                                 'its claims block. Check the block by hand.')
            already_all = already_all and (already or not changed)
        if text != before:
            previews.append((path, before, text))

    if not previews:
        result.data['status'] = 'already'
        result.add('info',
                   f'{fmt_id_display(ca)} and {fmt_id_display(cb)} are already linked '
                   f'({relation}). Nothing to do.')
        return result

    rel_summary = f'{fmt_id_display(ca)} {relation} {fmt_id_display(cb)} (reciprocal)'

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would write {rel_summary}')
        for path, before, after in previews:
            for dline in difflib.unified_diff(
                before.splitlines(), after.splitlines(),
                fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
            ):
                result.add('info', dline)
        if relation == 'contradicts':
            result.add('info', '[dry-run] Would spawn an open question in notes/questions.md.')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    written: list[tuple[Path, str]] = []   # (path, pristine text) for rollback

    def _rollback_xref() -> None:
        # Restore every file written so far to its pristine text, so a failure
        # part-way through the reciprocal pair never leaves a one-sided link.
        for p, original in reversed(written):
            try:
                # The rollback must be at least as safe as the write it undoes.
                # A truncating restore turns a recoverable half-done pair into a
                # destroyed source record - the failure path doing more damage
                # than the failure.
                write_text_exact_atomic(p, original)
            except OSError:
                pass
        result.changed.clear()
        result.messages.clear()

    for path, before, after in previews:
        try:
            # Atomic so `written` stays truthful: a path only enters the
            # rollback list after its write landed whole, and a path that
            # raised was never touched at all. With a truncating writer the
            # failing file would be ruined and absent from the list, so the
            # rollback would restore everything except the one file that
            # needed it.
            write_text_exact_atomic(path, reapply_newline(after, before))
        except OSError as e:
            _rollback_xref()
            return _fail(result, 'failed',
                         f'cannot write {path}: {e}; rolled earlier link writes back. '
                         'Nothing was changed.')
        written.append((path, before))
        result.note_changed(path)
        result.add('info', f'Wrote {relation} link in {path.name}', path=path)

    if relation == 'contradicts':
        # A `contradicts:` link only satisfies E009 once a co-occurring open
        # question exists. If spawning it fails (no notes/ dir, unreadable or
        # unwritable questions.md, disk full), roll the source edits back so we
        # never leave dangling contradicts: links without their question.
        try:
            q_path = _spawn_contradiction_question(archive_root, ca, path_a, cb, path_b)
        except OSError as e:
            _rollback_xref()
            return _fail(result, 'failed',
                         'linked the sources but could not spawn the required '
                         f'contradiction question ({e}); rolled the link writes back. '
                         'Nothing was changed.')
        result.data['question_spawned'] = True
        result.note_changed(q_path)
        result.add('info', f'Spawned an open question in {q_path}', path=q_path)

    result.data['status'] = 'ok'
    result.add('info', f'Linked {rel_summary}.')
    result.add('info', 'Reminder: run `fha index` so the link enters the query surface.',
               next_step='fha index')
    return result


def _claim_value_by_id(path: Path, cid: str) -> str | None:
    """The `value:` text of claim `cid` inside the source record at `path`, or
    None when the file can't be read or the id isn't found there.

    A thin lookup, not a scan: the caller already knows which source holds
    this claim (`_lib.locate_claim_records` did that work), so this just
    re-reads that one file rather than re-scanning `sources/`.
    """
    try:
        claims = read_record(path).get('claims') or []
    except Exception:  # noqa: BLE001 - a bad record just yields no value text
        return None
    for claim in claims:
        if isinstance(claim, dict) and normalize_id(str(claim.get('id', ''))) == cid:
            # `value:` is required (SPEC §8.4), but a hand-edit in progress
            # can still blank the line - `str(claim.get('value', '')) or
            # None` looked like it handled that, but `str()` ran on the raw
            # `.get()` result before the `or`, so a blank line (YAML null)
            # became the literal text 'None' first and the `or None` never
            # fired (a non-empty string is truthy). `optional_scalar` checks
            # for None before any `str()` conversion, matching this
            # function's own documented "or None" contract.
            return optional_scalar(claim.get('value'))
    return None


def _spawn_contradiction_question(archive_root: Path, ca: str, path_a: Path,
                                   cb: str, path_b: Path) -> Path:
    """Append an `origin: tool` open question naming both C-ids (satisfies E009).

    Worded via the shared `_lib.contradiction_question_heading` - the same
    value:-quoting heading `fha lint --spawn-questions` writes for the
    identical situation (issue #55), so the two spawners can never drift back
    into disagreeing about what a good question heading looks like. `path_a`/
    `path_b` are the source records the caller already resolved for `ca`/`cb`
    (`_lib.locate_claim_records`), passed in rather than re-found so this
    doesn't re-scan `sources/` a second time. `refs:` carries both ids for
    tooling (`fha find --related`, `fha report`'s question section).
    """
    notes_dir = archive_root / 'notes'
    notes_dir.mkdir(parents=True, exist_ok=True)
    q_path = notes_dir / 'questions.md'
    existing = read_text_exact(q_path) if q_path.exists() else ''
    a_disp, b_disp = fmt_id_display(ca), fmt_id_display(cb)
    heading = contradiction_question_heading(
        ca, _claim_value_by_id(path_a, ca), cb, _claim_value_by_id(path_b, cb))
    block = (
        f'\n## Q: {heading}\n'
        f'- origin: tool\n- status: open\n- refs: [{a_disp}, {b_disp}]\n'
        f'- context:\n  - (tool, {_today()}) Confirmed via `fha confirm xref`; '
        'resolve which claim stands.\n'
    )
    # The question log is archive truth and this is an append to it, so the
    # whole existing file is rewritten: a torn write would drop every question
    # the human has ever logged in order to add one. Byte-faithful IO too, so
    # appending to a CRLF-authored log does not rewrite its every line.
    write_text_exact_atomic(q_path, reapply_newline(existing + block, existing))
    return q_path


# ── Verb: confirm cooccur (mint a relationship claim) ───────────────────────────

def _existing_pair_claim(source_path: Path, pa: str, pb: str, subtype: str) -> dict | None:
    """Find a live relationship claim in this source already covering the pair.

    This is what makes `confirm cooccur` idempotent: a `suggested` claim derives
    no `relationships` edge, so `fha cooccur` keeps re-proposing the pair and the
    same confirm is easy to run twice - each run used to mint a duplicate claim.
    A claim blocks a re-mint when it is `type: relationship` with the same
    `subtype`, its `persons` cover both P-ids (in either order), and its status
    is anything except `rejected`/`superseded` - a dead claim must NOT block a
    fresh confirm (a human who rejected one bad claim may later confirm the same
    pair for real). Returns the blocking claim dict, or None. An unparseable
    record yields None; the append path's pre-write guard judges it from there.

    `persons:` entries are read the way every other tool reads link fields
    (`link_field_refs` + `resolve_typed_ref`), because hand-written claims
    carry every taught form: bare `P-x`, quoted `"[[P-x]]"` / `"[[P-x|Sam]]"`,
    and the unquoted `[[P-x]]` that YAML parses into a nested list. Comparing
    `normalize_id(str(p))` raw made every wikilink-form claim invisible to
    this gate, so a re-confirm minted a duplicate. A plain-name entry
    (`"[[Sam Rivera]]"`) still cannot block without an alias map; that fails
    toward a duplicate the human can see, never a silently skipped mint.
    """
    try:
        claims = read_record(source_path).get('claims') or []
    except Exception:  # noqa: BLE001 - unreadable record cannot show a duplicate
        return None
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        if str(claim.get('type') or '').strip().lower() != 'relationship':
            continue
        if str(claim.get('subtype') or '').strip().lower() != subtype:
            continue
        if str(claim.get('status') or '').strip().lower() in ('rejected', 'superseded'):
            continue
        norm: set[str] = set()
        for ref in link_field_refs(claim.get('persons')):
            rid = resolve_typed_ref(ref, None, want='P')
            if rid:
                norm.add(rid)
        if pa in norm and pb in norm:
            return claim
    return None


def run_confirm_cooccur(
    archive_root: Path, *, person_a: str, person_b: str, source_id: str, subtype: str,
    accept: bool = False, reviewed: str | None = None, dry_run: bool = False,
) -> Result:
    """Mint a social `relationship` claim into the confirming source's record.

    `data` is {'status', 'claim_id', 'person_a', 'person_b', 'subtype',
    'source', 'source_id', 'claim_status'}. `source` is the record path (kept
    for backward compat); `source_id` is the canonical `S-…` id this confirm
    already knows from its `source_id` argument - the field a downstream
    reindexer (`fha serve`) reads to know which source to refresh. Minted
    `suggested` by default (the human's
    confirm proposes; accepting into a graph edge is the step-05 review). With
    `--accept` the claim is minted `accepted` and stamped `reviewed:` (today
    unless given), treating this confirm as the review - the only way it becomes
    a derived `relationships` edge on the next `fha index`.

    Idempotent, mirroring `confirm xref`'s `already` no-op: when the source
    already holds a live relationship claim for this pair + subtype (any status
    except rejected/superseded), the run reports status `already` - `claim_id`/
    `claim_status` then describe that existing claim - and writes nothing.
    """
    result = Result(data={
        'status': None, 'claim_id': None, 'person_a': None, 'person_b': None,
        'subtype': subtype, 'source': None, 'source_id': None, 'claim_status': None,
    })

    # --reviewed only stamps the review date onto an *accepted* claim; a
    # suggested claim is by definition unreviewed. Passing it without --accept
    # used to be a silent no-op (the date was validated then discarded), so
    # refuse the combination rather than quietly dropping a date the human typed.
    if reviewed is not None and not accept:
        return _fail(result, 'failed',
                     '--reviewed only takes effect with --accept (it stamps the review '
                     'date on the accepted claim). Add --accept, or drop --reviewed to '
                     'mint the claim as suggested.')

    for label, pid in (('first', person_a), ('second', person_b)):
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            return _fail(result, 'invalid-id',
                         f'The {label} argument {pid!r} is not a valid person ID. '
                         'p-ids look like p-de957bcda1.')
    pa, pb = normalize_id(person_a), normalize_id(person_b)
    if pa == pb:
        return _fail(result, 'same-person',
                     'A relationship needs two different people - pass two distinct P-ids.')
    # Both people must have an actual profile record before we mint a claim that
    # names them, else the write leaves an E005 missing-person reference behind.
    known_people = {normalize_id(x) for x in scan_person_record_ids(archive_root)}
    missing_people = [fmt_id_display(p) for p in (pa, pb) if p not in known_people]
    if missing_people:
        return _notfound(result,
                         'No person profile record for: ' + ', '.join(missing_people)
                         + '. Mint the person first (no claim written).',
                         next_step='fha find ' + missing_people[0])
    if subtype not in SOCIAL_SUBTYPES:
        return _fail(result, 'invalid-subtype',
                     f'{subtype!r} is not a social relationship subtype. '
                     f'Use one of: {", ".join(SOCIAL_SUBTYPES)}.')
    if not (is_valid_id(source_id) and id_type_of(source_id) == 'S'):
        return _fail(result, 'invalid-id',
                     f'--source {source_id!r} is not a valid source ID. s-ids look like s-fa1234567b.')

    result.data['person_a'] = fmt_id_display(pa)
    result.data['person_b'] = fmt_id_display(pb)

    source_path = _find_source_path_by_id(archive_root, source_id)
    if source_path is None:
        return _notfound(result,
                         f'No source record {fmt_id_display(source_id)} found under '
                         f'{archive_root / "sources"}.',
                         next_step='fha find ' + fmt_id_display(source_id))
    result.data['source'] = str(source_path)
    # Publish the canonical `S-…` id (path kept above for backward compat) so a
    # downstream reindexer reads one field. This confirm already validated the
    # `source_id` argument as an S-id, so the display form is authoritative -
    # no filename parse needed, unlike claim.py which had only the record path.
    result.data['source_id'] = fmt_id_display(normalize_id(source_id))

    # Idempotency gate: never mint a second claim for a pair + subtype this
    # source already covers with a live claim (see _existing_pair_claim).
    existing = _existing_pair_claim(source_path, pa, pb, subtype)
    if existing is not None:
        ex_id = str(existing.get('id') or '').strip()
        ex_disp = fmt_id_display(normalize_id(ex_id)) if is_valid_id(ex_id) else None
        ex_status = str(existing.get('status') or '').strip() or 'unknown'
        # Comparisons use the lowercased form (a hand-edited `Status: Suggested`
        # must behave like the canonical spelling); ex_status keeps the
        # author's casing for display.
        ex_status_norm = ex_status.lower()
        # --accept on a pair this source already covers with a still-suggested
        # claim (reviewed or not) PROMOTES that claim rather than silently
        # dropping the request: the human directed the accept (TOOLING §3b), and
        # minting a second claim would duplicate. A claim already accepted (or
        # disputed/rejected) is left alone - only forward moves out of suggested.
        if accept and ex_disp and read_claim_status(ex_status_norm) == 'suggested':
            if reviewed is not None:
                try:
                    datetime.date.fromisoformat(reviewed)
                except ValueError:
                    return _fail(result, 'failed',
                                 f'--reviewed {reviewed!r} is not a calendar date. Use '
                                 f'YYYY-MM-DD, e.g. {_today()}.')
            stamp = reviewed or _today()
            try:
                before = read_text_exact(source_path)
                after, _ok = _set_scalar_on_claim(before, ex_id, 'status', 'accepted')
                after, _ok = _set_scalar_on_claim(after, ex_id, 'reviewed', stamp,
                                                  after_key='status')
                after, _ok = _set_scalar_on_claim(after, ex_id, 'reviewed_by', 'human',
                                                  after_key='reviewed')
            except _EditRefused as e:
                return _fail(result, 'refused',
                             f'{ex_disp} in {source_path}: {e} Nothing was written.')
            result.data['claim_id'] = ex_disp
            result.data['claim_status'] = 'accepted'
            if dry_run:
                result.data['status'] = 'accepted'
                result.add('info',
                           f'[dry-run] Would accept the existing {subtype} claim '
                           f'{ex_disp} in {source_path.name} (reviewed {stamp}).')
                for dline in difflib.unified_diff(
                    before.splitlines(), after.splitlines(),
                    fromfile=f'{source_path} (before)', tofile=f'{source_path} (after)',
                    lineterm=''):
                    result.add('info', dline)
                result.add('info', '[dry-run] No file written.')
                return result
            try:
                # Atomic: the refusal below tells the human nothing was
                # written, and only a writer that leaves the source untouched
                # on failure makes that message true.
                write_text_exact_atomic(source_path, reapply_newline(after, before))
            except OSError as e:
                return _fail(result, 'failed', f'cannot write {source_path}: {e}')
            result.note_changed(source_path)
            result.data['status'] = 'accepted'
            result.add('info',
                       f'Accepted the existing {subtype} relationship claim {ex_disp} '
                       f'in {source_path.name} (reviewed {stamp}).', path=source_path)
            return result
        result.data['status'] = 'already'
        result.data['claim_id'] = ex_disp
        result.data['claim_status'] = ex_status
        result.add('info',
                   f'{fmt_id_display(pa)} and {fmt_id_display(pb)} already have a '
                   f'{subtype} relationship claim in {source_path.name} '
                   f'({ex_disp or "no id yet"}, status {ex_status}). Nothing to do.')
        if ex_status_norm == 'suggested' and ex_disp:
            result.add('info',
                       f'To accept it, review it with `fha claim {ex_disp} --status accepted`.',
                       next_step=f'fha claim {ex_disp} --status accepted')
        return result

    claim_status = 'accepted' if accept else 'suggested'
    result.data['claim_status'] = claim_status
    if accept and reviewed is None:
        reviewed = _today()
    elif reviewed is not None:
        try:
            datetime.date.fromisoformat(reviewed)
        except ValueError:
            return _fail(result, 'failed',
                         f'--reviewed {reviewed!r} is not a calendar date. Use YYYY-MM-DD, '
                         f'e.g. {_today()}.')

    cid = mint_ids('C', 1, archive_root)[0]
    result.data['claim_id'] = fmt_id_display(cid)
    item_lines = _relationship_claim_lines(
        cid, pa, pb, subtype, claim_status, reviewed,
        names=record_display_names(archive_root, [pa, pb]),
    )

    try:
        before = read_text_exact(source_path)
    except OSError as e:
        return _fail(result, 'failed', f'cannot read {source_path}: {e}')
    try:
        after, changed = _append_claim_to_source(before, item_lines)
    except _EditRefused as e:
        # The pre-write guard rejected the appended block (e.g. the existing
        # block is hand-indented and the templated item would break its YAML).
        return _fail(result, 'refused',
                     f'{fmt_id_display(cid)} in {source_path}: {e} Nothing was written.')
    if not changed:
        return _notfound(result,
                         f'{source_path} has no `## Claims` block to append to. '
                         'Add the block by hand, then retry.')

    summary = (f'{fmt_id_display(cid)}: {fmt_id_display(pa)} <-> {fmt_id_display(pb)} '
               f'({subtype}, {claim_status}) cited to {fmt_id_display(source_id)}')

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would mint {summary}')
        for dline in difflib.unified_diff(
            before.splitlines(), after.splitlines(),
            fromfile=f'{source_path} (before)', tofile=f'{source_path} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        # Atomic: this rewrites the whole source record to append one claim, so
        # a torn write would cost every other claim on it.
        write_text_exact_atomic(source_path, reapply_newline(after, before))
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {source_path}: {e}')

    result.data['status'] = 'ok'
    result.note_changed(source_path)
    result.add('info', f'Minted {summary}', path=source_path)
    if not accept:
        result.add('info',
                   'Minted as `suggested` - review it with '
                   f'`fha claim {fmt_id_display(cid)} --status accepted` to make it a graph edge.',
                   next_step=f'fha claim {fmt_id_display(cid)} --status accepted')
    result.add('info', 'Reminder: run `fha index` so the claim enters the query surface.',
               next_step='fha index')
    return result


def _relationship_claim_lines(
    cid: str, pa: str, pb: str, subtype: str, status: str, reviewed: str | None,
    names: dict[str, str] | None = None,
) -> list[str]:
    """Build the YAML lines for one minted social `relationship` claim.

    `roles:` is required for relationship claims (lint E015); a social tie is
    symmetric, so both people sit under one role named for the subtype. The
    derived `relationships` edge (index `_derive_relationships`) pairs every
    person in the claim for social subtypes, so this shape yields the reciprocal
    edge once the claim is accepted.
    """
    a_disp, b_disp = fmt_id_display(pa), fmt_id_display(pb)
    lines = [
        f'- value: "{a_disp} and {b_disp}: {subtype} (co-occurrence confirmed)"',
        f'  id: {fmt_id_display(cid)}',
        '  type: relationship',
        f'  subtype: {subtype}',
        # persons: names beside the IDs, one per line (SPEC §8.7); roles: bare.
        *link_list_lines('persons', [pa, pb], names, indent='  '),
        '  roles:',
        f'    {subtype}: [{a_disp}, {b_disp}]',
        f'  status: {status}',
    ]
    if status == 'accepted' and reviewed:
        # The human said yes to this tie at this prompt: record who decided
        # beside when (SPEC §8.4), exactly as `fha claim` does.
        lines.append(f'  reviewed: {reviewed}')
        lines.append('  reviewed_by: human')
    lines += [
        '  confidence: medium',
        '  information: secondary',
        '  evidence: indirect',
        '  notes: >',
        f'    Social tie ({subtype}) suggested by co-occurrence in shared sources and',
        '    confirmed by a human from this source.',
    ]
    return lines


# ── Verb: dismiss (cooccur tombstone) ───────────────────────────────────────────

def _dismiss_pair_arg(result: Result, person_a: str, person_b: str,
                      verb: str) -> tuple[str, str] | None:
    """Validate the two ids of a dismiss/undismiss call; None after a refusal."""
    for label, pid in (('first', person_a), ('second', person_b)):
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            _fail(result, 'invalid-id',
                  f'The {label} argument {pid!r} is not a valid person ID. '
                  'p-ids look like p-de957bcda1.')
            return None
    pa, pb = normalize_id(person_a), normalize_id(person_b)
    if pa == pb:
        _fail(result, 'same-person', f'Pass two different P-ids to {verb} a pair.')
        return None
    result.data['person_a'] = fmt_id_display(pa)
    result.data['person_b'] = fmt_id_display(pb)
    return pa, pb


def _not_same_list(data: dict) -> list:
    entries = data.get(NOT_SAME_PERSON_KEY)
    return entries if isinstance(entries, list) else []


def _raw_pairs(data: dict) -> list:
    """The `pairs` list exactly as written, so an entry he typed in another
    shape (a pair with a note beside it) is kept by every write."""
    entries = data.get('pairs')
    return list(entries) if isinstance(entries, list) else []


def _read_after_migration(archive_root: Path, dry_run: bool):
    """Read the dismissal file for a writer, after any legacy move.

    Returns `(data, (pairs, migrated))`, or `(None, problem)` when the current
    file cannot be read (checked first, so a damaged file is never moved over).
    The dict is read AFTER `load_cooccur_dismissed` has moved a legacy
    `.cache/` file's pairs in, so writing it back keeps them; reading it before
    would write the pre-move copy over the moved pairs. A dry run never moves,
    and writes nothing, so its dict may lack legacy pairs: `pairs` (the union)
    is what it counts from. A corrupt or unreadable legacy copy is still
    treated as absent, as it always has been.
    """
    data, problem = read_dismissed_file(archive_root)
    if data is None:
        return None, problem
    pairs, migrated = load_cooccur_dismissed(archive_root, migrate=not dry_run)
    if migrated:
        data, problem = read_dismissed_file(archive_root)
        if data is None:
            return None, problem
    return data, (pairs, migrated)


def _not_same_entry_key(entry: object) -> frozenset[str] | None:
    persons = entry.get('persons') if isinstance(entry, dict) else None
    if not (isinstance(persons, list) and len(persons) == 2):
        return None
    return frozenset(normalize_id(str(p)) for p in persons)


def run_dismiss(
    archive_root: Path, *, person_a: str, person_b: str,
    not_same_person: bool = False, dry_run: bool = False,
) -> Result:
    """Remember that two records are not connected, or are two different people.

    `data` is {'status', 'kind', 'person_a', 'person_b', 'total'}, `kind` being
    'not-connected' or 'not-same-person'. By default the pair goes into the
    `{"pairs": [[id, id], ...]}` list `fha cooccur` reads (lowercased ids,
    deduped by unordered pair), so the report stops proposing the connection.
    With `not_same_person` it goes into the dated `not_same_person` list
    instead, so the report stops listing the pair as a possible duplicate. The
    two lists are independent. Every other key in the file is written back
    untouched, and a file that cannot be read is refused rather than replaced,
    because it holds decisions only the human could make.

    The tombstone moved out of `.cache/` in #48: a `.cache/` wipe must never
    be able to forget these decisions. Existing pairs are loaded through
    `_lib.load_cooccur_dismissed(archive_root, migrate=not dry_run)`, which
    also carries an older archive's `.cache/cooccur_dismissed.json` forward
    to the new location - `migrate=False` on a dry run so a preview still
    reports accurate counts without writing anything (a dry run must write
    NOTHING, migration included). When that carry-forward actually happens,
    it is reported (`result.changed` + an info message) regardless of what
    this call's own answer turns out to be - including the `already`
    no-op below, so a legacy file quietly disappearing is never a surprise.
    """
    kind = 'not-same-person' if not_same_person else 'not-connected'
    result = Result(data={'status': None, 'kind': kind, 'person_a': None,
                          'person_b': None, 'total': 0})
    ids = _dismiss_pair_arg(result, person_a, person_b, 'dismiss')
    if ids is None:
        return result
    pa, pb = ids
    da, db = fmt_id_display(pa), fmt_id_display(pb)

    new_path, old_path = cooccur_dismissed_paths(archive_root)
    data, state = _read_after_migration(archive_root, dry_run)
    if data is None:
        return _fail(result, 'unreadable', str(state))
    pairs, migrated = state
    seen = {frozenset(pair) for pair in pairs}

    # `migrated` is true the moment `load_cooccur_dismissed` above physically
    # moved a legacy file, regardless of what this call goes on to do with
    # the pair it was asked about - an "already dismissed" no-op still
    # performs (and must still report) that housekeeping move, so the human
    # is never left wondering why `.cache/cooccur_dismissed.json` vanished.
    migration_note = (
        'Also moved this archive\'s earlier dismissed pairs to their new, '
        f'permanent home ({new_path.relative_to(archive_root).as_posix()}) - '
        'a one-time tidy-up, nothing to do on your end.'
    )

    key = frozenset((pa, pb))
    if not_same_person:
        noted = load_not_same_person(archive_root)
        already = key in noted
        since = noted.get(key)
        total = len(noted) + (0 if already else 1)
        already_text = (
            f'{da} and {db} are already noted as two different people'
            + (f' (since {since})' if since else '') + '. Nothing to do.')
        dry_text = (f'[dry-run] Would note {da} and {db} as two different people '
                    f'({total} pair(s) noted in all). No file written.')
        done_text = (f'Noted: {da} and {db} are two different people. fha report will '
                     'stop listing them as a possible duplicate. '
                     + to_undo(f'{fha_launcher()} confirm undismiss {da} {db} --not-same-person'))
    else:
        already = key in seen
        total = len(pairs) + (0 if already else 1)
        already_text = f'{da} <-> {db} is already dismissed. Nothing to do.'
        dry_text = (f'[dry-run] Would dismiss {da} <-> {db} '
                    f'({total} pair(s) total). No file written.')
        done_text = (f'Dismissed {da} <-> {db}. `fha cooccur` will no longer propose '
                     f'this pair. ' + to_undo(f'{fha_launcher()} confirm undismiss {da} {db}'))
    result.data['total'] = total

    if already:
        result.data['status'] = 'already'
        if migrated:
            result.note_changed(new_path)
            result.note_changed(old_path)
            result.add('info', migration_note)
        result.add('info', already_text)
        return result

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', dry_text)
        return result

    if not_same_person:
        data[NOT_SAME_PERSON_KEY] = _not_same_list(data) + [
            {'persons': [pa, pb], 'date': _today()}]
    else:
        data['pairs'] = _raw_pairs(data) + [[pa, pb]]
    try:
        write_dismissed_file(archive_root, data)
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {new_path}: {e}')

    result.data['status'] = 'ok'
    result.note_changed(new_path)
    if migrated:
        result.note_changed(old_path)
        result.add('info', migration_note)
    result.add('info', done_text, path=new_path)
    return result


def run_undismiss(
    archive_root: Path, *, person_a: str, person_b: str,
    not_same_person: bool = False, dry_run: bool = False,
) -> Result:
    """Take a remembered pair back out, so the report may suggest it again.

    `data` is {'status', 'kind', 'person_a', 'person_b'}. Removes every copy of
    the unordered pair from the chosen list only, and writes the rest of the
    file back unchanged. A pair that sits only in the other list is not
    touched: the message gives the exact command for that list. A pair that
    exists only in an archive's legacy `.cache/` file is found too (the move
    to `notes/` happens first, as for `dismiss`).
    """
    kind = 'not-same-person' if not_same_person else 'not-connected'
    result = Result(data={'status': None, 'kind': kind, 'person_a': None,
                          'person_b': None})
    ids = _dismiss_pair_arg(result, person_a, person_b, 'undo')
    if ids is None:
        return result
    pa, pb = ids
    da, db = fmt_id_display(pa), fmt_id_display(pb)
    key = frozenset((pa, pb))

    new_path, old_path = cooccur_dismissed_paths(archive_root)
    data, state = _read_after_migration(archive_root, dry_run)
    if data is None:
        return _fail(result, 'unreadable', str(state))
    pairs, migrated = state
    in_pairs = key in {frozenset(p) for p in pairs}
    in_not_same = key in load_not_same_person(archive_root)

    if not (in_not_same if not_same_person else in_pairs):
        if migrated:
            result.note_changed(new_path)
            result.note_changed(old_path)
        if not_same_person and in_pairs:
            text = (f'{da} and {db} are not noted as two different people. They are in '
                    'the list of pairs you asked to stop suggesting as a connection; '
                    f'to undo that, run: {fha_launcher()} confirm undismiss {da} {db}')
        elif in_not_same:
            text = (f'{da} and {db} are not in the list of pairs you asked to stop '
                    'suggesting. They are noted as two different people; to undo '
                    f'that, run: {fha_launcher()} confirm undismiss {da} {db} --not-same-person')
        else:
            text = (f'{da} and {db} are not remembered in either list. Run '
                    'fha confirm undismiss --list to see what is.')
        return _notfound(result, text)

    if not_same_person:
        data[NOT_SAME_PERSON_KEY] = [
            e for e in _not_same_list(data) if _not_same_entry_key(e) != key]
        done = (f'{da} and {db} may be listed again as a possible duplicate '
                '(fha report section 4b).')
    else:
        data['pairs'] = [p for p in _raw_pairs(data) if dismissed_pair_key(p) != key]
        done = (f'{da} and {db} may be suggested again as a possible connection '
                '(fha report section 8).')

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would take the pair back out: {done} No file written.')
        return result
    try:
        write_dismissed_file(archive_root, data)
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {new_path}: {e}')
    result.data['status'] = 'ok'
    result.note_changed(new_path)
    if migrated:
        result.note_changed(old_path)
    result.add('info', done, path=new_path)
    return result


def run_list_dismissed(archive_root: Path) -> Result:
    """Everything the archive remembers about pairs, with the command to undo each.

    Read-only: it never moves a legacy file. `data` is {'not_connected': [...],
    'not_same_person': [...]}, each entry carrying both ids and names (the id
    again when no index is built yet), the second list also the date. A damaged
    file is a warning here, not a refusal: this is a read.
    """
    result = Result(data={'not_connected': [], 'not_same_person': []})
    _data, problem = read_dismissed_file(archive_root)
    if problem is not None:
        result.add('warning', problem.replace(
            'so nothing was written. ', 'so it cannot be listed. ', 1))
        result.exit_code = EXIT_WARNINGS
    pairs, _ = load_cooccur_dismissed(archive_root, migrate=False)
    noted = load_not_same_person(archive_root)

    names: dict[str, str] = {}
    paired = {normalize_id(pid) for pair in (*pairs, *noted) for pid in pair}
    # Names are a nicety: a missing or stale index must not print its own
    # warning into a plain listing, the id stands in.
    conn = None
    if paired:
        with contextlib.redirect_stderr(io.StringIO()):
            conn = open_index_db(archive_root, ('persons',), strict=False)
    if conn is not None:
        try:
            for pid, name in conn.execute(
                    'SELECT id, name FROM persons WHERE id IN (SELECT value FROM json_each(?))',
                    (json.dumps(sorted(paired)),)):
                names[normalize_id(pid)] = str(name or '')
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    def entry(a: str, b: str) -> dict:
        a, b = sorted((a, b))
        return {'person_a': fmt_id_display(a), 'person_b': fmt_id_display(b),
                'name_a': names.get(a) or fmt_id_display(a),
                'name_b': names.get(b) or fmt_id_display(b)}

    seen: set[frozenset[str]] = set()
    for a, b in pairs:
        if frozenset((a, b)) not in seen:
            seen.add(frozenset((a, b)))
            result.data['not_connected'].append(entry(a, b))
    for pair, date in noted.items():
        a, b = tuple(pair)
        result.data['not_same_person'].append(dict(entry(a, b), date=date))
    result.data['not_connected'].sort(key=lambda e: (e['name_a'], e['name_b']))
    result.data['not_same_person'].sort(key=lambda e: (e['name_a'], e['name_b']))

    if not result.data['not_connected'] and not result.data['not_same_person']:
        result.add('info', 'Nothing is remembered yet: no pair has been dismissed.')
        return result

    def lines(items: list[dict], flag: str, dated: bool) -> list[str]:
        out = []
        for e in items:
            when = ''
            if dated:
                when = f', noted {e["date"]}' if e.get('date') else ', noted (date unknown)'
            out.append(f'  {e["name_a"]} ({e["person_a"]}) and {e["name_b"]} '
                       f'({e["person_b"]}){when}')
            out.append(f'    undo: fha confirm undismiss {e["person_a"]} {e["person_b"]}{flag}')
        return out

    nc, ns = result.data['not_connected'], result.data['not_same_person']
    if nc:
        result.add('info', '\n'.join(
            [f'Pairs you said are not connected (fha report section 8 skips them): {len(nc)}']
            + lines(nc, '', False)))
    if ns:
        result.add('info', '\n'.join(
            [f'Pairs you said are two different people (fha report section 4b skips them): '
             f'{len(ns)}'] + lines(ns, ' --not-same-person', True)))
    return result


# ── Verb: confirm place (register/merge a place-text cluster) ────────────────────

def run_confirm_place(
    archive_root: Path, *, claim_ids: list[str], name: str | None = None,
    hierarchy: str | None = None, into: str | None = None, keep_spelling: bool = False,
    dry_run: bool = False,
) -> Result:
    """Register a place-text cluster into the registry and relink its claims.

    A `hierarchy` naming a county or country the archive already writes
    another way (`_other_spellings`) is refused with both commands: the
    archive's spelling, or the one typed with `keep_spelling`. He chooses;
    nothing is respelled for him.

    `data` is {'status', 'place_id', 'name', 'into', 'relinked', 'missing'}.
    With `--into L-id` the named claims are relinked to an existing place; else a
    new `L-id` is minted and a place block appended to `places/places.yaml`.
    Both halves run (registry write + claim relink) so the cluster stops
    surfacing as an unlinked `fha places candidates` group (the symmetric write).
    """
    result = Result(data={
        'status': None, 'place_id': None, 'name': name, 'into': None,
        'relinked': [], 'missing': [],
    })

    if not claim_ids:
        return _fail(result, 'failed', 'Pass at least one claim C-id to relink to the place.')
    norm_claims: list[str] = []
    for cid in claim_ids:
        if not (is_valid_id(cid) and id_type_of(cid) == 'C'):
            return _fail(result, 'invalid-id',
                         f'{cid!r} is not a valid claim ID. c-ids look like c-fd0000001a.')
        norm_claims.append(normalize_id(cid))

    # --into (relink to an existing place) and --name/--hierarchy (mint a new
    # one) are mutually exclusive; accepting both silently took the --into branch
    # and dropped the requested name, relinking to the wrong place.
    if into is not None and (name or hierarchy):
        return _fail(result, 'failed',
                     'Pass either --into (relink to an existing place) or '
                     '--name/--hierarchy (mint a new one), not both.')

    if into is not None:
        if not (is_valid_id(into) and id_type_of(into) == 'L'):
            return _fail(result, 'invalid-id',
                         f'--into {into!r} is not a valid place ID. l-ids look like l-7c1a9f4e22.')
        place_id = normalize_id(into)
        if not _place_exists(archive_root, place_id):
            return _notfound(result,
                             f'No place {fmt_id_display(place_id)} in places/places.yaml. '
                             'Drop --into to mint a new place instead.')
        result.data['into'] = fmt_id_display(place_id)
    else:
        if not (name and name.strip()):
            return _fail(result, 'failed',
                         'Pass --name to mint a new place, or --into L-id to merge into an existing one.')
        place_id = normalize_id(mint_ids('L', 1, archive_root)[0])
    result.data['place_id'] = fmt_id_display(place_id)
    place_disp = fmt_id_display(place_id)

    # Locate each claim's source up front so a missing one is reported, not half-written.
    claim_paths: dict[str, Path] = {}
    located = locate_claim_records(archive_root, list(norm_claims))   # one scan (#225)
    for cid in norm_claims:
        if cid not in located:
            result.data['missing'].append(fmt_id_display(cid))
        else:
            claim_paths[cid] = located[cid][0]
    if result.data['missing']:
        return _notfound(result,
                         'These claims were not found in any source record: '
                         + ', '.join(result.data['missing'])
                         + '. Fix the C-ids and retry (no changes written).')

    if into is None and hierarchy and not keep_spelling:
        offers = _other_spellings(archive_root, name, hierarchy)
        if offers:
            parts = [' '.join(p.split()) for p in hierarchy.split(',') if p.strip()]
            # Level by level: the place's own name may be the same word.
            for level, _typed, kept, _n in offers:
                parts[-1 - level] = kept
            command = (f'{fha_launcher()} confirm place {" ".join(map(fmt_id_display, norm_claims))} '
                       f'--name {shell_quote(name)} --hierarchy ')
            return _fail(result, 'other-spelling', '\n'.join([
                *(f'You wrote "{typed}". The archive already writes that place "{kept}" '
                  f'({n} place{"" if n == 1 else "s"}).' for _level, typed, kept, n in offers),
                'Nothing was written. To use the spelling already in the archive:',
                '  ' + command + shell_quote(', '.join(parts)),
                'To keep yours:',
                '  ' + command + shell_quote(hierarchy) + ' --keep-spelling']))

    places_yaml = archive_root / 'places' / 'places.yaml'
    new_block_lines = _place_block_lines(place_id, name, hierarchy) if into is None else None
    if into is None:
        # A registry that cannot take an entry at its end (one already
        # unreadable, or written as `[]`) is refused before the preview.
        try:
            before = read_text_exact(places_yaml) if places_yaml.exists() else ''
        except OSError as e:
            return _fail(result, 'failed', f'cannot read {places_yaml}: {e}')
        block_text = '\n'.join(new_block_lines) + '\n'
        problem = places_registry_edit_problem(
            before, before + ('' if not before or before.endswith('\n') else '\n') + block_text,
            added=block_text)
        if problem:
            return _fail(result, 'refused', problem)

    # Plan every edit before writing so a failure leaves nothing half-done.
    # Several claims can live in the same source file; chain each edit onto the
    # accumulated text (not the pristine original) so two C-ids in one record
    # both survive. Building each preview from the original would make the last
    # write for that path clobber the earlier relinks while still reporting
    # every C-id as relinked.
    file_originals: dict[Path, str] = {}     # path -> pristine text (for rollback)
    file_edits: dict[Path, str] = {}         # path -> text after all its claims
    for cid, path in claim_paths.items():
        before = file_edits.get(path)
        if before is None:
            try:
                before = read_text_exact(path)
            except OSError as e:
                return _fail(result, 'failed', f'cannot read {path}: {e}')
            file_originals[path] = before
        try:
            after, changed = _set_scalar_on_claim(before, cid, 'place', place_disp)
        except _EditRefused as e:
            # Raised in the planning pass, before the registry or any source
            # file is written - refusing here leaves the archive untouched.
            return _fail(result, 'refused',
                         f'{fmt_id_display(cid)} in {path}: {e} Nothing was written.')
        if not changed:
            return _notfound(result,
                             f'Found {fmt_id_display(cid)} but could not edit its claims block '
                             f'in {path}. Check the block by hand.')
        file_edits[path] = after

    if dry_run:
        result.data['status'] = 'ok'
        if into is None:
            result.add('info', f'[dry-run] Would register place {place_disp} ({name}) in places.yaml.')
            for ln in new_block_lines:
                result.add('info', '  ' + ln)
            result.add('info', '[dry-run] Once it is registered, `fha places geocode --place` '
                               'with its new id fills in its coordinates from GeoNames.')
        else:
            result.add('info', f'[dry-run] Would relink claims to existing place {place_disp}.')
        for cid, path in claim_paths.items():
            result.add('info', f'[dry-run] Would set place: {place_disp} on {fmt_id_display(cid)} in {path.name}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    # Apply every planned write, rolling back on the first failure so the
    # cluster is either fully relinked or left untouched - no new place stranded
    # with only some of its claims relinked. We restore in reverse: source files
    # to their pristine text, then the place registry to its prior state (or
    # remove it if this run created it).
    places_existed = places_yaml.exists()
    places_prior: str | None = None
    written_files: list[Path] = []

    def _rollback() -> None:
        # Restores go through the atomic writer for the same reason the writes
        # do: a rollback that dies partway would destroy the record it was
        # trying to rescue, and this path only ever runs when something has
        # already gone wrong.
        for p in reversed(written_files):
            try:
                write_text_exact_atomic(p, file_originals[p])
            except OSError:
                pass
        if into is None:
            try:
                if places_existed:
                    write_text_exact_atomic(places_yaml, places_prior or '')
                elif places_yaml.exists():
                    places_yaml.unlink()
            except OSError:
                pass

    # 1. Registry write (new place only).
    if into is None:
        try:
            places_prior = read_text_exact(places_yaml) if places_existed else None
            existing = places_prior or ''
            sep = '' if (not existing or existing.endswith('\n')) else '\n'
            places_yaml.parent.mkdir(parents=True, exist_ok=True)
            # The registry for every place in the archive, rewritten whole to
            # append one block - atomic, or one bad write costs all of them.
            new_registry = existing + sep + '\n'.join(new_block_lines) + '\n'
            write_text_exact_atomic(
                places_yaml, reapply_newline(new_registry, existing))
        except OSError as e:
            return _fail(result, 'failed', f'cannot write {places_yaml}: {e}')

    # 2. Relink claims - one write per source file (all of a file's claims are
    #    already folded into file_edits[path]).
    for path, after in file_edits.items():
        try:
            # Atomic keeps `written_files` honest: a path is appended only after
            # its bytes landed whole, so the rollback list and what is actually
            # on disk cannot disagree.
            write_text_exact_atomic(
                path, reapply_newline(after, file_originals[path]))
        except OSError as e:
            _rollback()
            return _fail(result, 'failed', f'cannot write {path}: {e}')
        written_files.append(path)

    # All writes landed - now it is safe to record what changed.
    if into is None:
        result.note_changed(places_yaml)
        result.add('info', f'Registered place {place_disp} ({name}) in {places_yaml.name}', path=places_yaml)
    for path in file_edits:
        result.note_changed(path)
    for cid in claim_paths:
        result.data['relinked'].append(fmt_id_display(cid))

    result.data['status'] = 'ok'
    result.add('info',
               f'Relinked {len(result.data["relinked"])} claim(s) to {place_disp}: '
               + ', '.join(result.data['relinked']))
    if into is None:
        # The new place has no coordinates yet. Geocoding stays its own
        # command rather than part of this write, so inferred coordinates
        # still go through geocode's table and yes (AGENTS.md: never written
        # unconfirmed). Geocode reads the index, so `fha index` comes first.
        result.add('info',
                   f'Next: run `fha index`, then `fha places geocode --place {place_disp}` '
                   'to fill in its coordinates from GeoNames (it shows the match and '
                   'asks before writing).',
                   next_step='fha index')
    else:
        result.add('info', 'Reminder: run `fha index` so the place link enters the query surface.',
                   next_step='fha index')
    return result


def _other_spellings(archive_root: Path, name: str, hierarchy: str) -> list[tuple[int, str, str, int]]:
    """The levels of a new place's hierarchy that the archive writes another
    way (`_lib.PlaceLevels.offers`). Asked
    only when the GeoNames data `fha places geocode` saves is there, which is
    what knows that two names are one county; nothing is downloaded."""
    rows, _error = read_places_registry(archive_root)
    with PlaceLevels(rows, archive_root / '.cache' / 'geonames' / 'gazetteer.sqlite') as levels:
        return levels.offers(name, hierarchy) if levels.has_gazetteer else []


def _place_exists(archive_root: Path, place_id: str) -> bool:
    """Whether `place_id` already appears as a `- id:` entry in places.yaml."""
    places_yaml = archive_root / 'places' / 'places.yaml'
    if not places_yaml.exists():
        return False
    target = normalize_id(place_id)
    id_re = re.compile(r'^\s*-\s+id:\s*(L-[0-9a-hjkmnp-tv-z]{10})\b', re.I)
    # utf-8-sig: a file saved with a byte-order mark carries it before the
    # first entry, which would hide that place's id from the pattern.
    for line in places_yaml.read_text(encoding='utf-8-sig').splitlines():
        m = id_re.match(line)
        if m and normalize_id(m.group(1)) == target:
            return True
    return False


def _place_block_lines(place_id: str, name: str, hierarchy: str | None) -> list[str]:
    """Build a minimal new place record for places.yaml (no coords: `fha places
    geocode` fills them in afterwards, behind its own yes).

    No `notes:`: SPEC §15 writes notes only when there is something to say
    about the place, so a new place carries none (place-research or
    `fha places note` adds real ones)."""
    lines = [
        f'- id: {fmt_id_display(place_id)}',
        f'  name: {_yaml_inline(name.strip())}',
    ]
    if hierarchy and hierarchy.strip():
        lines.append(f'  hierarchy: {_yaml_inline(hierarchy.strip())}')
    return lines


# ── Verb: discovery (append to the research-wins log) ────────────────────────────

# ── Verb: confirm event (promote or dismiss a report candidate) ─────────────────

def run_confirm_event(
    archive_root: Path, *, candidate: str, title: str | None = None,
    kind: str | None = None, subjects: str | None = None, date: str | None = None,
    place: str | None = None, dismiss: bool = False, undismiss: bool = False,
    dry_run: bool = False,
) -> Result:
    """Say yes or no to one of the report's event candidates (TOOLING §3e).

    `candidate` is the key the report prints: a claim code for one accepted
    event claim, or an exact day for a day several sources share. Promoting
    writes the event file through `_lib.write_new_event`, the engine behind
    `fha event new`, with the candidate's claims (and so their people and
    sources), its date and its place unless `--date`/`--place` say otherwise.
    `--title` and `--subjects` are always the owner's to give: whose event it
    is decides who may see it (SPEC §21a), so no default is guessed.
    `--kind` defaults to the event claim's subtype. The candidate is read
    from the index (`fha report` built it); the claims are checked against
    the files before anything is written.

    `dismiss` records the key in `notes/cooccur_dismissed.json` under
    `not_events` so the report stops offering it; `undismiss` takes it back.
    `data` is {'status', 'candidate', 'event_id', 'path'}.
    """
    result = Result(data={'status': None, 'candidate': None, 'event_id': None, 'path': None})
    key = event_candidate_key(candidate)
    if key is None:
        return _fail(result, 'invalid-id',
                     f'{candidate!r} is not an event candidate. A candidate is a claim code '
                     '(c-60730c8524) or a day (1871-02-15), as `fha report` prints it.')
    result.data['candidate'] = key
    if dismiss and undismiss:
        return _fail(result, 'failed', 'Pass --dismiss or --undismiss, not both.')
    if dismiss or undismiss:
        return _event_dismissal(archive_root, key, result, undo=undismiss, dry_run=dry_run)

    if not (title and str(title).strip()):
        return _fail(result, 'failed',
                     f'Give the event a name with --title, for example: fha confirm event '
                     f'{key} --title "Hartley-Cole wedding" --kind wedding --subjects '
                     'p-…,p-…. Nothing was written.')
    if subjects is None or not str(subjects).strip():
        return _fail(result, 'failed',
                     'Say whose event it is with --subjects p-…,p-…, or --subjects none for a '
                     'group event that belongs to everyone there. It decides who may see '
                     'the event on a shared site. Nothing was written.')

    with contextlib.redirect_stderr(io.StringIO()):
        conn = open_index_db(archive_root, ('claims', 'claim_persons', 'event_claims'))
    if conn is None:
        return _fail(result, 'failed',
                     'The index is missing or out of date, so the candidate cannot be read. '
                     'Run `fha index` (or `fha report`), then try again.')
    try:
        found = next((c for c in event_candidates(conn) if c['key'] == key), None)
    finally:
        conn.close()
    if found is None:
        return _notfound(
            result,
            f'{key} is not an event candidate now: its claims may already be on an event, '
            'or the records no longer name enough people. Run `fha report` to see the '
            'current list, or start one by hand with `fha event new`. Nothing was written.',
            next_step='fha report --section event-candidates')

    written = write_new_event(
        archive_root, title=title, kind=kind or found['subtype'] or '', subjects=subjects,
        date=date or found['date'], place=place or found['place_id'],
        claims=found['claims'], dry_run=dry_run)
    written.data['candidate'] = key
    if written.data.get('status') == 'ok' and key in load_not_events(archive_root):
        written.add('info', f'You had set {key} aside earlier; it is an event now. '
                    f'`fha confirm event {key} --undismiss` tidies the note away.')
    return written


def _event_dismissal(archive_root: Path, key: str, result: Result, *, undo: bool,
                     dry_run: bool) -> Result:
    """Write or take back one `not_events` entry; every other key survives."""
    data, problem = read_dismissed_file(archive_root)
    if data is None:
        return _fail(result, 'unreadable', str(problem))
    path = cooccur_dismissed_paths(archive_root)[0]
    entries = data.get(NOT_AN_EVENT_KEY)
    entries = list(entries) if isinstance(entries, list) else []
    present = key in load_not_events(archive_root)
    if undo:
        if not present:
            return _notfound(result, f'{key} is not in the list of candidates you set aside. '
                             'Nothing to do.')
        data[NOT_AN_EVENT_KEY] = [
            e for e in entries
            if not (isinstance(e, dict) and event_candidate_key(e.get('candidate')) == key)]
        done = f'{key} may be offered again as an event candidate (fha report section 6c).'
    else:
        if present:
            result.data['status'] = 'already'
            result.add('info', f'{key} is already set aside as not one event. Nothing to do.')
            return result
        data[NOT_AN_EVENT_KEY] = entries + [{'candidate': key, 'date': _today()}]
        done = (f'Set aside {key}: fha report will stop offering it as an event. '
                + to_undo(f'{fha_launcher()} confirm event {key} --undismiss'))
    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would write {path.name}: {done} No file written.')
        return result
    try:
        write_dismissed_file(archive_root, data)
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {path}: {e}')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', done, path=path)
    return result


def _discovery_ref_tokens(
    archive_root: Path, refs: list[str] | None, result: Result,
) -> tuple[list[str], Result | None]:
    """Check `refs` as archive IDs that name something, and return the
    `[S-…]` tokens to write after an entry, or a failed `result`."""
    ref_tokens: list[str] = []
    norm_refs: list[str] = []
    for ref in (refs or []):
        if not is_valid_id(ref):
            return [], _fail(result, 'invalid-id',
                             f'{ref!r} is not a valid archive ID. Refs are s-/p-/c-/l-/h- ids, '
                             'e.g. s-fa1234567b or p-de957bcda1.')
        norm_refs.append(normalize_id(ref))
        ref_tokens.append(f'[{fmt_id_display(normalize_id(ref))}]')

    # A syntactically valid but mistyped ref (e.g. S-0000000000) would land an
    # E004 orphan reference in the log, so verify each ref names something that
    # actually exists in the archive before appending. Every record carries its
    # own id, so an id that stands in no file is certainly an orphan.
    known_ids = ids_in_use(archive_root, norm_refs)
    missing_refs = [fmt_id_display(r) for r in norm_refs if r.lower() not in known_ids]
    if missing_refs:
        return [], _notfound(result,
                             'These refs name nothing in the archive: '
                             + ', '.join(missing_refs)
                             + '. Fix the IDs and retry (nothing written).')
    return ref_tokens, None


def run_add_discovery(
    archive_root: Path, *, text: str, refs: list[str] | None = None, dry_run: bool = False,
    date: str | None = None,
) -> Result:
    """Append a dated entry (with `[S-]`/`[P-]` refs) to `notes/discoveries.md`.

    `data` is {'status', 'entry'}. The entry is `- YYYY-MM-DD: <text> [refs]`,
    appended to the durable log `fha report` §0 leads with. Refs are validated as
    archive IDs and rendered as `[S-…]`/`[P-…]` tokens. `date` (`YYYY-MM-DD`)
    stands in for today: how a removed entry goes back exactly as it was.
    """
    result = Result(data={'status': None, 'entry': None})

    text = (text or '').strip()
    if not text:
        return _fail(result, 'failed', 'Pass the discovery text (what was found).')
    if date is not None:
        try:
            datetime.date.fromisoformat(str(date))
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', str(date)):
                raise ValueError(date)
        except ValueError:
            return _fail(result, 'failed',
                         f'{date!r} is not a day. Write it like 2026-07-03. Nothing was written.')

    ref_tokens, failed = _discovery_ref_tokens(archive_root, refs, result)
    if failed is not None:
        return failed

    suffix = (' ' + ' '.join(ref_tokens)) if ref_tokens else ''
    entry = f'- {date or _today()}: {text}{suffix}'
    # A link in the text is written in the archive's link form (SPEC §18).
    entry = convert_written_links('', entry, link_writer(archive_root))
    result.data['entry'] = entry

    path = archive_root / 'notes' / 'discoveries.md'

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would append to notes/discoveries.md:\n{entry}')
        result.add('info', '[dry-run] No file written.')
        return result

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = read_text_exact(path) if path.exists() else '# Discoveries Log\n'
        sep = '' if existing.endswith('\n') else '\n'
        # Appending one line rewrites the whole log, so the write is atomic:
        # a torn one would trade every recorded discovery for the new one.
        write_text_exact_atomic(
            path, reapply_newline(existing + sep + entry + '\n', existing))
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {path}: {e}')

    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', f'Appended discovery to {path.name}: {entry}', path=path)
    return result


# The entry lines of the log: a bullet at the left edge, with any indented lines
# under it. `##` sections (the site reads those too) are not numbered here.
_DISCOVERY_DATE_RE = re.compile(r'^- (\d{4}-\d{2}-\d{2}): ')
# The links an entry ends with (`[[p-…]]` or `[P-…]`), kept when only the words change.
_DISCOVERY_TRAIL_RE = re.compile(
    r'(?:[ \t]+(?:\[\[[^\[\]]+\]\]|\[[A-Za-z]-[0-9A-Za-z]{10}\]))+[ \t]*$')


def _discovery_layout(lines: list[str]) -> tuple[list[tuple[int, int]], list[str]]:
    """(entries, problems) of the log. An entry is a line that starts with
    `- ` at column 0 plus the lines right under it that are indented two
    spaces or more, with no blank line between. A single `# ` title and blank
    lines are fine. Anything else (a `<!--` line, a `##` heading, a `* ` or
    indented bullet, an unindented continuation, an indented paragraph after
    a blank line) is left out of the entries and named in `problems`, because
    an edit or removal around it could take a private fence or heading with
    it. The edit verbs refuse while there are any."""
    entries: list[list[int]] = []
    problems: list[str] = []
    open_entry = False
    seen_text = False
    for i, raw in enumerate(lines):
        ln = raw.rstrip('\r')
        if not ln.strip():
            open_entry = False
            continue
        if '<!--' in ln or '-->' in ln:
            # A private fence, a draft marker or a comment, anywhere on the line:
            # removing or rewording the entry around it could drop one half.
            problems.append(f'line {i + 1} has a comment or marker ({ln.strip()[:40]})')
            open_entry = False
            seen_text = True
            continue
        if ln.startswith('- '):
            entries.append([i, i + 1])
            open_entry = True
        elif open_entry and ln.startswith('  '):
            entries[-1][1] = i + 1
        else:
            open_entry = False
            if ln.startswith('# ') and not seen_text:
                pass
            elif ln.startswith('#'):
                problems.append(f'line {i + 1} is a heading ({ln.strip()[:40]})')
            else:
                problems.append(f'line {i + 1} is not a plain `- ` entry or an indented line '
                                f'under one ({ln.strip()[:40]})')
        seen_text = True
    return [(a, e) for a, e in entries], problems


_DISCOVERY_BY_HAND = ('Edit notes/discoveries.md by hand: this verb only changes a log made of '
                      'plain `- ` entries, and will not touch one with anything else in it.')


def _discovery_refusal(problems: list[str]) -> str:
    return ('notes/discoveries.md holds something this verb cannot place exactly: '
            + '; '.join(problems[:3]) + ('; and more' if len(problems) > 3 else '')
            + '. ' + _DISCOVERY_BY_HAND + ' Nothing was written.')


def _discovery_words(line: str) -> tuple[str, str, str]:
    """(date, words, trailing links) of one entry's first line."""
    body = line.rstrip('\r')[2:]
    m = _DISCOVERY_DATE_RE.match(line.rstrip('\r'))
    date = m.group(1) if m else ''
    if m:
        body = line.rstrip('\r')[m.end():]
    t = _DISCOVERY_TRAIL_RE.search(body)
    trail = t.group(0).strip() if t else ''
    words = body[:t.start()] if t else body
    return date, words.strip(), trail


def _ids_in(links: str) -> list[str]:
    return [m.lower() for m in re.findall(r'[A-Za-z]-[0-9a-z]{10}', links)]


def run_list_discoveries(archive_root: Path) -> Result:
    """Number the entries of `notes/discoveries.md`, in file order: the
    numbers `--edit` and `--remove` take. `data`: {'status', 'entries'}."""
    result = Result(data={'status': 'listed', 'entries': []})
    path = archive_root / 'notes' / 'discoveries.md'
    if not path.is_file():
        result.add('info', 'There is no notes/discoveries.md yet: nothing logged.')
        return result
    try:
        lines = read_text_exact(path).removeprefix('\ufeff').split('\n')
    except (OSError, UnicodeDecodeError) as e:
        return _fail(result, 'failed', f'cannot read {path}: {e}')
    entries, problems = _discovery_layout(lines)
    for n, (i, _j) in enumerate(entries, 1):
        result.data['entries'].append(lines[i].rstrip('\r'))
        result.add('info', f'{n}. {lines[i].rstrip(chr(13))[2:]}')
    if not entries:
        result.add('info', 'The log has no entries yet.')
    if problems:
        result.add('warning', 'This log has a shape the edit verbs will not touch ('
                   + '; '.join(problems[:3]) + '). ' + _DISCOVERY_BY_HAND)
    return result


def run_edit_discovery(
    archive_root: Path, *, number: int, text: str | None = None, refs: list[str] | None = None,
    remove: bool = False, dry_run: bool = False,
) -> Result:
    """Change the words of one entry of `notes/discoveries.md`, or take it out.

    `number` counts the entries in file order, as `--list` shows them. An edit
    keeps the entry's date and its links unless `refs` replaces the links; a
    removal takes the entry (and any indented lines under it) out and leaves
    every other line as it was. Both print the command that puts the old entry
    back. The write is atomic and read back: the log must hold the same
    entries, minus the one removed or with the one changed.
    `data`: {'status': 'ok'|'dry-run'|'not-found'|'failed', 'old', 'new'}."""
    result = Result(data={'status': None, 'old': None, 'new': None})
    if remove == (text is not None):
        return _fail(result, 'failed',
                     'Say what to do with the entry: new words to change it '
                     '(`--edit N "new words"`) or `--remove N` to take it out, not both.')
    if remove and refs:
        return _fail(result, 'failed', '--refs goes with new words, not with --remove.')
    if text is not None and not str(text).strip():
        return _fail(result, 'failed', 'the new words are empty. To take an entry out, '
                     'use --remove. Nothing was changed.')
    path = archive_root / 'notes' / 'discoveries.md'
    if not path.is_file():
        return _notfound(result, 'There is no notes/discoveries.md yet, so there is no entry '
                         'to change. Nothing was written.')
    try:
        old_text = read_text_exact(path)
    except (OSError, UnicodeDecodeError) as e:
        return _fail(result, 'failed', f'cannot read {path}: {e}')
    bom = '\ufeff' if old_text.startswith('\ufeff') else ''
    old_text = old_text[len(bom):]
    lines = old_text.split('\n')
    entries, problems = _discovery_layout(lines)
    if problems:
        return _fail(result, 'failed', _discovery_refusal(problems))
    if not (isinstance(number, int) and 1 <= number <= len(entries)):
        return _notfound(
            result, f'There is no entry {number}: the log has {len(entries)}. '
            '`fha confirm discovery --list` numbers them. Nothing was written.',
            next_step='fha confirm discovery --list')
    first, after = entries[number - 1]
    old_line = lines[first].rstrip('\r')
    date, old_words, old_trail = _discovery_words(lines[first])
    result.data['old'] = old_line
    launcher = fha_launcher()
    if remove:
        new_lines = lines[:first] + lines[after:]
        removed = '\n'.join(ln.rstrip('\r') for ln in lines[first:after])
        extra = ('' if after - first == 1 else
                 f' ({after - first - 1} indented line(s) under it went too)')
        undo_bits = [launcher, 'confirm', 'discovery']
        if date:
            undo_bits += ['--date', date]
        undo_bits += [shell_quote(old_words)]
        ids = _ids_in(old_trail)
        if ids:
            undo_bits += ['--refs', shell_quote(','.join(ids))]
        done = (f'Took entry {number} out of {path.name}. Entries after it moved up by one. '
                f'It read, word for word:\n{removed}\n{to_undo(" ".join(undo_bits))}. That '
                'adds the date, the words and the ID links back as a new entry at the end of '
                'the log; links written as names ([[Name]]), the old position and any '
                'indented lines under it do not come back, so paste the line above if you '
                'need them exactly.')
        result.data['new'] = None
    else:
        words = ' '.join(str(text).split())
        if refs:
            tokens, failed = _discovery_ref_tokens(archive_root, refs, result)
            if failed is not None:
                return failed
            trail = ' '.join(tokens)
        else:
            trail = old_trail
        new_first = '- ' + (f'{date}: ' if date else '') + words + (f' {trail}' if trail else '')
        new_first = convert_written_links('', new_first, link_writer(archive_root))
        if new_first == old_line:
            result.data['status'] = 'already'
            result.add('info', f'Entry {number} already reads that way: nothing to change.')
            return result
        cr = '\r' if lines[first].endswith('\r') else ''
        new_lines = lines[:first] + [new_first + cr] + lines[first + 1:]
        result.data['new'] = new_first
        undo_bits = [launcher, 'confirm', 'discovery', '--edit', str(number), shell_quote(old_words)]
        if refs and old_trail:
            undo_bits += ['--refs', shell_quote(','.join(_ids_in(old_trail)))]
        done = (f'Changed entry {number} of {path.name}: {old_line} -> {new_first}'
                f'{"" if new_first.endswith(".") else "."} {to_undo(" ".join(undo_bits))}')
        if refs and not old_trail:
            done = done.replace(' To undo:', ' The old entry had no links. To undo:')
    new_text = '\n'.join(new_lines)
    # Read back: the entries must be the old ones, less the removed or with the changed one.
    new_split = new_text.split('\n')
    got = [new_split[i].rstrip('\r') for i, _e in _discovery_layout(new_split)[0]]
    want = [lines[i].rstrip('\r') for k, (i, _e) in enumerate(entries)
            if not (remove and k == number - 1)]
    if not remove:
        want[number - 1] = new_first
    if got != want:
        return _fail(result, 'failed', 'the log would not read back as planned, so nothing was '
                     'written. Open notes/discoveries.md and change the entry by hand.')
    if dry_run:
        result.data['status'] = 'dry-run'
        result.add('info', '[dry-run] ' + done.split('To undo:')[0].rstrip())
        for dline in difflib.unified_diff(old_text.splitlines(), new_text.splitlines(),
                                          fromfile=f'{path} (before)', tofile=f'{path} (after)',
                                          lineterm=''):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result
    try:
        write_text_exact_atomic(path, bom + new_text)
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {path}: {e}')
    result.data['status'] = 'ok'
    result.note_changed(path)
    result.add('info', done, path=path)
    result.add('info', 'The site picks this up the next time it is built (`fha site`).')
    return result


# ── Verb: log a search he ran (SPEC §17c) ────────────────────────────────────────

SEARCH_RESULTS = ('nil', 'partial', 'found', 'unavailable')
_FULL_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def run_confirm_search(
    archive_root: Path, person_id: str, *, repository: str, result: str,
    collection: str = '', terms: str = '', source_id: str | None = None,
    note: str = '', years: str = '', date: str | None = None, dry_run: bool = False,
) -> Result:
    """File a search he ran for one person in `notes/research-log.md`.

    For the owner: after he looked for someone on another website and found
    nothing, one click writes that down, so the next report and `research-next`
    say "already searched" instead of sending him back to the same page. The
    person's id in `question:` is what makes the search count for that person
    (SPEC §17c). `result` is `nil`, `partial` (needs `note`), `found` (needs
    `source_id`) or `unavailable` (needs `note`, why it could not be searched).

    `data` is {'status', 'person_id', 'entry'}. Every refusal is a usage error
    (exit 2) that names the next step; nothing is written on one.
    """
    res = Result(data={'status': None, 'person_id': None, 'entry': None})

    def refuse(status: str, message: str) -> Result:
        return result_fail(res, status, message, exit_code=EXIT_ERRORS)

    pid = normalize_id(person_id) if is_valid_id(person_id or '') else ''
    profile = find_person_record_path(archive_root, pid) if pid else None
    if profile is None or id_type_of(pid) != 'P':
        return refuse('not-found',
                      f'No one in the archive has the ID {person_id}. '
                      'Run `fha find --json "name"` to look the person up.')
    res.data['person_id'] = fmt_id_display(pid)
    meta = read_record(profile).get('meta') or {}
    if is_merged_meta(meta):
        survivor = normalize_id(str(meta.get('merged_into') or ''))
        where = f' Log it on {fmt_id_display(survivor)} instead.' if is_valid_id(survivor) else ''
        return refuse('merged', f'{fmt_id_display(pid)} was merged into another record.{where} '
                                'Nothing was written.')
    name = ' '.join(str(meta.get('name') or '').split()) or fmt_id_display(pid)
    # A restricted or by-request person is never offered a search, and the
    # tools never write one down for them either (SPEC §19).
    if meta.get('restricted') not in (None, False, '', 'false'):
        return refuse('restricted',
                      f'{fmt_id_display(pid)} is marked restricted, so searches for this '
                      'person are not logged. Nothing was written.')

    repository = ' '.join((repository or '').split())
    if not repository:
        return refuse('failed', 'Say where you searched with --repository, '
                                'for example --repository FamilySearch.')
    result = (result or '').strip().lower()
    if result not in SEARCH_RESULTS:
        return refuse('failed', f'--result is one of {", ".join(SEARCH_RESULTS)}, not {result!r}. '
                                'Use nil when the search found nothing.')
    note = ' '.join((note or '').split())
    if result == 'found':
        if not (source_id and is_valid_id(source_id) and id_type_of(source_id) == 'S'):
            return refuse('failed', 'A search that found something names the source it filed: add '
                                    '--source s-… (capture the record first, then log the search).')
        if find_source_record_path(archive_root, source_id) is None:
            return refuse('not-found',
                          f'No source in the archive has the ID {source_id}. Check the ID with '
                          '`fha find --json "title"`; nothing was written.')
        result_text = f'found [[{normalize_id(source_id)}]]'
    elif result in ('partial', 'unavailable'):
        if not note:
            why = 'what was not covered' if result == 'partial' else 'why it could not be searched'
            return refuse('failed', f'A {result} search needs --note saying {why}.')
        result_text = f'{result} ({note})'
    else:
        result_text = 'nil'

    date = (date or '').strip() or _today()
    try:
        if not _FULL_DATE_RE.match(date):
            raise ValueError(date)
        datetime.date.fromisoformat(date)
    except ValueError:
        return refuse('failed', 'Write the day the search was run, like 2026-11-22.')
    years = (years or '').strip()
    if years and not is_valid_edtf(years):
        return refuse('failed', 'Write the years the search covered like 1875 or 1911/1925.')

    question = convert_written_links(
        '', f'[[{pid}|{name}]]', link_writer(archive_root))
    entry = render_research_log_entry(
        date=date, question=question, repository=repository, collection=collection,
        terms=terms, result=result_text, years=years)
    res.data['entry'] = entry
    outcome = {'nil': 'nothing found', 'found': 'found a record', 'partial': 'partly searched',
               'unavailable': 'could not be searched'}[result]

    if dry_run:
        res.data['status'] = 'ok'
        res.add('info', f'[dry-run] Would append to notes/research-log.md:\n{entry}')
        res.add('info', '[dry-run] No file written.')
        return res

    sink = append_research_log_entry(
        archive_root, date=date, question=question, repository=repository,
        collection=collection, terms=terms, result=result_text, years=years, person_id=pid,
        require_log=True)
    if sink == 'none':
        return result_fail(res, 'failed',
                           'Could not write notes/research-log.md. Check the file is not '
                           'open or read-only, then run the command again.')
    log_path = research_log_path(archive_root)
    res.data['status'] = 'ok'
    res.note_changed(log_path)
    res.add('info',
            f'Logged in notes/research-log.md: searched {repository} for {name} on {date}, '
            f'{outcome}. The next report will show this search as already run.',
            path=log_path)
    return res


# ── Verb: accept AI-DRAFT prose ─────────────────────────────────────────────────

_AI_DRAFT_RE = re.compile(r'<!--(\s*)AI-DRAFT\b(.*?)-->', re.S)


def _accept_draft_in_source(
    archive_root: Path, source_id: str, result: Result, *, dry_run: bool,
    event: bool = False, place: bool = False, narrative: Path | None = None,
) -> Result:
    """Accept the AI drafts in a source record's body (a proof argument),
    with `event` in an event record's body (its story, SPEC §15a), or with
    `place` in a place's page (its description or history, SPEC §15), with
    `narrative` in a story's file (SPEC §17e).

    He can mark a written argument, a drafted wedding story or the history
    of the family's house as his own once he has read it, the same way he
    marks a biography. Only markers in the body count: the frontmatter and
    the `## Claims` fence are never touched (a claim is accepted with `fha
    claim`, not here). A damaged marker refuses and names its line.
    """
    sid = normalize_id(source_id)
    result.data['person_id'] = fmt_id_display(sid)
    if narrative is not None:
        # A story has no ID; its file name is how he names it (SPEC §17e).
        record = narrative
        result.data['person_id'] = narrative.stem
        folder = narrative.parent
        noun = 'story'
    elif place:
        rows, error = read_places_registry(archive_root)
        if error is not None:
            # A typo in places.yaml must not read as "this is not a place":
            # he is sent to fix the file, not to look the place up.
            return _fail(result, 'registry-error',
                         f'places/places.yaml has a problem: {error}. Run `fha lint` to '
                         f'find and fix it, then accept {fmt_id_display(sid)}\'s drafts again.')
        names = {normalize_id(str(r.get('id', ''))): r.get('name') for r in rows}
        if sid not in names:
            return _notfound(result,
                             f'{fmt_id_display(sid)} is not a registered place in '
                             f'{archive_root / "places" / "places.yaml"}.',
                             next_step='fha find ' + fmt_id_display(sid))
        record = place_page_path(archive_root, sid, names[sid])
        if record is None:
            return _notfound(result,
                             f'{fmt_id_display(sid)} has no place page, so it has no '
                             'drafts to accept. A place page is made with `fha places '
                             f'page {fmt_id_display(sid)}`.',
                             next_step='fha places page ' + fmt_id_display(sid))
        noun = 'place page'
    elif event:
        record = find_event_record_path(archive_root, sid)
        folder = archive_root / 'events'
        noun = 'event record'
    else:
        record = find_source_record_path(archive_root, sid)
        folder = archive_root / 'sources'
        noun = 'source record'
    if record is None:
        return _notfound(result,
                         f'No {noun} found for {fmt_id_display(sid)} under {folder}.',
                         next_step='fha find ' + fmt_id_display(sid))
    result.data['profile'] = str(record)
    try:
        before = read_text_exact(record)
    except OSError as e:
        return _fail(result, 'failed', f'cannot read {record}: {e}')

    def _protected_lines(text: str) -> list[tuple[int, int]]:
        lines = text.split('\n')
        spans: list[tuple[int, int]] = []     # (first, last+1) line indexes
        for span in (frontmatter_fence_span(lines), _find_claims_block(lines)):
            if span is not None:
                spans.append((span[0], span[1] + 1))
        return spans

    def _line_starts(text: str) -> list[int]:
        starts = [0]
        for ln in text.split('\n'):
            starts.append(starts[-1] + len(ln) + 1)
        return starts

    protected = _protected_lines(before)

    starts = _line_starts(before)

    def _line_of(offset: int) -> int:
        return max(i for i, st in enumerate(starts) if st <= offset)

    def _in_protected(offset: int) -> bool:
        i = _line_of(offset)
        return any(a <= i < b for a, b in protected)

    today = _today()
    count = 0

    def _flip(m: re.Match) -> str:
        nonlocal count
        if _in_protected(m.start()):
            return m.group(0)
        count += 1
        return f'<!--{m.group(1)}AI-ACCEPTED{m.group(2).rstrip()} (accepted {today}) -->'

    after = _AI_DRAFT_RE.sub(_flip, before)
    result.data['count'] = count

    # A marker left unfinished (no closing `-->`) is not flipped; name its line
    # instead of accepting around it. Every accepted marker is longer than the
    # draft it replaced, so lines and the protected ranges are re-measured on
    # the new text; measured on the old text, a broken marker above
    # `## Claims` slid into the claims lines, was skipped, and he was told it
    # all went through.
    starts = _line_starts(after)
    protected = _protected_lines(after)
    for m in re.finditer(r'AI-DRAFT', after):
        if not _in_protected(m.start()):
            return _fail(result, 'damaged-marker',
                         f'{record.name} line {_line_of(m.start()) + 1} has an '
                         'AI-DRAFT marker that never closes with "-->". Fix that '
                         'line by hand, then run this again. Nothing was written.')

    if count == 0:
        result.data['status'] = 'none'
        result.exit_code = EXIT_WARNINGS
        result.ok = False
        result.add('warning',
                   f'No <!-- AI-DRAFT … --> markers found in the body of {record.name}. '
                   'Nothing to accept.')
        return result

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would accept {count} AI-DRAFT marker(s) in {record.name}.')
        for dline in difflib.unified_diff(
            before.splitlines(), after.splitlines(),
            fromfile=f'{record} (before)', tofile=f'{record} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written.')
        return result

    try:
        write_text_exact_atomic(record, reapply_newline(after, before))
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {record}: {e}')
    result.data['status'] = 'ok'
    result.note_changed(record)
    result.add('info', f'Accepted {count} AI-DRAFT marker(s) in {record.name}.', path=record)
    return result


def _narrative_file(archive_root: Path, name: str) -> Path | None:
    """The story file `name` points at, or None.

    A story (SPEC §17e) has no ID, so he names it by its file: the slug
    (`records-we-are-looking-for`), the file name, or a path to the file in
    `notes/narratives/`. A path into any other folder is not a story, so a
    draft elsewhere is never accepted by mistake. An ID never reads as a
    story name.
    """
    text = (name or '').strip()
    if not text or is_valid_id(text):
        return None
    given = Path(text)
    folder = Path(archive_root) / NARRATIVES_REL
    if len(given.parts) > 1:
        where = given if given.is_absolute() else Path(archive_root) / given
        try:
            # Windows paths ignore case, so "Notes/Narratives/" is the folder.
            if str(where.parent.resolve()).casefold() != str(folder.resolve()).casefold():
                return None
        except OSError:
            return None
    stem = given.name[:-3] if given.name.lower().endswith('.md') else given.name
    paths = narrative_paths(archive_root)
    for path in paths:
        if path.stem == stem:
            return path
    for path in paths:
        if path.stem.casefold() == stem.casefold():
            return path
    return None


def run_accept_draft(
    archive_root: Path, *, person_id: str, dry_run: bool = False,
) -> Result:
    """Flip a profile's `<!-- AI-DRAFT … -->` markers to accepted.

    `data` is {'status', 'person_id', 'profile', 'count'}. Each marker becomes
    `<!-- AI-ACCEPTED … (accepted DATE) -->`, preserving the original date/model
    (AI provenance is never erased - AGENTS.md §20). The drafted prose itself is
    untouched; only the marker's state flips, so the human-readable body is
    unchanged apart from the comment.
    """
    result = Result(data={'status': None, 'person_id': None, 'profile': None, 'count': 0})

    if is_valid_id(person_id) and id_type_of(person_id) == 'S':
        return _accept_draft_in_source(archive_root, person_id, result, dry_run=dry_run)
    if is_valid_id(person_id) and id_type_of(person_id) == 'E':
        return _accept_draft_in_source(archive_root, person_id, result, dry_run=dry_run,
                                       event=True)
    if is_valid_id(person_id) and id_type_of(person_id) == 'L':
        return _accept_draft_in_source(archive_root, person_id, result, dry_run=dry_run,
                                       place=True)
    story = _narrative_file(archive_root, person_id)
    if story is not None:
        return _accept_draft_in_source(archive_root, '', result, dry_run=dry_run,
                                       narrative=story)
    if not (is_valid_id(person_id) and id_type_of(person_id) == 'P'):
        return _fail(result, 'invalid-id',
                     f'{person_id!r} is not a valid person, source, event or place ID, '
                     'or the name of a story in notes/narratives/. p-ids look like '
                     'p-2b3c4d5e6f; s-ids look like s-2b3c4d5e6f; e-ids look like '
                     'e-5h4rq3mh5j; l-ids look like l-7c1a9f4e22; a story is named by '
                     'its file, as records-we-are-looking-for or '
                     'notes/narratives/records-we-are-looking-for.md.')
    pid = normalize_id(person_id)
    result.data['person_id'] = fmt_id_display(pid)

    profile = find_person_record_path(archive_root, pid)
    if profile is None:
        return _notfound(result,
                         f'No curated profile found for {fmt_id_display(pid)} under '
                         f'{archive_root / "people"}.',
                         next_step='fha find ' + fmt_id_display(pid))
    result.data['profile'] = str(profile)

    # A merged tombstone is never edited (the fha person set-living posture):
    # readers resolve THROUGH merged_into (SPEC §9), so accepting draft prose
    # onto the tombstone would grow a fork of the truth no reader ever sees.
    meta = read_record(profile).get('meta') or {}
    if is_merged_meta(meta):
        name = str(meta.get('name') or '').strip()
        label = f'{fmt_id_display(pid)} ({name})' if name else fmt_id_display(pid)
        survivor = normalize_id(str(meta.get('merged_into') or ''))
        if survivor and is_valid_id(survivor):
            return _fail(result, 'merged',
                         f'{label} was merged into {fmt_id_display(survivor)} - this '
                         'record is a tombstone that readers resolve through, so '
                         'draft prose belongs on the surviving record. Accept it '
                         f'there: `fha confirm draft {fmt_id_display(survivor)}`. '
                         'Nothing was written.')
        return _fail(result, 'merged',
                     f'{label} is a merged tombstone, but its merged_into: pointer '
                     'is missing or malformed, so the surviving record cannot be '
                     f'named. Find it with `fha find {fmt_id_display(pid)}`, then '
                     'accept the draft on the survivor. Nothing was written.')

    try:
        before = read_text_exact(profile)
    except OSError as e:
        return _fail(result, 'failed', f'cannot read {profile}: {e}')

    today = _today()

    def _flip(m: re.Match) -> str:
        inner = m.group(2).rstrip()
        return f'<!--{m.group(1)}AI-ACCEPTED{inner} (accepted {today}) -->'

    after, count = _AI_DRAFT_RE.subn(_flip, before)
    result.data['count'] = count

    if count == 0:
        result.data['status'] = 'none'
        result.exit_code = EXIT_WARNINGS
        result.ok = False
        result.add('warning',
                   f'No <!-- AI-DRAFT … --> markers found in {profile.name}. '
                   'Nothing to accept.')
        return result

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would accept {count} AI-DRAFT marker(s) in {profile.name}.')
        for dline in difflib.unified_diff(
            before.splitlines(), after.splitlines(),
            fromfile=f'{profile} (before)', tofile=f'{profile} (after)', lineterm='',
        ):
            result.add('info', dline)
        result.add('info', '[dry-run] No file written.')
        return result

    try:
        # A person profile is often the archive's only account of that
        # ancestor, and flipping the AI-DRAFT markers rewrites the whole file.
        # Atomic, so accepting a draft can never cost the biography.
        write_text_exact_atomic(profile, reapply_newline(after, before))
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {profile}: {e}')

    result.data['status'] = 'ok'
    result.note_changed(profile)
    result.add('info', f'Accepted {count} AI-DRAFT marker(s) in {profile.name}.', path=profile)
    return result


# ── Verb: confirm merge (enact a human-confirmed identity merge, SPEC §9) ───────
#
# The merge write is the highest-blast-radius operation in the suite: it edits
# the survivor, tombstones and renames the merged record, and rewrites person
# references across every source and profile. The discipline that contains it:
#   1. plan EVERYTHING in memory first (all validation and every rewritten text
#      exists before the first byte is written);
#   2. every rewritten file passes a re-parse guard in the planning pass, and a
#      guard failure is a refusal naming the file with nothing written anywhere;
#   3. apply with an undo journal (the convert_mining pattern: register the
#      cleanup BEFORE each write) so any mid-apply failure rolls the whole
#      archive back to its pre-merge bytes;
#   4. the rename happens LAST, after every content write has landed.

# The frontmatter surgery below assumes SPEC-shaped person records: top-level
# keys at column zero between `---` fences. Anything weirder fails the
# `_merge_fm_problem` re-parse guard and becomes a refusal, never a bad write.


def _fm_key_span(lines: list[str], fm_open: int, fm_close: int, key: str) -> tuple[int, int] | None:
    """Locate one TOP-LEVEL frontmatter key; return (key_line, end) or None.

    A top-level key sits at column zero; its block is the shared reading of
    where a value ends (`_lib.frontmatter_value_end`: nested list items, also
    ones whose dashes stand at the margin, mapping children, block-scalar
    continuations) and the blank lines after it. A column-zero comment after
    the last of them ends the block rather than joining it, so a human's
    comment ahead of the NEXT key is never swept up when a span is removed or
    replaced.
    """
    key_re = re.compile(fm_key_pattern(key))
    for i in range(fm_open + 1, fm_close):
        if key_re.match(lines[i]):
            end = frontmatter_value_end(lines, i, fm_close)
            while end < fm_close and not lines[end].strip():
                end += 1
            return i, end
    return None


def _render_scalar(value) -> str:
    """Render any YAML scalar/flow value on one line, quoting only when needed.

    The sibling of `_yaml_inline` for non-string values: folded external ids
    keep their type (an unquoted number stays a number, a quoted numeric
    string stays quoted), and a `{value:, restricted: true}` mapping keeps its
    key order (`sort_keys=False`) so the folded form reads like the original.

    `read_record` coerces YAML booleans to the strings 'true'/'false'
    (`_coerce_yaml`); a folded `restricted:` flag is written back as the real
    boolean so the mapping round-trips verbatim. Only that key is un-coerced -
    a display name that literally reads "true" stays the string it was.
    """
    if isinstance(value, dict):
        value = {
            k: (v == 'true' if str(k) == 'restricted' and v in ('true', 'false') else v)
            for k, v in value.items()
        }
    if isinstance(value, str):
        return _yaml_inline(value)
    rendered = yaml.safe_dump(
        value, default_flow_style=True, allow_unicode=True, width=10 ** 9,
        sort_keys=False,
    ).strip()
    if rendered.endswith('...'):
        rendered = rendered[:-3].strip()
    return rendered


def _variant_value(variant) -> str | None:
    """The display string of one `name_variants` entry.

    Mirrors index.py's unwrap of the `{value:, restricted: true}` mapping form
    (SPEC §18): the mapping's `value` is the name; `str()` on the dict would
    yield a Python repr that matches nothing.
    """
    if isinstance(variant, dict):
        val = variant.get('value')
        return str(val) if val else None
    return str(variant) if variant else None


def _relink_people_frontmatter(
    text: str, merged_id: str, survivor_id: str,
    alias_map: dict[str, str] | None, token_re: re.Pattern, key: str = 'people',
) -> tuple[str, bool]:
    """Repoint a source record's frontmatter `people:` list to the survivor
    (or an event record's `people:` or `subjects:`, named by `key`).

    A `people:` entry naming the merged person is a W107 source after the
    merge; the list is the human-maintained "this source shows these people"
    statement, so it must follow the identity. Inline and block-list forms
    both handled; an entry that becomes a duplicate of the survivor already
    listed is dropped. Raises `_EditRefused` if the rewritten frontmatter no
    longer parses.
    """
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return text, False
    span = _fm_key_span(lines, fm[0], fm[1], key)
    if span is None:
        return text, False
    key_line, end = span
    m = re.match(rf'^({fm_key_pattern(key)}\s*)(.*)$', lines[key_line])
    raw = m.group(2)
    value, comment = _split_inline_comment(raw)
    stripped = value.strip()
    changed = False
    if stripped:
        new_val, ch = _rewrite_person_list_value(
            stripped, merged_id, survivor_id, alias_map, token_re)
        if ch:
            suffix = f'  {comment}' if comment else ''
            lines[key_line] = m.group(1) + new_val + suffix
            changed = True
    else:
        item_re = re.compile(r'^(\s*-\s+)(.*)$')
        seen: set[str] = set()
        out: list[str] = []
        for j in range(key_line + 1, end):
            ln = lines[j]
            mi = item_re.match(ln)
            if not mi:
                out.append(ln)
                continue
            ival, icom = _split_inline_comment(mi.group(2))
            istr = ival.strip()
            rid = _resolve_person_item(istr, alias_map)
            new_item = istr
            if rid == merged_id:
                new_item = _rewrite_ref_item(istr, token_re, fmt_id_display(survivor_id))
                rid = survivor_id
                changed = True
            if rid is not None and rid in seen:
                changed = True
                continue
            if rid is not None:
                seen.add(rid)
            if new_item == istr:
                out.append(ln)
            else:
                suffix = f'  {icom}' if icom else ''
                out.append(mi.group(1) + new_item + suffix)
        if changed:
            lines[key_line + 1:end] = out
    if not changed:
        return text, False
    new_text = '\n'.join(lines) + ('\n' if text.endswith('\n') else '')
    problem = _fm_parse_problem(new_text)
    if problem is not None:
        raise _EditRefused(f'{problem} after the people: relink, so the edit was abandoned')
    return new_text, True


def _relink_relationship_targets(
    text: str, merged_id: str, survivor_id: str,
    alias_map: dict[str, str] | None, token_re: re.Pattern,
) -> tuple[str, int]:
    """Repoint `relationships:` entries' `to:` fields to the survivor.

    A `to:` left naming the merged person trips W115 (the entry stops
    reconciling with its backing claim, which this same merge relinks to the
    survivor) and keeps the human-facing relationship section naming a
    tombstone. Only the `to:` value changes; `claim:`/`source:`/`type:` and
    everything else pass through untouched. Returns (new_text, entries_changed).
    """
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return text, 0
    span = _fm_key_span(lines, fm[0], fm[1], 'relationships')
    if span is None:
        return text, 0
    to_re = re.compile(r'^(\s*-\s+to\s*:\s*|\s+to\s*:\s*)(.*)$')
    count = 0
    for j in range(span[0] + 1, span[1]):
        m = to_re.match(lines[j])
        if not m:
            continue
        value, comment = _split_inline_comment(m.group(2))
        stripped = value.strip()
        if not stripped:
            continue
        rid = _resolve_person_item(stripped, alias_map)
        if rid != merged_id:
            continue
        new_item = _rewrite_ref_item(stripped, token_re, fmt_id_display(survivor_id))
        suffix = f'  {comment}' if comment else ''
        lines[j] = m.group(1) + new_item + suffix
        count += 1
    if count == 0:
        return text, 0
    new_text = '\n'.join(lines) + ('\n' if text.endswith('\n') else '')
    # Repointing can leave the record listing the survivor twice for one
    # role (once as themselves, once through the merged record): one entry
    # per person and role (SPEC §9), so the two fold into one.
    new_text, _merged = collapse_relationship_entries(
        new_text, resolve=lambda ref: _resolve_person_item(ref, alias_map))
    problem = _fm_parse_problem(new_text)
    if problem is not None:
        raise _EditRefused(f'{problem} after the relationships relink, so the edit was abandoned')
    return new_text, count


def _fm_parse_problem(text: str) -> str | None:
    """Vet a rewritten record's frontmatter: it must still parse as a mapping."""
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return 'the record would lose its frontmatter'
    try:
        meta = safe_load_yaml('\n'.join(lines[1:fm[1]]))
    except yaml.YAMLError:
        return 'the frontmatter would no longer read as YAML'
    if not isinstance(meta, dict):
        return 'the frontmatter would no longer read as a mapping'
    return None


# The fields a merge writes on the tombstone and nowhere else, in order.
_MERGE_OWN_FIELDS = ('status', 'merged_into', 'merge_reason', 'merged_date', MERGE_NOTE_FIELD)

# The merge's declared frontmatter intent, per record (the changed_keys
# contract of `_lib.frontmatter_edit_problem`): the survivor gains folds in
# exactly these keys (its names, aliases, external ids, the days other sites
# were last looked at, and relationships);
# the tombstone additionally gains the five SPEC §9
# tombstone fields and loses `tier:` (a redirect is not a curated profile, so
# keeping the tier would keep regenerating companion views for it). Any other
# field appearing, disappearing, or changing value is a refusal - the same
# strictness `fha person set-living` applies to its one-key edit.
_MERGE_SURVIVOR_KEYS = frozenset(
    {'name_variants', 'name_at_birth', 'married_name', 'also_known_as',
     'aliases', 'external_ids', 'external_reviewed', 'external_duplicates',
     'relationships'})
# The tombstone keeps its own name_at_birth, married_name and also_known_as
# as written, so those three are not in its set.
_MERGE_TOMBSTONE_KEYS = frozenset(
    {'name_variants', 'aliases', 'external_ids', 'external_reviewed',
     'external_duplicates', 'relationships', 'tier', 'living', *_MERGE_OWN_FIELDS})


def _merge_fm_problem(
    before_text: str, new_text: str, changed_keys: frozenset[str],
) -> str | None:
    """Vet one rewritten person record against the merge's declared intent.

    Wraps the shared `_lib.frontmatter_edit_problem` with the strict-parsed
    original (`parse_frontmatter_strict` - read_record's coerced meta would
    false-flag booleans): the rewrite must still parse as a mapping, keep its
    id, and touch ONLY `changed_keys`. Replaces the old parse+id-only check,
    which let a surgery bug rewrite any unrelated field unnoticed.
    """
    before_meta = parse_frontmatter_strict(before_text)
    if before_meta is None:
        return ('the record\'s current frontmatter could not be re-read for '
                'the pre-write check')
    return frontmatter_edit_problem(
        new_text, before_meta=before_meta, changed_keys=changed_keys)


def _fold_fm_list(text: str, key: str, rendered_items: list[str],
                  insert_after: tuple[str, ...] = ('name', 'id')) -> str:
    """Append rendered items to a top-level frontmatter LIST key.

    Extends an inline list in place (mapping items render as flow mappings, so
    `[T. E. Hartley, {value: X, restricted: true}]` stays one line), appends
    `- item` lines to a block list at its own indent, and creates the key as
    an inline list after the first `insert_after` anchor found when absent.
    Raises `_EditRefused` when the existing value is a form this text edit
    cannot extend (a block scalar, a non-list scalar).
    """
    if not rendered_items:
        return text
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        raise _EditRefused('the record has no frontmatter to edit')
    span = _fm_key_span(lines, fm[0], fm[1], key)
    if span is None:
        pos = fm[1]
        for anchor in insert_after:
            a_span = _fm_key_span(lines, fm[0], fm[1], anchor)
            if a_span is not None:
                pos = a_span[1]
                break
        lines.insert(pos, f'{key}: [{", ".join(rendered_items)}]')
    else:
        key_line, end = span
        m = re.match(rf'^({fm_key_pattern(key)}\s*)(.*)$', lines[key_line])
        value, comment = _split_inline_comment(m.group(2))
        stripped = value.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            inner = stripped[1:-1].strip()
            items = _split_flow_items(inner) if inner else []
            items.extend(rendered_items)
            suffix = f'  {comment}' if comment else ''
            lines[key_line] = m.group(1) + '[' + ', '.join(items) + ']' + suffix
        elif not stripped:
            item_indent = '  '
            for j in range(key_line + 1, end):
                mi = re.match(r'^(\s*)-\s', lines[j])
                if mi:
                    item_indent = mi.group(1)
                    break
            insert_at = end
            while insert_at > key_line + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines[insert_at:insert_at] = [f'{item_indent}- {item}' for item in rendered_items]
        else:
            # A hand-typed `also_known_as: Ned` is one name, not a list. Say
            # the line to write rather than leave him guessing which entries
            # "by hand" means: once it is a list, the merge runs as usual.
            example = (f' ({key}: [{stripped}])'
                       if re.fullmatch(r'[^\[\]{}#,&*!|>\'"%@`]+', stripped) else '')
            raise _EditRefused(
                f'the {key}: value is one entry, not a list this tool can '
                f'extend. Write it as a list in square brackets{example} and '
                'run the merge again'
            )
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _fold_external_ids(text: str, pairs: list[tuple[str, object]],
                       field: str = 'external_ids') -> str:
    """Append site keys the survivor lacks to its `external_ids:` mapping (or,
    with `field`, its `external_reviewed:` one).

    Extends a block mapping at its child indent, extends an inline flow
    mapping in place, and creates the key (block form) before the closing
    fence when absent. Values render through `_render_scalar` so a quoted
    numeric string stays a string.
    """
    if not pairs:
        return text
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        raise _EditRefused('the record has no frontmatter to edit')
    span = _fm_key_span(lines, fm[0], fm[1], field)
    rendered = [f'{k}: {_render_scalar(v)}' for k, v in pairs]
    if span is None:
        lines[fm[1]:fm[1]] = [f'{field}:'] + [f'  {r}' for r in rendered]
    else:
        key_line, end = span
        m = re.match(rf'^({fm_key_pattern(field)}\s*)(.*)$', lines[key_line])
        value, comment = _split_inline_comment(m.group(2))
        stripped = value.strip()
        if stripped.startswith('{') and stripped.endswith('}'):
            inner = stripped[1:-1].strip()
            items = _split_flow_items(inner) if inner else []
            items.extend(rendered)
            suffix = f'  {comment}' if comment else ''
            lines[key_line] = m.group(1) + '{' + ', '.join(items) + '}' + suffix
        elif not stripped:
            child_indent = '  '
            for j in range(key_line + 1, end):
                if lines[j].strip():
                    child_indent = re.match(r'^(\s*)', lines[j]).group(1)
                    break
            insert_at = end
            while insert_at > key_line + 1 and not lines[insert_at - 1].strip():
                insert_at -= 1
            lines[insert_at:insert_at] = [f'{child_indent}{r}' for r in rendered]
        else:
            raise _EditRefused(
                f'the {field}: value is not a mapping this tool can extend; '
                'add the folded entries by hand'
            )
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _replace_external_ids(text: str, pairs: list[tuple[str, object]],
                          field: str = 'external_ids') -> str:
    """Set the value of site keys the survivor already has (an Ancestry
    number the merged record gave with its tree, a newer day under
    `external_reviewed:`). Works on a block mapping or
    an inline flow mapping, keeping any comment on the line."""
    if not pairs:
        return text
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        raise _EditRefused('the record has no frontmatter to edit')
    span = _fm_key_span(lines, fm[0], fm[1], field)
    if span is None:
        raise _EditRefused(f'the {field}: key to update is missing')
    key_line, end = span
    m = re.match(rf'^({fm_key_pattern(field)}\s*)(.*)$', lines[key_line])
    value, comment = _split_inline_comment(m.group(2))
    stripped = value.strip()
    wanted = {str(k): v for k, v in pairs}
    if stripped.startswith('{') and stripped.endswith('}'):
        inner = stripped[1:-1].strip()
        items = _split_flow_items(inner) if inner else []
        out = []
        for it in items:
            k = _unquote(it.split(':', 1)[0].strip())
            out.append(f'{k}: {_render_scalar(wanted[k])}' if k in wanted else it)
        suffix = f'  {comment}' if comment else ''
        lines[key_line] = m.group(1) + '{' + ', '.join(out) + '}' + suffix
    elif not stripped:
        for j in range(key_line + 1, end):
            mk = re.match(r'^(\s+)([^\s#][^:]*?)\s*:\s*(.*)$', lines[j])
            if not mk or _unquote(mk.group(2).strip()) not in wanted:
                continue
            k = _unquote(mk.group(2).strip())
            _old, line_comment = _split_inline_comment(mk.group(3))
            tail = f'  {line_comment}' if line_comment else ''
            lines[j] = f'{mk.group(1)}{mk.group(2)}: {_render_scalar(wanted[k])}{tail}'
    else:
        raise _EditRefused(
            f'the {field}: value is not a mapping this tool can extend; '
            'add the folded entries by hand'
        )
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _plan_page_folds(survivor_meta: dict, merged_meta: dict,
                     ancestry_tree: str | None = None) -> dict:
    """Where each of the merged record's pages on other sites goes (SPEC A.7).

    Every page keeps its own last look, so a look at one page never hides that
    the other was not opened. A page the survivor has too keeps the newer day
    of the two (and the Ancestry form that names its tree). A page it lacks
    becomes its main page there when it has none, else an extra page. A look
    that found no page says nothing about a page, so it is dropped, and said
    so, once either record has one. What he wrote beside an extra page goes
    with that page, or stays on the tombstone with a warning.

    What cannot be moved safely, a day that is not a day or a field that is
    not laid out as a list, stays on the tombstone and is named. Returns the
    edits for `_apply_page_folds`, the keys to take off the tombstone,
    `counts`, `lines` (what to tell him) and `warnings`."""
    mine = external_pages(survivor_meta, fold_case=False)[0]
    theirs, their_problems = external_pages(merged_meta, fold_case=False)
    days_block = survivor_meta.get('external_reviewed')
    days_blocked = days_block not in (None, '') and not isinstance(days_block, dict)
    extras_block = survivor_meta.get(EXTERNAL_DUPLICATES) or {}
    counts = {'external_ids': 0, 'external_reviewed': 0, 'external_duplicates': 0}
    strip_ids, strip_days = set(), set()
    keep_extras = bool(their_problems)
    lines: list[str] = []
    warnings: list[str] = []
    edits: list[tuple[str, dict | None, dict]] = []   # (site, the page before, the page after)
    uncompared: set[str] = set()

    for site, pages in theirs.items():
        here = mine.setdefault(site, [])
        before = [dict(p) for p in here]

        def drop_empty_look(look: dict) -> None:
            if look['day']:
                lines.append(f'{site}: the look on {look["day"]} found no page there, so that '
                             'day is dropped now that a page is on record.')
                look['day'] = None

        for page in pages:
            if page['id'] is None and page['written'] is None and any(p['id'] for p in here):
                strip_days.add(site)
                drop_empty_look(page)
                continue
            main = here[0] if here and here[0]['main'] else None
            same = main if page['id'] is None else next(
                (p for p in here if p['id'] and same_external_id(site, p['id'], page['id'])), None)
            if same is None and page['main'] and (main is None or main['id'] is None):
                if main is None:
                    main = dict(page, id=None, raw=None, day=None, written=None)
                    here.insert(0, main)
                    before.insert(0, None)
                same = main
                if page['id'] is not None:
                    drop_empty_look(same)
                    same.update(id=page['id'], raw=page['raw'])
                    counts['external_ids'] += 1
            if same is None:
                room = isinstance(extras_block, dict) and isinstance(
                    extras_block.get(site) or [], list)
                if not room or isinstance(page['raw'], (dict, list)):
                    warnings.append(
                        f'external_ids: {site}: the merged record has another page there, '
                        f'{page["id"]}, and it could not be added to the survivor\'s '
                        f'{EXTERNAL_DUPLICATES}: because that is not a list of pages. It stays '
                        'on the merged record; add it to the survivor by hand.')
                    keep_extras = keep_extras or not page['main']
                    continue
                entry = page['entry'] or {'id': page['id']}
                if page['main'] and (page['day'] or page['written']):
                    entry = {**entry, 'reviewed': page['day'] or page['written']}
                here.append(dict(page, main=False, entry=entry))
                before.append(None)
                counts['external_duplicates'] += 1
                if page['main']:
                    strip_ids.add(site)
                    strip_days.add(site)
                continue
            if page['id'] and external_id_adds_tree(site, same['id'], page['id']):
                same.update(id=page['id'], raw=page['raw'])
                counts['external_ids'] += 1
            if page['main']:
                strip_ids.add(site)
            if page_notes(page):
                # On the survivor's main page there is nowhere to write them.
                held = same['entry']
                same['entry'] = held and {**page['entry'], **held}
                lost = {k: v for k, v in page['entry'].items() if k not in ('id', 'reviewed')
                        and (held is None or str(same['entry'][k]) != str(v))}
                if lost:
                    keep_extras = True
                    warnings.append(
                        f'{EXTERNAL_DUPLICATES}: {site} page {page["id"]}: what the merged record '
                        f'says about it ({page_notes({"entry": lost})}) could not go on the '
                        'survivor'
                        + (', which says something else there' if held else
                           ', where that is the main page')
                        + '. It stays on the merged record; copy it by hand if it matters.')
            if page['written'] is not None or (page['day'] and (
                    same['written'] is not None or (same['main'] and days_blocked))):
                uncompared.add(site)
                keep_extras = keep_extras or not page['main']
                continue
            if page['main']:
                strip_days.add(site)
            if page['day'] and page['day'] > (same['day'] or ''):
                same['day'] = page['day']
                counts['external_reviewed'] += 1
        if here and here[0]['id'] is None and any(p['id'] for p in here):
            drop_empty_look(here[0])
        for was, now in zip(before, here):
            if was != now:
                edits.append((site, was, now))
        if any(was is None and not now['main'] for was, now in zip(before, here)):
            mistakes = pages_to_clean_up(site, here, ancestry_tree)
            lines.append(
                f'{site}: the survivor now has {sum(bool(p["id"]) for p in here)} pages there, '
                + ', '.join(p['id'] + (' (its main page)' if p['main'] else '')
                            for p in here if p['id'])
                + '. Each keeps its own last look.'
                + (' `fha find --duplicate-pages` lists such people, for tidying the site.'
                   if mistakes else ''))
    for site in sorted(uncompared):
        warnings.append(
            f'external_reviewed: {site}: the day last looked '
            'at could not be compared, because it is not a past day written like '
            '2026-06-11 on both records. Each record keeps what it has; correct '
            'the survivor by hand if the merged record\'s day is the newer one.')
    if their_problems:
        warnings.append(
            f'{EXTERNAL_DUPLICATES}: part of the merged record\'s list could not be read, so the '
            'list stays on the merged record too. Run `fha lint` to see what is wrong.')
    return {'edits': edits, 'strip_ids': strip_ids, 'strip_days': strip_days,
            'strip_extras': not keep_extras, 'counts': counts, 'lines': lines,
            'warnings': warnings,
            'had_ids': set(map(str, survivor_meta.get('external_ids') or ()))
            if isinstance(survivor_meta.get('external_ids'), dict) else set(),
            'had_days': set(map(str, days_block)) if isinstance(days_block, dict) else set()}


def _apply_page_folds(text: str, plan: dict) -> str:
    """The survivor's text with `_plan_page_folds`'s edits made."""
    changed = [e for e in plan['edits'] if e[2]['main']]
    ids = [(site, now['raw']) for site, was, now in changed
           if now['id'] and (was is None or was['id'] != now['id'])]
    days = [(site, datetime.date.fromisoformat(now['day'])) for site, was, now in changed
            if now['day'] and (was is None or was['day'] != now['day'])]
    text = _strip_external_id_keys(
        text, {site for site, was, now in changed if was and was['day'] and not now['day']},
        'external_reviewed')
    for field, pairs, had in (('external_ids', ids, plan['had_ids']),
                              ('external_reviewed', days, plan['had_days'])):
        text = _fold_external_ids(text, [p for p in pairs if p[0] not in had], field)
        text = _replace_external_ids(text, [p for p in pairs if p[0] in had], field)
    for site, was, now in plan['edits']:
        if now['main']:
            continue
        entry = now['entry']
        if was is not None:
            entry = {**entry, 'id': now['id'], **({'reviewed': now['day']} if now['day'] else {})}
        try:
            text = set_duplicate_page(text, site, was['id'] if was else None, entry)
        except ValueError as e:
            raise _EditRefused(f'{e}; put its pages one per line, or merge them by hand') from None
    return text


def _render_relationship_entry(entry: dict, item_indent: str) -> list[str]:
    """Render one folded `relationships:` entry as block-list YAML lines.

    Folding moves an entry between files, so it is re-rendered from its parsed
    dict (insertion order preserved - the author's key order survives; a hand
    comment inside the entry does not, which the fold reports honestly by
    listing the tombstone in `changed[]`). Scalars quote only when YAML needs
    it; nested values render flow-style on one line.
    """
    lines: list[str] = []
    first = True
    claim_ids = relationship_entry_claim_ids(entry)
    for k, v in entry.items():
        prefix = f'{item_indent}- ' if first else f'{item_indent}  '
        if k == 'claims':
            # The one written shape (SPEC §9): every backing claim in one
            # `claims:` list.
            if not claim_ids:
                continue
            lines.append(f'{prefix}claims: {relationship_claims_value(claim_ids)}')
            claim_ids = []
        else:
            lines.append(f'{prefix}{k}: {_render_scalar(v)}')
        first = False
    return lines


def _fold_relationship_entries(text: str, entries: list[dict]) -> str:
    """Append folded relationship entries to the survivor's `relationships:` block."""
    if not entries:
        return text
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        raise _EditRefused('the record has no frontmatter to edit')
    span = _fm_key_span(lines, fm[0], fm[1], 'relationships')
    if span is None:
        new_lines = ['relationships:']
        for entry in entries:
            new_lines.extend(_render_relationship_entry(entry, '  '))
        lines[fm[1]:fm[1]] = new_lines
    else:
        key_line, end = span
        m = re.match(rf'^({fm_key_pattern("relationships")}\s*)(.*)$', lines[key_line])
        value, _comment = _split_inline_comment(m.group(2))
        stripped = value.strip()
        if stripped and stripped != '[]':
            raise _EditRefused(
                'the relationships: value is not a block list this tool can '
                'extend; add the folded entries by hand'
            )
        if stripped == '[]':
            lines[key_line] = m.group(1).rstrip()
        item_indent = '  '
        for j in range(key_line + 1, end):
            mi = re.match(r'^(\s*)-\s', lines[j])
            if mi:
                item_indent = mi.group(1)
                break
        insert_at = end
        while insert_at > key_line + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        new_lines = []
        for entry in entries:
            new_lines.extend(_render_relationship_entry(entry, item_indent))
        lines[insert_at:insert_at] = new_lines
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _set_fm_scalar(text: str, key: str, rendered_value: str,
                   insert_after: tuple[str, ...] = ()) -> str:
    """Set one top-level frontmatter key to a scalar (replace or append).

    An existing key's whole span (including any nested block) is replaced by
    the single scalar line. A missing key goes after the first `insert_after`
    key the record has (so a folded `married_name:` sits with the other
    names, where the person key order puts it), else at the bottom of the
    frontmatter, so the tombstone fields land together in call order.
    """
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        raise _EditRefused('the record has no frontmatter to edit')
    span = _fm_key_span(lines, fm[0], fm[1], key)
    new_line = f'{key}: {rendered_value}'
    if span is None:
        pos = fm[1]
        for anchor in insert_after:
            a_span = _fm_key_span(lines, fm[0], fm[1], anchor)
            if a_span is not None:
                pos = a_span[1]
                break
        lines.insert(pos, new_line)
    else:
        lines[span[0]:span[1]] = [new_line]
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _remove_fm_key(text: str, key: str) -> str:
    """Remove one top-level frontmatter key and its nested block, if present."""
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return text
    span = _fm_key_span(lines, fm[0], fm[1], key)
    if span is None:
        return text
    del lines[span[0]:span[1]]
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _replace_fm_inline_list(text: str, key: str, rendered_items: list[str]) -> str:
    """Replace an existing top-level list key with a one-line inline list.

    Used to reduce the tombstone's `aliases:` to the bare P-id so the merged
    person's name-aliases resolve at the survivor rather than clashing. A
    record without the key is left alone (there is nothing to reduce; its
    `name:` stays, as SPEC §9's tombstone keeps its identity readable).
    """
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return text
    span = _fm_key_span(lines, fm[0], fm[1], key)
    if span is None:
        return text
    lines[span[0]:span[1]] = [f'{key}: [{", ".join(rendered_items)}]']
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _strip_external_id_keys(text: str, keys: set[str], field: str = 'external_ids') -> str:
    """Remove folded keys from the tombstone's `external_ids:` (or `field`).

    A key whose value moved to (or already matched) the survivor is stripped;
    one that could not be moved stays on the tombstone, so it is never lost,
    and a warning names it. When nothing remains, the whole key goes.
    """
    if not keys:
        return text
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    if fm is None:
        return text
    span = _fm_key_span(lines, fm[0], fm[1], field)
    if span is None:
        return text
    key_line, end = span
    m = re.match(rf'^({fm_key_pattern(field)}\s*)(.*)$', lines[key_line])
    value, comment = _split_inline_comment(m.group(2))
    stripped = value.strip()
    if stripped.startswith('{') and stripped.endswith('}'):
        inner = stripped[1:-1].strip()
        items = _split_flow_items(inner) if inner else []
        kept = [it for it in items
                if _unquote(it.split(':', 1)[0].strip()) not in keys]
        if kept:
            suffix = f'  {comment}' if comment else ''
            lines[key_line] = m.group(1) + '{' + ', '.join(kept) + '}' + suffix
        else:
            del lines[key_line:end]
    else:
        kept_lines: list[str] = []
        remaining = False
        for j in range(key_line + 1, end):
            ln = lines[j]
            mk = re.match(r'^\s+([^\s#][^:]*?)\s*:', ln)
            if mk and _unquote(mk.group(1).strip()) in keys:
                continue
            if mk:
                remaining = True
            kept_lines.append(ln)
        if remaining:
            lines[key_line + 1:end] = kept_lines
        else:
            del lines[key_line:end]
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def _scan_person_profiles(archive_root: Path, on_error=None) -> dict[str, tuple[Path, dict]]:
    """Map every P-id under `people/` to its profile (path, frontmatter meta).

    One scan feeds everything the merge needs - locating both records, the
    merged_into chain walk, and the archive-wide alias map - so the verb works
    with a stale or absent index (the §14a3 contract) and never scans twice.
    Companion views are excluded; a record that will not parse is skipped
    (it cannot be merged or resolve names, and lint owns reporting it).

    `on_error` is the merge's shared unreadable-folder recorder. It matters
    most here, where a folder that will not list makes a person who is filed
    in it look like a person who does not exist: the merge would refuse with
    "check the ID" while the record sits in plain sight, and the alias map
    every relink resolves through would be missing that whole branch.
    """
    people_dir = archive_root / 'people'
    out: dict[str, tuple[Path, dict]] = {}
    if not people_dir.is_dir():
        return out
    for path in read_ahead(sorted(walk_files(people_dir, suffix='.md', on_error=on_error))):
        parsed = parse_filename(path)
        if not parsed or parsed.get('id_type') != 'P' or parsed.get('is_companion'):
            continue
        try:
            rec = read_record(path)
        except Exception:  # noqa: BLE001 - unreadable record cannot take part
            continue
        meta = rec.get('meta') or {}
        if not meta:
            # read_record reports junk via parse_errors rather than raising, so
            # a file with no parseable frontmatter must be skipped here, not
            # caught above - otherwise a lookalike filename ending in the same
            # _{P-id}.md suffix can shadow the real record, and which of the
            # two wins depends on Path sort order (case-insensitive on Windows
            # only).
            continue
        pid = normalize_id(parsed['id_str'])
        if pid not in out:
            out[pid] = (path, meta)
    return out


# The GENERATED companion view kinds the merge cleans up. `research` is a
# companion by filename grammar too, but it is human-authored - never deleted.
_GENERATED_VIEW_KINDS = frozenset({'timeline', 'sources-index', 'draft-queue'})


def _merged_companion_views(
    archive_root: Path, person_id: str, on_error=None,
) -> tuple[list[Path], list[Path]]:
    """The merged person's companion VIEW files: (generated, lookalikes).

    A merge leaves the tombstone with no curated life to view, so its
    timeline / sources-index / draft-queue files are deleted with the merge
    (regeneration is prevented by the tombstone's tier strip - `fha views
    refresh` only generates for curated persons). Only files that carry the
    GENERATED header are deletable; a human file parked at a companion
    filename is never touched (AGENTS.md: never delete without instruction)
    and is returned separately so the merge can name it as a loose end.
    """
    people_dir = archive_root / 'people'
    generated: list[Path] = []
    lookalike: list[Path] = []
    if not people_dir.is_dir():
        return generated, lookalike
    for path in sorted(walk_files(people_dir, suffix='.md', on_error=on_error)):
        parsed = parse_filename(path)
        if not parsed or parsed.get('id_type') != 'P' or not parsed.get('is_companion'):
            continue
        if normalize_id(parsed['id_str']) != person_id:
            continue
        if parsed.get('kind') not in _GENERATED_VIEW_KINDS:
            continue
        (generated if is_generated_file(path) else lookalike).append(path)
    return generated, lookalike


def _merged_written_files(archive_root: Path, person_id: str, record: Path) -> list[Path]:
    """The merged person's other files that hold the owner's words: the
    separate research file, and any file named for the person that no tool
    generated. A research file with nothing but the template's words in it is
    left out; one that cannot be read is listed."""
    template = {line.strip() for line in
                strip_purpose_block(research_template_text(archive_root)).splitlines()}
    written: list[Path] = []
    for path in sorted(walk_files(archive_root / 'people', suffix='.md')):
        parsed = parse_filename(path)
        if (path == record or not parsed or parsed.get('id_type') != 'P'
                or normalize_id(parsed['id_str']) != person_id or is_generated_file(path)):
            continue
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeDecodeError):
            written.append(path)
            continue
        body = strip_purpose_block(FRONT_RE.sub('', text, count=1))
        if any(line.strip() and line.strip() not in template for line in body.splitlines()):
            written.append(path)
    return written


def _final_survivor(profiles: dict[str, tuple[Path, dict]], person_id: str) -> str:
    """Follow a `merged_into` chain to its living end (cycle-safe).

    SPEC §9: tools resolve references *through* merged_into. Used to name the
    chain's final survivor when someone tries to merge INTO a tombstone - the
    refusal tells them where the merge should actually land.
    """
    seen: set[str] = set()
    current = person_id
    while current not in seen:
        seen.add(current)
        entry = profiles.get(current)
        if entry is None:
            return current
        meta = entry[1]
        if not is_merged_meta(meta):
            return current
        nxt = normalize_id(str(meta.get('merged_into') or ''))
        if not nxt:
            return current
        current = nxt
    return current


def _relationship_edge_key(entry: dict, alias_map: dict[str, str] | None) -> tuple:
    """The dedupe identity of one relationships entry: (to, type, subtype,
    working answer of a guess).

    `to:` compares by resolved P-id when it resolves, else by its normalized
    text; a missing `subtype` means `biological` (the SPEC §8.2 default), so
    an explicit `subtype: biological` and an omitted one are the same edge.
    A guess also keys on the working answer it names (`hypothesis:`), the
    rule the fold uses, so two records guessing one tie for different
    reasons both survive a merge with their links.
    """
    to_raw = str(entry.get('to') or '')
    to_key = resolve_typed_ref(to_raw, alias_map, want='P') \
        or strip_link_wrapper(to_raw).strip().lower()
    type_key = str(entry.get('type') or '').strip().lower()
    subtype_key = str(entry.get('subtype') or 'biological').strip().lower()
    guess_link = (relationship_entry_hypothesis(entry) or ''
                  if relationship_entry_is_guess(entry) else '')
    return to_key, type_key, subtype_key, guess_link


def _unreadable_merge_refusal(
    result: Result, unreadable: list[Path], archive_root: Path,
) -> Result:
    """Refuse a merge drawn from an archive this run could not fully read.

    A merge is the widest write in the tool: it rewrites claims in every
    source that names the merged person, rewrites other people's profiles,
    deletes generated views and renames the record. Every one of those
    decisions is made from a walk of the tree, so a folder that will not list
    means claims left pointing at a tombstone, prose left uncounted, and a
    merge reported as finished that is not. Nothing is written and nothing is
    half-done - the merge can simply be re-run once the folder opens, which is
    the cheap half of a very lopsided trade.
    """
    shown = ', '.join(sorted(_display_dir(d, archive_root) for d in unreadable)[:5])
    return _fail(result, 'unreadable-folders',
                 f'The merge was NOT made. {len(unreadable)} folder(s) could '
                 f'not be opened, so this run cannot see the whole archive: '
                 f'{shown}. A merge rewrites every record that mentions the '
                 f'person, and doing that from a partial picture would leave '
                 f'some of them pointing at the merged person forever, with '
                 f'nothing to show which. Usually a folder whose permissions '
                 f'changed, or a drive or network share that is not connected: '
                 f'reconnect it (or restore your access), then run the same '
                 f'`fha confirm merge` command again. Nothing was changed.')


def _display_dir(path: Path, archive_root: Path) -> str:
    """A folder's name as the human filed it - 'people/003 Hartley'."""
    try:
        return Path(path).relative_to(archive_root).as_posix()
    except ValueError:
        return str(path).replace('\\', '/')


# After a merge the survivor's record still says which name was her maiden
# name and which her married name. Each of these person name fields (SPEC
# §9) is written, when the survivor lacks it, after the first of these keys
# the record has: the person key order `fha lint` uses.
_NAME_FIELD_ANCHORS = {
    'name_at_birth': ('name_variants', 'surname', 'name', 'aliases', 'id'),
    'married_name': ('name_at_birth', 'name_variants', 'surname', 'name',
                     'aliases', 'id'),
    'also_known_as': ('married_name', 'name_at_birth', 'name_variants',
                      'surname', 'name', 'aliases', 'id'),
}


def _name_key(item) -> str:
    """How a merge compares two names: the text of a plain name or of a
    `{value:, restricted:}` entry, link wrapper stripped, case and outer
    spaces ignored. '' for an entry with no name in it."""
    text = _variant_value(item)
    return strip_link_wrapper(text).strip().lower() if text else ''


def _name_items(raw) -> list:
    """A name field's entries as a list: a list as written, one value as one
    entry, nothing for an empty field."""
    if raw is None or raw == '':
        return []
    return list(raw) if isinstance(raw, (list, tuple)) else [raw]


def _plan_merge_name_folds(survivor_meta: dict, merged_meta: dict,
                           merged_disp: str) -> dict:
    """Decide where each of the merged record's names goes on the survivor.

    A name keeps the kind its record gave it. The merged record's
    `name_at_birth` and `married_name` fill the survivor's same field when
    that is empty; when the survivor already holds a different one, the
    merged name goes into `name_variants` (display variants, SPEC §9), since
    a record has one birth name and `also_known_as` is for nicknames and
    other spellings. `also_known_as` entries are appended after the
    survivor's own, in the merged record's order. Then the merged `name` and
    `name_variants` go into `name_variants`. The typed fields are
    read first so a name the merged record files as its married name arrives
    as the married name, not as a bare variant.

    A name already shown anywhere on the survivor (`name` or any of the four
    other-name fields), or already placed by this plan, is skipped
    (`_name_key`). A `{value:, restricted: true}` entry is copied as the same
    mapping (`_render_scalar`), so the privacy marker travels with the name.

    Returns {'set': {field: rendered value}, 'also_known_as': [rendered],
    'name_variants': [rendered], 'counts': {field: n}, 'lines': [one preview
    line per name placed], 'moved': True when a name went to name_variants
    because its own field was taken, 'prefold_known': the survivor's name
    keys before the fold}.
    """
    known: set[str] = set()
    for field in ('name',) + PERSON_OTHER_NAME_FIELDS:
        for item in _name_items(survivor_meta.get(field)):
            if _name_key(item):
                known.add(_name_key(item))
    plan: dict = {
        'set': {}, 'also_known_as': [], 'name_variants': [], 'lines': [],
        'moved': False, 'prefold_known': set(known),
        'counts': {'name_variants': 0, 'name_at_birth': 0, 'married_name': 0,
                   'also_known_as': 0},
    }
    # A name the merged record marks private in any one field is private in
    # all of them (`person_alias_mirror`). Each field is placed separately
    # and a repeat is skipped, so a plain copy placed first would otherwise
    # carry the name over with no marker. Every placed copy of such a name
    # takes the marker its private entry has.
    private_markers: dict[str, object] = {}
    for _field, value, marker in person_other_name_entries(merged_meta):
        key = strip_link_wrapper(value).strip().lower()
        if marker not in (None, False, '', 'false') and key not in private_markers:
            private_markers[key] = (marker, strip_link_wrapper(value).strip())

    def with_marker(item):
        """`item`, as a `{value:, restricted:}` mapping when the merged
        record marks its name private anywhere and this copy is plain."""
        marker = private_markers.get(_name_key(item), (None,))[0]
        if marker is None or (isinstance(item, dict) and item.get('restricted')
                              not in (None, False, '', 'false')):
            return item
        return {'value': _variant_value(item), 'restricted': marker}

    def place(item, field: str, origin: str = '', note: str = '') -> None:
        """Record one placed name: its count and its preview line,
        `married_name: Margaret Hartley (from p-…)`."""
        known.add(_name_key(item))
        plan['counts'][field] += 1
        restricted = isinstance(item, dict) and \
            item.get('restricted') not in (None, False, '', 'false')
        plan['lines'].append(
            f'{field}: {_variant_value(item)} (from {merged_disp}{origin}'
            f'{", restricted" if restricted else ""}{note})')

    for field in ('name_at_birth', 'married_name'):
        held = next((_variant_value(x) for x in _name_items(survivor_meta.get(field))
                     if _name_key(x)), None)
        for item in _name_items(merged_meta.get(field)):
            if not _name_key(item) or _name_key(item) in known:
                continue
            item = with_marker(item)
            if held is None:
                plan['set'][field] = _render_scalar(item)
                held = _variant_value(item)
                place(item, field)
            else:
                plan['name_variants'].append(_render_scalar(item))
                plan['moved'] = True
                place(item, 'name_variants', origin=f"'s {field}",
                      note=f"; the survivor's {field} is already {held}")

    for item in _name_items(merged_meta.get('also_known_as')):
        if not _name_key(item) or _name_key(item) in known:
            continue
        item = with_marker(item)
        plan['also_known_as'].append(_render_scalar(item))
        place(item, 'also_known_as')

    candidates: list = [str(merged_meta['name'])] if merged_meta.get('name') else []
    candidates += _name_items(merged_meta.get('name_variants'))
    for item in candidates:
        if not _name_key(item) or _name_key(item) in known:
            continue
        item = with_marker(item)
        plan['name_variants'].append(_render_scalar(item))
        place(item, 'name_variants')

    # A name the survivor shows plain but the merged record marks private:
    # the skip above leaves the survivor's plain copy and the tombstone's
    # private entry is stripped, so the marker would be lost. A private entry
    # in the survivor's name_variants keeps it private there, as it was on
    # the merged record. Not for the survivor's own `name:`, which is public.
    survivor_private = person_restricted_names(survivor_meta)
    survivor_name = _name_key(survivor_meta.get('name'))
    for key, (marker, text) in private_markers.items():
        if key in plan['prefold_known'] and same_name_key(key) not in survivor_private \
                and key != survivor_name:
            item = {'value': text, 'restricted': marker}
            plan['name_variants'].append(_render_scalar(item))
            place(item, 'name_variants',
                  note='; the survivor lists it without the marker, which now '
                       'keeps it private there too')
    return plan


# ── The note of what a merge moved (SPEC §9 `merge_moved:`) ──────────────────
#
# Once the claims name only the survivor, nothing on disk says which of them
# came from the old record, so a merge that proved wrong could be taken apart
# only from git. The old record keeps that now, one entry per file the merge
# changed. An entry is worked out by comparing the file before and after, so
# no change can be missing from it. Where putting the old person's ID back
# makes the line what it was, naming the claim or the field is enough; any
# other line is kept word for word, as it was and as the merge left it.

# The header fields a merge repoints from one person to the other.
_MERGE_PERSON_FIELDS = ('people', 'subjects', 'relationships')
_HEADER_KEY_RE = re.compile(r'''["']?([A-Za-z_][\w-]*)["']?[ \t]*:''')


class _MergeNoteDumper(yaml.SafeDumper):
    """Writes the note the way a person would: entries indented under their
    key, a list of IDs or line numbers on one line, and words that run over
    several lines as a `|` block, line for line."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)


def _merge_note_words(dumper: yaml.SafeDumper, text: str):
    # YAML reads three rare characters as line ends too; only in double quotes,
    # where they are written out, do they come back as what they were.
    style = '"' if re.search('[\x85\u2028\u2029]', text) else '|' if '\n' in text else None
    return dumper.represent_scalar('tag:yaml.org,2002:str', text, style=style)


_MergeNoteDumper.add_representer(str, _merge_note_words)
_MergeNoteDumper.add_representer(list, lambda dumper, value: dumper.represent_sequence(
    'tag:yaml.org,2002:seq', value, flow_style=not any(isinstance(v, dict) for v in value)))


def _merge_line_places(lines: list[str]) -> tuple[list[str], set[int]]:
    """Where each line of a record sits, and which lines name its people.

    A line's place is the claim it belongs to, by ID, or its header field; ''
    for prose. The second value holds the indexes of the claims' `persons:`
    and `roles:` lines and of the header's `_MERGE_PERSON_FIELDS`.
    """
    places = [''] * len(lines)
    naming: set[int] = set()
    fm = frontmatter_fence_span(lines)
    field = ''
    for i in range(1, fm[1] if fm else 0):
        m = _HEADER_KEY_RE.match(lines[i])
        field = places[i] = m.group(1) if m else field
        if field in _MERGE_PERSON_FIELDS:
            naming.add(i)
    block = _find_claims_block(lines)
    base_indent, spans = _claim_spans(lines, *block) if block else ('', [])
    for start, end in spans:
        own = _own_id_key_line(lines, start, end, base_indent)
        if own is None:
            continue
        indent = claim_item_key_indent(lines[start:end], base_indent)
        key_re = re.compile(rf'(?:{re.escape(base_indent)}-\s+|{re.escape(indent)})([\w-]+)\s*:')
        key = ''
        for i in range(start, end):
            m = key_re.match(lines[i])
            key = m.group(1) if m else key
            places[i] = normalize_id(own[1])
            if key in ('persons', 'roles'):
                naming.add(i)
    return places, naming


def _merge_named_people(text: str, alias_map: dict[str, str] | None) -> dict[str, set[str]]:
    """{claim ID or header field: the people it names} for one record, each
    person named by ID or by a name that resolves to them."""
    named: dict[str, set[str]] = {}
    for claim in claims_in_text(text) or []:
        if isinstance(claim, dict):
            named.setdefault(normalize_id(str(claim.get('id') or '')), set()).update(
                _claim_resolved_persons(claim, alias_map))
    meta = parse_frontmatter_strict(text) or {}
    for field in _MERGE_PERSON_FIELDS:
        refs = meta.get(field)
        if field == 'relationships' and isinstance(refs, list):
            refs = [e.get('to') for e in refs if isinstance(e, dict)]
        named[field] = {resolve_typed_ref(r, alias_map, want='P') for r in link_field_refs(refs)}
    return named


def _lines_reading(lines: list[str], places: list[str], place: str, words: list[str]) -> list[int]:
    """Where `words` stand, line for line, in one claim or header field (''
    for prose). Spaces at the end of a line say nothing, so they do not count."""
    n = len(words)
    ends = [line.rstrip() for line in lines]
    words = [line.rstrip() for line in words]
    return [i for i in range(len(lines) - n + 1) if ends[i:i + n] == words
            and (place in places[i:i + n] if place else not any(places[i:i + n]))]


def _links_on(line: str) -> list[tuple[str, str, tuple[int, int]]]:
    """(the link as written, the ID it leads to, where it stands) for each link on a line."""
    return [(line[a:b], normalize_id(target), (a, b))
            for target, _shown, _part, (a, b) in extract_wikilinks(line)]


def _links_changed(was: str, now: str, survivor_id: str) -> list[tuple[str, str]]:
    """The links of one line that differ, as (was, now), or [] when anything
    but links to the survivor differs."""
    def words_between(line: str, links: list) -> list[str]:
        edges = [0, *(x for _link, _to, span in links for x in span), len(line)]
        return [line[a:b] for a, b in zip(edges[::2], edges[1::2])]

    old, new = _links_on(was), _links_on(now)
    if len(old) != len(new) or words_between(was, old) != words_between(now, new):
        return []
    pairs = [(o, n, to) for (o, _id, _at), (n, to, _span) in zip(old, new) if o != n]
    return [(o, n) for o, n, _to in pairs] if all(to == survivor_id for *_, to in pairs) else []


def _links_found(lines: list[str], naming: set[int]) -> dict[str, list[tuple[int, tuple[int, int]]]]:
    """{a link as written: every (line, place on it)}, for the links outside
    the people lines, code and the regions the tools rebuild."""
    kinds = _link_line_kinds(lines)
    found: dict[str, list[tuple[int, tuple[int, int]]]] = {}
    for i, line in enumerate(lines):
        if '[[' in line and kinds[i] != 'skip' and i not in naming:
            for link, _to, span in _links_on(line):
                found.setdefault(link, []).append((i, span))
    return found


class _Edit(NamedTuple):
    """Lines a merge changed: `old[a1:a2]` became `new[b1:b2]`, in one place."""
    place: str
    a1: int
    a2: int
    b1: int
    b2: int


def _merge_note_entry(
    file: str, before: str, after: str, merged_id: str, survivor_id: str,
    alias_map: dict[str, str] | None, stems: tuple[str, str], *, by_line: bool = True,
) -> dict:
    """What the merge changed in one file, as the note keeps it (SPEC §9).

    `by_line` is how a merge writes it: `lines` holds each line where the
    survivor's ID went in, and `links` each link as it was and is. Without it
    the entry is the one an older merge wrote, with no `lines` and only line
    numbers under `links`; `confirm unmerge` compares such a note with it.

    `stems` is the survivor's file name and the old record's, which the links
    carry with `links: obsidian`. To get the text before back: on the people
    lines of each claim and field listed, and on the `links` lines, put the
    old name and ID where the survivor's are, then put each `changed` line
    back as it was. The comparison here is made after that swap, so what it
    leaves over is exactly what has to be kept word for word. A claim or
    field that named both of them is never swapped: only its own words say
    which entry was whose.
    """
    old, new = (text.replace('\r\n', '\n').split('\n') for text in (before, after))
    survivor_re = _person_token_re(survivor_id)
    old_places, old_naming = _merge_line_places(old)
    places, naming = _merge_line_places(new)

    def people_lines(lines: list[str], at: list[str], on: set[int], place: str) -> list[str]:
        return [lines[i] for i in sorted(on) if at[i] == place]

    named = _merge_named_people(before, alias_map)
    moved = {p for p, people in named.items() if merged_id in people
             and people_lines(old, old_places, old_naming, p)
             != people_lines(new, places, naming, p)}
    both = {p for p in moved if survivor_id in named[p]
            or any(survivor_re.search(ln) for ln in people_lines(old, old_places, old_naming, p))}

    def put_back(line: str) -> str:
        return survivor_re.sub(fmt_id_display(merged_id), line.replace(*stems))

    swapped = [put_back(line) if i in naming and places[i] in moved - both else line
               for i, line in enumerate(new)]
    kinds = _link_line_kinds(new)
    links: list = []
    link_items: list[dict] = []
    relinked: list[_Edit] = []
    edits: list[_Edit] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, swapped).get_opcodes():
        if tag == 'equal':
            continue
        spans = [(i1, i2, j1, j2)]
        if i2 - i1 == j2 - j1:      # changed one for one: each line on its own
            spans = [(i1 + k, i1 + k + 1, j1 + k, j1 + k + 1) for k in range(i2 - i1)]
        for a1, a2, b1, b2 in spans:
            was, now = old[a1:a2], new[b1:b2]
            if was == swapped[b1:b2]:
                continue
            at = places[b1:b2] if by_line and now else old_places[a1:a2] + places[b1:b2]
            place = next((p for p in at if p), '')
            edit = _Edit(place, a1, a2, b1, b2)
            if by_line:
                pairs = _links_changed(was[0], now[0], survivor_id) if len(was) == len(now) == 1 \
                    and b1 not in naming and kinds[b1] != 'skip' else []
                if pairs:
                    link_items += [{'line': b1 + 1, 'was': o, 'now': n} for o, n in pairs]
                    relinked.append(edit)
                    continue
            elif place not in moved and was == [put_back(line) for line in now]:
                links.append(b1 + 1)
                continue
            edits.append(edit)

    lines: list[dict] = []
    if by_line:
        written = {i for e in edits for i in range(e.b1, e.b2) if new[i] not in old[e.a1:e.a2]}
        lines = [{'in': places[i], 'line': i + 1, 'now': new[i]} for i in sorted(naming)
                 if places[i] in moved and survivor_re.search(new[i])
                 and (i in written or swapped[i] != new[i])]
        # A link on a line that is kept whole, since more than the link changed there.
        link_items += [{'line': i + 1, 'was': o, 'now': n} for e in edits for i in range(e.b1, e.b2)
                       if i not in naming and new[i] not in old[e.a1:e.a2]
                       for o, n in next(filter(None, (_links_changed(line, new[i], survivor_id)
                                                      for line in old[e.a1:e.a2])), [])]
        links = sorted(link_items, key=lambda x: x['line'])
        # Where the merge left a link of the same words alone, his own words
        # around the link are what tells the two apart, so the line is kept too.
        found_links = _links_found(new, naming)
        twins = {x['now'] for x in links
                 if len(found_links.get(x['now'], ())) > sum(y['now'] == x['now'] for y in links)}
        edits += [e for e in relinked if any(x['line'] == e.b1 + 1 and x['now'] in twins for x in links)]
        edits.sort(key=lambda e: e.b1)
    changed = [{**({'in': e.place} if e.place else {}), 'line': e.b1 + 1,
                **({'was': '\n'.join(old[e.a1:e.a2])} if e.a2 > e.a1 else {}),
                **({'now': '\n'.join(new[e.b1:e.b2])} if e.b2 > e.b1 else {})} for e in edits]
    found = [p for p in dict.fromkeys(places) if p in moved]
    entry = {'file': file,
             'claims': [p for p in found if id_type_of(p) == 'C'],
             'fields': [p for p in found if id_type_of(p) != 'C'],
             'named_both': [p for p in found if p in both],
             'lines': lines, 'links': links, 'changed': changed}
    return {key: value for key, value in entry.items() if value}


def _merge_note(
    archive_root: Path, planned: dict[Path, tuple[str, str]], merged_path: Path,
    survivor_path: Path, merged_id: str, survivor_id: str, alias_map: dict[str, str] | None,
) -> list[dict]:
    """The note's entries for a planned merge, one per file it changes.

    The records that named the old person come first, since which claims were
    his is what a reader wants to know; the survivor and the old record itself
    come last. The old record is compared without the merge's own fields, so
    its line numbers do not depend on how long the note is.
    """
    entries: list[dict] = []
    last = [p for p in (survivor_path, merged_path) if p in planned]
    for path in [p for p in planned if p not in last] + last:
        before, after = planned[path]
        if path == merged_path:
            for key in _MERGE_OWN_FIELDS:
                after = _remove_fm_key(after, key)
        entries.append(_merge_note_entry(
            path.relative_to(archive_root).as_posix(), before, after, merged_id, survivor_id,
            alias_map, (survivor_path.stem, merged_path.stem)))
    return entries


def _add_merge_note(text: str, entries: list[dict]) -> str:
    """The tombstone's text with the note under its other merge fields."""
    lines = text.splitlines()
    fm = frontmatter_fence_span(lines)
    _start, at = _fm_key_span(lines, fm[0], fm[1], 'merged_date')
    note = yaml.dump({MERGE_NOTE_FIELD: entries}, Dumper=_MergeNoteDumper, sort_keys=False,
                     allow_unicode=True, width=10 ** 9).split('\n')[:-1]
    note[0] += '  # what this merge changed, file by file, so it can be taken apart'
    lines[at:at] = note
    return '\n'.join(lines) + ('\n' if text.endswith('\n') else '')


def run_confirm_merge(
    archive_root: Path, *, person_merged: str, into: str, reason: str,
    dry_run: bool = False,
) -> Result:
    """Enact a human-confirmed identity merge - the full SPEC §9 write.

    `data` is {'status', 'merged', 'survivor', 'folded': {counts},
    'relinked_claims', 'relinked_profiles', 'prose_refs_remaining',
    'renamed_to', 'deleted_views'}. The plan is built completely in memory
    (validation, folds, tombstone, every relink, the generated companion
    views to delete) before anything is written; `--dry-run` prints that
    plan as per-file unified diffs plus the pending rename/deletions and
    writes nothing. Live mode applies with an undo journal and rolls
    everything back on any failure. The merged record keeps `merge_moved:`,
    its note of every change the run made (`_merge_note`), so a merge that
    proves wrong can be taken apart. Exit: 0 clean or idempotent `already`;
    1 when the merge landed but carries warnings (a last look that could not be compared,
    evidence of a relationship between the two); 3 for a refusal or a
    rolled-back failure.

    Deliberately out of scope: the split (`confirm separate` stays a guided
    human task, SPEC §9) and evidence judgment - the merge-identities skill
    lays out the case and the human decides; this verb enacts, warning (never
    refusing) when the records themselves hint the two may be different
    people.
    """
    result = Result(data={
        'status': None, 'merged': None, 'survivor': None, 'folded': {},
        'relinked_claims': 0, 'relinked_profiles': 0,
        'prose_refs_remaining': 0, 'renamed_to': None, 'deleted_views': [],
    })

    # ── Validation: everything refusable is refused before any write ────────
    for label, pid in (('person to merge', person_merged), ('--into survivor', into)):
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            return _fail(result, 'invalid-id',
                         f'The {label} argument {pid!r} is not a valid person ID. '
                         'p-ids look like p-de957bcda1.')
    pm, ps = normalize_id(person_merged), normalize_id(into)
    pm_disp, ps_disp = fmt_id_display(pm), fmt_id_display(ps)
    result.data['merged'] = pm_disp
    result.data['survivor'] = ps_disp
    if pm == ps:
        return _fail(result, 'same-person',
                     'A person cannot be merged into themselves - pass two '
                     'different P-ids.')
    if not (reason or '').strip():
        return _fail(result, 'failed',
                     'Pass --reason "<why you decided these are one person>" - it '
                     'is kept on the tombstone as merge_reason: so the decision '
                     'is never lost.')
    reason = reason.strip()

    # One recorder for every walk this merge makes (people, sources, and the
    # prose sweep). A merge rewrites claims and profiles across the whole
    # archive and then renames the merged record, so it must see the whole
    # archive: a folder that will not list leaves claims still pointing at the
    # tombstone while the run reports how many it relinked. Checked twice
    # against the same list - once here, so a person hidden by a shut folder
    # is not reported as a bad ID, and once when the plan is complete, before
    # the first write.
    unreadable: list[Path] = []
    on_error = unreadable_dir_recorder(unreadable)

    profiles = _scan_person_profiles(archive_root, on_error)
    if unreadable:
        return _unreadable_merge_refusal(result, unreadable, archive_root)
    for label, pid in (('person to merge', pm), ('--into survivor', ps)):
        if pid not in profiles:
            # A not-found here is exit 3 (via _fail), NOT the exit-1 posture the
            # other `confirm` verbs use for a missing target. Deliberate: merge
            # reserves exit 1 for "the merge LANDED but carries warnings", so a
            # not-found returning 1 would be indistinguishable from a successful
            # merge-with-homework - the one confusion this verb must not create
            # (audit flag 14; TOOLING §14a3).
            return _fail(result, 'not-found',
                         f'No person record for {fmt_id_display(pid)} (the {label}) '
                         f'under {archive_root / "people"}. Check the ID with '
                         f'`fha find {fmt_id_display(pid)}`.')
    merged_path, merged_meta = profiles[pm]
    survivor_path, survivor_meta = profiles[ps]

    # Idempotence and chain checks come before anything else so a re-run of a
    # finished merge is a clean no-op, matching confirm cooccur's `already`.
    if is_merged_meta(merged_meta):
        existing_target = normalize_id(str(merged_meta.get('merged_into') or ''))
        if existing_target == ps:
            result.data['status'] = 'already'
            result.add('info',
                       f'{pm_disp} is already merged into {ps_disp}. Nothing to do.')
            return result
        return _fail(result, 'already-merged-elsewhere',
                     f'{pm_disp} is already merged into '
                     f'{fmt_id_display(existing_target) or "another person"}. To '
                     f'move it to {ps_disp} instead, take the earlier merge apart '
                     f'first (fha confirm unmerge {pm_disp} --dry-run), then re-run.')
    if is_merged_meta(survivor_meta):
        final = _final_survivor(profiles, ps)
        final_disp = fmt_id_display(final)
        return _fail(result, 'merged-survivor',
                     f'{ps_disp} is itself merged (a tombstone). Merge into the '
                     f'chain\'s final survivor instead: fha confirm merge '
                     f'{pm_disp} --into {final_disp} --reason "..."')

    dest = merged_path.with_name(f'MERGED-INTO-{ps_disp}__{merged_path.name}')
    if dest.exists():
        return _fail(result, 'rename-collision',
                     f'Cannot rename the merged record: {dest.name} already exists '
                     f'in {dest.parent}. Move that file aside, then retry.')

    # The merged person's generated companion views (timeline, sources-index,
    # draft-queue) go with the merge: they describe a life the survivor now
    # owns, and left behind they sit beside the tombstone forever (refresh
    # only regenerates for curated persons, and the tombstone's tier is
    # stripped below). A companion-NAMED file without the GENERATED header is
    # human-owned: it is left in place and named as a loose end.
    view_files, view_lookalikes = _merged_companion_views(archive_root, pm, on_error)
    result.data['deleted_views'] = [str(p) for p in view_files]
    if view_lookalikes:
        names = ', '.join(p.name for p in view_lookalikes)
        result.add('warning',
                   f'{names}: named like a generated companion view of the '
                   'merged person but missing the GENERATED header, so it is '
                   'human-written and was left in place. Review it and remove '
                   'or rename it by hand if it is stale.')

    # Names resolve through the archive-wide alias map (built from every person
    # record), so an ambiguous name - two people sharing it - never resolves
    # and is never relinked by guess; that is lint's clash to surface.
    alias_map = build_alias_map(
        dict(meta, id=pid) for pid, (_p, meta) in profiles.items()
    )
    token_re = _person_token_re(pm)

    # ── Plan: survivor folds ────────────────────────────────────────────────
    folded = {'name_variants': 0, 'name_at_birth': 0, 'married_name': 0,
              'also_known_as': 0, 'aliases': 0, 'external_ids': 0,
              'external_reviewed': 0, 'external_duplicates': 0, 'relationships': 0}
    try:
        survivor_before = read_text_exact(survivor_path)
        merged_before = read_text_exact(merged_path)
    except OSError as e:
        return _fail(result, 'failed', f'cannot read the person records: {e}')

    survivor_text = survivor_before

    # Fold names so the survivor still says which was the birth name, which
    # the married name and which the nicknames (`_plan_merge_name_folds`),
    # deduped against every name the survivor already shows. A restricted
    # `{value:, restricted: true}` mapping folds as a mapping (SPEC §18) so
    # the privacy flag travels with the name.
    name_plan = _plan_merge_name_folds(survivor_meta, merged_meta, pm_disp)
    folded.update(name_plan['counts'])
    fold_variant_items: list[str] = name_plan['name_variants']
    # The PRE-fold display names: the aliases fold compares against what the
    # survivor knew before, since the freshly folded names are exactly what
    # the aliases mirror needs to gain.
    survivor_prefold_known = name_plan['prefold_known']
    merged_name_candidates: list[object] = []
    if merged_meta.get('name'):
        merged_name_candidates.append(str(merged_meta['name']))
    merged_variants = merged_meta.get('name_variants') or []
    if isinstance(merged_variants, (list, tuple)):
        merged_name_candidates.extend(merged_variants)

    # Fold alias stems. The survivor's aliases: is the tool-maintained mirror
    # (id + name + variants + human stems); when it exists, the folded names
    # join it so the mirror stays complete. When it does not exist, only the
    # merged record's HUMAN STEMS force its creation - name/variants already
    # resolve through the name_variants fold above. A RESTRICTED variant's
    # value never enters aliases: as plain text - it would strip the privacy
    # marker from a name someone no longer uses; it resolves through the
    # folded `{value:, restricted: true}` mapping instead (SPEC §18).
    def _alias_strings(meta: dict) -> list[str]:
        return [alias_key_text(str(a)).strip() for a in (meta.get("aliases") or [])]

    def _is_restricted_variant(variant) -> bool:
        return isinstance(variant, dict) and \
            variant.get('restricted') not in (None, False, '', 'false')

    survivor_alias_known = {a.lower() for a in _alias_strings(survivor_meta) if a}
    survivor_alias_known |= survivor_prefold_known
    survivor_alias_known.add(ps)
    # Every name the merged record files in a name field arrives on the
    # survivor through the name fold above, so its mirror in the merged
    # aliases: is not a hand-typed stem and does not create the survivor's.
    merged_variant_values = {v.strip().lower() for v in
                             (_variant_value(x) for x in merged_name_candidates) if v}
    merged_variant_values |= {value.lower() for _field, value, _marker
                              in person_other_name_entries(merged_meta)}
    merged_public_names = [
        v for v in (_variant_value(x) for x in merged_name_candidates
                    if not _is_restricted_variant(x)) if v
    ]
    merged_stems: list[str] = []
    fold_alias_items: list[str] = []
    # A name the merged record marks restricted in any of its name fields
    # stays off the survivor's aliases: even when a hand edit had put it in
    # the merged record's own list: the survivor carries no marker for it.
    merged_private = person_restricted_names(merged_meta)
    for a in _alias_strings(merged_meta):
        if not a or normalize_id(a) == pm or id_type_of(a):
            continue
        if same_name_key(a) in merged_private:
            continue   # a copy with two spaces or a separate accent mark too
        if a.lower() not in merged_variant_values:
            merged_stems.append(a)
    survivor_has_aliases = bool(survivor_meta.get('aliases'))
    alias_candidates: list[str] = []
    if survivor_has_aliases:
        alias_candidates = merged_public_names + merged_stems
    elif merged_stems:
        alias_candidates = merged_stems
    for a in alias_candidates:
        if a.strip().lower() in survivor_alias_known:
            continue
        survivor_alias_known.add(a.strip().lower())
        fold_alias_items.append(_yaml_inline(a))
        folded['aliases'] += 1
    if fold_alias_items and not survivor_has_aliases:
        # The fold is about to CREATE the survivor's aliases: list. A
        # non-empty aliases: list must carry the record's own ID (lint W111),
        # so the merge writes it first rather than minting a warning. Not
        # counted in folded['aliases']: it is the survivor's own id, nothing
        # folded from the merged record.
        fold_alias_items.insert(0, ps_disp)

    # Fold the pages on other sites (SPEC A.7): each page keeps its own last
    # look, and a second page on one site becomes an extra page of the survivor.
    site_config = load_fha_yaml(archive_root).get('site')
    own_tree = site_config.get('ancestry_tree') if isinstance(site_config, dict) else None
    page_plan = _plan_page_folds(survivor_meta, merged_meta,
                                 str(own_tree).strip() if own_tree else None)
    folded.update(page_plan['counts'])
    for line in page_plan['warnings']:
        result.add('warning', line)

    # Fold relationships entries not already present (same to+type+subtype);
    # an edge pointing AT the survivor is evidence the two may be different
    # people, so it is skipped and warned about, never copied as a self-edge.
    def _rel_entries(meta: dict) -> list[dict]:
        block = meta.get('relationships')
        return [e for e in block if isinstance(e, dict)] if isinstance(block, list) else []

    survivor_edges = {_relationship_edge_key(e, alias_map) for e in _rel_entries(survivor_meta)}
    survivor_block_claims = {
        cid for e in _rel_entries(survivor_meta) for cid in relationship_entry_claim_ids(e)
    }
    survivor_links: dict[tuple, set[str]] = {}
    for e in _rel_entries(survivor_meta):
        if relationship_entry_hypothesis(e):
            survivor_links.setdefault(_relationship_edge_key(e, alias_map)[:3], set()).add(
                relationship_entry_hypothesis(e))
    fold_rel_entries: list[dict] = []
    skipped_self_types: list[str] = []
    for entry in _rel_entries(merged_meta):
        to_resolved = resolve_typed_ref(str(entry.get('to') or ''), alias_map, want='P')
        if to_resolved in (ps, pm):
            skipped_self_types.append(str(entry.get('type') or 'relationship'))
            continue
        edge_key = _relationship_edge_key(entry, alias_map)
        entry_cids = relationship_entry_claim_ids(entry)
        # A working-answer link the survivor's entries for this tie lack is
        # carried over too, so the fold below can add it (never lost in a
        # merge); an unlinked guess still matches the survivor's linked one.
        link = relationship_entry_hypothesis(entry)
        brings_link = bool(link) and link not in survivor_links.get(edge_key[:3], set())
        if relationship_entry_is_guess(entry) and not link and any(
                k[:3] == edge_key[:3] and k[3] for k in survivor_edges):
            continue
        if edge_key in survivor_edges and not set(entry_cids) - survivor_block_claims \
                and not brings_link:
            continue
        if link:
            survivor_links.setdefault(edge_key[:3], set()).add(link)
        # A tie the survivor already lists still brings its claims along:
        # the fold appends the entry and the collapse below merges its
        # claims into the survivor's one entry for that person and role.
        survivor_edges.add(edge_key)
        fold_rel_entries.append(entry)
        survivor_block_claims.update(entry_cids)
        folded['relationships'] += 1
    if skipped_self_types:
        result.add('warning',
                   'The record being merged lists a relationship to the survivor '
                   f'({", ".join(sorted(set(skipped_self_types)))}) - evidence the '
                   'two may be different people. Re-check the decision if in '
                   'doubt; that edge was not copied onto the survivor.')
    # A pair the human earlier noted as two different people still merges when
    # he asks (evidence warns, never refuses), but he should hear about the
    # earlier note, and how to clear it if that note was the mistake. The note
    # is left alone here: clearing it would join the merge's undo journal, and
    # the duplicate scan skips merged records anyway.
    noted_on = load_not_same_person(archive_root)
    if frozenset((pm, ps)) in noted_on:
        when = noted_on[frozenset((pm, ps))]
        result.add('warning',
                   f'{"On " + when if when else "Earlier"} you noted {pm_disp} and '
                   f'{ps_disp} as two different people. The merge went ahead because '
                   'you asked for it; if that earlier note was the mistake, clear it '
                   f'with fha confirm undismiss {pm_disp} {ps_disp} --not-same-person.')

    try:
        survivor_text = _fold_fm_list(survivor_text, 'name_variants', fold_variant_items)
        for field, rendered in name_plan['set'].items():
            survivor_text = _set_fm_scalar(survivor_text, field, rendered,
                                           insert_after=_NAME_FIELD_ANCHORS[field])
        survivor_text = _fold_fm_list(survivor_text, 'also_known_as',
                                      name_plan['also_known_as'],
                                      insert_after=_NAME_FIELD_ANCHORS['also_known_as'])
        survivor_text = _fold_fm_list(survivor_text, 'aliases', fold_alias_items,
                                      insert_after=('name_variants', 'name', 'id'))
        # The survivor's own name and every public variant it now carries are
        # in its aliases: too (SPEC §9), even on a record written before the
        # mirror was kept, so the merged names show up in Obsidian's [[ list.
        survivor_text, _, _ = sync_person_aliases(survivor_text)
        before_pages = survivor_text
        survivor_text = _apply_page_folds(survivor_text, page_plan)
        page_comments = comments_dropped(before_pages, survivor_text)
        survivor_text = _fold_relationship_entries(survivor_text, fold_rel_entries)
        survivor_text, _merged = collapse_relationship_entries(
            survivor_text,
            resolve=lambda ref: resolve_typed_ref(ref, alias_map, want='P'))
        # The survivor's own relationships may name the merged person; those
        # entries repoint like any other profile's (the self-edge they become
        # is covered by the evidence warning above).
        survivor_text, survivor_self_relinks = _relink_relationship_targets(
            survivor_text, pm, ps, alias_map, token_re)
        problem = _merge_fm_problem(survivor_before, survivor_text,
                                    _MERGE_SURVIVOR_KEYS)
    except _EditRefused as e:
        return _fail(result, 'refused',
                     f'{survivor_path.name}: {e}. Nothing was written.')
    if problem is not None:
        return _fail(result, 'refused',
                     f'{survivor_path.name}: {problem}, so the merge was '
                     'abandoned. Nothing was written.')
    if survivor_self_relinks:
        result.add('warning',
                   f'The survivor\'s own relationships: block listed the merged '
                   f'person {survivor_self_relinks} time(s) - those entries now '
                   'point at the survivor themselves. Evidence the two may be '
                   'different people; review (and likely remove) those entries.')

    # ── Plan: tombstone ─────────────────────────────────────────────────────
    # Folds and strip land together: a folded name or sourced relationship
    # left on the tombstone would clash as an alias or trip W115 (the
    # reconciliation check has no merged filter), so steps 2 and 3 of SPEC §9
    # are one atomic plan.
    try:
        tombstone_text = _remove_fm_key(merged_before, 'name_variants')
        tombstone_text = _remove_fm_key(tombstone_text, 'relationships')
        # The tier goes too: a tombstone is a redirect, not a profile (SPEC
        # §9), and a `tier: curated` left behind would keep `fha views
        # refresh` regenerating companion views for a person who no longer
        # exists as an identity. Absent tier reads as stub everywhere.
        tombstone_text = _remove_fm_key(tombstone_text, 'tier')
        # A note left by an earlier merge that was taken apart by hand.
        tombstone_text = _remove_fm_key(tombstone_text, MERGE_NOTE_FIELD)
        before_pages = tombstone_text
        tombstone_text = _strip_external_id_keys(tombstone_text, page_plan['strip_ids'])
        tombstone_text = _strip_external_id_keys(
            tombstone_text, page_plan['strip_days'], 'external_reviewed')
        if page_plan['strip_extras']:
            tombstone_text = _remove_fm_key(tombstone_text, EXTERNAL_DUPLICATES)
        page_comments += comments_dropped(before_pages, tombstone_text)
        if page_comments:
            result.add('warning',
                       'Comments typed beside a page or a day on another site do not come along '
                       'in a merge, and go with the line they were on: '
                       f'{"; ".join(page_comments)}. '
                       'Copy them into the survivor\'s research notes if they matter.')
        tombstone_text = _replace_fm_inline_list(tombstone_text, 'aliases', [pm_disp])
        tombstone_text = _set_fm_scalar(tombstone_text, 'status', 'merged')
        tombstone_text = _set_fm_scalar(tombstone_text, 'merged_into', ps_disp)
        tombstone_text = _set_fm_scalar(tombstone_text, 'merge_reason', _yaml_inline(reason))
        tombstone_text = _set_fm_scalar(tombstone_text, 'merged_date', _today())
        # The same person: where the tombstone said nothing about being alive
        # (`unknown`, the default every new stub is minted with, or no line)
        # and the survivor is recorded as dead, the tombstone says so too, so
        # it never keeps a dead ancestor out of shared output. Only `false` is
        # copied: a living survivor is already withheld on his own record, and
        # a copied `true` would keep hiding him after he dies and is marked
        # `living: false`, until someone hand-edits the merged file. An
        # explicit `living: true` on the tombstone stays: it is someone's word.
        merged_living = normalize_living(merged_meta.get('living'))
        survivor_living = normalize_living(survivor_meta.get('living'))
        if merged_living in (None, 'unknown') and survivor_living == 'false':
            tombstone_text = _set_fm_scalar(tombstone_text, 'living', survivor_living)
        problem = _merge_fm_problem(merged_before, tombstone_text,
                                    _MERGE_TOMBSTONE_KEYS)
    except _EditRefused as e:
        return _fail(result, 'refused',
                     f'{merged_path.name}: {e}. Nothing was written.')
    if problem is not None:
        return _fail(result, 'refused',
                     f'{merged_path.name}: {problem}, so the merge was abandoned. '
                     'Nothing was written.')

    # ── Plan: relink claims + source frontmatter, then other profiles ───────
    planned: dict[Path, tuple[str, str]] = {}
    if survivor_text != survivor_before:
        planned[survivor_path] = (survivor_before, survivor_text)
    planned[merged_path] = (merged_before, tombstone_text)

    text_cache: dict[Path, str] = {
        survivor_path: survivor_text, merged_path: tombstone_text,
    }
    relinked_claims = 0
    relinked_profiles = 0
    both_named_claims: list[str] = []
    edited_claim_meta: list[dict] = []
    sources_dir = archive_root / 'sources'
    if sources_dir.is_dir():
        for path in read_ahead(
                sorted(walk_files(sources_dir, suffix='.md', on_error=on_error))):
            try:
                before = read_text_exact(path)
            except OSError as e:
                return _fail(result, 'failed', f'cannot read {path}: {e}')
            try:
                rec = read_record(path)
            except Exception:  # noqa: BLE001 - handled by the token check below
                rec = None
            if rec is not None and rec.get('unfenced_claims'):
                if any(pm in _claim_resolved_persons(c, alias_map)
                       for c in rec.get('claims') or [] if isinstance(c, dict)):
                    return _fail(result, 'refused',
                                 f'{path} keeps its claims outside a ```yaml fence '
                                 'and they reference the person being merged. Wrap '
                                 'the block first (`fha lint --fix-claims-fence` '
                                 'offers to), then re-run. Nothing was written.')
            try:
                text, edited, both = relink_claims_in_source(
                    before, pm, ps, alias_map, token_re)
                text, people_changed = _relink_people_frontmatter(
                    text, pm, ps, alias_map, token_re)
            except _EditRefused as e:
                return _fail(result, 'refused',
                             f'{path}: {e}. Nothing was written.')
            relinked_claims += len(edited)
            both_named_claims.extend(both)
            if rec is not None and edited:
                edited_ids = {normalize_id(str(x)) for x in edited if is_valid_id(str(x))}
                for c in rec.get('claims') or []:
                    if isinstance(c, dict) and \
                            normalize_id(str(c.get('id') or '')) in edited_ids:
                        edited_claim_meta.append(c)
            if people_changed:
                relinked_profiles += 1
            if text != before:
                planned[path] = (before, text)
                text_cache[path] = text
            else:
                text_cache[path] = before

    for pid, (path, _meta) in profiles.items():
        if path in (merged_path, survivor_path):
            continue
        try:
            before = read_text_exact(path)
        except OSError as e:
            return _fail(result, 'failed', f'cannot read {path}: {e}')
        try:
            text, n_changed = _relink_relationship_targets(
                before, pm, ps, alias_map, token_re)
        except _EditRefused as e:
            return _fail(result, 'refused', f'{path}: {e}. Nothing was written.')
        if n_changed:
            relinked_profiles += 1
            planned[path] = (before, text)
        text_cache[path] = text

    # An event's subjects: and people: follow the identity the same way a
    # source's people: does, so the merged wedding names one Thomas, not
    # two (SPEC §15a: a merged person resolves to the survivor everywhere).
    relinked_events = 0
    for path in event_files(archive_root, on_error=on_error):
        try:
            before = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            continue    # lint names an event file it cannot read (W175)
        text = before
        try:
            for key in ('subjects', 'people'):
                text, _changed = _relink_people_frontmatter(
                    text, pm, ps, alias_map, token_re, key=key)
        except _EditRefused as e:
            return _fail(result, 'refused', f'{path}: {e}. Nothing was written.')
        if text != before:
            relinked_events += 1
            planned[path] = (before, text)
        text_cache[path] = text

    result.data['folded'] = folded
    result.data['relinked_events'] = relinked_events
    result.data['relinked_claims'] = relinked_claims
    result.data['relinked_profiles'] = relinked_profiles
    result.data['renamed_to'] = str(dest)

    if both_named_claims:
        ids = ', '.join(dict.fromkeys(fmt_id_display(c) for c in both_named_claims))
        result.add('warning',
                   f'Relationship claim(s) {ids} recorded an edge between these '
                   'two people - evidence they may be two different people. '
                   'Review those claims after the merge (they now name only the '
                   'survivor).')

    # W115 heads-up: the reverse reconciliation check expects an opted-in
    # relationships: block to APPLY every accepted kin claim naming its
    # person. Relinked accepted kin claims the survivor's block does not link
    # will surface as W115 - warn now so the human is not surprised by lint.
    survivor_opted_in = bool(_rel_entries(survivor_meta)) or bool(fold_rel_entries)
    if survivor_opted_in:
        uncovered = []
        for c in edited_claim_meta:
            if str(c.get('status') or '').strip().lower() != 'accepted':
                continue
            if str(c.get('type') or '').strip().lower() not in _TOMBSTONE_KIN_TYPES:
                continue
            cid = normalize_id(str(c.get('id') or ''))
            if cid and cid not in survivor_block_claims:
                uncovered.append(fmt_id_display(cid))
        if uncovered:
            result.add('warning',
                       f'The survivor\'s relationships: block does not yet apply '
                       f'accepted claim(s) {", ".join(uncovered)}, which now name '
                       'them - `fha lint` will list this (W115). Add the entries '
                       'to the block, or remove the block if it is not meant to '
                       'be complete.')

    # Prose mentions are deliberately left for W107's gradual-cleanup list
    # (SPEC §9); count them against the PLANNED text state so the number is
    # what lint will actually see after the merge. Generated views are
    # skipped - they are rebuilt, not cleaned up.
    prose_refs = 0
    for tree in ('people', 'sources', 'notes', 'places'):
        tree_dir = archive_root / tree
        if not tree_dir.is_dir():
            continue
        for path in sorted(walk_files(tree_dir, on_error=on_error)):
            if not path.is_file() or path.suffix.lower() not in ('.md', '.yaml', '.yml'):
                continue
            if path == merged_path:
                continue
            text = text_cache.get(path)
            if text is None:
                try:
                    text = path.read_text(encoding='utf-8', errors='ignore')
                except OSError:
                    continue
            # A whole generated file, not his own record with a generated summary.
            if is_generated_text(text, after_frontmatter=is_place_note_path(path, archive_root)):
                continue
            if MERGE_NOTE_FIELD in text:    # an earlier merge's note only quotes IDs
                text = '\n'.join(without_merge_note(text.splitlines()))
            prose_refs += len(token_re.findall(text))
    result.data['prose_refs_remaining'] = prose_refs

    # The plan is complete; nothing has been written yet. This is the last
    # honest moment to refuse, and the reason to refuse is that the plan was
    # drawn from an archive this run could not fully read.
    if unreadable:
        return _unreadable_merge_refusal(result, unreadable, archive_root)

    has_warnings = any(m.level == 'warning' for m in result.messages)

    # The links the merge re-points to the survivor are written in the
    # archive's link form (SPEC §18), in the preview and the write alike.
    links = link_writer(archive_root)
    links.find_claim_links(after for _before, after in planned.values())   # one pass for all
    planned = {path: (before, convert_written_links(before, after, links))
               for path, (before, after) in planned.items()}

    # With links: obsidian, every link that names the merged person, by ID
    # or by the file name the tombstone rename retires, is pointed at the
    # survivor across the archive (SPEC §18). Folded into `planned`, so the
    # preview shows it and the undo journal covers it.
    link_edits = plan_rename_links(
        archive_root,
        rename_link_writer(archive_root, None, [pm], stems={pm: dest.stem},
                           survivors={pm: ps}),
        pending={path: after for path, (_before, after) in planned.items()})
    for edit in link_edits:
        before = planned[edit.path][0] if edit.path in planned else edit.before
        planned[edit.path] = (before, edit.after)
        if edit.path != merged_path:
            prose_refs -= (len(token_re.findall(edit.before))
                           - len(token_re.findall(edit.after)))
    prose_refs = max(prose_refs, 0)
    result.data['prose_refs_remaining'] = prose_refs
    links_line = rename_links_message(link_edits, dry_run=dry_run,
                                      target=f"the survivor's file ({ps_disp})")

    # Every edit of the run is in the plan now, so the note can list them all.
    # The preview shows the tombstone without it: it repeats the diffs beside it.
    shown = dict(planned)
    tombstone_text = _add_merge_note(planned[merged_path][1], _merge_note(
        archive_root, planned, merged_path, survivor_path, pm, ps, alias_map))
    problem = _merge_fm_problem(merged_before, tombstone_text, _MERGE_TOMBSTONE_KEYS)
    if problem is not None:
        return _fail(result, 'refused',
                     f'{merged_path.name}: {problem}, so the merge was abandoned. '
                     'Nothing was written.')
    planned[merged_path] = (merged_before, tombstone_text)

    left_behind = _merge_left_behind(
        survivor_meta, merged_meta, FRONT_RE.sub('', survivor_before, count=1),
        FRONT_RE.sub('', merged_before, count=1))
    left_behind += [f'the file {p.name}'
                    for p in _merged_written_files(archive_root, pm, merged_path)]
    result.data['left_behind'] = left_behind

    # ── Dry-run: the complete, honest preview ───────────────────────────────
    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would merge {pm_disp} into {ps_disp}.')
        _add_name_lines(result, name_plan, ps_disp, dry_run=True)
        for line in page_plan['lines']:
            result.add('info', f'[dry-run] {line}')
        if left_behind:
            result.add('info',
                       f'[dry-run] Would stay on the old record, not copied to {ps_disp}: '
                       + ', '.join(left_behind) + '.')
        for path, (before, after) in shown.items():
            for dline in difflib.unified_diff(
                before.splitlines(), after.splitlines(),
                fromfile=f'{path} (before)', tofile=f'{path} (after)', lineterm='',
            ):
                result.add('info', dline)
        result.add('info',
                   '[dry-run] Would note every change above on the old record (merge_moved:), '
                   'so the merge can be taken apart if it proves wrong.')
        result.add('info', f'[dry-run] Would rename {merged_path.name} -> {dest.name}')
        for p in view_files:
            result.add('info',
                       f'[dry-run] Would delete the generated companion view '
                       f'{p.name} (the merged life now belongs to the survivor).')
        result.add('info',
                   f'[dry-run] Would relink {relinked_claims} claim(s) and '
                   f'{relinked_profiles} other record(s); {prose_refs} prose '
                   f'mention(s) of {pm_disp} would remain for gradual cleanup (W107).')
        if links_line:
            result.add('info', f'[dry-run] {links_line}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        if has_warnings:
            result.exit_code = EXIT_WARNINGS
        return result

    # ── Apply: undo journal, rename last ────────────────────────────────────
    # Each entry is (what it puts back, how). An entry is registered only
    # once its step has landed, so the rollback never re-writes a file the
    # run could not write in the first place (a read-only file would refuse
    # the restore too and be reported as damage that is not there).
    undo: list[tuple] = []

    def _rollback_merge() -> list[str]:
        """Run the journal in reverse; return what could not be put back."""
        stuck: list[str] = []
        for what, fn in reversed(undo):
            try:
                fn()
            except OSError as undo_err:
                stuck.append(f'{what} ({undo_err})')
        result.changed.clear()
        return stuck

    def _rolled_back(problem: str) -> Result:
        stuck = _rollback_merge()
        if not stuck:
            return _fail(result, 'failed', f'{problem}; every earlier write was rolled back, '
                                           'so there is nothing to clean up.')
        return _fail(result, 'failed',
                     f'{problem}, and putting things back could not finish. Could not undo: '
                     + '; '.join(stuck) + '. Those files keep the merge\'s change. Close any '
                     'program holding them, then put them back with `fha undo`, or from a '
                     'backup, and run `fha lint`.')

    try:
        for path, (before, after) in planned.items():
            # The journal is for the OTHER files: the atomic writer leaves a
            # failing path holding its original bytes, but a failure on
            # record N leaves records 1..N-1 written to a merge the human
            # never authorised, and only a replay of their pristine text
            # undoes that. The restore is atomic too: a rollback is exactly
            # when the archive can least afford a second failure.
            try:
                write_text_exact_atomic(path, reapply_newline(after, before))
            except OSError as e:
                return _rolled_back(f'cannot write {path}: {e}')
            undo.append((f'restore {path.name}',
                         lambda p=path, t=before: write_text_exact_atomic(p, t)))

        # Companion-view deletion sits between the content writes and the
        # rename (rename stays LAST): each file's bytes are captured for the
        # undo journal before the unlink, so a mid-apply failure restores them.
        for path in view_files:
            try:
                original_bytes = path.read_bytes()
            except OSError as e:
                return _rolled_back(f'cannot read {path} before deleting it: {e}')
            try:
                path.unlink()
            except OSError as e:
                return _rolled_back(f'cannot delete the generated view {path}: {e}')
            undo.append((f'put back {path.name}',
                         lambda p=path, b=original_bytes: p.write_bytes(b)))

        try:
            merged_path.rename(dest)
        except OSError as e:
            return _rolled_back(f'cannot rename {merged_path.name} -> {dest.name}: {e}')
        undo.append((f'rename {dest.name} back to {merged_path.name}',
                     lambda src=dest, back=merged_path: src.rename(back)))
    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C part-way is put back too: a merge stopped between files would
        # leave some records naming the survivor and some the merged person.
        # The exception goes on up, so what was put back is said here.
        stuck = _rollback_merge()
        if stuck:
            print('ERROR: The merge was stopped (Ctrl+C), and putting things back could '
                  'not finish. Could not undo: ' + '; '.join(stuck) + '. Those files keep '
                  "the merge's change; put them back with `fha undo`, or from a backup, "
                  'and run `fha lint`.', file=sys.stderr)
        else:
            print('ERROR: The merge was stopped (Ctrl+C); everything it had written was put '
                  'back, so nothing changed.', file=sys.stderr)
        raise

    for path in planned:
        if path != merged_path:
            result.note_changed(path)
    for path in view_files:
        result.note_changed(path)
    result.note_changed(dest)

    result.data['status'] = 'ok'
    result.add('info',
               f'Merged {pm_disp} into {ps_disp}. The old record is kept forever '
               f'as a tombstone, renamed to {dest.name}. It keeps a note of everything '
               'that moved (merge_moved:), so the merge can be taken apart if it proves '
               'wrong.', path=dest)
    if view_files:
        result.add('info',
                   f'Deleted {len(view_files)} generated companion view(s) of '
                   f'the merged person ({", ".join(p.name for p in view_files)}) '
                   '- that life now shows on the survivor\'s views instead.')
    _add_name_lines(result, name_plan, ps_disp, dry_run=False)
    for line in page_plan['lines']:
        result.add('info', line)
    result.add('info',
               f'Folded into the survivor: {folded["name_variants"]} name '
               f'variant(s), {folded["name_at_birth"]} birth name, '
               f'{folded["married_name"]} married name, '
               f'{folded["also_known_as"]} other name(s), {folded["aliases"]} alias(es), '
               f'{folded["external_ids"]} external id(s), '
               + (f'{folded["external_reviewed"]} newer day(s) last looked at, '
                  if folded['external_reviewed'] else '')
               + (f'{folded["external_duplicates"]} extra page(s) on other sites, '
                  if folded['external_duplicates'] else '')
               + f'{folded["relationships"]} relationship entr(y/ies).')
    if left_behind:
        result.add('info',
                   f'Still on the old record, not copied to {ps_disp}: '
                   + ', '.join(left_behind)
                   + f'. Nothing shows it any more; copy across what you want to keep.')
    result.add('info',
               f'Relinked {relinked_claims} claim(s) and {relinked_profiles} '
               f'other record(s) to {ps_disp}.')
    if links_line:
        result.add('info', links_line)
    if prose_refs:
        result.add('info',
                   f'{prose_refs} prose mention(s) of {pm_disp} remain - they '
                   'still resolve through the tombstone, and `fha lint` lists '
                   'them (W107) for gradual cleanup.')
    result.add('info', 'Next: run `fha index` so the merge enters the query surface.',
               next_step='fha index')
    if str(survivor_meta.get('tier') or '').strip().lower() == 'curated':
        result.add('info',
                   f'Then refresh the survivor\'s views - `fha views timeline '
                   f'{ps_disp}`, `fha views sources-index {ps_disp}`, and '
                   f'`fha views draft-queue {ps_disp}` - so the relinked life '
                   'shows up there.',
                   next_step=f'fha views timeline {ps_disp}')
    result.add('info',
               'Finish with `fha lint` to confirm nothing new points at the '
               'merged id.', next_step='fha lint')
    if has_warnings:
        result.exit_code = EXIT_WARNINGS
    return result


# The fields a merge handles itself or that tools keep: folded into the person
# kept, compared by name, or written by the merge. Every other field on the old
# record is his, so a field added later is listed without a change here.
_MERGE_HANDLED_FIELDS = _MERGE_SURVIVOR_KEYS | {
    'id', 'name', 'created', 'tier', *_MERGE_OWN_FIELDS}
_MERGE_FIELD_WORDS = {
    'birth': 'birth estimate', 'birth_place': 'birth place',
    'death': 'death estimate', 'death_place': 'death place',
    'profile_photo': 'profile photo',
}
_SOURCES_REGION = 'sources-index'


def _merge_field_items(value) -> list[str]:
    """A field's value as the words to compare and show: a list's items, a
    `a, b` line's parts, a mapping's `key: value` pairs."""
    if isinstance(value, dict):
        return [f'{k}: {", ".join(_merge_field_items(v))}' for k, v in value.items()]
    if isinstance(value, (list, tuple)):
        return [item for v in value for item in _merge_field_items(v)]
    if isinstance(value, bool):
        return [str(value).lower()]
    return [] if value is None or not str(value).strip() else [str(value).strip()]


def _merge_body_parts(body: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(words under the title, lines typed under `## Sources`, [(heading,
    text)]) of a person record's body, with everything the tools wrote taken
    off: the title, the notice, the generated regions, comments and
    placeholders."""
    body = strip_generated_region(body.replace('\r\n', '\n'), SUMMARY_REGION)
    body = strip_unfilled_person_sections(
        strip_purpose_block(strip_generated_region(body, _SOURCES_REGION)))
    parts = re.split(r'^## +(.+?) *$', body, flags=re.M)
    placeholders = {'*(none yet)*', '(none yet)', PERSON_SOURCES_PLACEHOLDER}

    def _words(text: str) -> str:
        text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
        return '\n'.join(ln.rstrip() for ln in text.split('\n')
                         if ln.strip() not in placeholders).strip()

    opening = _words(re.sub(r'^# [^\n]*$', '', parts[0], count=1, flags=re.M))
    sources, sections = '', []
    for heading, content in zip(parts[1::2], parts[2::2]):
        if heading.strip().lower() == 'sources':
            sources = f'{sources}\n{_words(content)}'.strip()
        elif _words(content):
            sections.append((heading.strip(), _words(content)))
    return opening, sources, sections


def _merge_left_behind(survivor_meta: dict, merged_meta: dict,
                       survivor_body: str, merged_body: str) -> list[str]:
    """What the owner wrote on the merged record that the person kept lacks.

    A biography he typed on the record merged away stays in that file, and no
    page shows it again, so the merge has to say so. Lists the words he typed
    that the kept record does not have word for word, and every field but
    `_MERGE_HANDLED_FIELDS` whose value is missing or different there.
    `unknown`, and a yes-or-no flag still at `false` that the kept record
    does not carry, say nothing worth copying.
    """
    left: list[str] = []
    opening, sources, sections = _merge_body_parts(merged_body)
    kept_opening, kept_sources, kept_sections = _merge_body_parts(survivor_body)
    if opening and opening != kept_opening:
        left.append('the words under the title')
    if sources and sources != kept_sources:
        left.append('the lines typed under "Sources"')
    for heading, text in sections:
        if (heading.lower(), text) not in [(h.lower(), t) for h, t in kept_sections]:
            left.append(f'"{heading}" section')

    for key, value in merged_meta.items():
        if key in _MERGE_HANDLED_FIELDS:
            continue
        items, kept_items = _merge_field_items(value), _merge_field_items(survivor_meta.get(key))
        if [v.lower() for v in items] == ['false'] and not kept_items and key != 'living':
            continue
        if key == 'page_sections':   # one comma-separated line, or a list (SPEC §9)
            items, kept_items = ([p.strip() for v in side for p in v.split(',') if p.strip()]
                                 for side in (items, kept_items))
        kept = {v.lower() for v in kept_items}
        missing = [v for v in items if v.lower() not in kept
                   and v.lower() not in ('unknown', 'none')]
        if missing:
            shown = ', '.join(missing)
            shown = shown if len(shown) <= 100 else shown[:97].rstrip() + '...'
            left.append(f'{_MERGE_FIELD_WORDS.get(key, key)} ({shown})')
    return left


def _add_name_lines(result: Result, name_plan: dict, survivor_disp: str, *,
                    dry_run: bool) -> None:
    """Say which of the merged record's names the survivor gains, and in
    which field, so the owner sees a maiden name filed as a variant before
    he says yes. One line per name; nothing when no name moves."""
    if not name_plan['lines']:
        return
    tag = '[dry-run] ' if dry_run else ''
    verb = 'Would add' if dry_run else 'Added'
    result.add('info', f'{tag}{verb} these names to {survivor_disp}:')
    for line in name_plan['lines']:
        result.add('info', f'{tag}  {line}')
    if name_plan['moved']:
        when = 'before or after the merge' if dry_run else 'by hand'
        result.add('info',
                   f'{tag}A name listed under name_variants above came from a '
                   'field the survivor already fills. If it is the right one '
                   f"for that field, swap the two in the survivor's record {when}.")


# ── Verb: confirm unmerge (take a wrong merge apart) ─────────────────────────────
#
# The reverse of `_merge_note_entry`. The note says what the merge changed, and
# this puts it back only where the files still are what the merge left. Every
# check below exists because the wrong answer would be silent: a claim, a part
# in a household or a family tie on the wrong man reads like any other.

_BY_HAND = ('ask your assistant to take the kept record apart with `fha person split`, naming the '
            'facts to move (the merge-identities skill, step 4b)')


class _UnmergeRefused(Exception):
    """The merge cannot be taken apart as things stand: a status and why."""

    def __init__(self, status: str, message: str, left: Iterable[tuple[str, _Left]] = ()):
        super().__init__(message)
        self.status = status
        self.left = list(left)       # the changed lines it is about, by file


def _changed_since(rel: str, what: str) -> _UnmergeRefused:
    return _UnmergeRefused(
        'changed-since',
        f'{rel}: {what}. It has changed since the merge, and guessing could leave a fact on '
        'the wrong person. Put it back as the merge left it (`fha undo --list` shows recent '
        f'changes) and run this again, or {_BY_HAND}.')


def _cannot_tell(rel: str, what: str) -> _UnmergeRefused:
    """For what may be older than the merge or newer: the note does not say,
    so neither does the message, and "put it back" would be wrong advice."""
    return _UnmergeRefused(
        'cannot-tell',
        f'{rel}: {what}. The note of the merge does not say whose it is, or whether it was '
        'written before the merge or since, and guessing could put it on the wrong person. If '
        'you wrote it since, take it out, run this again, and write it again afterwards. '
        f'Otherwise, {_BY_HAND}.')


def _merge_note_of(record: Path, text: str, survivor_id: str) -> list[dict]:
    """The note on a merged person's record, once it is sure to be whole.

    The merged record's own entry comes last (`_merge_note`) under the name it
    had, so that name and the file's name now have to agree.
    """
    # Read with the newline that ends the header: FRONT_RE leaves it out, and
    # the last words the note quotes would lose a blank line they ended in.
    lines = text.replace('\r\n', '\n').split('\n')
    fm = frontmatter_fence_span(lines)
    try:
        meta = safe_load_yaml('\n'.join(lines[1:fm[1]]) + '\n') if fm else None
    except yaml.YAMLError:
        meta = None
    meta = meta if isinstance(meta, dict) else {}
    if MERGE_NOTE_FIELD not in meta:
        raise _UnmergeRefused(
            'no-note',
            f'{record.name} has no note of what its merge moved ({MERGE_NOTE_FIELD}:), so '
            'nothing says which facts were whose. The merge was made before the tools kept '
            f'that note, or by hand. To take it apart, {_BY_HAND}.')
    note = meta[MERGE_NOTE_FIELD]
    problem = merge_note_problem(note)
    if problem is None:
        outside = next((e['file'] for e in note if Path(e['file']).is_absolute()
                        or '..' in Path(e['file']).parts), None)
        own = Path(note[-1]['file']).name
        if outside is not None:
            problem = f'it names a file outside the archive ({outside})'
        elif record.name != f'MERGED-INTO-{fmt_id_display(survivor_id)}__{own}':
            problem = f'its last entry is about {own}, and this record is named {record.name}'
    if problem is not None:
        raise _UnmergeRefused(
            'damaged-note',
            f'The note of what the merge moved ({MERGE_NOTE_FIELD}: in {record.name}) is '
            f'damaged: {problem}. Put the record back as the merge left it, with `fha undo` or '
            f'from a backup, and run this again. If you cannot, {_BY_HAND}.')
    return note


def _check_list_places(rel: str, text: str, entry: dict, merged_id: str, survivor_id: str) -> None:
    """Refuse when a line of a claim could go back into more than one list.

    The note gives a line number and the claim, not the part (SPEC §9). Two
    comments added above, and the old person's line under `household_member:`
    lands under `head:`. That shows in the people the claim names, unless the
    survivor is on both lists; then nothing does, so nothing is guessed.
    A folded entry has to go back between two entries, never inside one.
    """
    lines = text.replace('\r\n', '\n').split('\n')
    places, naming = _merge_line_places(lines)
    keys = [''] * len(lines)
    key = ''
    for i in sorted(naming):
        m = re.match(r'\s*(?:-\s+)?([\w-]+)\s*:(?:\s|$)', lines[i])
        key = keys[i] = m.group(1) if m else key
    survivor_re = _person_token_re(survivor_id)

    def item_indent(line: str) -> int | None:
        m = re.match(r'(\s*)-\s', line)
        return len(m.group(1)) if m else None

    def words(chunk: list[str]) -> list[str]:
        return [ln for ln in chunk if ln.strip() and not ln.lstrip().startswith('#')]

    for change in entry.get('changed', []):
        at, place = change['line'] - 1, change.get('in', '')
        now = change['now'].split('\n') if 'now' in change else []
        was = words(change['was'].split('\n')) if 'was' in change else []
        indent = item_indent(was[0]) if was else None
        if indent is None:
            continue
        if not now:
            after = next(iter(words(lines[at:])), '')
            if place == 'relationships' and len(after) - len(after.lstrip()) > indent:
                raise _changed_since(rel, f'a tie the merge folded away belongs at line {at + 1}, '
                                          'and that is inside another tie now')
        if id_type_of(place) != 'C' or any(item_indent(ln) != indent for ln in was):
            continue
        if now:                      # the same words under another part
            into = {keys[i] for i in naming if places[i] == place
                    and lines[i:i + len(now)] == now}
        else:                        # a line the merge took out as a repeat of him
            into = {keys[i] for i in naming if places[i] == place
                    and item_indent(lines[i]) == indent and survivor_re.search(lines[i])}
        if len(into) > 1:
            raise _UnmergeRefused(
                'cannot-tell',
                f'{rel}: {fmt_id_display(place)} names {fmt_id_display(survivor_id)} under '
                f'{", ".join(sorted(into))}, and the note of the merge does not say which of them '
                f'{fmt_id_display(merged_id)} was under, only the line. A line added or taken out '
                f'since would put them back under the wrong one. To take it apart, {_BY_HAND}.')


def _put_lines_back(text: str, entry: dict, rel: str, merged_id: str, survivor_id: str,
                    stems: tuple[str, str]) -> str:
    """One file as it was before the merge, from the file now and its entry in
    the note (SPEC §9): put the old name and ID where the survivor's are on
    the noted lines, then each `changed` line as it was."""
    lines = text.replace('\r\n', '\n').split('\n')
    places, naming = _merge_line_places(lines)
    for change in entry.get('changed', []):
        now = change['now'].split('\n') if 'now' in change else []
        at = change['line'] - 1
        if not 0 <= at <= len(lines) or lines[at:at + len(now)] != now:
            why = _changed_since(rel, f'the merge left this at line {change["line"]}, and it is '
                                      f'not there now: {" / ".join(ln.strip() for ln in now)}')
            why.left = [(rel, x) for x in _lines_that_differ(lines, places, entry)]
            raise why
    moved = {*entry.get('claims', []), *entry.get('fields', [])} - {*entry.get('named_both', [])}
    swap = {i for i in naming if places[i] in moved} | {n - 1 for n in entry.get('links', [])}
    survivor_re = _person_token_re(survivor_id)
    lines = [survivor_re.sub(fmt_id_display(merged_id), line.replace(*stems)) if i in swap else line
             for i, line in enumerate(lines)]
    for change in reversed(entry.get('changed', [])):
        at = change['line'] - 1
        now = change['now'].split('\n') if 'now' in change else []
        lines[at:at + len(now)] = change['was'].split('\n') if 'was' in change else []
    return '\n'.join(lines)


class _Left(NamedTuple):
    """A line the merge wrote that he has changed or taken out since. It is his
    now, so it stays, and he is shown all three versions of it."""
    place: str           # the claim or the field it is in, '' for prose
    was: str             # before the merge
    now: str             # as the merge left it
    stands: str          # as it reads now, '' when nothing like it is there


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _says(line: str) -> bool:
    return bool(line.strip()) and not line.lstrip().startswith('#')


def _is_opener(line: str) -> bool:
    """`relationships:` alone, which only says that its entries follow."""
    return re.match(r'\s*[\w-]+\s*:\s*(?:#.*)?$', line) is not None


def _one_part_each(item: dict, now: list[str]) -> list[tuple[dict, list[str]]]:
    """A run of lines the merge wrote, one item for each field, and for each
    entry in it, so that an edit to one does not keep the others back. The
    comments and blank lines over an entry go with it. Whole when what the
    merge took out there is more than one line's worth, since then nothing
    says which of the new lines it belongs to."""
    place, was = item.get('in', ''), item['was'].split('\n') if 'was' in item else []
    if not place:
        return [(item, now)]
    is_claim = id_type_of(place) == 'C'

    def key(line: str) -> str:
        m = None if is_claim else _HEADER_KEY_RE.match(line)
        return m[1] if m else ''

    if was and (len(was) > 1 or key(was[0]) != key(now[0])
                or any(re.match(r'\s*-\s', line) for line in (was[0], now[0]))):
        return [(item, now)]
    starts = {0, *(i for i, line in enumerate(now) if key(line))}
    for a, b in list(zip(sorted(starts), [*sorted(starts)[1:], len(now)])):
        starts_at = a
        if key(now[a]) and not _is_opener(now[a]):
            continue                 # a field with its value beside it
        while a < b and not is_claim and key(now[starts_at]) and _is_opener(now[a]):
            a += 1                   # `external_duplicates:`, and `wikitree:` under it
        body = [i for i in range(a, b) if _says(now[i])]
        for i in body:
            if _indent(now[i]) == min(_indent(now[j]) for j in body):
                starts.add(i)
    cuts = [0]
    for i in sorted(starts - {0}):
        while i - 1 > cuts[-1] and not _says(now[i - 1]):
            i -= 1
        cuts.append(i)
    out, field = [], place
    for a, b in zip(cuts, [*cuts[1:], len(now)]):
        field = next((key(line) for line in now[a:b] if key(line)), field)
        out.append(({**{k: v for k, v in item.items() if k != 'was' or a == 0}, 'in': field,
                     'line': item['line'] + a, 'now': '\n'.join(now[a:b])}, now[a:b]))
    return out


def _most_like(line: str, others: list[str], in_claim: bool) -> list[str]:
    """The one of `others` that says most nearly the same, or none. By the
    words a reader sees: the file name in a link is long, and two lines that
    both have it would pass for alike.

    Outside a claim it has to be about the same person, or the same field:
    beside a line he took out stand other people's, and he would be told to
    change one of those."""
    def seen(text: str) -> str:
        return re.sub(r'\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]', r'\1', text)

    def ids(text: str, kind: str) -> set[str]:
        return set(re.findall(rf'(?<![0-9a-z]){kind}-[0-9a-z]{{10}}(?![0-9a-z])', text.lower()))

    def key(text: str) -> str:
        m = re.match(r'\s*([\w-]+)\s*:', text)
        return m[1] if m else ''

    def page(text: str) -> str:
        """Which page on a site a `- {id: ..., reviewed: ...}` entry is about."""
        m = re.match(r'''\s*-\s+(?:\{(?:[^{}]*,)?\s*)?["']?id["']?\s*:\s*["']?([^\s,}"']+)''', text)
        return m[1] if m else ''

    def same(other: str) -> bool:
        if page(line) or page(other):
            return page(line) == page(other)
        if people := ids(line, 'p'):
            return people <= ids(other, 'p')
        claims = ids(line, 'c')
        return bool(key(line)) and key(line) == key(other) and (not claims or bool(claims & ids(other, 'c')))

    by_words = {seen(other): other for other in reversed(others) if in_claim or same(other)}
    return [by_words[w] for w in difflib.get_close_matches(seen(line), list(by_words), 1, 0.5)]


def _what_stands(words: list[str], others: list[str], noted: set[str], in_claim: bool) -> str:
    """What is left in the record of a run of lines that is not whole there any
    more, '' when nothing is: the first line or the one most like it, with
    the lines under it."""
    def under(i: int) -> list[str]:
        out = [others[i]]
        for line in others[i + 1:] if len(words) > 1 else ():
            if _says(line) and _indent(line) <= _indent(others[i]):
                break
            out.append(line)
        while not out[-1].strip():
            out.pop()
        return out

    first = words[0]
    at = [i for i, line in enumerate(others) if line == first] or [
        i for i, line in enumerate(others) if line in _most_like(
            first, [ln for ln in others if ln not in noted], in_claim)]
    if at:
        found = max(map(under, at), key=lambda unit: len({*unit} & {*words}))
        spaces = found[0] != first and found[0].strip() == first.strip()
        return ' / '.join(line.strip() for line in found if line.strip()) + (
            ' (the same words, with other spaces before them)' if spaces else '')
    if re.match(r'\s*-\s', first):     # an entry that is gone: `type: child` is another's
        return ''
    return ' / '.join(line.strip() for line in words if line.strip() and line in others)


def _lines_that_differ(lines: list[str], places: list[str], entry: dict) -> list[_Left]:
    """The noted lines of one file that are not there word for word any more.
    One that only moved is not among them."""
    changed = [(c, c['now'].split('\n')) for c in entry.get('changed', []) if 'now' in c]
    noted = {line for _c, now in changed for line in now}
    out: list[_Left] = []
    for change, now in changed:
        for part, words in _one_part_each(change, now):
            place = part.get('in', '')
            if not _lines_reading(lines, places, place, words):
                beside = [line for i, line in enumerate(lines) if places[i] == place]
                out.append(_Left(place, part.get('was', ''), part['now'],
                                 _what_stands(words, beside, noted, id_type_of(place) == 'C')))
    return out


def _three_versions(x: _Left) -> str:
    def one(words: str) -> str:
        return ' / '.join(line.strip() for line in words.split('\n'))

    where = f'in {fmt_id_display(x.place) if id_type_of(x.place) == "C" else x.place}, ' if x.place else ''
    return (f'{where}a line the merge changed reads differently. Before the merge: '
            f'{one(x.was) or "(no such line)"}. As the merge left it: {one(x.now)}. '
            f'Now: {x.stands or "it is not there"}')


def _reads_differently(rel: str, x: _Left, *more: tuple[str, _Left]) -> _UnmergeRefused:
    """The refusal for a changed line. `more` has every changed line it may be
    about, where that is not one alone."""
    why = _changed_since(rel, _three_versions(x))
    why.left = list(more) or [(rel, x)]
    return why


def _spots_in_both(lines: list[str], places: list[str], naming: set[int], place: str,
                   items: list[tuple[dict, list[str]]]) -> list[int] | None:
    """Where the noted lines of a place that named both people stand, when
    lines were added or taken out above it. None when words cannot say.

    They can in two forms. `head: p-...` has its own key, and a claim has each
    key once. A `people:` or `subjects:` list has each person once after a merge,
    and says no more of them than that they are on it. In any other form a
    line of the survivor's own may read the same (`_put_noted_back`).
    """
    flat = place in ('people', 'subjects')
    if not flat and (id_type_of(place) != 'C' or not all(
            len(now) == 1 and re.match(r'\s*(?:-\s+)?[\w-]+\s*:\s*[^\s#]', now[0]) for _c, now in items)):
        return None
    spots = [[i for i in _lines_reading(lines, places, place, now) if i in naming]
             if now else [] for _c, now in items]
    found = [spot[0] for spot in spots if len(spot) == 1]
    if any(len(spot) != 1 for spot, (_c, now) in zip(spots, items) if now) \
            or not found or len(set(found)) != len(found):
        return None
    return [spot[0] if spot else -1 for spot in spots]


def _put_noted_back(text: str, entry: dict, rel: str, merged_id: str, survivor_id: str,
                    stems: tuple[str, str], *, whole_record: bool = False,
                    ) -> tuple[str, list[_Left], set[str]]:
    """One file as it was before the merge, from a note that has every line
    and link the merge changed (`lines:`, SPEC §9), with what he changed since
    left as it is: (the text, those lines, the `named_both` places that moved).

    Each is found by its words, in its own claim or field, so a line added
    above it changes nothing. Its number only puts lines that read the same
    in order. One that is not there any more was changed by him since, so
    whatever stands there stays (`_Left`), and a claim with such a line in it
    stays whole: half of it on one man and half on the other would be true of
    neither. Only the old record itself (`whole_record`) has to be as the merge
    left it. More lines of the same words than the note has are a refusal,
    since nothing says which of them the merge wrote. A line that names the
    survivor and is not in the note stays as it is.

    A claim or list in `named_both` is the exception. A father and a son of one
    name were both on the mother's record, and now two ties there start with
    the same line. The note has the son's, and cannot say that there was a
    second one. If one of the two is taken out, the words find the other. So
    there each line has to stand at its number, as with an older note, or be of
    a form that nothing else there can read like (`_spots_in_both`).
    """
    lines = text.replace('\r\n', '\n').split('\n')
    places, naming = _merge_line_places(lines)
    survivor_re = _person_token_re(survivor_id)
    changed = [(c, c['now'].split('\n') if 'now' in c else []) for c in entry.get('changed', [])]
    noted_words = {ln.rstrip() for _c, now in changed for ln in now} | {
        x['now'].rstrip() for x in entry.get('lines', []) + entry.get('links', [])}
    edits: list[tuple[int, int, list[str]]] = []
    edit_places: list[str] = []              # the claim or field of each edit
    left: list[_Left] = []
    found_at: list[tuple[int, int]] = []     # (its line in the note, and in the file now)
    used: set[int] = set()
    both = {*entry.get('named_both', [])}
    if not whole_record:
        changed = [part for c, now in changed for part in (
            _one_part_each(c, now) if len(now) > 1 and c.get('in', '') not in both
            and not _lines_reading(lines, places, c.get('in', ''), now) else [(c, now)])]

    def put(place: str, start: int, end: int, was: list[str]) -> None:
        edits.append((start, end, was))
        edit_places.append(place)

    def by_words(items: list[dict]) -> list[list[dict]]:
        groups: dict[tuple, list[dict]] = {}
        for item in items:
            words = '\n'.join(ln.rstrip() for ln in item['now'].split('\n'))
            groups.setdefault((item.get('in', ''), words), []).append(item)
        # The longest first: a short one may read like a line inside a long one.
        return sorted(groups.values(), key=lambda g: -g[0]['now'].count('\n'))

    def paired(items: list[dict], found: list, was: str, others: list[str]) -> zip:
        """Each noted item with the spot it is at. One that is not there is
        his to keep as it reads now; too many are a refusal."""
        if len(found) == len(items):
            return zip(items, found)
        item = items[0]
        place = item.get('in', '')
        where = f'in {fmt_id_display(place) if id_type_of(place) == "C" else place}, ' if place else ''
        now = ' / '.join(ln.strip() for ln in item['now'].split('\n'))
        if len(found) > len(items):
            raise _UnmergeRefused(
                'cannot-tell',
                f'{rel}: {where}these words are there {len(found)} times, and the merge wrote '
                f'{len(items)} of them: {now}. Nothing says which. '
                + ('If you wrote the same words again since the merge, change those, run this '
                   'again, and put them back afterwards. Otherwise, ' if place or '\n' not in now
                   else 'To take the merge apart, ') + f'{_BY_HAND}.')
        words = [ln.rstrip() for ln in item['now'].split('\n')]
        stands = _what_stands(words, [ln.rstrip() for ln in others], noted_words, id_type_of(place) == 'C')
        # Two that read the same now and did not before: which one went is not known.
        if not whole_record and place not in both and len({x.get('was') for x in items}) == 1:
            left.extend([_Left(place, was, item['now'], stands)] * (len(items) - len(found)))
            return zip(items, found)
        raise _reads_differently(rel, _Left(place, was, item['now'], stands))

    moved: dict[str, dict[int, int]] = {}    # {a place that named both: {line in the note: line now}}
    for place in both - {''}:
        items = [(c, now) for c, now in changed if c.get('in', '') == place]
        if any(now and c['line'] - 1 not in _lines_reading(lines, places, place, now) for c, now in items):
            spots = _spots_in_both(lines, places, naming, place, items)
            if spots is not None:
                moved[place] = {c['line'] - 1: i for (c, now), i in zip(items, spots) if now}

    for item, now in changed:
        place, at = item.get('in', ''), item['line'] - 1
        if place not in both or not now:
            continue
        if place in moved:
            i = moved[place][at]
            put(place, i, i + len(now), item['was'].split('\n') if 'was' in item else [])
            found_at.append((at, i))
            used.update(range(i, i + len(now)))
            continue
        there = _lines_reading(lines, places, place, now)
        if at not in there:
            if not there:
                next(paired([item], [], item.get('was', ''),
                            [ln for i, ln in enumerate(lines) if places[i] == place]), None)
            raise _changed_since(
                rel, f'{fmt_id_display(place) if id_type_of(place) == "C" else place} named both '
                     f'people before the merge, and the lines there are not where the merge left them, '
                     f'so nothing says which line was whose. The merge changed line {at + 1}: '
                     f'{" / ".join(ln.strip() for ln in now)}')
        put(place, at, at + len(now), item['was'].split('\n') if 'was' in item else [])
        found_at.append((at, at))
        used.update(range(at, at + len(now)))

    for group in by_words([c for c, now in changed if now and c.get('in', '') not in both]):
        now, place = group[0]['now'].split('\n'), group[0].get('in', '')
        spots = [i for i in _lines_reading(lines, places, place, now)
                 if not used & {*range(i, i + len(now))}]
        beside = [ln for i, ln in enumerate(lines) if places[i] == place]
        for item, i in paired(group, spots, group[0].get('was', ''), beside):
            put(place, i, i + len(now), item['was'].split('\n') if 'was' in item else [])
            found_at.append((item['line'] - 1, i))
            used.update(range(i, i + len(now)))

    # A line or a link on one that is also kept word for word under `changed` is done.
    whole = {c['line'] + k for c, now in changed for k in range(len(now))}
    for group in by_words([x for x in entry.get('lines', []) if x['line'] not in whole]):
        place, now = group[0]['in'], group[0]['now']
        # The kept man's file may have another name by now, so the whole name before
        # the ID goes, and not only the one he has today.
        was = survivor_re.sub(fmt_id_display(merged_id), re.sub(
            rf'(?<=\[\[)[^\[\]|#]*_{re.escape(survivor_id)}(?![0-9a-z])', lambda _m: stems[1], now))
        here = [i for i in sorted(naming) if places[i] == place and i not in used]
        for item, i in paired(group, [i for i in here if lines[i].rstrip() == now.rstrip()], was,
                              [lines[i] for i in here]):
            put(place, i, i + 1, [survivor_re.sub(fmt_id_display(merged_id),
                                                  lines[i].replace(*stems))])
            found_at.append((item['line'] - 1, i))

    all_links = {link: [at for at in spots if at[0] not in used]
                 for link, spots in _links_found(lines, naming).items()}
    relinked: dict[int, list[tuple[tuple[int, int], str]]] = {}
    for group in by_words([x for x in entry.get('links', []) if x['line'] not in whole]):
        # Another link to the kept person, elsewhere in the story, is not this one.
        lines_now = {x['line'] - 1 + k for x in group for k in {i - n for n, i in found_at} or {0}}
        to_him = [link for link, spots in all_links.items() if _links_on(link)[0][1] == survivor_id
                  and any(i in lines_now for i, _span in spots)]
        for item, (i, span) in paired(group, all_links.get(group[0]['now'], []), group[0]['was'],
                                      to_him):
            relinked.setdefault(i, []).append((span, item['was']))
            found_at.append((item['line'] - 1, i))
    for i, links in relinked.items():
        line = lines[i]
        for (a, b), was in sorted(links, reverse=True):
            line = line[:a] + was + line[b:]
        put('', i, i + 1, [line])

    # Lines the merge took out have no words to find. They go in at their
    # number, moved as far as the noted lines around them have moved.
    found_at.sort()
    taken_out: list[dict] = []
    for item in (c for c, now in changed if not now):
        at, was = item['line'] - 1, item['was'].split('\n')
        moves = [i - n for n, i in found_at if n < at][-1:] + [i - n for n, i in found_at if n >= at][:1]
        spot = next((at + m for m in ([0] if item.get('in', '') in both - {*moved} else [*moves, 0])
                     if _fits_there(lines, places, at + m, was, item.get('in', ''))), None)
        if spot is None:
            raise _changed_since(rel, f'the merge took this out at line {at + 1}, and the lines '
                                      f'around it are different now: '
                                      f'{" / ".join(ln.strip() for ln in was if ln.strip())}')
        put(item.get('in', ''), spot, spot, was)
        taken_out.append({**item, 'line': spot + 1})
    _check_list_places(rel, text, {'changed': taken_out + [
        c for c, now in changed if now and c.get('in', '') in both]}, merged_id, survivor_id)

    his = {x.place for x in left if id_type_of(x.place) == 'C'}
    going = [edit for edit, place in zip(edits, edit_places) if place not in his]
    # `relationships:` stays while an entry of his stays under it.
    gone = {i for start, end, was in going if not was for i in range(start, end)}
    for edit in list(going):
        start, end, was = edit
        if not was and start < end and all(_is_opener(ln) for ln in lines[start:end]):
            under = next((i for i in range(end, len(lines)) if i not in gone and _says(lines[i])), len(lines))
            if under < len(lines) and places[under] == places[start]:
                going.remove(edit)
    for start, end, was in sorted(going, key=lambda e: e[:2], reverse=True):
        lines[start:end] = was
    return '\n'.join(lines), left, {*moved}


def _fits_there(lines: list[str], places: list[str], at: int, was: list[str], place: str) -> bool:
    """Would lines put in at `at` belong to `place`, with every other line
    still in the claim or the field it is in now?"""
    if not 0 <= at <= len(lines):
        return False

    def says(line: str) -> bool:
        return bool(line.strip()) and not line.lstrip().startswith('#')

    after = _merge_line_places(lines[:at] + was + lines[at:])[0]
    n = len(was)
    return (next((p for p in after[at:at + n] if p), '') == place
            and all(after[i if i < at else i + n] == places[i]
                    for i, line in enumerate(lines) if says(line)))


def _people_facts(text: str, alias_map: dict[str, str], same: dict[str, str]) -> list[tuple]:
    """Who a record names, and as what: one tuple for each person on a claim
    and in a part of it, on a header list, and for each family tie with the
    claims and words it carries. `same` reads one person as another.

    In the order written, one for each entry, so the same text read with two
    maps can be compared entry by entry (`_check_names_since`)."""
    def person(ref: object) -> str:
        rid = resolve_typed_ref(ref, alias_map, want='P') or str(ref)
        return same.get(rid, rid)

    facts: list[tuple] = []
    for claim in claims_in_text(text) or []:
        if not isinstance(claim, dict):
            continue
        cid = normalize_id(str(claim.get('id') or ''))
        facts += [(cid, 'persons', person(r)) for r in link_field_refs(claim.get('persons'))]
        roles = claim.get('roles')
        for role, value in (roles.items() if isinstance(roles, dict) else ()):
            facts += [(cid, role, person(r)) for r in link_field_refs(value)]
    meta = parse_frontmatter_strict(text) or {}
    for field in ('people', 'subjects', *SOURCE_PERSON_ID_LISTS, *SOURCE_PERSON_SCALARS):
        facts += [(field, person(r)) for r in link_field_refs(meta.get(field))]
    for field, key in SOURCE_PERSON_ENTRY_LISTS:
        rows = meta.get(field)
        for entry in rows if isinstance(rows, list) else [rows]:
            if isinstance(entry, dict):
                facts += [(field, person(r)) for r in link_field_refs(entry.get(key))]
    ties = meta.get('relationships')
    for entry in ties if isinstance(ties, list) else ():
        if not isinstance(entry, dict):
            continue
        to, kind, subtype, _guess = _relationship_edge_key(entry, alias_map)
        tie = ('relationships', same.get(to, to), kind, subtype)
        facts.append(tie)
        facts += [(*tie, 'claims', c) for c in relationship_entry_claim_ids(entry)]
        # A folded duplicate may lose its source and status, never anything else
        # he wrote, and only a tie to one of the two people is ever folded.
        folds = ('source', 'status', 'hypothesis') if tie[1] in same.values() else ()
        facts += [(*tie, key, str(value)) for key, value in entry.items()
                  if key not in ('to', 'type', 'subtype', 'claims', *folds)]
    return facts


def _whose_words(shown: str | None, his: list[set[str]], kept: list[set[str]]) -> str:
    """Whose name a link shows: 'his' (the old person's), 'kept' (the
    survivor's), or '' when it fits both or neither. The merge left a link's
    words alone, so "Thos. Hartley" on a link to Thomas was a link to Thos.
    `his` and `kept` hold the words of each name; "Thos." fits "Thos. Hartley".
    """
    words = set(re.findall(r'\w+', (shown or '').casefold()))
    is_his = bool(words) and any(words <= name for name in his)
    is_kept = bool(words) and any(words <= name for name in kept)
    return '' if is_his == is_kept else 'his' if is_his else 'kept'


def _name_words(meta: dict) -> list[set[str]]:
    """The words of each name a person has, for `_whose_words`."""
    names = [str(meta.get('name') or ''), *(v for _f, v, _m in person_other_name_entries(meta)),
             *(a for a in _record_aliases(meta) if not id_type_of(a))]
    return [set(re.findall(r'\w+', name.casefold())) for name in names if name.strip()]


def _record_aliases(meta: dict) -> list[str]:
    value = meta.get('aliases')
    return [str(a) for a in (value if isinstance(value, list) else [value]) if a]


def _check_links(rel: str, text: str, noted: list[int], survivor_id: str,
                 his: list[set[str]], kept: list[set[str]]) -> list[int]:
    """Refuse unless the links the note gives by line number are still his,
    and return the lines whose link shows neither name, or fits both.

    The note holds the number and not the words (SPEC §9), so a paragraph put
    in above, or a second link on the line, has to show in the links
    themselves. On a noted line every link shows no name of the survivor's,
    and a line with several shows the old person's on each. No other line
    may show his name, or words that fit either while a noted line does too.
    """
    lines = text.replace('\r\n', '\n').split('\n')
    kinds = _link_line_kinds(lines)
    _places, naming = _merge_line_places(lines)
    found: dict[int, list[str]] = {}
    for i, line in enumerate(lines):
        if '[[' in line and i not in naming and (kinds[i] != 'skip' or i + 1 in noted):
            whose = [_whose_words(shown, his, kept) for target, shown, _f, _s
                     in extract_wikilinks(line) if normalize_id(target) == survivor_id]
            if whose:
                found[i + 1] = whose
    unsure: list[int] = []
    for n in noted:
        whose = found.get(n)
        if not whose:
            raise _changed_since(rel, f'the merge changed a link at line {n}, and that link is '
                                      'not there now')
        if 'kept' in whose or (len(whose) > 1 and set(whose) != {'his'}):
            raise _cannot_tell(rel, f'line {n} has a link that may be about '
                                    f'{fmt_id_display(survivor_id)}, on a line the merge changed')
        if '' in whose:
            unsure.append(n)
    for n, whose in found.items():
        if n not in noted and ('his' in whose or (unsure and '' in whose)):
            raise _cannot_tell(rel, f'line {n} has a link to {fmt_id_display(survivor_id)} that '
                                    'may be one the merge changed on another line')
    return unsure


def _check_ties(
    metas: dict[str, dict], paths: dict[str, Path], archive_root: Path, note: list[dict],
    merged_id: str, survivor_id: str, alias_map: dict[str, str],
    his: list[set[str]], kept: list[set[str]],
) -> list[str]:
    """Refuse a family tie that shows a sign of being the survivor's, and
    return a line for each tie that goes back with no proof either way.

    `metas` are the records as they would be afterwards. A tie is proved by
    the claims under it, when they named only the old person, or by the same
    tie on his own record, which comes back word for word. Signs against it: a
    claim the merge never moved, the survivor's name on the link, or the same
    tie on the survivor's record. A tie left with the survivor that rests on
    a claim going back is refused too.
    """
    all_moved = {c for e in note for c in e.get('claims', [])}
    only_his = all_moved - {c for e in note for c in e.get('named_both', [])}
    his_lists = {e['file'] for e in note if 'relationships' in e.get('fields', [])
                 and 'relationships' not in e.get('named_both', [])}

    def entries(pid: str) -> list[tuple[str, tuple, dict]]:
        ties = metas[pid].get('relationships')
        return [((key := _relationship_edge_key(e, alias_map))[0],
                 (*key[1:], relationship_entry_is_guess(e)), e)
                for e in (ties if isinstance(ties, list) else ()) if isinstance(e, dict)]

    # An adoptive tie, or a guess, on his record proves only a tie of its own
    # sort. Any tie of that kind on the survivor's record is a sign.
    on_his = [(to, sort) for to, sort, _e in entries(merged_id)]
    on_kept = [(to, sort[0]) for to, sort, _e in entries(survivor_id)]
    name = str(metas[merged_id].get('name') or fmt_id_display(merged_id))
    unproved: list[str] = []
    for pid in metas:
        if pid == merged_id:
            continue
        rel = paths[pid].relative_to(archive_root).as_posix()
        mine = entries(pid)
        for to, sort, entry in mine:
            kind = sort[0]
            cited = set(relationship_entry_claim_ids(entry))
            goes = to == merged_id and rel in his_lists
            wrong = cited & only_his if survivor_id in (pid, to) else \
                cited - all_moved if goes else set()
            if wrong:
                facts = ', '.join(fmt_id_display(c) for c in sorted(wrong))
                other = to if pid == survivor_id else survivor_id
                raise _cannot_tell(rel, f'the {kind} tie to {fmt_id_display(other)} rests on '
                                        f'{facts}, which '
                                        + ('the merge did not move' if goes
                                           else f'goes back to {name}'))
            if not goes or (cited and cited <= only_his):
                continue
            m = _WIKI_PARTS_RE.match(str(entry.get('to') or '').strip())
            if _whose_words(m.group('display') if m else None, his, kept) == 'kept':
                raise _cannot_tell(rel, f'the {kind} tie to {fmt_id_display(survivor_id)} shows '
                                        'the name of the person who was kept')
            back = RECIPROCAL_RELATIONSHIP_TYPE.get(kind, kind)
            if (pid, (back, *sort[1:])) in on_his and sum(t[:2] == (to, sort) for t in mine) == 1:
                continue
            if (pid, back) in on_kept:
                raise _cannot_tell(rel, f'the {kind} tie to {fmt_id_display(survivor_id)} is on '
                                        'the record of the person who was kept as well')
            unproved.append(f'the {kind} tie in {rel} goes back to {name}, and nothing shows '
                            f'whether it was there before the merge. If it is about '
                            f'{fmt_id_display(survivor_id)}, change it there.')
    return unproved


def _both_as_noted(
    entry: dict, was: str, left: str, merged_id: str, survivor_id: str,
    alias_map: dict[str, str], stems: tuple[str, str], moved: set[str],
) -> bool:
    """Whether each claim and list that named both people names both again, and
    merging this text would give the very lines the note has for it. In the
    `moved` ones the numbers are others by now, and only the words count."""
    both = {*entry.get('named_both', [])}
    if not both:
        return True

    def noted(item: dict) -> list[dict]:
        return [{k: re.sub(r'[ \t]+(?=\n|$)', '', v) if isinstance(v, str) else v for k, v in x.items()
                 if k != 'line' or x['in'] not in moved}
                for key in ('lines', 'changed') for x in item.get(key, []) if x.get('in') in both]

    again = _merge_note_entry(entry['file'], was, left, merged_id, survivor_id, alias_map, stems)
    return both <= {*again.get('named_both', [])} and noted(again) == noted(entry)


def _check_ties_back(rel: str, was: str, planned: dict[Path, tuple[str, str]], merged_id: str,
                     alias_map: dict[str, str], stays: set[str]) -> None:
    """Refuse a tie that would go back to the old person and rests only on
    claims that name somebody else, in a list that named both people: it is
    the kept person's tie, standing where the old person's was. The note says
    a claim in `stays` was the old person's, though it is not going back."""
    claims = {normalize_id(str(c.get('id') or '')): c for _now, text in planned.values()
              for c in claims_in_text(text) or [] if isinstance(c, dict)}
    all_moved = stays | {cid for cid, c in claims.items() if merged_id in claim_person_pids(c, alias_map)}
    for tie in (parse_frontmatter_strict(was) or {}).get('relationships') or []:
        if relationship_entry_target(tie, alias_map) != merged_id:
            continue
        cited = relationship_entry_claim_ids(tie)
        if cited and not all_moved & set(cited):
            raise _changed_since(
                rel, f'relationships named both people before the merge, and the {tie.get("type")} tie '
                     f'that stands where the merge changed one rests on '
                     f'{", ".join(map(fmt_id_display, cited))}, which is not about '
                     f'{fmt_id_display(merged_id)}')


def _ties_after_claims(
    archive_root: Path, planned: dict[Path, tuple[str, str]], moves: list[tuple[Path, list[str]]],
    given: set[str], metas: dict[str, dict], paths: dict[str, Path], record: Path, merged_id: str,
    survivor_id: str, alias_map: dict[str, str], read: Callable[[Path], str],
) -> tuple[list[str], list[str]]:
    """The kept person's ties that cite a claim going back to the old person,
    or one he gave to that person (`given`). `moves` has both, by file.

    He merged the two, then accepted "Thos. is John's father", and `fha claim`
    wrote the tie on both records, as Thomas's. The note cannot list it, since
    the merge did not write it. Left there with nothing said, the tree shows
    John as the wrong man's son.

    An entry that says, line for line, what the tools write for that claim is
    the claim's and goes with it: it comes off, and the ties the claim makes
    are written for the old person as on an accept (`plan_relationship_entries`),
    where a record keeps a list. That goes into `planned`. Any other entry has
    his hand in it, so it stays and is named with the command that takes it
    off. Returns (what went along, what to check), in words."""
    turned: dict[str, tuple[dict, dict]] = {}       # {claim: (as it is, as it was)}
    stems = {pid: path.stem for pid, path in paths.items()}
    homes: dict[str, str] = {}
    for path, claims in moves:
        if not claims:
            continue
        now, was = planned[path]
        source_id = normalize_id(str((parse_frontmatter_strict(was) or {}).get('id') or ''))
        stems[source_id] = path.stem
        is_now, was_then = ({normalize_id(str(c.get('id') or '')): c for c in claims_in_text(text) or []
                             if isinstance(c, dict)} for text in (now, was))
        for cid in map(normalize_id, claims):
            if cid in is_now and cid in was_then:
                turned[cid], homes[cid] = (is_now[cid], was_then[cid]), source_id

    def says_less(cid: str, pid: str, entry: dict) -> bool:
        now, was = turned[cid]
        return survivor_id not in claim_person_pids(was, alias_map) \
            or relationship_entry_support(was, pid, entry, alias_map) \
            < relationship_entry_support(now, pid, entry, alias_map)

    people = {pid: (paths[pid], meta) for pid, meta in metas.items()}
    links = LinkWriter(archive_root, link_mode(load_fha_yaml(archive_root)), stems=stems,
                       survivors={}, claim_sources=homes)

    def by_the_tools(entry: dict) -> list[str]:
        cited = relationship_entry_claim_ids(entry)
        other = relationship_entry_target(entry, alias_map)
        kind = str(entry.get('type') or '').strip().lower()
        if len(cited) != 1 or cited[0] not in turned or other is None \
                or kind not in ('parent', 'child', 'spouse'):
            return []
        now = turned[cited[0]][0]
        return _tie_entry_lines(people, other, kind, claim_relationship_nature(now, kind),
                                cited[0], links)

    texts: dict[Path, str] = {}
    gone: dict[str, set[str]] = {}                  # {claim: whose ties went with it}
    kept: dict[tuple[str, tuple[str, ...], bool], list[str]] = {}
    for pid, (path, meta) in people.items():
        block = meta.get('relationships')
        if pid == merged_id or is_merged_meta(meta) or not isinstance(block, list):
            continue

        def about(entry: object, pid: str = pid) -> list[str]:
            """The claims going back that this entry of the kept person cites."""
            if not isinstance(entry, dict):
                return []
            other = relationship_entry_target(entry, alias_map)
            if other in (None, pid) or survivor_id not in (pid, other):
                return []
            return [c for c in relationship_entry_claim_ids(entry)
                    if c in turned and says_less(c, pid, entry)]

        if not any(map(about, block)):
            continue
        text = (planned[path][1] if path in planned else read(path)).replace('\r\n', '\n')
        after, dropped = _drop_tool_entries(text, lambda e: by_the_tools(e) if about(e) else [])
        if dropped and frontmatter_edit_problem(
                after, before_meta=parse_frontmatter_strict(text),
                changed_keys={'relationships'}) is None:
            texts[path] = after
            for entry in dropped:
                other = relationship_entry_target(entry, alias_map)
                gone.setdefault(about(entry)[0], set()).add(other if pid == survivor_id else pid)
            block = (parse_frontmatter_strict(after) or {}).get('relationships') or []
        for entry in block:
            if cited := about(entry):
                other = relationship_entry_target(entry, alias_map)
                whole = set(cited) == set(relationship_entry_claim_ids(entry))
                kept.setdefault((other if pid == survivor_id else pid, tuple(cited), whole), []).append(
                    f'{str(entry.get("type") or "family").strip()} in '
                    f'{path.relative_to(archive_root).as_posix()}')

    def name(pid: str) -> str:
        return str(metas[pid].get('name') or fmt_id_display(pid)) if pid in metas \
            else fmt_id_display(pid)

    def goes(cited) -> str:
        one = len(cited) == 1
        return ('goes' if one else 'go') + (' to' if {*cited} <= given else ' back to')

    old, stays = name(merged_id), name(survivor_id)
    # On the records as they are by now, so that a claim's tie for him joins
    # the entry he has, as when a claim is accepted.
    seen = {pid: (path, (parse_frontmatter_strict(texts[path]) or meta) if path in texts else meta)
            for pid, (path, meta) in people.items()}
    owed = plan_relationship_entries(
        [turned[cid][1] for cid in gone], seen, alias_map, claim_sources=homes, links=links,
        only={(pid, cid) for cid, others in gone.items() for pid in (*others, merged_id)},
        read_text=lambda path: texts[path] if path in texts else (
            planned[record if path == paths[merged_id] else path][1]
            if (record if path == paths[merged_id] else path) in planned
            else read(path)).replace('\r\n', '\n'))
    texts.update((path, edit['after']) for path, edit in owed['edits'].items())
    for path, text in texts.items():
        at = record if path == paths[merged_id] else path
        planned[at] = (planned[at][0] if at in planned else read(at), text)
    follow = [f'The tie between {stays} and {name(other)} came from {fmt_id_display(cid)}, which '
              f'{goes([cid])} {old}, so it goes with it.' for cid, others in gone.items()
              for other in sorted(others)]
    check = list(owed['problems'])
    launch = fha_launcher()
    for (other, cited, whole), where in kept.items():
        facts = ', '.join(map(fmt_id_display, cited))
        tie = f'the tie between {stays} and {name(other)} ({", ".join(where)})'
        if whole:
            check.append(
                f'{tie} rests on {facts}, which {goes(cited)} {old}, and it was not written by the '
                f'tools alone, so it stays. If it is {old}\'s, take it off both records afterwards: '
                f'{launch} person relate {fmt_id_display(survivor_id)} --remove '
                f'{fmt_id_display(other)}. Then `{launch} lint --fix-applied` writes what the '
                f'accepted facts say of {old}.')
        else:
            check.append(
                f'{tie} cites {facts}, which {goes(cited)} {old}, beside other facts that stay. '
                f'Take {facts} out of its claims: there. Then `{launch} lint --fix-applied` writes '
                f'what the accepted facts say of {old}.')
    return follow, check


class _Naming(NamedTuple):
    """A source record that names the kept person, as it is now."""
    path: Path
    rel: str
    id: str
    title: str
    created: str
    listed: bool                           # its header names him, and not only a claim
    claims: dict[str, dict]                # {claim id: the claim} for those that name him


def _records_naming(archive_root: Path, person_id: str, names: dict[str, str], on_error) -> list[_Naming]:
    """Every source record that names one person, by ID or by a name of his.

    From the files and not the index: he may have written a fact a minute ago,
    and one that is missing here would stay with the wrong man unsaid."""
    said = [person_id, *(key for key, pid in names.items() if pid == person_id)]
    out: list[_Naming] = []
    for path in read_ahead(sorted(walk_files(archive_root / 'sources', suffix='.md', on_error=on_error))):
        try:
            text = read_text_exact(path)
        except UnicodeDecodeError:
            continue                 # lint names it; no tool reads a claim from it
        flat = ' '.join(text.replace("''", "'").casefold().split())
        if not ('\\' in text or any(key.casefold() in flat for key in said)):
            continue
        # A claim's part is (claim, part, person), a header's is (field, person).
        found = {f[0] for f in _people_facts(text, names, {}) if f[-1] == person_id}
        if not found:
            continue
        meta = parse_frontmatter_strict(text) or {}
        claims = {cid: c for c in claims_in_text(text) or [] if isinstance(c, dict)
                  and (cid := normalize_id(str(c.get('id') or ''))) in found}
        out.append(_Naming(path, path.relative_to(archive_root).as_posix(),
                           normalize_id(str(meta.get('id') or '')), str(meta.get('title') or path.stem),
                           str(meta.get('created') or '')[:10], bool(found - {*claims}), claims))
    return out


def _since_why(cid: str, claim: dict, row: _Naming, day: str, back: dict[str, str], old: str) -> str | None:
    """Why a fact that names the kept person may be the other's, in words, or
    None when it was reviewed before the merge, and so was the kept person's.

    A claim has no date of its own but `reviewed:`. One without it, in a record
    older than the merge, may be older too, and only he knows."""
    reviewed = str(claim.get('reviewed') or '')[:10]
    if cid in back:
        return f'was {old}\'s before the merge, in {back[cid]}'
    if row.created >= day:
        return ''
    if not reviewed:
        return 'with no date, so it may be older than the merge'
    return f'reviewed {reviewed}' if reviewed >= day else None


def _read_gives(typed: Iterable[str], merged_id: str, survivor_id: str) -> dict[str, str]:
    """`--give c-...:p-...` as {claim or source: person}, or a refusal."""
    gives: dict[str, str] = {}
    old, kept = fmt_id_display(merged_id), fmt_id_display(survivor_id)
    for words in typed:
        what, _sep, who = (part.strip().strip('[]') for part in re.sub('=', ':', words, count=1).partition(':'))
        what, who = normalize_id(what), normalize_id(who)
        if not (is_valid_id(what) and id_type_of(what) in ('C', 'S')
                and is_valid_id(who) and id_type_of(who) == 'P'):
            raise _UnmergeRefused(
                'invalid-give', f'--give {words}: write the ID of a fact or a record, a colon, and whose it '
                                f'is, for example --give c-2b3c4d5e6f:{old}.')
        if who not in (merged_id, survivor_id):
            raise _UnmergeRefused(
                'invalid-give', f'--give {words}: {fmt_id_display(who)} is neither of the two people this merge '
                                f'was about. Give it to {old} or to {kept}.')
        if gives.setdefault(what, who) != who:
            raise _UnmergeRefused(
                'invalid-give', f'{fmt_id_display(what)} is given to both people. Give it to one of them.')
    return gives


def _give(
    archive_root: Path, gives: dict[str, str], naming: list[_Naming], planned: dict[Path, tuple[str, str]],
    back: dict[str, str], both: set[str], metas: dict[str, dict], stems: dict[str, str], merged_id: str,
    survivor_id: str, now_names: dict[str, str], alias_map: dict[str, str], read: Callable[[Path], str],
    day: str, his: set[tuple[str, str]], both_lists: set[str],
) -> tuple[list[tuple[Path, list[str]]], dict[str, str], list[str], list[str]]:
    """Put what he gave the old person on that person, in `planned`.

    Only his word moves anything here. A fact takes the other ID in `persons:`
    and `roles:`, as a merge or a split writes it, and says the same otherwise.
    A record he gave takes along the facts he was shown: those written since,
    or with no date, and the ones of the old person's that he changed (`his`).
    A fact that was the kept person's before the merge needs a `--give` of its
    own. The header goes too, unless a fact in it is still about the person who
    was kept, or it named both before the merge (`both_lists`, by file). Returns (the claims moved, by file; {ID
    given: file}; what to check; what he may want to do afterwards)."""
    old, kept = fmt_id_display(merged_id), fmt_id_display(survivor_id)
    old_name, kept_name = (str(metas[pid].get('name') or '') for pid in (merged_id, survivor_id))
    token_re = _person_token_re(survivor_id)
    links = LinkWriter(archive_root, link_mode(load_fha_yaml(archive_root)), stems=stems, survivors={})
    where = {cid: row for row in naming for cid in row.claims}
    records = {row.id: row for row in naming if row.id}
    given: dict[str, str] = {}
    chosen: dict[Path, list[str]] = {}
    whole: set[Path] = set()
    offers: list[str] = []

    def names_both(cid: str) -> _UnmergeRefused:
        return _UnmergeRefused(
            'names-both', f'{fmt_id_display(cid)} names both {old} and {kept}, so it cannot be given to one of '
                          'them. Leave it out. If one of the two does not belong on it, put that right '
                          f'afterwards with `fha claim {fmt_id_display(cid)} --persons`.')

    for rid, who in gives.items():
        shown = fmt_id_display(rid)
        if rid in both:
            raise names_both(rid)
        if rid in back:
            if who == survivor_id:
                raise _UnmergeRefused(
                    'not-theirs', f'{shown} was about {old} before the merge, so it goes back. If it is about '
                                  f'{kept} after all, leave this --give out and move it afterwards: '
                                  f'fha claim {shown} --persons {kept}')
            continue
        row = where.get(rid) or records.get(rid)
        if row is None:
            raise _UnmergeRefused(
                'not-found', f'--give {shown}: no {"fact" if id_type_of(rid) == "C" else "record"} with that ID '
                             f'names {kept}. See what it is with `fha find {shown}`.')
        if who == survivor_id:
            continue
        given[rid] = row.rel
        if id_type_of(rid) == 'C':
            chosen.setdefault(row.path, []).append(rid)
        else:
            whole.add(row.path)
            theirs = [c for c in row.claims if back.get(c) != row.rel and c not in gives]
            shown = [c for c in theirs if (row.rel, c) in his
                     or _since_why(c, row.claims[c], row, day, back, old) is not None]
            chosen.setdefault(row.path, []).extend(shown)
            if older := [c for c in theirs if c not in shown and c not in both]:
                some = ', '.join(map(fmt_id_display, older[:_ROLES_SHOWN])) + (
                    f' and {len(older) - _ROLES_SHOWN} more' if len(older) > _ROLES_SHOWN else '')
                offers.append(f'{fmt_id_display(row.id)} goes to {old} without {some}, reviewed before the merge '
                              f'as a fact about {kept}. To give one too: --give {fmt_id_display(older[0])}:{old}')

    moves: list[tuple[Path, list[str]]] = []
    check: list[str] = []
    for path, claims in chosen.items():
        row = next(r for r in naming if r.path == path)
        claims = list(dict.fromkeys(claims))
        now = planned[path][0] if path in planned else read(path)
        before = (planned[path][1] if path in planned else now).replace('\r\n', '\n')
        named: dict[str, set[str]] = {}
        for fact in _people_facts(before, alias_map, {}):
            named.setdefault(fact[0], set()).add(fact[-1])
        on_both = [c for c in claims if {merged_id, survivor_id} <= named.get(c, set())]
        if any(c in gives for c in on_both):
            raise names_both(next(c for c in on_both if c in gives))
        claims = [c for c in claims if c not in on_both]     # in a record he gave whole, it stays
        try:
            text = relink_claims_in_source(before, survivor_id, merged_id, now_names, token_re, only=claims)[0] \
                if claims else before
            passes = path in whole and row.rel not in both_lists and not any(
                id_type_of(f[0]) == 'C' and f[-1] == survivor_id for f in _people_facts(text, alias_map, {}))
            for key in ('people', *SOURCE_PERSON_ID_LISTS, *SOURCE_PERSON_SCALARS) if passes else ():
                text = _relink_people_frontmatter(text, survivor_id, merged_id, now_names, token_re, key=key)[0]
        except ClaimEditRefused as why:
            raise _UnmergeRefused('cannot-edit', f'{row.rel}: {why}.') from None
        lines, was = text.split('\n'), before.split('\n')
        if passes:
            fm = frontmatter_fence_span(lines)
            for key, part in SOURCE_PERSON_ENTRY_LISTS:
                span = _fm_key_span(lines, fm[0], fm[1], key)
                for i in range(*span) if span else ():
                    if m := re.match(rf'(\s*(?:-\s+)?{part}\s*:)(.*)$', lines[i]):
                        lines[i] = m[1] + token_re.sub(old, m[2])
        # A link by file name has to name the other's file, and one that gave
        # the kept person's name in full gives the other's.
        his = {*was}
        lines = [line if line in his else line.replace(
            token_re.sub(old, stems[survivor_id]), stems[merged_id]) for line in lines]
        if kept_name and old_name and not {*old_name} & {*'"\\|[]'}:
            words = re.compile(rf'(\[\[[^\[\]|]*{re.escape(merged_id)}\|){re.escape(kept_name)}(?=\]\])')
            lines = [line if line in his else words.sub(lambda m: m[1] + old_name, line) for line in lines]
        text = convert_written_links(before, '\n'.join(lines), links)
        after = _people_facts(text, alias_map, {})
        for cid in claims:
            people = {f[-1] for f in after if f[0] == cid}
            if merged_id not in people or survivor_id in people:
                raise _UnmergeRefused(
                    'cannot-edit', f'{row.rel}: {fmt_id_display(cid)} names people in a way the tools cannot '
                                   f'change. Leave its --give out, and write {old} there by hand afterwards.')
        if _fm_parse_problem(text) is not None:
            raise _UnmergeRefused('cannot-edit', f'{row.rel}: its header could not be read back once '
                                                 f'{old} is in it. Leave its --give out.')
        planned[path] = (now, text)
        moves.append((path, claims))
        on_list = {f[-1] for f in after if f[0] == 'people'}
        if passes:
            still = sorted({f[0] for f in after if f[-1] == survivor_id and id_type_of(f[0]) != 'C'})
            table, _problems = read_household(text) if '## Household' in text else (None, [])
            if any(resolve_typed_ref(r, now_names, want='P') == survivor_id
                   for line in (table or {}).get('rows', ()) for r in link_field_refs(line['person'])):
                still.append('Household')
            if still:
                check.append(f'{row.rel} goes to {old}, and its {", ".join(still)} still names {kept}. If that '
                             f'is {old} too, write the ID there by hand.')
        elif merged_id not in on_list:
            left_there = any(id_type_of(f[0]) == 'C' and f[-1] == survivor_id for f in after)
            offers.append(
                f'The people list of {row.rel} does not name {old}, and a fact in it does now. This puts that '
                f'right: fha source set {fmt_id_display(row.id)} --add-person {old}'
                + ('' if left_there or survivor_id not in on_list else
                   f'. No fact there is about {kept} any more; if the record is not either, add '
                   f'--remove-person {kept}'))
        for cid in claims:
            given.setdefault(cid, row.rel)
    for cid, (_eid, title, path) in claims_on_events(archive_root, [c for _p, cs in moves for c in cs]).items():
        text = planned[path][1] if path in planned else read(path)
        if any(f[0] in ('people', 'subjects') and f[-1] == survivor_id
               for f in _people_facts(text, alias_map, {})):
            check.append(f'the event "{title}" ({path.relative_to(archive_root).as_posix()}) lists '
                         f'{fmt_id_display(cid)}, which goes to {old}, and still names {kept}. If {old} was the '
                         'one there, write that ID in its subjects: and people: by hand.')
    return moves, given, check, offers


_ROLES_SHOWN = 20     # a live unmerge lists the roles that went back, up to this many
_UNDATED_SHOWN = 20   # and an unmerge the facts with no date to show that they are older
_NAME_PLACES = ('aliases', 'name', 'name_variants', 'name_at_birth', 'married_name')


class _UnmergePlan(NamedTuple):
    """A merge that can come apart."""
    files: dict[Path, tuple[str, str]]     # {path now: (text now, text before the merge)}
    home: Path                             # the path the old record had
    names: dict[str, str]                  # what each name means to the index afterwards
    check: list[str]                       # what goes back with no proof, for him to look at
    parts: list[tuple[str, str, str]]      # (claim, part, file) that went back by a bare ID
    whole: dict[Path, set[str]]            # {path: claims and fields that go back whole}
    follow: list[str]                      # ties written since that go with a claim, in words
    noted: int                             # how many files the merge changed
    offers: list[str]                      # what he may want to do afterwards, and need not
    left: list[tuple[str, _Left]]          # (file, a line he changed since, which stays)
    back: dict[str, str]                   # {claim: file} that goes back to the old person
    given: dict[str, str]                  # {claim or source he gave the old person: file}
    survivor: str                          # the kept person's ID
    survivor_file: str                     # and the file of that record


def _check_parts(rel: str, text: str, entry: dict, survivor_id: str,
                 his: list[set[str]], kept: list[set[str]]) -> list[tuple[str, str, str]]:
    """Refuse when a claim or a list that goes back whole shows the survivor's
    name, and return each part nothing shows is his: (claim, part, file).

    The note says a claim was his and not which parts it had (SPEC §9), so
    `subject: p-...` added since for the survivor reads like one the merge
    changed. The words of a link tell the two apart; a bare ID has none, and
    most parts are bare, so those are counted for him and are no warning.
    """
    def whose(value: object) -> list[str]:
        out = []
        for item in value if isinstance(value, list) else [value]:
            link = yaml_list_link_text(item) if isinstance(item, list) else str(item)
            target, _bar, shown = link.strip().strip('[]').partition('|')
            if normalize_id(strip_link_wrapper(target)) == survivor_id:
                out.append(_whose_words(shown, his, kept))
        return out

    whole = {*entry.get('claims', []), *entry.get('fields', [])} - {*entry.get('named_both', [])}
    kept_disp = fmt_id_display(survivor_id)
    places: list[tuple[str, dict]] = []
    for claim in claims_in_text(text) or []:
        cid = normalize_id(str(claim.get('id') or '')) if isinstance(claim, dict) else ''
        if cid in whole:
            roles = claim.get('roles')
            places.append((cid, {'persons': claim.get('persons'),
                                 **(roles if isinstance(roles, dict) else {})}))
    meta = parse_frontmatter_strict(text) or {}
    places += [('', {field: meta.get(field)}) for field in ('people', 'subjects')
               if field in whole]
    unproved: list[tuple[str, str, str]] = []
    for cid, parts in places:
        found = {str(part): whose(value) for part, value in parts.items()}
        for part, words in found.items():
            if len(words) > 1 and set(words) != {'his'}:    # the merge leaves one of each
                raise _cannot_tell(rel, f'{part}: {"of " + fmt_id_display(cid) + " " if cid else ""}'
                                        f'names {kept_disp} more than once')
            if 'kept' in words:
                raise _cannot_tell(rel, f'{part}: {"of " + fmt_id_display(cid) + " " if cid else ""}'
                                        f'shows the name of {kept_disp}, the person who was kept')
        unproved += [(fmt_id_display(cid), part, rel) for part, words in found.items()
                     if cid and part != 'persons' for shown in words if not shown]
    return unproved


def _index_name_map(metas: dict[str, dict]) -> dict[str, str]:
    """What each name means to `fha index`, over these person records.

    The index follows a name in any of the name fields, private ones too, and
    `build_alias_map` alone reads only `name:`, `name_variants:` and
    `aliases:`, where a private birth name is never listed.
    """
    return build_alias_map(
        dict(meta, id=pid, name=None if meta.get('name') == 'unknown' else meta.get('name'),
             name_variants=[value for _field, value, _m in person_other_name_entries(meta)])
        for pid, meta in metas.items())


def _check_names_since(
    archive_root: Path, profiles: dict[str, tuple[Path, dict]], plan: _UnmergePlan,
    merged_id: str, survivor_id: str, on_error,
) -> list[str]:
    """Refuse when a name on a fact, a list or a tie would change person with
    the unmerge, and return a line for each such name in a story.

    `[[Tommy]]` meant the survivor while he held that name, and means the old
    person once he has it back; a name both of them have means nobody then.
    The merge wrote the survivor's ID over the names it could tell on facts,
    lists and ties. It leaves stories and notes alone, so a name there may be
    older than the merge, and is only named. Every file `fha index` reads links
    from is read here too, and every line of it that can hold one.
    """
    now_map = _index_name_map({pid: meta for pid, (_p, meta) in profiles.items()})
    turned = {key for key, rid in now_map.items() if plan.names.get(key) != rid}
    if not turned:
        return []
    name_re = re.compile(r'(?<!\w)(?:' + '|'.join(
        re.escape(' '.join(key.split())) for key in sorted(turned, key=len, reverse=True))
        + r')(?!\w)', re.I)
    record = profiles[merged_id][0]
    old, kept = fmt_id_display(merged_id), fmt_id_display(survivor_id)
    strict = {path for path, _meta in profiles.values()}
    strict.update(event_files(archive_root, on_error=on_error))
    pages = set(place_page_files(archive_root))
    paths = set(strict)
    for path in walk_files(archive_root, suffix='.md', on_error=on_error,
                           skip_top=(SET_ASIDE_DIR, 'out')):
        if '.cache' in path.parts or DOCUMENTS_SET_ASIDE_DIR in path.parts \
                or is_template_file(path) \
                or (is_place_note_path(path, archive_root) and path not in pages):
            continue
        paths.add(path)
        if path.is_relative_to(archive_root / 'sources'):
            strict.add(path)

    def becomes(name: str) -> str:
        to = plan.names.get(name.lower())
        return f'means {fmt_id_display(to)} again' if to else 'means nobody, as both of them have it,'

    check: list[str] = []
    for path in read_ahead(sorted(paths - {record})):
        try:
            text = read_text_exact(path)
        except UnicodeDecodeError:
            continue                 # lint names it; no reader takes a name from it
        # Reading the fields of every record takes long, so one with none of the
        # names is passed over. YAML can write a name in ways its letters do not
        # show: `O''Hartley`, over two lines, or with a `\\` in double quotes.
        flat = ' '.join(text.replace("''", "'").split())
        if not (name_re.search(flat) or '\\' in text) or is_generated_text(text):
            continue
        rel = path.relative_to(archive_root).as_posix()
        # What he gave to one of the two is settled, by whatever name it says it.
        source_id = normalize_id(str((parse_frontmatter_strict(text) or {}).get('id') or '')) \
            if plan.given and path in plan.files else ''
        after = _people_facts(text, plan.names, {})
        # Entry by entry: a name beside the survivor's own ID changes too. Only
        # a second mention that comes to mean nobody is nothing lost, on a
        # claim or a list that names the survivor once the IDs are back; a row
        # of its own words
        # (`named_as:`, a quote) or a tie is lost with its person.
        left = _people_facts(plan.files[path][1], plan.names, {}) if path in plan.files else after
        turns = [(was, raw) for was, then, raw in zip(
                     _people_facts(text, now_map, {}), after, _people_facts(text, {}, {}))
                 if was != then and was[0] not in plan.given and not (
                     source_id in plan.given and id_type_of(was[0]) != 'C') and not (
                     was in left and id_type_of(then[-1]) != 'P'
                     and (id_type_of(was[0]) == 'C' or was[0] in ('people', 'subjects')))]
        moved = {str(was[0]) for was, _raw in turns}
        names = []
        for _was, raw in turns:      # as he wrote it: a tie is compared in small letters
            name = raw[1] if raw[0] == 'relationships' else raw[-1]
            m = re.search(re.escape(name), flat, re.I)
            names.append(m.group() if m else name)
        names = list(dict.fromkeys(names))
        if moved & plan.whole.get(path, set()) and path in strict:
            # An ID written there would go back to the old person with the rest.
            raise _UnmergeRefused(
                'changed-since',
                f'{rel}: {", ".join(sorted(moved))} names somebody by a name that would not mean '
                f'the same person once the merge is apart ({", ".join(f"[[{n}]]" for n in names)}), '
                f'beside an ID that goes back to {old}. If you wrote it since, take the name out, '
                'run this again, and write it again afterwards with the ID of the person you mean. '
                f'Otherwise, {_BY_HAND}.')
        if moved and path in strict:
            raise _UnmergeRefused(
                'changed-since',
                f'{rel}: {", ".join(sorted(moved))} names somebody by a name that would not mean '
                f'the same person once the merge is apart ({", ".join(f"[[{n}]]" for n in names)}). '
                f'Write [[{kept}]] or [[{old}]] there in place of the name, whichever of the two '
                'you mean, and run this again.')
        advice = f'once the merge is apart. If it is about {kept}, write [[{kept}|'
        check += [f'{rel}, {field}: the name {name} {becomes(name)} {advice}{name}]] there.'
                  for field in sorted(moved) for name in names]
        # A census table gives the name as the clerk wrote it, linked or not.
        table, _problems = read_household(text) if '## Household' in text else (None, [])
        check += [f'{rel}, Household: the name {name} {becomes(name)} {advice}{name}]] there.'
                  for name in dict.fromkeys(r for row in (table or {}).get('rows', ())
                                            for r in link_field_refs(row['person']))
                  if name.lower() in turned]
        lines = without_merge_note(text.replace('\r\n', '\n').split('\n'))
        places, _naming = _merge_line_places(lines)
        written = generated_region_line_mask(lines)
        for i, line in enumerate(lines):
            if '[[' not in line or written[i] or places[i] in ('id', 'aliases', *moved):
                continue
            check += [f'{rel}, line {i + 1}: the name {name} {becomes(name)} {advice}{name}]] there.'
                      for name in dict.fromkeys(t for t, _d, _f, _s in extract_wikilinks(line))
                      if name.lower() in turned]
    return check


def _plan_unmerge(
    archive_root: Path, profiles: dict[str, tuple[Path, dict]], merged_id: str,
    pending: dict[Path, str] | None = None, *, gives: dict[str, str] | None = None,
    naming: list[_Naming] | None = None,
) -> _UnmergePlan:
    """Every file one merge changed, as it is and as it was before. Raises
    `_UnmergeRefused`. `gives` is what he gave to one of the two (`_give`),
    found in `naming`.

    Reads `pending` for a file it holds, so a merge can be tried as things
    would stand once another one is taken apart. Two checks prove the text is
    the one from before: comparing it with the file now must give the very
    note the merge wrote, and the people it names must be the people the file
    names now, with the old person read as the survivor. The second catches a
    line put back into another part of a claim, which the first cannot see.
    Links given by line number and family ties have checks of their own.

    A note that has the lines and links themselves (`by_line`) needs neither
    those checks nor the comparison: whatever it does not list was not the
    merge's (SPEC §9). There the text must only name the old person wherever
    the note says it did, and the same people in the same parts as now. A line
    he changed since stays and is in `left`. What was written since on the
    strength of a claim that goes back is looked at afterwards
    (`_ties_after_claims`).
    """
    pending = pending or {}

    def read(path: Path) -> str:
        return pending[path] if path in pending else read_text_exact(path)

    record, record_meta = profiles[merged_id]
    survivor_id = normalize_id(str(record_meta.get('merged_into') or ''))
    record_text = read(record)
    note = _merge_note_of(record, record_text, survivor_id)
    if survivor_id not in profiles:
        raise _UnmergeRefused(
            'not-found', f'{record.name} was merged into {fmt_id_display(survivor_id)}, and no '
            f'record has that ID. Check it with `fha find {fmt_id_display(survivor_id)}`.')
    survivor = profiles[survivor_id][0]
    home = archive_root / note[-1]['file']
    if home.parent != record.parent:
        raise _changed_since(note[-1]['file'], 'the old record is in another folder now '
                             f'({record.relative_to(archive_root).parent.as_posix()})')
    stems = (survivor.stem, home.stem)
    by_line = merge_note_has_lines(note)

    planned: dict[Path, tuple[str, str]] = {}
    left: dict[Path, str] = {}       # each file as the merge left it, for the comparison
    his_lines: list[tuple[str, _Left]] = []
    note_file = survivor.relative_to(archive_root).as_posix()
    moved: dict[str, set[str]] = {}
    for entry in note:
        path = record if entry is note[-1] else archive_root / entry['file']
        try:
            now = read(path)
        except FileNotFoundError:
            raise _changed_since(entry['file'], 'the file is not there now') from None
        left[path] = now
        if path == record:
            for key in _MERGE_OWN_FIELDS:
                left[path] = _remove_fm_key(left[path], key)
        where = (left[path], entry, entry['file'], merged_id, survivor_id, stems)
        if by_line:
            was, stay, moved[entry['file']] = _put_noted_back(*where, whole_record=path == record)
            his_lines += [(entry['file'], x) for x in stay]
        else:
            was = _put_lines_back(*where)
        planned[path] = (now, was)

    # Names resolve as they did before the merge: the two records as they were.
    paths = {pid: path for pid, (path, _meta) in profiles.items()}
    metas = {}
    for pid, (path, meta) in profiles.items():
        text = planned[path][1] if path in planned else pending.get(path)
        metas[pid] = meta if text is None else parse_frontmatter_strict(text)
        if metas[pid] is None:
            raise _changed_since(path.relative_to(archive_root).as_posix(),
                                 'its header would no longer read as a set of fields')
    alias_map = build_alias_map(dict(meta, id=pid) for pid, meta in metas.items())
    his, kept = _name_words(metas[merged_id]), _name_words(metas[survivor_id])

    check: list[str] = []
    parts: list[tuple[str, str, str]] = []
    follow: list[str] = []
    offers: list[str] = []
    whole = {} if by_line else {
        path: {*entry.get('claims', []), *entry.get('fields', [])} - {*entry.get('named_both', [])}
        for path, entry in zip(planned, note)}
    name = str(metas[merged_id].get('name') or fmt_id_display(merged_id))
    for entry in note:
        path = record if entry is note[-1] else archive_root / entry['file']
        now, was = planned[path]
        stay = {x.place for file, x in his_lines if file == entry['file']}
        if entry.get('links') and not by_line:
            check += [
                f'the link at line {n} of {entry["file"]} goes back to {name}, and its words do '
                f'not show which of the two it is about. If it is about '
                f'{fmt_id_display(survivor_id)}, change it there.'
                for n in _check_links(entry['file'], left[path], entry['links'], survivor_id,
                                      his, kept)]
        if by_line:
            named = _merge_named_people(was, alias_map)
            all_back = all(merged_id in named.get(p, ())
                           for p in entry.get('claims', []) + entry.get('fields', []) if p not in stay) \
                and _both_as_noted(entry, was, left[path], merged_id, survivor_id, alias_map, stems,
                                   moved[entry['file']])
        else:
            # A merge of somebody no record named has no lines to list, so its
            # note may be a new one too: either way of writing it will do.
            all_back = any(entry == _merge_note_entry(
                entry['file'], was, left[path], merged_id, survivor_id, alias_map, stems,
                by_line=form) for form in (False, True))
        # The old ID in both: he may have written it since, to say whom he means.
        # As sets: the merge folds two entries that became one person's.
        facts_now = set(_people_facts(now, alias_map, {merged_id: survivor_id}))
        facts_was = set(_people_facts(was, alias_map, {merged_id: survivor_id}))
        if path == record:
            sound = _merge_fm_problem(now, was, _MERGE_TOMBSTONE_KEYS) is None
        elif path == survivor:       # it gained ties in the merge, and lost none
            sound = (_merge_fm_problem(now, was, _MERGE_SURVIVOR_KEYS) is None
                     and facts_was <= facts_now)
        else:
            sound = facts_was == facts_now
        if by_line and 'relationships' in entry.get('named_both', []):
            _check_ties_back(entry['file'], was, planned, merged_id, alias_map,
                             {normalize_id(x.place) for _file, x in his_lines if id_type_of(x.place) == 'C'})
        if not all_back or not sound:
            # A name he changed on the kept record decides who a fact names by it.
            names = [x for file, x in his_lines if file == note_file and x.place in _NAME_PLACES]
            if names:
                raise _reads_differently(note_file, names[0], *his_lines)
            raise _changed_since(entry['file'], 'the lines the merge changed are not all as it '
                                                'left them')
        if not by_line:
            _check_list_places(entry['file'], left[path], entry, merged_id, survivor_id)
            parts += _check_parts(entry['file'], left[path], entry, survivor_id, his, kept)
        # Off a source's list, though a claim in it names him: it may have been
        # so before the merge, or the claim may be new.
        source_id = normalize_id(str((parse_frontmatter_strict(was) or {}).get('id') or ''))
        if id_type_of(source_id) == 'S' and 'people' in entry.get('fields', []) \
                and 'people' not in {*entry.get('named_both', []), *stay}:
            still = sorted({fmt_id_display(f[0]) for f in _people_facts(was, alias_map, {})
                            if id_type_of(f[0]) == 'C' and f[-1] == survivor_id})
            add = f'fha source set {fmt_id_display(source_id)} --add-person {fmt_id_display(survivor_id)}'
            still = [c for c in still if normalize_id(c) in stay
                     or not by_line or normalize_id(c) not in entry.get('claims', [])]
            still = [c for c in still if (gives or {}).get(normalize_id(c), (gives or {}).get(source_id))
                     != merged_id]
            if still and by_line:    # the list is as it was: that he is off it is no fault
                offers.append(
                    f'The people list of {entry["file"]} is as it was before the merge, without '
                    f'{fmt_id_display(survivor_id)}, and {", ".join(still)} there '
                    f'{"names" if len(still) == 1 else "name"} that person. If you wrote '
                    f'{"it" if len(still) == 1 else "one of them"} since the merge, this puts the '
                    f'name on the list: {add}')
            elif still:
                kept_disp = fmt_id_display(survivor_id)
                check.append(
                    f'the people list of {entry["file"]} no longer names {kept_disp}, and '
                    f'{", ".join(still)} there does. The note does not say whether the list left '
                    f'them out before the merge. To put them on it: {add}')
    stays = {(file, x.place) for file, x in his_lines}
    back = {normalize_id(cid): entry['file'] for entry in note for cid in entry.get('claims', [])
            if (entry['file'], cid) not in stays}
    both = {normalize_id(cid) for entry in note for cid in entry.get('named_both', [])}
    moves = [(path, [c for c in entry.get('claims', []) if normalize_id(c) in back])
             for path, entry in zip(list(planned), note)] if by_line else []
    given: dict[str, str] = {}
    if gives:
        more, given, unsure, extra = _give(
            archive_root, gives, naming or [], planned, back, both, metas,
            {pid: path.stem for pid, path in {**paths, merged_id: home}.items()}, merged_id, survivor_id,
            _index_name_map({pid: meta for pid, (_p, meta) in profiles.items()}), alias_map, read,
            str(record_meta.get('merged_date') or '')[:10], stays,
            {entry['file'] for entry in note if any(id_type_of(p) != 'C' for p in entry.get('named_both', []))})
        moves += more
        check += unsure
        offers += extra
    if moves:
        follow, unmoved = _ties_after_claims(
            archive_root, planned, moves, {*given}, metas, {**paths, merged_id: home}, record, merged_id,
            survivor_id, alias_map, read)
        check += unmoved
    if not by_line:
        check += _check_ties(metas, paths, archive_root, note, merged_id, survivor_id, alias_map,
                             his, kept)
    return _UnmergePlan(planned, home, _index_name_map(metas), check, parts, whole, follow, len(note), offers,
                        his_lines, back, given, fmt_id_display(survivor_id),
                        survivor.relative_to(archive_root).as_posix())


def _written_since(
    naming: list[_Naming], plan: _UnmergePlan, gives: dict[str, str], day: str, merged_id: str,
    who: Callable[[str], str], show_all: bool,
) -> tuple[list[dict], list[str]]:
    """What names the kept person and may belong to the other (`_since_why`):
    (each fact and record as data, the lines that say so). Of the undated facts
    he gave to nobody the lines have the first few, unless `show_all`, and say
    how many there are. What moves is always there."""
    undated = 0
    items: list[dict] = []
    said: list[str] = []
    old = fmt_id_display(merged_id)
    left = {(file, x.place) for file, x in plan.left}

    def fate(rid: str, row: _Naming) -> str:
        if rid in plan.given:
            return f'goes to {who(merged_id)}, as you said'
        return f'stays with {who(normalize_id(survivor))}' + (', as you said' if rid in gives else '')

    survivor = plan.survivor
    for row in naming:
        new_record = row.created >= day
        facts = []
        for cid, claim in row.claims.items():
            if plan.back.get(cid) == row.rel or (row.rel, cid) in left:
                continue
            why = _since_why(cid, claim, row, day, plan.back, old)
            if why is None:
                if cid not in gives and cid not in plan.given:
                    continue
                why = f'reviewed {str(claim.get("reviewed"))[:10]}, before the merge'
            undated += (spare := why.startswith('with no date') and cid not in gives and cid not in plan.given)
            words = ' '.join(str(claim.get('value') or '').split())
            words = words if len(words) <= 80 else words[:77].rstrip() + '...'
            facts.append({'id': fmt_id_display(cid), 'kind': 'fact', 'says': words, 'path': row.rel,
                          'why': why, 'to': old if cid in plan.given else survivor,
                          'line': f'{fmt_id_display(cid)} "{words}"', 'fate': fate(cid, row),
                          'hide': spare and undated > _UNDATED_SHOWN and not show_all})
        if new_record or row.id in gives:
            items.append({'id': fmt_id_display(row.id), 'kind': 'record', 'says': row.title, 'path': row.rel,
                          'why': f'made {row.created}' if row.created else '',
                          'to': old if row.id in plan.given else survivor})
            said.append(f'  {fmt_id_display(row.id)} "{row.title}", in {row.rel}'
                        + (f', made {row.created}' if row.created else '')
                        + ('' if facts and row.id not in gives else f': {fate(row.id, row)}'))
            said += [f'    {f["line"]}{", " + f["why"] if f["why"] else ""}: {f["fate"]}' for f in facts if not f['hide']]
        else:
            said += [f'  {f["line"]}, in {row.rel}, {f["why"]}: {f["fate"]}' for f in facts if not f['hide']]
        items += [{k: v for k, v in f.items() if k not in ('line', 'fate', 'hide')} for f in facts]
    if undated > _UNDATED_SHOWN and not show_all:
        said.append(f'  and {undated - _UNDATED_SHOWN} more with no date, which stay with '
                    f'{who(normalize_id(survivor))}. To see them all: fha confirm unmerge {old} --dry-run '
                    '--list-parts')
    return items, said


def _left_lines(
    plan: _UnmergePlan, naming: list[_Naming], archive_root: Path, merged_id: str, who: Callable[[str], str],
    dry_run: bool,
) -> list[str]:
    """What he changed since, in words: how each line was, what the merge
    wrote, how it stands, and what to do if it is the other person's."""
    old, kept = fmt_id_display(merged_id), plan.survivor
    about = {(row.rel, cid): claim for row in naming for cid, claim in row.claims.items()}
    texts: dict[str, set[str]] = {}
    # The old person's own ties go back with his record, also one that rests on
    # a fact that stays. That leaves the two at odds, so it is said.
    old_meta = next(parse_frontmatter_strict(was) for path, (_now, was) in reversed(plan.files.items())
                    if path.name.startswith('MERGED-INTO-') and path.name.endswith(plan.home.name)) or {}
    rests = {cid for tie in old_meta.get('relationships') or [] if isinstance(tie, dict)
             for cid in relationship_entry_claim_ids(tie)}

    def one(words: str) -> str:
        said = ' / '.join(line.strip() for line in words.split('\n') if line.strip())
        return said + '.' * (said[-1:] not in ('', '.', '?', '!'))

    groups: dict[tuple, list[_Left]] = {}
    for n, (rel, x) in enumerate(plan.left):
        groups.setdefault((rel, x.place, 0 if id_type_of(x.place) == 'C' else n), []).append(x)
    out: list[str] = []
    for (rel, place, _n), lines in groups.items():
        versions = ' '.join(
            f'Before the merge: {one(x.was) or "(no such line)."} As the merge left it: {one(x.now)} '
            f'Now: {one(x.stands) or "it is not there."}' for x in lines)
        if id_type_of(place) != 'C':
            what = f'a line of {place}:' if place else 'a line' if '\n' in lines[0].now or \
                not lines[0].now.startswith('[[') else 'a link'
            if not lines[0].stands:
                advice = ''              # he took it out, and nothing is left to change
            elif rel == plan.survivor_file:
                advice = (f'If that still has something of {who(merged_id)} in it, take it out by hand: '
                          'the old record has its own again.')
            else:
                advice = f'If it is about {who(merged_id)}, write {old} there in place of {kept}.'
            out.append(f'{rel}: {what} was changed since the merge, so it stays as it is now. {versions} {advice}'.rstrip())
            continue
        cid = fmt_id_display(place)
        claim = about.get((rel, place))
        if place in plan.given:
            out.append(f'{rel}: {cid} was changed since the merge. It goes to {who(merged_id)}, as you said, and '
                       f'keeps your words. {versions} See that the rest of it is right.')
        elif claim is None:
            if rel not in texts:
                texts[rel] = {normalize_id(str(c.get('id') or '')) for c in claims_in_text(
                    read_text_exact(archive_root / rel)) or [] if isinstance(c, dict)}
            out.append(f'{rel}: {cid} ' + (
                f'was changed since the merge and does not name {who(normalize_id(kept))} now, so it stays as it is. '
                f'{versions}' if place in texts[rel] else
                f'is not in this record any more, so nothing of it goes back to {who(merged_id)}. {versions}'))
        else:
            give = f'--give {cid}:{old}'
            out.append(f'{rel}: {cid} was about {who(merged_id)} before the merge, and it was changed since, so all '
                       f'of it stays as it is now, with {who(normalize_id(kept))}. {versions} '
                       + (f'A family tie that rests on it does go back to {who(merged_id)}. '
                          if place in rests else '') + f'If it is '
                       f'{old}\'s, ' + (f'add {give} to this command.' if dry_run else
                                       f'take this back with `fha undo`, and run it again with {give}.'))
    return out


def _same_day_merges(profiles: dict[str, tuple[Path, dict]], merged_id: str) -> list[str]:
    """The other merges made the same day that changed a file this one did. The
    records give the day and not the hour, so a line that reads differently
    may be his edit or the work of a merge made on top."""
    def files(meta: dict) -> set[str]:
        note = meta.get(MERGE_NOTE_FIELD)
        return {str(e.get('file')) for e in note if isinstance(e, dict)} if isinstance(note, list) else set()

    mine = profiles[merged_id][1]
    return sorted(pid for pid, (_path, meta) in profiles.items()
                  if pid != merged_id and is_merged_meta(meta) and files(mine) & files(meta)
                  and str(meta.get('merged_date') or '') == str(mine.get('merged_date') or ''))


def _merge_to_take_apart_first(
    archive_root: Path, profiles: dict[str, tuple[Path, dict]], merged_id: str,
    plan: _UnmergePlan | None,
) -> str | None:
    """The merged person whose merge stands on this one, or None.

    A note counts the lines of a file as its own merge left it, so merges that
    share a file come apart last first. The records give the day of a merge
    and not the hour. For two of one day the files answer: the later merge is
    the one that comes apart now, and the earlier one only after it.
    `plan` is this merge's own `_plan_unmerge`, None when it has none. Only a
    merge with every noted line in place counts as one that comes apart: a line
    that reads differently is his edit, or the mark of a merge made on top.
    When nothing here says which, `_same_day_merges` stops the unmerge.
    """
    edited = plan is not None and bool(plan.left)
    plan = None if edited else plan

    def comes_apart_after(person_id: str, first: str, its_plan: _UnmergePlan) -> bool:
        """Would one merge come apart once `first` had been, by its plan?"""
        home = its_plan.home
        record, meta = profiles[first]
        pending = {home if path == record else path: was
                   for path, (_now, was) in its_plan.files.items()}
        try:
            its = _plan_unmerge(archive_root, {**profiles, first: (home, meta)}, person_id, pending)
        except (_UnmergeRefused, OSError, UnicodeDecodeError):
            return False
        return not its.left

    def files(meta: dict) -> set[str]:
        note = meta.get(MERGE_NOTE_FIELD)
        return {str(e.get('file')) for e in note if isinstance(e, dict)} \
            if isinstance(note, list) else set()

    mine = profiles[merged_id][1]
    day = str(mine.get('merged_date') or '')
    into = normalize_id(str(mine.get('merged_into') or ''))
    found: list[tuple[str, str]] = []
    for pid, (_path, meta) in profiles.items():
        other_day = str(meta.get('merged_date') or '')
        if pid == merged_id or not is_merged_meta(meta) or other_day < day:
            continue
        if other_day > day and normalize_id(str(meta.get('merged_into') or '')) == into:
            found.append((other_day, pid))
            continue
        if not files(mine) & files(meta):
            continue
        if edited and other_day > day:
            found.append((other_day, pid))
            continue
        try:
            theirs = _plan_unmerge(archive_root, profiles, pid)
        except (_UnmergeRefused, OSError, UnicodeDecodeError):
            continue
        if theirs.left:
            continue
        if plan is None:
            if comes_apart_after(merged_id, pid, theirs):
                found.append((other_day, pid))
        elif not comes_apart_after(pid, merged_id, plan):
            found.append((other_day, pid))
    return max(found)[1] if found else None


def run_confirm_unmerge(
    archive_root: Path, *, person_merged: str, dry_run: bool = False, list_parts: bool = False,
    gives: Iterable[str] = (),
) -> Result:
    """Take a merge of two people apart, also after weeks of work on the record.

    `data` is {'status', 'unmerged', 'survivor', 'restored': [paths],
    'renamed_to', 'check': [what goes back with no proof whose it is], 'parts':
    [(claim, part, file) that went back by a bare ID]}. The parts are counted
    in one line, listed with `list_parts`, and never a warning; only an older
    note, without `lines:`, leaves any. The old person's claims, ties and
    record come back from the note the merge left (`merge_moved:`, SPEC §9);
    what was written since stays, with the survivor, and is listed; `gives`
    (`c-...:p-...` or `s-...:p-...`) says which of it is the old person's. `data`
    has it under 'since', and under 'left' the lines the merge wrote that he
    changed since, which stay as he left them. Planned whole in memory, shown
    as diffs by `--dry-run`, written with an undo journal like the merge. Exit:
    0 done, or `already` for a person who is not merged; 1 done with something
    to check; 3 for a refusal or a failure that was put back.

    It never decides whose a changed line is. A merge with no note, a damaged
    one, a later merge on top, or lines that nothing tells apart are a refusal
    that says what to do next.
    """
    result = Result(data={'status': None, 'unmerged': None, 'survivor': None,
                          'restored': [], 'renamed_to': None, 'check': [], 'parts': [], 'left': [], 'since': []})

    def refuse(status: str, message: str) -> Result:
        return _fail(result, status, f'{message} Nothing was written.')

    if not (is_valid_id(person_merged) and id_type_of(person_merged) == 'P'):
        return refuse('invalid-id', f'{person_merged!r} is not a valid person ID. p-ids look '
                                    'like p-de957bcda1.')
    pm = normalize_id(person_merged)
    pm_disp = fmt_id_display(pm)
    result.data['unmerged'] = pm_disp

    unreadable: list[Path] = []

    def shut_folders() -> Result:
        shown = ', '.join(sorted(_display_dir(d, archive_root) for d in unreadable)[:5])
        return refuse('unreadable-folders',
                      f'{len(unreadable)} folder(s) could not be opened, so what was written '
                      f'since the merge could go unseen: {shown}. Reconnect the drive, or restore '
                      'your access to the folder, and run this again.')

    profiles = _scan_person_profiles(archive_root, unreadable_dir_recorder(unreadable))
    if unreadable:
        return shut_folders()
    if pm not in profiles:
        return refuse('not-found', f'No person record for {pm_disp} under '
                      f'{archive_root / "people"}. Check the ID with `fha find {pm_disp}`.')
    record, meta = profiles[pm]
    ps = normalize_id(str(meta.get('merged_into') or ''))
    ps_disp = fmt_id_display(ps)
    if is_merged_meta(meta) != bool(ps):
        return refuse('half-merged', f'{record.name} is only half marked as merged: it needs both '
                      'status: merged and merged_into:. `fha lint` says how to put it right.')
    if not ps:
        into_him = [fmt_id_display(pid) for pid, (_p, m) in profiles.items() if is_merged_meta(m)
                    and normalize_id(str(m.get('merged_into') or '')) == pm]
        if into_him:
            return refuse('not-merged', f'{pm_disp} is the person who was kept. Name the old '
                          'record instead: '
                          + ' or '.join(f'fha confirm unmerge {p}' for p in into_him) + '.')
        result.data['status'] = 'already'
        result.add('info', f'{pm_disp} is not merged into anyone. Nothing to do.')
        return result
    result.data['survivor'] = ps_disp

    def take_apart_first(other: str) -> Result:
        into = fmt_id_display(normalize_id(str(profiles[other][1].get('merged_into') or '')))
        other = fmt_id_display(other)
        return refuse('later-merge',
                      f'{other} was merged into {into} after this merge, and merges come apart '
                      f'last first. Take that one apart first: fha confirm unmerge {other} '
                      '--dry-run. If it was right, make it again afterwards.')

    if ps in profiles and is_merged_meta(profiles[ps][1]):
        return take_apart_first(ps)
    problem: _UnmergeRefused | None = None
    plan = None
    try:
        try:
            given = _read_gives(gives, pm, ps)
            naming = _records_naming(
                archive_root, ps, _index_name_map({pid: m for pid, (_p, m) in profiles.items()}),
                unreadable_dir_recorder(unreadable))
            plan = _plan_unmerge(archive_root, profiles, pm)
        except _UnmergeRefused as e:
            problem = e
        if problem is None or problem.status in ('changed-since', 'cannot-tell'):
            later = _merge_to_take_apart_first(archive_root, profiles, pm, plan)
            if later is not None:
                return take_apart_first(later)
            changed = plan.left if plan is not None else problem.left if problem is not None else []
            same_day = _same_day_merges(profiles, pm) if changed else []
            if same_day:
                shown = ' '.join(f'{rel}: {_three_versions(x)}.' for rel, x in dict.fromkeys(changed))
                others = ' and '.join(f'{profiles[p][1].get("name") or "?"} ({fmt_id_display(p)})' for p in same_day)
                one = len(same_day) == 1
                return refuse(
                    'changed-since',
                    f'{shown} {"Another merge was" if one else "Other merges were"} made the same day in the same '
                    f'records: {others}. The records do not say which merge came last, so this may be your own '
                    f'change or the work of {"that merge" if one else "one of those"}. If it is yours, put it back '
                    'as it was before you changed it (`fha undo --list` shows recent changes) and run this again. '
                    f'If it is not, see whether {"that one comes" if one else "one of those comes"} apart first: '
                    + ' or '.join(f'fha confirm unmerge {fmt_id_display(p)} --dry-run' for p in same_day)
                    + f'. If neither helps, {_BY_HAND}.')
        if problem is None:
            try:
                if given:
                    plan = _plan_unmerge(archive_root, profiles, pm, gives=given, naming=naming)
                plan.check.extend(_check_names_since(
                    archive_root, profiles, plan, pm, ps, unreadable_dir_recorder(unreadable)))
            except _UnmergeRefused as e:
                problem = e
    except (OSError, UnicodeDecodeError) as e:
        return refuse('failed', f'A record could not be read: {e}. Close any program holding it '
                                'and run this again.')
    if problem is not None:
        return refuse(problem.status, str(problem))
    if unreadable:
        return shut_folders()
    planned, home = plan.files, plan.home
    if home.exists():
        return refuse('rename-collision',
                      f'The old record cannot have its name back: {home.name} already exists in '
                      f'{home.parent}. Move that file aside, then run this again.')
    result.data['restored'] = [str(home if path == record else path) for path in planned]
    result.data['renamed_to'] = str(home)
    result.data['left'] = [{'path': rel, 'in': x.place, 'was': x.was, 'now': x.now, 'stands': x.stands,
                            'to': pm_disp if x.place in plan.given else ps_disp}
                           for rel, x in plan.left]

    def who(pid: str) -> str:            # a father and a son may have one name
        return f'{profiles[pid][1].get("name") or "?"} ({fmt_id_display(pid)})'

    result.data['since'], since = _written_since(naming, plan, given, str(meta.get('merged_date') or '')[:10], pm, who, list_parts)
    plan.check[:0] = _left_lines(plan, naming, archive_root, pm, who, dry_run)
    result.data['check'] = plan.check
    result.data['parts'] = plan.parts
    stays = (f'{"Everything else" if plan.parts or plan.follow or plan.given else "What was"} written about {ps_disp} since the '
             'merge {} with them' + (', apart from anything listed under "Please check".'
                                     if plan.check else '.'))

    def say_parts() -> None:
        """The roles that go back by a bare ID: a count, or all of them. A
        live run lists a few itself: there is no preview left to list them."""
        n = len(plan.parts)
        if not n:
            return
        tag, go = ('[dry-run] ', 'would go') if dry_run else ('', 'went')
        old, kept = (str(profiles[pid][1].get('name') or fmt_id_display(pid)) for pid in (pm, ps))
        shown = list_parts or (not dry_run and n <= _ROLES_SHOWN)
        see = f'fha confirm unmerge {pm_disp} --dry-run --list-parts'
        result.add('info', f'{tag}{n} role{"s" * (n != 1)} (such as spouse or witness) {go} back '
                           f'with {old}\'s facts. If you added one for {kept} since the merge, it '
                           f'{go} back too.' + (
                               '' if shown else
                               f' To see them: {see}' if dry_run else
                               f' To see them, take this back with `fha undo` and run: {see}'))
        for cid, part, rel in plan.parts if shown else ():
            result.add('info', f'{tag}  {part} of {cid} in {rel}')

    def say_since() -> None:
        if not since:
            return
        tag = '[dry-run] ' if dry_run else ''
        result.add('info', f'{tag}These name {who(ps)}, and were written since the merge or have no date to show '
                           'that they are older. Only you know whose each one is:')
        for line in since:
            result.add('info', f'{tag}{line}')
        if dry_run and any(x['to'] == ps_disp for x in result.data['since']):
            result.add('info', f'{tag}To give one to {who(pm)}, add --give and its ID to this command, once for '
                               f'each: --give {next(x["id"] for x in result.data["since"] if x["to"] == ps_disp)}:'
                               f'{pm_disp}. The ID of a record (s-) gives the facts listed here that are in it.')

    if dry_run:
        result.data['status'] = 'ok'
        if plan.check:
            result.exit_code = EXIT_WARNINGS
        result.add('info', f'[dry-run] Would take the merge of {pm_disp} into {ps_disp} apart.')
        for path, (now, was) in planned.items():
            # Without the note: it goes, and it only repeats the diffs beside it.
            shown = _remove_fm_key(now, MERGE_NOTE_FIELD) if path == record else now
            for line in difflib.unified_diff(shown.splitlines(), was.splitlines(),
                                             fromfile=f'{path} (now)', tofile=f'{path} (after)',
                                             lineterm=''):
                result.add('info', line)
        result.add('info', '[dry-run] Would take the note of what moved (merge_moved:) off the '
                           'old record.')
        result.add('info', f'[dry-run] Would rename {record.name} -> {home.name}')
        say_parts()
        for line in plan.follow:
            result.add('info', f'[dry-run] {line}')
        say_since()
        result.add('info', '[dry-run] ' + stays.format('would stay'))
        for line in plan.offers:
            result.add('info', f'[dry-run] {line}')
        for line in plan.check:
            result.add('warning', f'[dry-run] Please check: {line}')
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    undo: list[tuple] = []           # (what it puts back, how), once a step has landed

    def put_back() -> str:
        """Undo every step that landed; name what could not be put back."""
        stuck = []
        for what, step in reversed(undo):
            try:
                step()
            except OSError as e:
                stuck.append(f'{what} ({e})')
        return '; '.join(stuck)

    try:
        for path, (now, was) in planned.items():
            write_text_exact_atomic(path, reapply_newline(was, now))
            undo.append((path.name, lambda p=path, t=now: write_text_exact_atomic(p, t)))
        record.rename(home)          # last, as in the merge
    except (OSError, KeyboardInterrupt, SystemExit) as e:
        stuck = put_back()
        stopped = not isinstance(e, OSError)
        why = 'it was stopped (Ctrl+C)' if stopped else f'a file could not be written: {e}'
        if stuck:
            message = (f'The merge was not taken apart ({why}), and putting things back could not '
                       f'finish. Not put back: {stuck}. Close any program holding those files, '
                       'then put them back with `fha undo`, or from a backup, and run `fha lint`.')
        else:
            message = (f'The merge was not taken apart ({why}). Every file was put back, so '
                       'nothing changed.')
        if stopped:
            print(f'ERROR: {message}', file=sys.stderr)
            raise
        return _fail(result, 'failed', message)

    for path in planned:
        if path != record:
            result.note_changed(path)
    result.note_changed(home)
    result.data['status'] = 'ok'
    result.add('info', f'Took the merge of {pm_disp} into {ps_disp} apart. '
                       f'{plan.noted} record(s) have back what it changed, and the old record has its name '
                       f'back: {home.name}.', path=home)
    say_parts()
    for line in plan.follow:
        result.add('info', line)
    say_since()
    result.add('info', stays.format('stays') + f' If a fact of it belongs to {pm_disp}, move it '
                       'with `fha claim <c-id> --persons`.')
    for line in plan.offers:
        result.add('info', line)
    for line in plan.check:
        result.add('warning', f'Please check: {line}')
    if plan.check:
        result.exit_code = EXIT_WARNINGS
    result.add('info', f'So the report does not offer the two as one person again: fha confirm '
                       f'dismiss {ps_disp} {pm_disp} --not-same-person')
    result.add('info', 'Next: run `fha index` so both people enter the query surface.',
               next_step='fha index')
    refresh = f'fha views refresh --around {ps_disp} {pm_disp}'
    result.add('info', f'Then write both people\'s timelines and lists of sources again: {refresh}',
               next_step=refresh)
    result.add('info', 'Finish with `fha lint`.', next_step='fha lint')
    return result


# ── Result helpers ──────────────────────────────────────────────────────────────

def _fail(result: Result, status: str, message: str) -> Result:
    """A plain hard refusal (exit 3, error-level) - delegates to _lib.result_fail."""
    return result_fail(result, status, message)


def _notfound(result: Result, message: str, next_step: str | None = None) -> Result:
    """A not-found warning (exit 1) - delegates to _lib.result_fail."""
    return result_fail(result, 'not-found', message,
                       exit_code=EXIT_WARNINGS, level='warning', next_step=next_step)


# ── CLI ─────────────────────────────────────────────────────────────────────────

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


def _cmd_xref(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm xref', args, archive_root, run_confirm_xref(
        archive_root, claim_a=args.claim_a, claim_b=args.claim_b,
        relation=args.relation, dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_cooccur(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm cooccur', args, archive_root, run_confirm_cooccur(
        archive_root, person_a=args.person_a, person_b=args.person_b,
        source_id=args.source, subtype=args.subtype,
        accept=bool(getattr(args, 'accept', False)),
        reviewed=getattr(args, 'reviewed', None),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_dismiss(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm dismiss', args, archive_root, run_dismiss(
        archive_root, person_a=args.person_a, person_b=args.person_b,
        not_same_person=bool(getattr(args, 'not_same_person', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_undismiss(args: argparse.Namespace) -> int:
    ids = [i for i in (args.person_a, args.person_b) if i]
    if getattr(args, 'list', False) and ids:
        print('ERROR: Use either --list or two p-ids, not both.', file=sys.stderr)
        return EXIT_ERRORS
    if not getattr(args, 'list', False) and len(ids) != 2:
        print('ERROR: Name the two people to undo, e.g. fha confirm undismiss '
              'p-aaaaaaaaaa p-bbbbbbbbbb, or see what is remembered with '
              'fha confirm undismiss --list.', file=sys.stderr)
        return EXIT_ERRORS
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    if getattr(args, 'list', False):
        return _emit(run_list_dismissed(archive_root))
    return _emit_write('fha confirm undismiss', args, archive_root, run_undismiss(
        archive_root, person_a=args.person_a, person_b=args.person_b,
        not_same_person=bool(getattr(args, 'not_same_person', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_place(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm place', args, archive_root, run_confirm_place(
        archive_root, claim_ids=args.claim_ids, name=getattr(args, 'name', None),
        hierarchy=getattr(args, 'hierarchy', None), into=getattr(args, 'into', None),
        keep_spelling=bool(getattr(args, 'keep_spelling', False)),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_event(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm event', args, archive_root, run_confirm_event(
        archive_root, candidate=args.candidate, title=args.title, kind=args.kind,
        subjects=args.subjects, date=args.date, place=args.place,
        dismiss=bool(args.dismiss), undismiss=bool(args.undismiss),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_discovery(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    refs = []
    if getattr(args, 'refs', None):
        refs = [r.strip() for r in args.refs.split(',') if r.strip()]
    edit_n, remove_n = getattr(args, 'edit', None), getattr(args, 'remove', None)
    if getattr(args, 'list_entries', False):
        if args.text or edit_n is not None or remove_n is not None:
            print('ERROR: --list only shows the entries; leave the rest out.', file=sys.stderr)
            return EXIT_FAILURE
        return _emit(run_list_discoveries(archive_root))
    if edit_n is not None or remove_n is not None:
        if edit_n is not None and remove_n is not None:
            print('ERROR: change an entry (--edit N) or take one out (--remove N), not both.',
                  file=sys.stderr)
            return EXIT_FAILURE
        if getattr(args, 'date', None):
            print('ERROR: --date goes with a new entry, not with --edit or --remove: the '
                  'entry keeps its own date.', file=sys.stderr)
            return EXIT_FAILURE
        return _emit_write('fha confirm discovery', args, archive_root, run_edit_discovery(
            archive_root, number=edit_n if edit_n is not None else remove_n,
            text=args.text,
            refs=refs, remove=remove_n is not None,
            dry_run=bool(getattr(args, 'dry_run', False))))
    if not args.text:
        print('ERROR: say what was discovered, for example `fha confirm discovery "Found '
              'the 1850 census page"`, or use --list, --edit N or --remove N.', file=sys.stderr)
        return EXIT_FAILURE
    return _emit_write('fha confirm discovery', args, archive_root, run_add_discovery(
        archive_root, text=args.text, refs=refs, date=getattr(args, 'date', None),
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_search(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm search', args, archive_root, run_confirm_search(
        archive_root, args.person_id, repository=args.repository or '', result=args.result or '',
        collection=args.collection or '', terms=args.terms or '', source_id=args.source,
        note=args.note or '', years=args.years or '', date=args.date,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_draft(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm draft', args, archive_root, run_accept_draft(
        archive_root, person_id=args.person_id,
        dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_merge(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm merge', args, archive_root, run_confirm_merge(
        archive_root, person_merged=args.person_merged, into=args.into,
        reason=args.reason, dry_run=bool(getattr(args, 'dry_run', False))))


def _cmd_unmerge(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    return _emit_write('fha confirm unmerge', args, archive_root, run_confirm_unmerge(
        archive_root, person_merged=args.person_merged,
        dry_run=bool(getattr(args, 'dry_run', False)), list_parts=args.list_parts, gives=args.gives))


def _add_subcommands(subs: argparse._SubParsersAction, *, suppress_root: bool) -> None:
    """Build the `confirm` subparsers (shared by main fha + standalone)."""
    def root_arg(p: argparse.ArgumentParser) -> None:
        if suppress_root:
            p.add_argument('--root', metavar='PATH', default=argparse.SUPPRESS,
                           help='Archive root (auto-detected if omitted).')
        else:
            p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')

    xref_p = subs.add_parser('xref', help='Write down that two claims agree, or that they contradict each other')
    xref_p.add_argument('claim_a', metavar='c-id-a', help='First claim (e.g. c-fd0000001a).')
    xref_p.add_argument('claim_b', metavar='c-id-b', help='Second claim.')
    xref_p.add_argument('--as', dest='relation', required=True, choices=XREF_RELATIONS,
                        help='The link to write between the two claims.')
    xref_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                        help='Preview the change without writing.')
    root_arg(xref_p)
    xref_p.set_defaults(func=_cmd_xref)

    co_p = subs.add_parser('cooccur', help='Write down how two people who keep showing up together are connected')
    co_p.add_argument('person_a', metavar='p-id-a', help='First person.')
    co_p.add_argument('person_b', metavar='p-id-b', help='Second person.')
    co_p.add_argument('--source', metavar='s-id', required=True,
                      help='The source that supports this connection (cited on the claim).')
    co_p.add_argument('--subtype', required=True, choices=SOCIAL_SUBTYPES,
                      help='The social relationship subtype.')
    co_p.add_argument('--accept', action='store_true',
                      help='Mint the claim accepted (treat this confirm as the review) rather than suggested.')
    co_p.add_argument('--reviewed', metavar='DATE',
                      help='Review date for --accept (YYYY-MM-DD); defaults to today.')
    co_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the change without writing.')
    root_arg(co_p)
    co_p.set_defaults(func=_cmd_cooccur)

    dis_p = subs.add_parser(
        'dismiss',
        help='Remember a pair: not connected, or (--not-same-person) two different people')
    dis_p.add_argument('person_a', metavar='p-id-a', help='First person.')
    dis_p.add_argument('person_b', metavar='p-id-b', help='Second person.')
    dis_p.add_argument('--not-same-person', action='store_true', dest='not_same_person',
                       help='Record that these are two different people, so fha report '
                            'stops listing them as a possible duplicate.')
    dis_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                       help='Preview the change without writing.')
    root_arg(dis_p)
    dis_p.set_defaults(func=_cmd_dismiss)

    und_p = subs.add_parser(
        'undismiss',
        help='Take a remembered pair back out, or list every one the archive remembers')
    und_p.add_argument('person_a', metavar='p-id-a', nargs='?', help='First person.')
    und_p.add_argument('person_b', metavar='p-id-b', nargs='?', help='Second person.')
    und_p.add_argument('--not-same-person', action='store_true', dest='not_same_person',
                       help='Undo a "two different people" note instead of a '
                            '"not connected" pair.')
    und_p.add_argument('--list', action='store_true', dest='list',
                       help='List every remembered pair with the command that undoes it.')
    und_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                       help='Preview the change without writing.')
    root_arg(und_p)
    und_p.set_defaults(func=_cmd_undismiss)

    pl_p = subs.add_parser('place', help='Add a place that claims name to the list of places, and link those claims to it')
    pl_p.add_argument('claim_ids', metavar='c-id', nargs='+', help='Claim(s) to relink to the place.')
    pl_p.add_argument('--name', metavar='NAME', help='Name for a new place (required unless --into).')
    pl_p.add_argument('--hierarchy', metavar='TEXT', help='The full place up to its country, e.g. "Topeka, Shawnee County, Kansas, USA".')
    pl_p.add_argument('--into', metavar='l-id', help='Merge into this existing place instead of minting.')
    pl_p.add_argument('--keep-spelling', action='store_true', dest='keep_spelling',
                      help='Write the hierarchy as you typed it, though other places write '
                           'one of its names another way.')
    pl_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the change without writing.')
    root_arg(pl_p)
    pl_p.set_defaults(func=_cmd_place)

    ev_p = subs.add_parser(
        'event', help="Make an event record of one of the report's event candidates, "
                      'or set it aside')
    ev_p.add_argument('candidate', metavar='c-id|YYYY-MM-DD',
                      help='The candidate as fha report prints it: a claim code or a day.')
    ev_p.add_argument('--title', metavar='TEXT', help='Your name for the happening.')
    ev_p.add_argument('--kind', metavar='TEXT',
                      help="What kind (wedding, funeral, reunion, ...); default: the "
                           "event claim's subtype.")
    ev_p.add_argument('--subjects', metavar='P-IDS|none',
                      help='Whose event it is (comma list of person codes), or none for a '
                           'group event.')
    ev_p.add_argument('--date', metavar='EDTF', help="Override the candidate's date.")
    ev_p.add_argument('--place', metavar='L-ID', help="Override the candidate's place.")
    ev_p.add_argument('--dismiss', action='store_true',
                      help='Not one event: stop the report offering it.')
    ev_p.add_argument('--undismiss', action='store_true',
                      help='Let the report offer a set-aside candidate again.')
    ev_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the change without writing.')
    root_arg(ev_p)
    ev_p.set_defaults(func=_cmd_event)

    dv_p = subs.add_parser(
        'discovery', help='Write down a discovery in notes/discoveries.md, or list, change or '
                          'remove one')
    dv_p.add_argument('text', metavar='TEXT', nargs='?',
                      help='What was discovered (with --edit: the new words).')
    dv_p.add_argument('--refs', metavar='IDS', help='Comma-separated S-/P-/C-/L-/H- refs.')
    dv_p.add_argument('--list', action='store_true', dest='list_entries',
                      help='Number the entries in the log, as --edit and --remove count them.')
    dv_p.add_argument('--edit', metavar='N', type=int,
                      help='Change the words of entry N (its date and links stay).')
    dv_p.add_argument('--remove', metavar='N', type=int,
                      help='Take entry N out of the log.')
    dv_p.add_argument('--date', metavar='YYYY-MM-DD',
                      help='A new entry dated this day instead of today (puts a removed entry back).')
    dv_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the change without writing.')
    root_arg(dv_p)
    dv_p.set_defaults(func=_cmd_discovery)

    se_p = subs.add_parser(
        'search', help='Log a search you ran for one person in notes/research-log.md')
    se_p.add_argument('person_id', metavar='p-id', help='The person you searched for.')
    se_p.add_argument('--repository', metavar='NAME', required=True,
                      help='Where you searched, e.g. FamilySearch.')
    se_p.add_argument('--result', metavar='RESULT', required=True,
                      help='nil (nothing found), partial, found or unavailable.')
    se_p.add_argument('--terms', metavar='TEXT',
                      help='What you typed in, e.g. "Thomas Hartley, born about 1840".')
    se_p.add_argument('--collection', metavar='TEXT', help='The collection or index searched.')
    se_p.add_argument('--years', metavar='EDTF',
                      help='The years of records it covered, like 1875 or 1911/1925.')
    se_p.add_argument('--source', metavar='s-id', help='The source the search found (--result found).')
    se_p.add_argument('--note', metavar='TEXT',
                      help='What was not covered (partial) or why it could not be searched (unavailable).')
    se_p.add_argument('--date', metavar='YYYY-MM-DD', help='The day you searched (default: today).')
    se_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the entry without writing.')
    root_arg(se_p)
    se_p.set_defaults(func=_cmd_search)

    dr_p = subs.add_parser(
        'draft', help='Accept what an AI drafted in the record of a person, a source or an event, '
                      'on a place page or in a story')
    dr_p.add_argument('person_id', metavar='p-id|s-id|e-id|l-id|story',
                      help='The person profile, source record (a proof argument), event '
                           'record or place page whose drafts to accept, or a story in '
                           'notes/narratives/ named by its file (its-name or '
                           'notes/narratives/its-name.md).')
    dr_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview the change without writing.')
    root_arg(dr_p)
    dr_p.set_defaults(func=_cmd_draft)

    mg_p = subs.add_parser(
        'merge',
        help='Make two records of one person into one')
    mg_p.add_argument('person_merged', metavar='p-merged',
                      help='The duplicate record that becomes the tombstone.')
    mg_p.add_argument('--into', metavar='p-survivor', required=True,
                      help='The record that keeps the canonical home.')
    mg_p.add_argument('--reason', metavar='TEXT', required=True,
                      help='Why these are one person; stored as merge_reason: on the tombstone.')
    mg_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview every edit and the rename without writing.')
    root_arg(mg_p)
    mg_p.set_defaults(func=_cmd_merge)

    um_p = subs.add_parser(
        'unmerge',
        help='Take a wrong merge apart: both people get their own facts and records back')
    um_p.add_argument('person_merged', metavar='p-merged',
                      help='The old record, the one whose file name starts with MERGED-INTO-.')
    um_p.add_argument('--dry-run', action='store_true', dest='dry_run',
                      help='Preview every line that would go back, without writing.')
    um_p.add_argument('--give', metavar='ID:p-id', dest='gives', action='append', default=[],
                      help='Whose a fact or a record is that was written since the merge, as '
                           'c-2b3c4d5e6f:p-2b3c4d5e6f; repeat the flag for more. A record (s-) gives the facts '
                           'in it that the preview lists. What you do not give stays with the person who was kept. The preview lists '
                           'them.')
    um_p.add_argument('--list-parts', action='store_true', dest='list_parts',
                      help='List each role (spouse, witness) that goes back with the claims, by '
                           'claim and file, instead of only counting them, for an older merge whose '
                           'note does not list the lines it changed. Lists every fact with no date '
                           'too, where there are many.')
    root_arg(um_p)
    um_p.set_defaults(func=_cmd_unmerge)


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Write down a suggestion you've decided to accept.

  fha confirm xref <c-a> <c-b> --as corroborates|contradicts
  fha confirm cooccur <p-a> <p-b> --source <s-id> --subtype friend|associate|neighbor
  fha confirm dismiss <p-a> <p-b> [--not-same-person]
  fha confirm undismiss <p-a> <p-b> [--not-same-person]   (or: --list)
  fha confirm place <c-id...> (--name NAME [--hierarchy H] | --into <l-id>)
  fha confirm event <c-id|day> --title TEXT --subjects P-IDS|none [--kind TEXT]   (or: --dismiss)
  fha confirm discovery "<text>"
  fha confirm search <p-id> --repository NAME --result nil|partial|found|unavailable
  fha confirm draft <p-id|s-id|e-id|l-id|story>
  fha confirm merge <p-merged> --into <p-survivor> --reason "<why>"
  fha confirm unmerge <p-merged> [--give <c-id|s-id>:<p-id>]

Each verb writes one kind of decision you have made into the records: a
link, a connection, a place, an event, a note, a draft, or an identity merge (and
unmerge takes a wrong merge apart). Every verb previews with --dry-run first."""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'confirm' onto the main fha parser."""
    p = subs.add_parser(
        'confirm',
        help='Write back a decision the human made (xref/cooccur/dismiss/undismiss/place/event/discovery/search/draft/merge/unmerge)',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    sub = p.add_subparsers(dest='confirm_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=True)
    # Bare `fha confirm` (no verb) is a usage error, not a tool failure: exit 2,
    # matching `fha person`/`fha wikitree` (audit flag 15).
    p.set_defaults(func=lambda a: p.print_help() or EXIT_ERRORS)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha confirm',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest='confirm_command', metavar='SUBCOMMAND')
    _add_subcommands(sub, suppress_root=False)
    args = parser.parse_args(argv)
    if not getattr(args, 'func', None):
        parser.print_help()
        return EXIT_ERRORS
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
