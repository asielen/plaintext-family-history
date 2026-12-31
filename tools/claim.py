#!/usr/bin/env python3
"""
claim.py - fha claim: human-directed claim review + minting (AGENTS.md, SPEC §8).

  fha claim <c-id> [<c-id> ...]
                   --status accepted|disputed|rejected|superseded|suggested
                   [--reviewed DATE] [--reviewed-by NAME] [--value "…"] [--date EDTF]
                   [--type TYPE] [--place L-id] [--place-text TEXT]
                   [--persons P-id[,P-id...]] [--role PART:P-id[,P-id...] ...]
                   [--confidence high|medium|low]
                   [--information primary|secondary|undetermined]
                   [--evidence direct|indirect|negative] [--anchor TEXT]
                   [--notes TEXT] [--clear FIELD ...] [--keep-living]
                   [--confirm-deceased] [--root PATH] [--dry-run]

  fha claim new --source S-id --type TYPE --value TEXT [--date DATE]
                [--place L-id] [--place-text TEXT] [--persons P-id[,P-id...]]
                [--role PART:P-id[,P-id...] ...]
                [--subtype WORD] [--status suggested|accepted] [--negated]
                [--confidence high|medium|low]
                [--information primary|secondary|undetermined]
                [--evidence direct|indirect|negative] [--anchor TEXT]
                [--notes TEXT] [--reviewed-by NAME] [--keep-living]
                [--confirm-deceased] [--dry-run] [--root PATH]

  fha claim new --from-file DRAFTS.yaml [--dry-run] [--json] [--no-wait] [--root PATH]
                (many records at once: claim_file.py)

Two verbs share one file because both are surgical `## Claims` block writers on
an existing source record, and the second (`new`) was built by lifting the
first's machinery rather than inventing a second way to edit the block.

**`fha claim <C-id>`** is the deterministic write-back a human reaches for
during review: moving one claim's `status:` out of `suggested` into any of the
SPEC §8.1 review outcomes (`accepted` / `disputed` / `rejected` / `superseded`,
or `suggested` to park a claim the reviewer looked at but cannot settle yet), and now also correcting any of `value`/`date`/`type`/`place`/
`place_text`/`persons`/`roles`/`information`/`evidence`/`anchor`/`notes` on a claim
that already exists. Today that move is done by hand-editing the `## Claims`
YAML or through the `review-claims` AI skill; this tool makes it a real,
contract-safe CLI action that any front door (chat now, a UI later) can drive.

**Mills fields and notes (2026-08, issue #50):** `--information`/`--evidence`
close the gap `--confidence` left open - SPEC §8.5's analytical vocabulary
(Mills, *Evidence Explained*) was only ever settable by hand-editing the
claim's YAML, even though AI-assisted drafting is directed to populate these
fields by default (SPEC §8.4) and the linter's W106 pings an accepted claim
that is still missing them. `--anchor` and `--notes` close the same gap for
the position-in-source pointer and the free-text context line (W109 pings an
accepted substantive/low-confidence-vital claim with no `notes:`). All four
follow the same REPLACE contract every other field flag on this verb already
has (`--value`, `--place-text`, …) - there is no append mode; passing the
flag sets the field to exactly what was given. `--evidence`/`--information`
are validated against SPEC §8.5's closed vocabularies (shared with
`fha claim new` via `_validate_field_args`, `_lib.EVIDENCE_VALUES`/
`INFORMATION_VALUES`); `--anchor`/`--notes` are free text, quoted the same
way `--value`/`--place-text` are (`yaml_inline`). `--notes` deliberately does
NOT share `--value`'s block-scalar refusal: a hand-written `notes: >` or
`notes: |` block is common (SPEC §8.4's own illustrative example uses one),
and refusing to correct it would defeat the flag's whole purpose. The
existing `set_scalar` machinery already replaces a key's FULL span - including
a multi-line block-scalar continuation - safely (`_value_span_end`, built for
`persons:`'s block-list form and exercised here against `notes:` by
`tests/test_claim.py`'s `NotesFieldEditTests`), so no new corruption-guard
logic is needed for this field specifically.

**Contract (AGENTS.md / SPEC §8.2):** only the *human* moves a claim to
`accepted`, and an accepted claim must carry a `reviewed:` date (lint E006). The
human satisfies that contract by *directing* this tool - the editing method does
not matter, only that the decision is theirs. So `--status accepted` always
writes a `reviewed:` stamp: the explicit `--reviewed DATE` when given, otherwise
today (forgiving, since a human is at the keyboard) - and beside it
`reviewed_by: human` (SPEC §8.4: who made the decision; `--reviewed-by NAME`
records a researcher's name instead, when the archive has several). `fha claim
new` stamps the same pair on a claim it mints `accepted`, and neither on one it
mints `suggested` - that is the AI's draft, not a decision. A claim written
before this keeps whatever it had: nothing back-fills `reviewed_by:`, so an
older claim without it simply does not say who decided. The tool never accepts
on its own. `disputed` / `rejected` / `superseded` change status rather than
deleting, so the research trail is preserved - `disputed` marks a claim that is
actively contested (e.g. a `contradicts:` standoff) rather than settled either
way, distinct from a `rejected` claim the reviewer has ruled out.

**Compatibility change (2026-07, deliberate):** `--status` is now OPTIONAL on
the edit verb. Before this build every call had to move the status; now a
field-only correction (`fha claim <c-id> --place l-baba9801fa`) is legal on its
own, and at least one mutation flag (`--status`/`--value`/`--date`/`--type`/
`--place`/`--place-text`/`--persons`/`--role`/`--confidence`/`--information`/
`--evidence`/`--anchor`/`--notes`) is required so a bare `fha claim <C-id>`
with nothing to do is refused rather than silently doing nothing. `reviewed:`
is stamped only when `--status` is given, exactly as before - a field-only edit
never touches status or reviewed.

**Echo on success (2026-08, issue #54).** A successful field write used to say
only "value updated" / "place_text updated" - identical whether the value
written was the one intended or a corrupted one (the concrete repro: on
Windows PowerShell 5.1 a single-quoted string loses embedded double quotes
before the tool ever sees the argument, so `Calvin "Cal" Hartley`
silently arrives as `Calvin Cal Hartley`; `--dry-run` showed this in
its diff, a live run did not show it at all). Every free-text/vocabulary field
this verb (and `fha claim new`) can write now echoes the value it actually
wrote as an extra `field: value` line on success - cheap insurance against any
wrapper (a different shell, a CI runner, an MCP bridge) that mangles an
argument before this tool sees it. `--date`/`--type`/`--place`/`--persons`/
`--confidence`/`--information`/`--evidence` already echoed (or now echo,
for the two new Mills fields) their new value inline in the summary line -
closed-vocabulary or already-short values, so the summary line is legible
either way; `--value`/`--place-text`/`--anchor`/`--notes` gained the
explicit echo line.

**Write-time place resolution (2026-08, issue #79 point 3).** Both verbs now
look `--place-text` up against `places/places.yaml` (`_lib.
match_place_text_to_registry`, reusing the exact sorted-token-set
normalization `fha places candidates` clusters unlinked place_text with -
`_lib.place_text_cluster_key`, moved out of places.py so this file can share
it without violating "tools never import tools") whenever `--place` is not
also given. An EXACT match (same normalized text as a registered place's
`name:`/`alt_names:`) auto-attaches that `place_id` - the claim is minted (or,
on the edit verb, only when it does not already carry a `place:`) with
`place:` already set, no separate `fha confirm place` step needed for a place
the registry already knows. A NEAR match (same token set, different word
order or an expanded abbreviation) is reported as a nudge only and never
auto-attached - a wrong `place_id` is worse than an unlinked `place_text`
that the existing candidate-clustering report will still catch. A miss
changes nothing: `place_text:` is written exactly as before. This is the
"real fix" half of #79 (points 1-2, the report-side call-to-action and
threshold escalation, shipped earlier in #100/#142); it is a pure code-level
backstop underneath the skill-level lookup `process-source`/`review-claims`
already perform by hand (issue #81) - a claim minted straight from
`fha claim new` (no skill in the loop) gets the same resolution.

The edit is **surgical**: only the one named claim's entry inside its source
`.md` `## Claims` block is touched - its sibling claims, the block's key order,
and any hand comments are preserved - mirroring `places geocode`'s surgical
`places.yaml` edit and `process --more`'s frontmatter edit. The claim is read
in its source file, which the index may name but never decides (the `.md` files
are the truth, `_lib.locate_claim_records`), so the command works even when `.cache/index.sqlite` is stale or absent. After a
write the command line brings the index up to date itself
(`_lib.index_after_write`, #658); the engine's "run `fha index`" reminder is
what shows when it cannot (no index yet, another fha command busy).

**Batch status moves (2026-07, TOOLING §3b amendment).** The edit verb takes
SEVERAL c-ids at once - `fha claim c-a c-b c-c --status accepted` - because the
review gesture "accept 1, 2 and 4" is one human decision per claim delivered in
one breath, and the tool should meet that gesture with one command, not four
retypings. The gate: a batch is legal ONLY for a status-only mutation (any of
the review statuses - batch-reject and batch-park-at-suggested are as
legitimate as batch-accept). Any field-edit flag with more than one id is
refused: a field correction states a new fact about one particular claim, so it
is inherently per-claim and keeps the surgical single-id form. Validation is
ALL-OR-NOTHING: every id is checked (shape and existence) before any write, so
a typo'd id refuses the whole batch rather than applying half a decision.
Duplicate ids are deduped preserving order (one decision, applied once, said so
in the output). The live run edits each claim through the SAME single-claim
surgical path (`run_claim`) - one edit path, never a second one - holding the
results in memory, then writes each record ONCE however many of its claims the
batch touched (#225 follow-up: rewriting one census record per claim, a
fraction of a second apart, collided with Windows antivirus still reading the
last write). One `--dry-run` previews every edit in the batch.

**Accepting a death marks the person as no longer living (2026-11, #246).**
A person with an accepted death certificate, grave or obituary used to stay
`living: unknown`, which counts as living, so every shared export and the site
left them out. Accepting a `death`/`burial` claim - one claim, a batch, or
`fha claim new` minting an accepted one - now runs `_mark_deceased_not_living`
after the write: the person the claim names `deceased:` (or its one person,
when it has no roles) goes from `unknown` to `false` through the shared
`_lib.set_person_living` writer, with one plain line saying so. Nobody else is
ever changed, and a `living: true` is never overwritten - those cases, and a
claim that does not say who died, get a warning naming the fix. Who died is
`_lib.claim_death_reading`, the rule `fha lint` W136 reads; a claim whose
`roles:` names someone missing from its `persons:`, or any name link, names
nobody. Only a claim the command moves INTO accepted marks anyone, so
re-accepting never undoes an earlier `--keep-living`; moving an accepted death
claim back out never reverts the flag, but warns with the `set-living ...
unknown` command (#250 review). `--keep-living` accepts without touching any
flag, and a stopped batch's recovery command carries it. Someone marked
`living: true` is asked about first (`_living_question`), when a death is
accepted and when an accepted one is corrected onto them; `--confirm-deceased`
is his answer, and marks them.

**Accepting a kin claim writes the relationships: entries.** A relationship,
marriage or birth claim the command moves into accepted (one claim, a batch,
or `fha claim new`) is applied to the person records it connects that already
keep a `relationships:` list (SPEC §9), by the rule lint W115 checks
(`_apply_relationships`). Disputing, rejecting or superseding a claim, or
parking an accepted one at suggested, takes it back out of every `claims:`
list. Correcting one that stays accepted undoes only what the claim itself
made, and adds what it makes now (`_lib.plan_relationship_corrections`): an
entry goes only when it says, line for line, what a tool writes for that tie;
anything else is his, and only loses the claim. Where another accepted claim
makes the tie, the entry stays and cites that one. An entry that cites the claim
for a tie it never made is left as it is, and named, and so is an event record
that still names someone the claim has dropped (`_say_events_still_naming`).

**`fha claim new`** mints a brand-new claim onto an EXISTING source record - the
CLI-driven counterpart to hand-typing a claim item under `## Claims`. It shares
`_lib.append_claim_to_source` with `fha confirm cooccur` (both mint a claim and
append it to a source's block) rather than a third copy of that machinery.

**Who is who (`--role`, both verbs).** A birth certificate records nothing
about the family until the claim says who is the child and who her parents
are: `--role child:p-a --role parent:p-b,p-c` writes that `roles:` map (SPEC
§8.3). Everyone given a part is added to `persons:`; on a claim that already
has a map the flag REPLACES it, like every other field flag, and refuses to
leave someone who had a part with none (`_settle_roles`). Two people on a
marriage or divorce are both spouses without the flag (`_couple_roles`), but a
record of a bride and her father names two people as well, so he is asked when
accepted claims already make them close family (`_already_kin`). `--type
relationship` is allowed once the roles name both sides of a tie
(`_relationship_problem`). The words are SPEC §8.3's: a near miss (`parents`)
is refused, another word is kept as a description that makes no tie. What was
written is said with names, and what was taken away as before and now
(`_who_changed`): two swapped ids look alike.

**A refusal is a question with its answers (`_Ask`).** It says why nothing was
written, then prints each likely answer as a whole command to paste, every
flag he typed included, the correction first (`_left_with_no_part`). Each is
tried before it is printed, by the code that will run it, and the line above
it is worked out from the parts before and after (`_offering`). One that would
be refused is not printed, nor one that marries three people or gives one birth
two children. The parts are guesses, only ever shown, never written. The
workbench shows no command: its page fills the same guess into the list beside
each name, for him to check and apply.

CODE MAP
--------
  Shared
    _today                    - review-stamp default (overridable in tests)
    _ClaimEditRefused         - alias of _lib.ClaimEditRefused (shared with fha confirm)
    _fail / _notfound         - thin delegators to the shared _lib.result_fail builder
    _claim_type_problem       - unknown-type gate (shared by both verbs)
    _parse_role_args / _checked_roles - --role as typed, then the words and people checked
    _Ask / _refuse            - a refusal that asks him something: why, then each likely
                                answer as a whole command (`Command`, `Way`)
    _offering / _what_it_does - each command tried before it is printed, and the line
                                above it: who gets a part, who gives one up
    _settle_roles             - fit --persons, --role and the claim's own map together
                                (`_Settled`)
    _left_with_no_part        - --role would leave someone with no part: the correction
                                (_room, _parts_clash, _too_many: what a record can hold;
                                _in_words: what to do when no command can be printed)
    _taken_off_the_list       - --persons would drop someone who still has a part
    _couple_roles             - two people on a marriage are both spouses
    _already_kin              - not when the archive has them as parent and child, or
                                brother and sister: the question he is asked instead
    _relationship_problem     - a relationship claim must name both sides of a tie
                                (_one_side_only: which part it has and which it lacks)
    relationship_kind_parts   - the parts each kind of relationship is recorded with
    _who_is_who / _suggested_roles - the whole --role command for a claim that does not say
    _typed_flags / _persons_flag / _role_flags - what he typed, as it goes back into a command
    _role_command             - "fha claim c-… --role …", where a line says how to add a part
    _naming / _and / _roles_text - "Ada Hartley (p-…)" in the lines he reads
    _say_parts / _who_changed - the parts filled in for him or left open; who came off
                                and who lost a part, as before and now
    _name_finder / _everyone_on - who a name with no p-id on the claim is; everyone it names
    _invalid_person_ids       - which --persons entries are not P-id shaped
    _unresolvable_person_ids  - which (shape-valid) P-ids have no person record
    _place_known_in_index     - best-effort L-id existence check (warns, never refuses)
    _validate_field_args      - the place/place_text/confidence/date/persons/
                                information/evidence checks both verbs share
                                verbatim (identical wording)
    _echo_field_lines         - "field: value" success lines shared by run_claim
                                and run_claim_new (issue #54)

    _say_whose_event / _event_reading_line - "c-… records the BIRTH of Ada Hartley"
    _accept_question          - why a claim must not be accepted as it stands
    _living_question          - a death for someone marked as living: is it really theirs?

  Accepting a death (#246)
    _pronouns / _stays_out    - she/her, he/him, they/them from gender:/sex:, for plain lines
    _effective_claim          - the claim as accepted, with this edit's --type/--persons
    _death_reading_of         - _lib.claim_death_reading for a non-negated death/burial
    _death_subjects           - who a death or burial claim is read as the death of
    _mark_deceased_not_living - THE accept-side step every accept path calls: mark
                                who died as living: false (unknown only), warn otherwise
    _say_still_unmarked       - accepted again: who is still not marked, and the command
    _warn_still_marked        - an accepted death claim that stops naming someone
                                (un-accepted, or edited): say who is still marked as
                                no longer living (never reverted)

  Applying a kin claim to the person records (SPEC §9)
    _apply_relationships      : after an accept, write the relationships: entries the
                                claim owes on records that keep the list; after a
                                dispute/reject/supersede, take the claim back out;
                                after a correction, move the ties it changed
    _people_may_cite          - is there a record that could cite it at all
    _say_events_still_naming  : an event record listing the claim and someone it no
                                longer names (reported with the command, never edited)

  fha claim <c-id> [<c-id> ...] (review + field edit; batch = status-only)
    _find_claim_record        - scan sources/ for the .md holding one C-id
    _own_key_indent / _own_id_key_line - which id: line is an item's OWN key
    _apply_claim_review       - surgical `## Claims` block edit (status/value/date/
                                type/place/persons/confidence/information/
                                evidence/anchor/notes; --clear removes a key line)
    _clear_problem            - why a --clear list (or an empty free-text flag)
                                cannot be applied, or None (#273)
    run_claim                 - validate, locate, edit ONE claim, return a Result
    _cannot_write             - the one "cannot write" wording, single claim or batch
    _changed_meanwhile        - why a batch left a record someone else wrote mid-batch
    run_claim_batch           - dedupe, all-or-nothing validate, edit each claim via
                                run_claim in memory, write each record once
    _cmd_claim

  fha claim new (mint onto an existing source)
    _render_new_claim_lines   - build one new claim item's YAML lines (SPEC §8.4 field order)
    run_claim_new             - validate, locate source, mint id, append, return a Result
    _cmd_claim_new

  fha claim list (the open facts, read from the index)
    count_open_facts / read_open_facts - the one reader of them, for this
                                command and the workbench's Review page
    run_claim_list            - whole, or around some people and sources
    _open_fact_lines          - one fact as the terminal shows it
    _cmd_claim_list

  CLI wiring
    _add_arguments / _add_new_arguments
    register / build_claim_new_parser / build_claim_list_parser / _standalone_main
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime
import difflib
import functools
import io
import itertools
import json
import math
import re
import sqlite3
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).parent))

import yaml

from _lib import walk_files
from _lib import (
    CLAIM_ROLE_SYNONYMS,
    CLAIM_ROLE_WORDS,
    clean_role_word,
    role_word,
    fha_launcher,
    relationship_sides_missing,
    relationship_claim_records_tie,
    relationship_nature_word,
    claim_persons_with_roles,
    SOCIAL_TIE_SUBTYPES,
    RELATIONSHIP_NATURES,
    role_meaning,
    role_near_miss,
    shell_flag,
    add_no_wait_argument,          # one run of `--from-file` at a time
    heavy_run_lock_or_refusal,
    IdsInUse,
    ids_in_use,
    index_after_write,    # the index catches up with each write in the same run (#658)
    let_others_in,        # and after many of them other commands write meanwhile (turns.py)
    event_role_gaps,     # an event claim naming several people says whose event it is (SPEC §8.3)
    SEX_IMPLYING_ROLES,
    VITAL_SUBJECT_ROLES,
    vital_subjects,
    roles_by_person,
    resolve_claim_persons_with_roles,
    claim_role_lines,
    link_list_lines,
    record_display_names,
    yaml_link_item,
    strip_link_wrapper,
    split_yaml_comment,
    written_link_display,
    locate_claim_records,
    person_pronouns,
    record_claims_by_id,
    CLAIM_TYPES,
    CONFIDENCE_VALUES,
    claim_subtype_fits,
    DEATH_CLAIM_TYPES,
    EVIDENCE_VALUES,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    INFORMATION_VALUES,
    ClaimEditRefused,
    default_confidence,
    INDEX_SCHEMA_VERSION,
    Result,
    append_claim_to_source,
    claim_item_key_indent,
    claims_edit_problem,
    configure_utf8_stdout,
    DeceasedReading,
    claim_death_reading,
    death_reading_why,
    claim_in_text,
    claims_in_text,
    find_person_record_path,
    listing_people_once,
    locate_source_record,
    fmt_id_display,
    convert_written_links,
    yaml_list_link_text,
    link_writer,
    format_edtf_error,
    id_type_of,
    build_alias_map,
    is_merged_meta,
    is_valid_id,
    link_field_refs,
    person_name_key,
    _person_frontmatter,
    match_place_text_to_registry,
    mint_ids,
    normalize_date,
    normalize_id,
    normalize_living,
    parse_filename,
    parse_frontmatter_strict,
    parse_questions,               # open questions a batch accept holds claims back for
    identity_open_vitals,
    IDENTITY_QUESTION_TYPES,
    question_ref_ids,
    read_record,
    read_text_exact,
    accepted_claims_naming,       # another accepted claim that makes the same tie
    KIN_CLAIM_TYPES,              # relationships: entries an accepted claim owes (SPEC §9)
    person_alias_map,
    plan_relationship_corrections,
    plan_relationship_entries,
    plan_relationship_removals,
    read_person_records,
    KIN_INDEX_TABLES,             # are two people already parent and child, or siblings
    RecordedKin,
    index_person_survivor,
    merged_source_holder,
    open_index_db,
    open_index_quietly,
    recorded_kin_between,
    event_files,                  # an event listing a corrected claim (SPEC §15a)
    read_event,
    resolve_typed_ref,
    claim_person_pids,
    relationship_plan_lines,
    relationship_plan_ties,
    reapply_newline,
    resolve_root_arg,
    result_fail,
    scan_person_merge_survivors,
    set_person_living,
    sqlite_cache_schema_status,
    write_text_exact_atomic,
    yaml_edtf,
    yaml_inline,
    safe_load_yaml,
)

configure_utf8_stdout()

# The review statuses a human can move a claim into (SPEC §8.1 lifecycle:
# `suggested → accepted | disputed | rejected | superseded`). `suggested` is
# here as the "park" gesture: a reviewer who looked and cannot settle the claim
# leaves it `suggested` and the tool stamps `reviewed:` (and `reviewed_by:`), so
# a dated suggested claim reads "looked at, still open" (SPEC §8.1).
REVIEW_STATUSES = ('accepted', 'disputed', 'rejected', 'superseded', 'suggested')

# The statuses `fha claim new` can mint a claim at (SPEC §8.1: suggested is the
# AI-draft entry point, accepted is the human-directed one - review only moves
# a claim OUT of suggested through the other statuses, so minting straight to
# disputed/rejected/superseded makes no sense and stays refused).
NEW_CLAIM_STATUSES = ('suggested', 'accepted')

# The claim fields `fha claim <C-id> --clear FIELD` may remove (#273). Only
# fields SPEC §8.4/§8.5 leave optional: place, place_text, anchor, notes and the
# Mills information/evidence pair are "present only when used", and date is
# "omit only if truly undatable". value/id/type/persons/status/confidence are
# required on every claim, so removing one would write a claim `fha lint`
# rejects (E010) - those are corrected with their own flag instead.
CLEARABLE_CLAIM_FIELDS = ('place', 'place_text', 'date', 'information', 'evidence',
                          'anchor', 'notes')

# What to say when someone asks to --clear a field that cannot be removed: the
# flag that corrects it instead.
_REQUIRED_FIELD_FLAG = {
    'value': '--value', 'type': '--type', 'persons': '--persons',
    'status': '--status', 'confidence': '--confidence', 'id': None,
}

# The flags of optional fields whose empty value is refused with a pointer to
# --clear (#273): an empty free-text one would write `key: ''`, and an empty
# --date/--place used to get a bare "not a date"/"not a place ID" refusal that
# never said how to remove the field.
_FREE_TEXT_FLAGS = (('date', '--date'), ('place', '--place'),
                    ('place_text', '--place-text'), ('anchor', '--anchor'),
                    ('notes', '--notes'))

# run_claim's two per-call trailer lines, named so `run_claim_batch` can
# recognise and drop the per-claim repeats (a batch of five accepts should
# nudge `fha index` once, not five times) without the texts ever drifting
# apart from what the single-claim path prints.
_INDEX_REMINDER = 'Reminder: run `fha index` so the new status enters the query surface.'
_DRY_RUN_TRAILER = '[dry-run] No file written. Re-run without --dry-run to apply.'

# The SHAPE of a claim's `id:` key line (optionally after the list dash).
# Shape alone is not ownership: a block scalar (`notes: |`) can quote an
# `id: C-...` line verbatim, so every consumer must also check the line sits at
# the item's own key column (`_own_id_key_line`). Mirrors confirm.py - KEEP IN SYNC.
_CLAIM_ID_KEY_RE = re.compile(
    r'^\s*(?:-\s+)?id:\s*(C-[0-9a-hjkmnp-tv-z]{10})\b', re.I
)


def _today() -> str:
    return datetime.date.today().isoformat()


def _fail(result: Result, status: str, message: str, *, next_step: str | None = None) -> Result:
    """A plain EXIT_FAILURE refusal - delegates to the shared `_lib.result_fail`.

    Both `run_claim` and `run_claim_new` refuse from many call sites; the one
    shared builder (also used by confirm/person/source) keeps the shape from
    drifting. `next_step` carries the exact recovery command when there is one."""
    return result_fail(result, status, message, next_step=next_step)


def _notfound(result: Result, message: str, *, next_step: str | None = None) -> Result:
    """A plain EXIT_WARNINGS not-found - delegates to the shared `_lib.result_fail`."""
    return result_fail(result, 'not-found', message,
                       exit_code=EXIT_WARNINGS, level='warning', next_step=next_step)


def _claim_type_problem(claim_type: str) -> str | None:
    """A refusal message for a `--type` outside the SPEC §8.2 vocabulary, or
    None. Shared by both verbs. A `relationship` claim has a rule of its own
    (it must say who is who): `_relationship_problem`, once the roles are known."""
    if claim_type not in CLAIM_TYPES:
        return (f'{claim_type!r} is not a claim type. Use one of: '
                f'{", ".join(sorted(CLAIM_TYPES))}.')
    return None


# ── Who is who on a claim (`--role`, SPEC §8.3) ───────────────────────────────

# `{role word: [p-id, …]}` in the order given: a claim's roles: map as this
# file builds it.
RoleMap = dict[str, list[str]]

_COUPLE_CLAIM_TYPES = ('marriage', 'divorce')


def _parse_role_args(raw: list[str] | None) -> tuple[RoleMap | None, str | None]:
    """`--role child:p-a --role parent:p-b,p-c` -> `{'child': ['p-a'], …}`.

    Only the shape is read here; the words and the people are checked by
    `_checked_roles`, which callers without a command line go through too. A
    word given twice adds to the same part. Returns `(roles, problem)`."""
    if raw is None:
        return None, None
    roles: RoleMap = {}
    for text in raw:
        word, colon, people = str(text).partition(':')
        ids = [p.strip() for p in people.split(',') if p.strip()]
        if not colon or not word.strip() or not ids:
            return None, (f'--role {text!r} does not say who has which part. Write the '
                          'part, a colon and the p-ids, once for each part, e.g. '
                          '--role child:p-de957bcda1 --role parent:p-a1b2c3d4e5,p-b1c2d3e4f5.')
        roles.setdefault(word.strip(), []).extend(ids)
    return roles, None


def _checked_roles(
    archive_root: Path, result: Result, roles: RoleMap | None,
) -> tuple[Result | None, RoleMap | None]:
    """The roles map to write, or a completed refusal.

    A role word is written as given, in lower case with `_` for a space or a
    hyphen (`Mother` -> `mother`, `household member` -> `household_member`). A
    near miss (`parents`, `parnet`) is refused with the word it was meant to
    be: written, it would keep the parents out of the tree (SPEC §8.3). Any
    other word outside the list is a descriptive role, valid and kept
    (`_say_what_makes_no_tie`). So is `brother`, except on a relationship
    (`_relationship_problem`). The people pass the same checks as
    `--persons`."""
    if roles is None:
        return None, None
    out: RoleMap = {}
    for raw_word, people in roles.items():
        word = role_word(raw_word)
        if re.fullmatch(r'[pslche]_[0-9a-z]{10}', word):
            return _refuse(result, _Ask(
                f'--role {raw_word!r} is the code of a record, not a part. Write the part first and then '
                'who had it, e.g. --role child:p-de957bcda1. Nothing was changed.',
                page=f'"{raw_word}" is the code of a record, not a part somebody had. Type the part in the '
                     'box, such as godparent, and put the person under People. Nothing was changed.'),
                status='failed'), None
        if not word.isidentifier() or safe_load_yaml(word) != word:
            return _refuse(result, _Ask(
                f'--role {raw_word!r} is not a word a part can have. The parts are: {_role_words()}.',
                page=f'"{raw_word}" cannot be written as a part. Type one plain word in the box, '
                     'such as godparent, or choose a part from the list. Nothing was changed.'),
                status='failed'), None
        meant = role_near_miss(word)
        if meant not in (None, 'sibling'):
            return _refuse(result, _Ask(
                f'--role {raw_word} is not a part the tools read, and left that way '
                f'it would record no tie. Use --role {meant}:… instead. Nothing was changed.',
                page=f'"{raw_word}" is not a part the archive reads, and left that way it would '
                     f'record no family tie. Choose "{_PAGE_PARTS.get(meant, meant)}" from the list '
                     'instead. Nothing was changed.'), status='failed'), None
        out.setdefault(word, []).extend(people)
    refusal, _date, _ids = _validate_field_args(
        result, archive_root, place=None, place_text=None, persons=_role_people(out),
        confidence=None, date=None)
    if refusal is not None:
        return refusal, None
    out = {word: list(dict.fromkeys(map(normalize_id, ids))) for word, ids in out.items()}
    if not out:
        return _fail(result, 'failed', '--role was empty. Give each part and who has it, '
                     'e.g. --role child:p-de957bcda1.'), None
    parts = {m: {p for w, ids in out.items() if role_meaning(w) == m for p in ids}
             for m in ('child', 'parent')}
    both = sorted(parts['child'] & parts['parent'])
    if both:
        return _fail(result, 'failed',
                     f'{fmt_id_display(both[0])} is given as both the child and a parent. '
                     'Nobody is their own parent; keep the one the record says. '
                     'Nothing was changed.'), None
    return None, out


def _say_what_makes_no_tie(result: Result, typed: RoleMap | None) -> None:
    """A line for each word he typed that places people and makes no family tie."""
    for word in typed or ():
        if word not in CLAIM_ROLE_WORDS | set(CLAIM_ROLE_SYNONYMS) | {'subject'}:
            result.add('info', f'`{word}` is not one of the parts that make a family tie, so it '
                               'only says what part they had in this record. The parts that do '
                               'are child, parent and spouse (son, daughter, mother, father, '
                               'husband and wife are read as those).')


def _role_words() -> str:
    """The role words a message or --help lists: SPEC §8.3's own list."""
    first = ['child', 'parent', 'spouse', 'deceased']
    return ', '.join(first + sorted(CLAIM_ROLE_WORDS - set(first)))


def _role_people(roles: RoleMap | None) -> list[str]:
    """Everyone a roles map names, once each, in order."""
    return list(dict.fromkeys(p for ids in (roles or {}).values() for p in ids))


def _claim_people(claim: dict) -> tuple[list[str], bool]:
    """(the p-ids on the claim's `persons:`, whether it also names anyone by
    a name link this tool cannot resolve without the index)."""
    ids, names = _everyone_on({'persons': claim.get('persons')}, lambda _name: None)
    return ids, bool(names)


def _written_roles(claim: dict, find: Callable[[str], str | None] | None = None, *,
                   names: bool = False) -> RoleMap:
    """The claim's own roles map as `{word: [p-id, …]}`. A name link is the
    person `find` says it means; one that means nobody is left out, or with
    `names` is the name itself."""
    roles = claim.get('roles')
    out: RoleMap = {}
    for word, value in (roles.items() if isinstance(roles, dict) else ()):
        for ref in (strip_link_wrapper(str(r)).strip() for r in link_field_refs(value)):
            pid = (normalize_id(ref) if id_type_of(ref) == 'P' else
                   find and ref and find(ref) or names and ref)
            if pid and pid not in out.setdefault(role_word(word), []):
                out[role_word(word)].append(pid)
    return {word: ids for word, ids in out.items() if ids}


def _names_with_a_part(claim: dict, find: Callable[[str], str | None] | None = None) -> list[str]:
    """Everyone the claim's roles: map names by a name link, not a p-id; with
    `find`, only the names nobody answers to."""
    return [p for p in _role_people(_written_roles(claim, find, names=True)) if not is_valid_id(p)]


Who = Callable[[str], str]


def _naming(names: dict[str, str], *, short: bool = False) -> Who:
    """p-id -> "Ada Hartley (p-…)", for a line a person reads. Two swapped ids
    look alike; two swapped names do not. `short` leaves the p-id out, for the
    line above a command that has it, unless two people share the name."""
    def who(pid: str) -> str:
        name = names.get(pid)
        if not name:
            return ('someone not listed yet' if pid == 'p-…' else
                    fmt_id_display(pid) if is_valid_id(pid) else pid)
        alone = short and [*names.values()].count(name) == 1
        return name if alone else f'{name} ({fmt_id_display(pid)})'
    return who


def _and(names: Iterable[str]) -> str:
    """`Ada`, `Ada and John`, `Ada, John and Margaret`."""
    *first, last = [*names] or ['']
    return f'{", ".join(first)} and {last}' if first else last


# The command he typed, whole and ready to paste, with other parts, another
# list of people, or --confirm-deceased: `command(roles, people=…, confirm=…)`.
Command = Callable[..., str]
# One likely answer: (the line above it, the command).
Way = tuple[str, str]
# The same arguments, to that answer, or to none when it would be refused (`_offering`).
Offer = Callable[..., tuple[Way, ...]]


class _Ask(NamedTuple):
    """A refusal that asks him something about the record: why nothing was
    written, then the commands that answer it, likeliest first.

    The workbench asks the same question on its page (`serve._asked_on_the_page`),
    where he chooses each person's part from a list and types no command, so
    `ways` is not shown there. `roles` is the likeliest set of parts, which the
    page fills in for him to check; empty when there is nothing to propose, and
    `p-…` stands for somebody nobody has named yet. `page` is `why` in the page's
    words, given wherever `why` names a flag or a command. `living` marks the one
    question that is not about who is who, and `tick` says `--confirm-deceased`
    alone answers it, so the page can ask with a tick box."""
    why: str
    ways: tuple[Way, ...] = ()
    living: bool = False
    tick: bool = False
    roles: RoleMap = {}
    page: str = ''

    @property
    def text(self) -> str:
        return '\n'.join([self.why, *(f'{when}\n  {line}' for when, line in self.ways)])


# What the workbench's list calls the parts whose word is not the plain one.
_PAGE_PARTS = {'spouse': 'husband or wife', 'deceased': 'the one who died',
               'sibling': 'brother or sister', 'enslaved': 'the person enslaved'}


def relationship_kind_parts(subtype: object) -> tuple[str, ...]:
    """The parts a kind of relationship is recorded with (SPEC §8.2, §8.3): a
    parent and a child for every nature of parentage, two of the same part for
    half-siblings and the social ties, both sides of a power tie, and `member`
    alone, whose other side is an organisation named in the value. () for no
    kind, or a word of his own."""
    word = relationship_nature_word(subtype)
    if word in SOCIAL_TIE_SUBTYPES:
        return (word,)
    odd = {'half': ('sibling',), 'member-of': ('member',),
           'enslaver': ('enslaver', 'enslaved'), 'enslaved-by': ('enslaver', 'enslaved'),
           'employer': ('employee', 'employer'), 'employee': ('employee', 'employer')}
    return odd.get(word) or (('child', 'parent') if word in RELATIONSHIP_NATURES else ())


def _refuse(result: Result, ask: _Ask, *, status: str = 'refused') -> Result:
    """Refuse with the question, and leave its parts in `data['ask']` for a
    caller that has to word it for another place."""
    result.data['ask'] = ask._asdict()
    return _fail(result, status, ask.text)


def _people_with(roles: RoleMap, part: str) -> list[str]:
    """Everyone a roles map gives this part, by any word that means it."""
    return list(dict.fromkeys(
        p for word, ids in roles.items() if role_meaning(word) == part for p in ids))


# How many people one record usually gives a part. Any number can have another.
_USUAL = {'spouse': 2, 'parent': 2, 'deceased': 1, 'head': 1}


def _room(claim_type: str, part: str, written: RoleMap) -> float:
    """How many people a command we print may give this part: two who marry,
    one who is born, two parents, one who died, or as many as the claim has
    already."""
    usual = 1 if part == 'child' == VITAL_SUBJECT_ROLES.get(claim_type) else _USUAL.get(part, math.inf)
    return max(usual, len(_people_with(written, part)))


def _too_many(claim_type: str, roles: RoleMap) -> list[str]:
    """The spouses of a marriage claim that names more than two, or the
    children of a birth claim that names more than one; else empty. A third
    spouse is another marriage, so another claim, and is refused; twins on one
    record are his to write, and said. No command we print has either."""
    part = VITAL_SUBJECT_ROLES.get(claim_type, '')
    people = _people_with(roles, part) if part in ('spouse', 'child') else []
    return people if len(people) > _room(claim_type, part, {}) else []


def _couple_roles(claim_type: str, claim: dict, people: list[str],
                  has_name_links: bool) -> RoleMap | None:
    """The roles map that makes both people on a marriage or divorce spouses,
    or None when it is not about exactly two people or says so already.

    Two people on a marriage record who are given no other part married each
    other (SPEC §8.3 "Who married"), so nobody is asked to say it, unless the
    archive already has them as close family (`_already_kin`). Someone given
    another part (a witness, a parent) has answered the question, and that
    answer stands. A word he wrote (`husband:`) is kept."""
    if (claim_type not in _COUPLE_CLAIM_TYPES or len(people) != 2 or has_name_links
            or _names_with_a_part(claim)):
        return None
    roles = claim.get('roles')
    if roles and not isinstance(roles, dict):
        return None
    if any(role_meaning(word) != 'spouse' for word in roles or {}):
        return None
    written = _written_roles(claim)
    missing = [p for p in people if p not in _role_people(written)]
    if not missing or not set(_role_people(written)) <= set(people):
        return None
    spouses = [p for p in people if p in missing or p in written.get('spouse', ())]
    return {**written, 'spouse': spouses}


# (a, b) -> (whether that could be looked up, what the archive says they are).
KinLookup = Callable[[str, str], tuple[bool, RecordedKin | None]]


def _already_kin(
    archive_root: Path, claim_type: str, claim: dict, couple: list[str], married: RoleMap,
    lookup: KinLookup, offer: Offer,
) -> tuple[bool, _Ask | None]:
    """Before two people are written as the couple (`married`): does the
    archive already say they are parent and child, or brother and sister?
    `(whether that could be looked up, the refusal)`.

    A record naming the bride and her father, the groom not in the archive
    yet, names two people too. Taken for the couple, they are married to each
    other in the tree, on the site and in every export. So he is asked, with
    the command for each answer. `--role spouse:` is never questioned."""
    a, b = couple
    known, kin = lookup(a, b)
    if kin is None:
        return known, None
    who = _naming(record_display_names(archive_root, [a, b, *kin.parents]))
    # Whoever the claim already calls a spouse married; else the child, not the parent.
    written = _written_roles(claim)
    one = next(iter(_role_people(written)), None) or kin.child or a
    other = b if one == a else a
    part = 'parent' if one == kin.child else 'witness'
    old = '' if known else (' The index is older than your files: if you have corrected that '
                            'since, run `fha index` and try again.')
    swap = '' if kin.child else ' (swap the two if it was the other way round)'
    likely = {**(written or {'spouse': [one]}), part: [other]}
    why = (f'Two people on a {claim_type} are taken as the couple, but {kin.said(a, b, who)}, so say who married. '
           f'Nothing was written.{old}')
    return known, _Ask(
        why,
        offer(likely, when=(
            f'If this is the {claim_type} of {who(one)}, with {who(other)} on it as a {part}{swap}:'))
        + offer(married, when='If they did marry each other:'),
        roles=likely,
        page=f'{why} If they did marry each other, choose "husband or wife" for both.')


def _parts_clash(claim_type: str, a: str, b: str) -> bool:
    """Whether one person cannot have both these parts on one record: nobody
    is a child and a parent of the same tie, neither of the couple is a parent
    or a witness at their own marriage, a newborn and the dead sign nothing,
    and the head of a household is not also one of its members."""
    pair = {a, b}
    if pair in ({'child', 'parent'}, {'head', 'household_member'}):
        return True
    subject = VITAL_SUBJECT_ROLES.get(claim_type)
    others = {'parent', 'witness'} if subject == 'spouse' else {'informant', 'witness'}
    return subject in pair and bool(pair & others)


def _what_it_does(was: RoleMap, now: RoleMap, name: Who) -> tuple[str, bool]:
    """(the line above a printed command, whether anybody loses a part), from
    the parts before it and after it; no line when they are the same. "To add"
    is said only when nobody loses one; whoever does is named, with what they
    stay."""
    def parts(pid: str, of: RoleMap, unless: RoleMap) -> tuple[str, ...]:
        return tuple(w for w, ids in of.items() if pid in ids and pid not in unless.get(w, ()))

    def plain(words: Iterable[str]) -> str:
        return _and(w.replace('_', ' ') for w in words)

    # {(parts given, parts taken, what someone who is given none stays): everyone it happens to}
    alike: dict[tuple, list[str]] = {}
    for pid in dict.fromkeys([*_role_people(now), *_role_people(was)]):
        new, gone = parts(pid, now, was), parts(pid, was, now)
        if new or gone:
            alike.setdefault((new, gone, () if new else parts(pid, now, {})), []).append(name(pid))

    def losing(key: tuple) -> str:
        one = len(alike[key]) == 1
        return f'{_and(alike[key])}, who ' + (f'{"stays" if one else "stay"} ' + plain(
            f'{"the" if len(now[w]) == 1 else "an" if w[0] in "aeiou" else "a"} {w}' for w in key[2])
            if key[2] else f'{"comes" if one else "come"} off the record')

    if not alike:
        return '', False
    if not any(gone for _new, gone, _stays in alike):
        return 'To add ' + _and(f'{_and(who)} as {plain(new)}' for (new, _g, _s), who
                                in alike.items()) + ', and keep every other part', False
    said, out = [], [key for key in alike if not key[0]]
    for (new, gone, _stays), who in ((k, ids) for k, ids in alike.items() if k[0]):
        mine = [key for key in out if {*map(role_meaning, key[1])} & {*map(role_meaning, new)}]
        out = [key for key in out if key not in mine]
        said.append(f'{"" if said else "puts "}{_and(who)} in as {plain(new)}'
                    + (f' instead of {plain(gone)}{"," if mine else ""}' if gone else '')
                    + (f' in place of {", and ".join(map(losing, mine))}' if mine else ''))
    line = ', and '.join([*said, *(f'takes {plain(key[1])} from {losing(key)}' for key in out)])
    return line[0].upper() + line[1:], True


def _offering(run: Callable[..., Result], asked: dict, command: Command, claim: dict,
              claim_type: str, find: Callable[[str], str | None]) -> Offer:
    """What makes a printed command of other parts, another list of people or
    --confirm-deceased. `asked` is what he typed, as `run` was given it.

    It is tried first, by the very code that runs it when he pastes it. One
    that would be refused or change nothing is not printed, nor one that marries
    three people, gives one birth two children, or leaves out whoever the event
    is about. The line above it is worked out from the parts before and after
    (`_what_it_does`), so the two cannot differ; a `when` line, for a question of
    another kind, has what anybody loses put before it. A command with `p-…` in
    it, for him to fill in, cannot be tried."""
    def offer(roles: RoleMap | None = None, *, people: list[str] | None = None,
              confirm: bool = False, when: str = '') -> tuple[Way, ...]:
        if asked['_trial']:
            return ()               # this run is a trial: whether it is refused is all it tells
        line = command(roles, people=people, confirm=confirm)
        if 'p-…' in (*_role_people(roles), *(people or ())):
            return ((when, line),)
        tried = run(**{**asked, 'roles': roles or asked['roles'], 'persons': people or asked['persons'],
                       'confirm_deceased': confirm or asked['confirm_deceased'],
                       'dry_run': True, '_trial': find})
        was, now = (_written_roles(c, find, names=True) for c in (claim, tried.data.get('claim') or {}))
        about = VITAL_SUBJECT_ROLES.get(claim_type, '')
        if (not tried.ok or _too_many(claim_type, now)
                or (_people_with(was, about) and not _people_with(now, about))):
            return ()
        said, loses = _what_it_does(was, now, _naming(record_display_names(
            asked['archive_root'], [*_role_people(was), *_role_people(now)]), short=True))
        line_above = f'{said}. {when}' if when and loses else when or said and f'{said}:'
        return ((line_above, line),) if line_above else ()
    return offer


def _left_with_no_part(
    archive_root: Path, written: RoleMap, claim_type: str, typed: RoleMap, there: list[str],
    lost: list[str], who: Who, offer: Offer, *, listing: bool, known: bool,
) -> _Ask:
    """The refusal when `--role` leaves `lost` with no part. `there` is
    everyone on the record; `listing` says the command has to list them;
    `known` is False when somebody is listed by a name nobody answers to, and
    then no command may list them.

    He most likely meant a correction (the husband was really John), so that
    comes first: whoever has the part he typed gives it up, and every other
    part stays. When the part is full there is one line for each person who
    could be the wrong one, the father first when he typed `father`. When the
    record has room for everybody, the second line keeps them all."""
    new = {p: {role_meaning(w) for w, ids in typed.items() if p in ids} for p in _role_people(typed)}

    def retyped(word: str) -> bool:     # `parent` and `father` are one part, `mother` and `father` two
        part = role_meaning(word)
        return any(role_meaning(w) == part and (w == word or part in (w, word)
                                                or _room(claim_type, part, written) == 1) for w in typed)

    # The parts the claim gives now, as (word, p-id), but for the ones he typed again.
    olds = [(w, p) for w, ids in written.items() for p in ids
            if p in there and role_meaning(w) not in new.get(p, ())]
    vacated = [(w, p) for w, p in olds      # by somebody whose new part cannot stand beside it
               if any(_parts_clash(claim_type, role_meaning(w), part) for part in new.get(p, ()))]
    rivals = [old for old in olds if old not in vacated and retyped(old[0])]
    kept = [old for old in olds if old not in vacated and old not in rivals]
    # Whoever is last here is the first to give up the part: with `father`, the man.
    sexes = {*map(SEX_IMPLYING_ROLES.get, typed)}
    rivals.sort(key=lambda old: str((_read_person(archive_root, old[1])[1] or {}).get('sex')) in sexes)

    def plan(stay: Iterable[tuple[str, str]]) -> RoleMap:
        roles = {word: [p for p in ids if (word, p) in stay or p in typed.get(word, ())]
                 for word, ids in written.items()}
        for word, ids in typed.items():
            roles[word] = list(dict.fromkeys([*roles.get(word, ()), *ids]))
        return {word: ids for word, ids in roles.items() if ids}

    def fits(roles: RoleMap) -> bool:       # and there is one mother, one husband
        return all(len(_people_with(roles, part)) <= _room(claim_type, part, written)
                   for part in map(role_meaning, roles)) and all(
            len(roles[w]) == len(ids) for w, ids in typed.items() if role_meaning(w) not in (w, 'child'))

    def answer(roles: RoleMap) -> tuple[Way, ...]:
        people = [p for p in there if p in _role_people(roles) or p not in _role_people(written)]
        listed = people if listing or len(people) < len(there) else None
        return () if listed and not known else offer(roles, people=listed)

    if not rivals and plan(kept) == written:
        kept, rivals = [], kept             # nothing new: they are all there is, or he meant to add
    readings = [plan(kept)]
    for n in range(len(rivals), 0, -1):
        full = [roles for back in itertools.combinations(rivals, n)
                if fits(roles := plan([*kept, *back]))]
        if full:
            readings = [*(readings if n == len(rivals) else ()), *full]
            break
    ways = [way for roles in readings for way in answer(roles)]
    off = [p for _w, p in olds if p not in _role_people(readings[0])]
    if off and vacated and not ways and fits(swap := {**readings[0], vacated[0][0]: off}):
        ways = [*answer(swap)]      # one side of a tie records nothing: the two are the wrong way round
    why = (f'--role replaces every part on the claim, and {_and(map(who, lost))} would be left with '
           'none.' + (' If they keep the parts they have now, leave --role out.'
                      if written in readings else ''))
    one = len(lost) == 1
    return _Ask(f'{why} Nothing was changed.' + ('' if ways else _in_words(claim_type, written, who)),
                tuple(ways), page=(
        f'{_and(map(who, lost))} had a part on this claim and would be left with none. Choose '
        f'{"their part" if one else "a part for each of them"} in the list beside the name, or take '
        'them off the list of people. Nothing was changed.'))


def _in_words(claim_type: str, written: RoleMap, who: Who) -> str:
    """What to do about a missing part when no command can be printed for it."""
    now = f' The claim now says {_roles_text(written, who)}.' if written else ''
    if claim_type in _COUPLE_CLAIM_TYPES and _too_many(claim_type, written):
        return (f'{now} Each {claim_type} is its own claim: record each with `fha claim new`, or '
                'add the part to this one in the source file.')
    return (f'{now} Give every part there is in one command, each with its own --role, and '
            'everyone on the record with --persons if somebody on the claim is not.')


def _taken_off_the_list(
    archive_root: Path, written: RoleMap, claim_type: str, persons: list[str], gone: list[str],
    who: Who, offer: Offer,
) -> _Ask:
    """The refusal when `--persons` alone drops someone the claim's roles: map
    gives a part. One person out and one with no part yet: most likely the
    second has the part the first had."""
    rest = {word: stay for word, ids in written.items() if (stay := [p for p in ids if p in persons])}
    unplaced = [p for p in persons if p not in _role_people(rest)]
    why = (f'This takes {_and(map(who, gone))} off the claim, but its roles: map still '
           'gives them a part, and whoever is left could then be misread as the person this '
           'record is about (fha lint W133). If they are on the record after all, leave them on '
           'the list of people. Nothing was changed.')
    page = (f'{_and(map(who, gone))} had a part on this claim and is no longer on it, so say what part '
            'everyone else had. If they are on the record after all, put them back on the list of '
            'people. Nothing was changed.')
    if len(gone) > 1:
        page = page.replace(' is no longer on it', ' are no longer on it', 1)
    swapped = {word: [unplaced[0] if p == gone[0] else p for p in ids]
               for word, ids in written.items()} if len(gone) == len(unplaced) == 1 else {}
    ways = offer(swapped) if swapped else ()
    if ways:
        return _Ask(why, ways, roles=swapped, page=page)
    more, ways, roles = _who_is_who(archive_root, claim_type, persons, rest, offer)
    return _Ask(why + more, ways, roles=roles, page=page)


class _Settled(NamedTuple):
    """What `_settle_roles` decided: a refusal, or the two fields to write
    (None leaves one as it is) and what there is to say once they are."""
    problem: _Ask | None = None
    persons: list[str] | None = None
    roles: RoleMap | None = None
    couple: bool | None = None          # two people filled in as the couple: were they looked up?
    unplaced: tuple[str, ...] = ()      # on a claim about a tie, and given no part
    twins: tuple[str, ...] = ()         # the children, when he gave one birth more than one


def _settle_roles(
    archive_root: Path, claim: dict, claim_type: str,
    persons: list[str] | None, roles: RoleMap | None, *,
    fill_couple: bool, retyped: bool, offer: Offer, kin: KinLookup,
    find: Callable[[str], str | None],
) -> _Settled:
    """Fit `--persons`, `--role` and what the claim already says together.

    `--role` replaces the whole map, so:
      - everyone given a part is also listed under persons: (a part naming
        someone missing there is lint W133);
      - someone on the claim who had a part and would be left with none is
        refused, so `--role informant:p-x` never drops the parents unseen,
        however the claim lists them; the refusal prints the commands
        (`_left_with_no_part`), and leaving them out of `--persons` as well
        says they are not on it;
      - a part held by a name nobody answers to is refused the same way.
    `--persons` alone still refuses to drop someone the roles: map names:
    whoever is left could be read as the person the record is about
    (`_taken_off_the_list`). A marriage or divorce of two people makes both
    spouses (`_couple_roles`), after `kin` has been asked what the archive
    already says they are (`_already_kin`); one that he gives three is refused
    (`_too_many`), also when it is the new --type (`retyped`) that makes it a
    marriage."""
    listed, has_links = _claim_people(claim)
    # `find` reads every person record, so it is asked only when who is who is in question.
    written = _written_roles(claim, find if persons or roles or retyped else None)

    def naming(ids: Iterable[str]) -> Who:
        return _naming(record_display_names(archive_root, list(ids)))

    crowd = _too_many(claim_type, roles if roles is not None else written if retyped else {})
    if crowd and claim_type in _COUPLE_CLAIM_TYPES:
        said = (f'A {claim_type} is between two people, and this gives it {len(crowd)} spouses: '
                f'{_and(map(naming(crowd), crowd))}. Each {claim_type} is its own claim: keep two '
                'of them here, and record the other one with ')
        return _Settled(_Ask(f'{said}`fha claim new`. Nothing was written.',
                             page=f'{said}"Add a claim" on the page of the record. Nothing was written.'))
    twins = tuple(crowd)

    if roles is None:
        if persons is not None:
            orphaned = [p for p in _role_people(written) if p not in persons]
            if orphaned:
                return _Settled(_taken_off_the_list(
                    archive_root, written, claim_type, persons, orphaned,
                    naming([*orphaned, *persons]), offer))
        if not fill_couple:
            return _Settled(None, persons, twins=twins)
        people = persons if persons is not None else listed
        roles = _couple_roles(claim_type, claim, people, has_links and persons is None)
        if roles is None:
            return _Settled(None, persons, twins=twins)
        if claim.get('negated') in (True, 'true'):   # "never married": nobody is made a couple
            return _Settled(None, persons, roles)
        known, problem = _already_kin(archive_root, claim_type, claim, people, roles, kin, offer)
        return _Settled(problem) if problem else _Settled(None, persons, roles, couple=known)

    given = _role_people(roles)
    by_name = _names_with_a_part(claim, find)
    if persons is None and by_name:
        return _Settled(_Ask(
            f'--role replaces every part on the claim, and it gives one to '
            f'{_and(by_name)}, by a name with no p-id, which would be lost. '
            'Give the whole list of people with --persons p-id[,p-id...], and '
            'everyone\'s part, in the same command. Nothing was changed.',
            page=f'This claim gives a part to {_and(by_name)}, by a name that leads to no record, and it '
                 'would be lost. List everyone on the claim under People, each with their part. '
                 'Nothing was changed.'))
    # Everyone on the record: by the list he typed, or by the claim's own list
    # and parts (someone listed by name is there too, if the archive knows them).
    unknown: list[str] = []
    on = persons
    if on is None:
        on, unknown = _everyone_on(claim, find)
    there = list(dict.fromkeys([*on, *given]))
    joins = persons is None and not set(given) <= set(listed)
    lost = [p for p in _role_people(written) if p in there and p not in given]
    if lost:
        return _Settled(_left_with_no_part(
            archive_root, written, claim_type, roles, there, lost,
            naming([*there, *_role_people(written)]), offer,
            listing=joins and has_links, known=not unknown))
    if joins and has_links:
        why = ('This claim names someone by a name with no p-id, so the people with a part '
               'cannot be added to its list safely. Give the whole list in the same command, '
               'with --persons p-id[,p-id...]. Nothing was changed.')
        return _Settled(_Ask(why, () if unknown else offer(
            roles, people=there, when='If this is everyone on the record:'),
            page='This claim names someone by a name that leads to no record. List everyone on the '
                 'claim under People, each with their part. Nothing was changed.'))
    about_a_tie = claim_type in VITAL_SUBJECT_ROLES or claim_type == 'relationship'
    return _Settled(None, there if joins or persons is not None else None, roles, twins=twins,
                    unplaced=tuple(p for p in there if about_a_tie and p not in given))


def _role_command(cid: str | None) -> str:
    """`fha claim c-… --role …`, for a line that says where a part is given.
    The workbench points to the list beside each name in its place
    (`serve._asked_on_the_page`). Just the flag for a claim that is only being
    previewed, and has no id yet."""
    return f'`{fha_launcher()} claim {cid} --role …`' if cid else '--role'


def _say_parts(result: Result, settled: _Settled, claim_type: str, who: Who, cid: str | None, *,
               dry_run: bool = False) -> None:
    """The lines about parts he did not type, or may not have meant: the
    couple filled in for him, two children on one birth, and anyone left with
    no part. Said once the claim is written (or in the preview), never before
    a refusal. `cid` as `_role_command` takes it."""
    lead = '[dry-run] ' if dry_run else ''
    say_who = _role_command(cid)
    if settled.couple is not None:
        a, b = _role_people(settled.roles)
        said = (f'{lead}Two people on a {claim_type}: {who(a)} and {who(b)} '
                f'{"would both be" if dry_run else "are both"} recorded as spouses.')
        if settled.couple:
            result.add('info', said)
        else:
            result.add('warning', said + ' Whether the archive already has them as parent and '
                       'child, or brother and sister, could not be checked, because the index is '
                       'missing or older than your files (`fha index` makes a new one). If they '
                       f'are, say who is who with {say_who}.')
    if settled.twins:
        number = {2: 'two', 3: 'three'}.get(len(settled.twins), len(settled.twins))
        result.add('info', f'{lead}This {claim_type} has {number} children: '
                           f'{_and(map(who, settled.twins))}. That is right for twins on one '
                           f'record; two {claim_type}s on two dates are two claims.')
    if settled.unplaced:
        one = len(settled.unplaced) == 1
        result.add('info', f'{lead}{", ".join(map(who, settled.unplaced))} {"is" if one else "are"} '
                           f'on this claim with no part. Say what part they had with {say_who}.')


def _name_finder(archive_root: Path) -> Callable[[str], str | None]:
    """The p-id a name link on a claim means, as the index reads it, or None.
    Everybody's names are read for it (`_lib.read_person_records`), at the
    first name asked about, so a claim that lists p-ids costs nothing."""
    aliases: list[dict[str, str]] = []

    def find(name: str) -> str | None:
        if not aliases:
            aliases.append(person_alias_map(read_person_records(archive_root)))
        return resolve_typed_ref(name, aliases[0], want='P')
    return find


def _everyone_on(
    claim: dict, find: Callable[[str], str | None],
) -> tuple[list[str], list[str]]:
    """(everyone on a claim, the names nobody answers to): its persons: list,
    a name read as `find` reads it, then anyone only its roles: map names."""
    listed = _written_roles({'roles': {'on': claim.get('persons')}}, find, names=True)
    people = _role_people({**listed, **_written_roles(claim, find, names=True)})
    return [p for p in people if is_valid_id(p)], [p for p in people if not is_valid_id(p)]


def _who_changed(claim: dict, persons: list[str] | None, roles: RoleMap | None, who: Who,
                 find: Callable[[str], str | None]) -> list[str]:
    """What an edit took away, in the claim's own words before and after: who
    is no longer on it, and whoever stays but no longer has a part they had."""
    said = []
    if persons is not None:
        on, unknown = _everyone_on(claim if roles is not None else {**claim, 'roles': None}, find)
        gone = [*(who(p) for p in on if p not in persons), *unknown]
        if gone:
            said.append(f'taken off: {", ".join(gone)}')
    written = _written_roles(claim, find) if roles is not None else {}
    for pid in _role_people(written):
        was, now = ([w for w, ids in of.items() if pid in ids] for of in (written, roles))
        if now and {*map(role_meaning, was)} - {*map(role_meaning, now)}:
            was, now = (' and '.join(w.replace('_', ' ') for w in words) for words in (was, now))
            said.append(f'{who(pid)} was {was}, now {now}')
    return said


def _typed_flags(*flags: tuple[str, object]) -> str:
    """The flags of a command as he typed them, ready to paste again. None
    and False are left out; True is a bare flag; a list repeats the flag."""
    words = []
    for flag, value in flags:
        for one in value if isinstance(value, (list, tuple)) else [value]:
            if one is None or one is False or one == '':
                continue
            words.append(flag if one is True else shell_flag(flag, str(one)))
    return ' '.join(words)


def _roles_text(roles: RoleMap, who: Who) -> str:
    """`child: Ada Hartley (p-a), parent: …`, for a summary line."""
    return ', '.join(f'{word}: {_and(map(who, ids))}' for word, ids in roles.items())


def _persons_flag(people: list[str] | None) -> str:
    """`--persons p-a,p-b`, or nothing for an empty list."""
    return f'--persons {",".join(fmt_id_display(p) for p in people)}' if people else ''


def _role_flags(roles: RoleMap) -> str:
    """`--role child:p-a --role parent:p-b,p-c`."""
    return ' '.join(f'--role {word}:{",".join(fmt_id_display(p) for p in ids)}'
                    for word, ids in roles.items())


def _suggested_roles(claim_type: str, people: list[str], written: RoleMap,
                     subtype: object = None) -> RoleMap:
    """A full set of parts to show in a refusal, for him to correct: the ones
    the claim has, with everyone who has none given the likeliest.

    Only ever printed, never written: who is the child is the record's to
    say. A person missing altogether shows as `p-…`."""
    roles = {word: list(ids) for word, ids in written.items()}
    waiting = [p for p in people if p not in _role_people(roles)]
    # Each part in turn: how many it needs, and how many it can take.
    if claim_type == 'relationship':
        meant = [*map(role_meaning, roles)]
        # With no part chosen yet, the kind of relationship says which there are.
        kind = () if meant else relationship_kind_parts(subtype)
        pair = next((p for p in (*meant, *kind) if p in {'spouse', 'sibling'} | SOCIAL_TIE_SUBTYPES), None)
        # A tie between two equals (a couple, two sisters): the other one.
        equals = pair and bool(_people_with(roles, 'parent')) == bool(_people_with(roles, 'child'))
        power = next((sides for sides in (('enslaver', 'enslaved'), ('employee', 'employer'))
                      if set(sides) & {*meant, *kind}), None)
        if equals:
            turns = [(pair, 2, 2)]
        elif power and not {'child', 'parent'} & set(meant):
            turns = [(power[0], 1, 1), (power[1], 1, math.inf)]
        elif kind == ('member',):
            turns = [('member', 1, math.inf)]
        else:
            turns = [('child', 1, 1), ('parent', 1, math.inf)]
    else:
        turns = {'child': [('child', 1, 1), ('parent', 0, 2), ('informant', 0, math.inf)],
                 'spouse': [('spouse', 1, 2), ('witness', 0, math.inf)],
                 'deceased': [('deceased', 1, 1), ('informant', 0, math.inf)],
                 # Whose fact it is; the others' parts are his to say.
                 }.get(VITAL_SUBJECT_ROLES.get(claim_type, ''), [('subject', 0, int(not written))])
    for word, least, most in turns:
        while len(_people_with(roles, word)) < (most if waiting else least):
            roles.setdefault(word, []).append(waiting.pop(0) if waiting else 'p-…')
    return dict(sorted(roles.items(), key=lambda kv: role_meaning(kv[0]) != turns[0][0]))


def _who_is_who(archive_root: Path, claim_type: str, people: list[str], written: RoleMap,
                offer: Offer, subtype: object = None) -> tuple[str, tuple[Way, ...], RoleMap]:
    """What ends a refusal for want of a part: (words, the command that says
    who is who, the parts in it). The command comes after the names it stands
    for ("If the child is Ada Hartley, …") so he can check them against the
    record. When it would be refused there are only words (`_in_words`)."""
    roles = _suggested_roles(claim_type, people, written, subtype)
    names = record_display_names(archive_root, _role_people(roles))
    said = ', '.join(f'the {word.replace("_", " ")} is {_and(map(_naming(names, short=True), ids))}'
                     for word, ids in roles.items())
    ways = offer(roles, when=f'If {said}, type the line below; if not, change the parts to fit '
                             'the record.')
    return '' if ways else _in_words(claim_type, written, _naming(names)), ways, roles


def _one_side_only(claim: dict, find: Callable[[str], str | None]) -> tuple[str, str] | None:
    """(the part this claim names, the part it lacks) when it names one side of
    a tie, or None. `relationship_sides_missing` answers for the family ties;
    here are the others: one friend, an enslaver and nobody enslaved, an
    employer and nobody employed. An employee alone is whole, since the employer
    is most often a company named in the value, and so is a member."""
    if halves := relationship_sides_missing(claim):
        return halves[0][0], halves[0][1]
    roles = _written_roles(claim, find, names=True)
    if relationship_claim_records_tie(claim_persons_with_roles(claim), claim.get('subtype')):
        return None
    for word in sorted(SOCIAL_TIE_SUBTYPES):
        if len(_people_with(roles, word)) == 1:
            return word, word
    for have, lack in (('enslaver', 'enslaved'), ('enslaved', 'enslaver'), ('employer', 'employee')):
        if _people_with(roles, have) and not _people_with(roles, lack):
            return have, lack
    return None


def _relationship_problem(archive_root: Path, claim: dict, people: list[str], offer: Offer,
                          find: Callable[[str], str | None]) -> _Ask | None:
    """Why this claim cannot be a `relationship` claim yet, or None.

    SPEC §8.3 requires its roles: map (lint E015), and a map naming one side
    of a tie only records nothing (lint W159). Neither does `brother:`, since
    the tie of brothers and sisters is read from `sibling:` alone."""
    if slip := next((word for word in claim.get('roles') or () if role_near_miss(word) == 'sibling'), None):
        return _Ask(f'--role {slip} is not a part that makes a tie between two people. Use --role sibling:… '
                    'instead, with both of them. Nothing was changed.',
                    page=f'"{slip}" is not a part that makes a tie between two people. Choose "brother or '
                         'sister" for both of them. Nothing was changed.')
    if not claim.get('roles'):
        why = ('A relationship claim has to say who is who, and this one does not '
               '(SPEC §8.3).')
        page = 'A relationship has to say what each person was to the other, and this one does not yet.'
    else:
        sides = _one_side_only(claim, find)
        if not sides:
            return None

        def one_side(have: str, lack: str) -> str:
            if have == lack:
                return f'This names one person as {have} and nobody beside them, so it would record no tie.'
            a = '' if have.startswith('the ') else 'an ' if have[0] in 'aeiou' else 'a '
            no = f'does not name {lack}' if lack.startswith('the ') else f'no {lack}'
            return f'This names {a}{have} and {no}, so it would record no tie.'
        why, page = one_side(*sides), one_side(*(_PAGE_PARTS.get(s, s) for s in sides))
    more, ways, roles = _who_is_who(archive_root, 'relationship', people, _written_roles(claim, find), offer,
                                    claim.get('subtype'))
    return _Ask(f'{why} Nothing was written. For a tie you only suspect, use `fha person relate` '
                f'instead.{more}', ways, roles=roles, page=f'{page} Nothing was written.')


def _invalid_person_ids(raw_ids: list[str]) -> list[str]:
    """Return the entries of `raw_ids` that are not shaped like a P-id."""
    return [p for p in raw_ids if not (is_valid_id(p) and id_type_of(p) == 'P')]


def _unresolvable_person_ids(archive_root: Path, ids: list[str]) -> list[str]:
    """Return the (already shape-valid) ids in `ids` with no person record file.

    SPEC §9: every referenced P-id must resolve to at least a stub. `persons:`
    is the load-bearing cross-link on a claim, so writing one that names
    nobody is worse than writing none - it leaves an E005 broken reference for
    lint to find later instead of a plain refusal now. Returned display-cased
    (`fmt_id_display`) since the only use is a human-facing message.
    """
    return [fmt_id_display(normalize_id(p)) for p in ids
            if find_person_record_path(archive_root, p) is None]


def _no_source(archive_root: Path, sid: str) -> str:
    return f'No source record {fmt_id_display(sid)} found under {archive_root / "sources"}.'


def _place_known_in_index(archive_root: Path, place_id: str) -> bool:
    """Best-effort check: does `place_id` appear in `.cache/index.sqlite`'s places table?

    Existence is checked against the INDEX, not `places/places.yaml` directly,
    because this is a deliberately soft, forgiving check (AGENTS.md: "forgiving,
    not fussy") - a freshly-registered place may not be reindexed yet, so a miss
    here becomes a WARNING the caller adds, never a refusal. Returns False both
    when the index genuinely lacks the id and when the index can't be trusted at
    all (missing, corrupt, wrong schema) - the caller's warning wording already
    covers both readings ("it may be new, or the index may be stale"), so the
    distinction does not need to leak out through this return value.
    """
    db_path = archive_root / '.cache' / 'index.sqlite'
    status, _detail = sqlite_cache_schema_status(db_path, INDEX_SCHEMA_VERSION, ('places',))
    if status != 'fresh':
        return False
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.DatabaseError:
        return False
    try:
        row = conn.execute('SELECT 1 FROM places WHERE id=?', (normalize_id(place_id),)).fetchone()
        return row is not None
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def _resolve_place_text_for_write(
    archive_root: Path, place: str | None, place_text: str | None, *,
    known: Callable[[], dict] | None = None,
) -> dict | None:
    """Issue #79 point 3 - "resolve at write time": when a claim is about to
    carry `place_text` but no `place`, look the text up against the
    registry (`_lib.match_place_text_to_registry`) before writing.

    Returns None when there is nothing to look up (a `place` was already
    given explicitly - never override an explicit choice - or there is no
    `place_text` to match). Otherwise returns the match dict
    (`{'tier', 'place_id', 'name', 'registry_error'}`); the caller decides
    what to DO with it - only `run_claim`/`run_claim_new` know whether this
    is a brand-new claim or a correction to one that may already carry its
    own `place:`. `registry_error` (Codex review, PR #150) is set only when
    `places/places.yaml` EXISTS but could not be parsed - the caller warns
    with `_place_registry_error_note` instead of treating it as a silent
    miss (`tier` is always `None` alongside a set `registry_error`, since a
    malformed registry yields no rows to match against).

    Deliberately conservative: this only ever *proposes* an id for the
    caller to adopt when the tier is `'exact'`, meaning the text fits exactly
    one registered place by SPEC §15's write-time rule (its name or an alt
    name, or its first part names the place and every other part is in the
    place's hierarchy). `fha places link` applies the same rule to claims
    written earlier. A `'near'` tier is never auto-attached; see the
    docstring on `match_place_text_to_registry` for why a wrong `place_id`
    is worse than an unlinked `place_text`. `known` gives the registry
    already read (`SourceInHand.places`).
    """
    if place is not None or not place_text or not place_text.strip():
        return None
    return match_place_text_to_registry(archive_root, place_text, **(known() if known else {}))


def _place_match_note(cid_display: str, match: dict, *, dry_run: bool = False) -> str | None:
    """The human-facing line for a `_resolve_place_text_for_write` result,
    or None when the tier is neither `'exact'` nor `'near'` (nothing to say
    - a plain miss is silent, exactly as it was before this feature: an
    unlinked `place_text` is the normal case, not a shortfall).

    `'exact'` reports the automatic `place:` write - phrased as something
    that ALREADY HAPPENED on a live run, or something that WOULD happen on
    a `--dry-run` preview (`dry_run=True`). Before this distinction (Codex
    review, PR #150), a `--dry-run` call said "attached place: automatically"
    in the very same breath the dry-run trailer said nothing was written -
    two directly contradictory mutation-status lines in one preview. `'near'`
    reports what did NOT happen and why, with the exact command that would
    link it on the human's own say-so - the same `fha confirm place ...
    --into` arm `process-source`/`place-research` already document for this
    merge case; that wording is accurate on both dry-run and live calls (a
    near match is never auto-attached either way), so it needs no
    dry_run-conditional form.
    """
    if match['tier'] == 'exact':
        verb = 'would attach' if dry_run else 'attached'
        return (
            f"place_text matched the registered place {match['name']!r} "
            f"({match['place_id']}) - {verb} place: automatically (issue #79 "
            f"point 3: write-time place resolution). Wrong match? Correct it with "
            f"`fha claim {cid_display} --place L-...`.")
    if match['tier'] == 'near':
        return (
            f"place_text is close to the registered place {match['name']!r} "
            f"({match['place_id']}) but does not fit it (the words are in another "
            "order, or abbreviated differently), so it was NOT linked automatically: "
            "a wrong place is worse than none. "
            f"If this is the same place, link it with `fha confirm place {cid_display} "
            f"--into {match['place_id']}`.")
    return None


def _place_registry_error_note(place_text: str, error: str, *, dry_run: bool = False,
                               already: bool = False) -> str:
    """The human-facing warning for a `_resolve_place_text_for_write` result
    whose `registry_error` is set (Codex review, PR #150) - `places.yaml`
    exists but could not be parsed, so the write-time lookup never ran at
    all. Deliberately a WARNING, not a refusal: the claim still mints/edits
    successfully with `place_text` left unlinked (same as a genuine miss),
    but the human deserves an honest reason instead of a silent no-op that
    looks identical to "nothing in the registry matched".

    `dry_run` (Codex review, PR #150 follow-up) exists for the same reason
    `_place_match_note` takes it: the caller only ever emits this note AFTER
    the outcome is known - inside the `--dry-run` preview branch (nothing
    written) or after a live write actually SUCCEEDED - never up front where
    a genuine write failure would surface the false-success wording in the
    same breath as the write error. `dry_run=True` phrases the trailing
    sentence as a preview ("would still be written"); the live wording
    ("was still written") is only ever reached once the write has happened.
    `already` is the third outcome: the claim already said this, so nothing
    was written at all (`run_claim`'s `already-done`).
    """
    if already:
        outcome = 'already said this'
    else:
        outcome = 'would still be written' if dry_run else 'was still written'
    return (
        f'place_text {place_text!r} could not be checked against the place registry - '
        f'places/places.yaml has a problem: {error}. Run `fha lint` to find and fix it; '
        f"until then, place_text won't auto-resolve to a registered place. The claim "
        f'{outcome}, with place_text left unlinked.')


def _validate_field_args(
    result: Result,
    archive_root: Path,
    *,
    place: str | None,
    place_text: str | None,
    persons: list[str] | None,
    confidence: str | None,
    date: str | None,
    information: str | None = None,
    evidence: str | None = None,
) -> tuple[Result | None, str | None, list[str] | None]:
    """Validate the claim field-arguments common to both verbs of `fha claim`.

    `run_claim` (edit) and `run_claim_new` (mint) accept the same
    `--place`/`--place-text`/`--persons`/`--confidence`/`--date`/
    `--information`/`--evidence` arguments and refuse each malformed value
    with byte-identical wording; this is the one copy of those checks so the
    strings cannot drift. The checks run in a
    fixed order - confidence vocabulary, information/evidence vocabulary, date
    shape, place L-id shape, persons shape + resolvability - matching the order
    `run_claim_new` already used; `run_claim` calls this after its own
    status/type checks, which nudges (only) where its confidence refusal fires
    relative to a status refusal when more than one argument is malformed at
    once, but changes no message text.

    `--anchor`/`--notes` are NOT validated here - SPEC §8.4 leaves both free
    text (a position pointer, a context note), so there is no vocabulary to
    check; each caller passes them straight through to the writer.

    Returns `(refusal, normalized_date, persons_norm)`:
      - `refusal` - a completed refusal `Result` the caller returns as-is, or
        None when every check passed.
      - `normalized_date` - `normalize_date(date)` when `date` was given (and
        readable), else None.
      - `persons_norm` - the normalized P-id list when `persons` was given
        (possibly empty), else None. `run_claim` keeps None as "leave the
        list alone"; `run_claim_new` treats None as the empty list.
    """
    # --place and --place-text may be given together: they are DIFFERENT
    # facts, not two spellings of one (SPEC §15 - `place:` is the normalized
    # registry link, `place_text:` the place as written in the source; the
    # elevation flow's whole point is a claim carrying both). Each flag only
    # ever touches its own key - see _apply_claim_review.
    if confidence is not None and confidence not in CONFIDENCE_VALUES:
        return _fail(result, 'failed',
                     f'{confidence!r} is not a confidence level. confidence records evidence '
                     'quality (separate from status, the review state) - use one of: '
                     f'{", ".join(CONFIDENCE_VALUES)} (SPEC §8.5).'), None, None

    if information is not None and information not in INFORMATION_VALUES:
        return _fail(result, 'failed',
                     f'{information!r} is not a Mills information value. information records '
                     'whether the informant behind this assertion was there at the time '
                     '(primary), reporting secondhand (secondary), or unknown - use one of: '
                     f'{", ".join(INFORMATION_VALUES)} (SPEC §8.5).'), None, None

    if evidence is not None and evidence not in EVIDENCE_VALUES:
        return _fail(result, 'failed',
                     f'{evidence!r} is not a Mills evidence value. evidence records whether '
                     'the source answers the question directly (direct), only through '
                     "correlation (indirect), or is evidence of an absence (negative) - use "
                     f'one of: {", ".join(EVIDENCE_VALUES)} (SPEC §8.5).'), None, None

    normalized_date = None
    if date is not None:
        normalized_date = normalize_date(date)
        if normalized_date is None:
            return _fail(result, 'failed', '--date ' + format_edtf_error(date)), None, None

    if place is not None and not (is_valid_id(place) and id_type_of(place) == 'L'):
        return _fail(result, 'failed',
                     f'--place {place!r} is not a valid place ID. l-ids look like '
                     'l-baba9801fa. For the place as the source wrote it, use '
                     '--place-text (the two may be given together).'), None, None

    persons_norm: list[str] | None = None
    if persons is not None:
        bad_shape = _invalid_person_ids(persons)
        if bad_shape:
            return _fail(result, 'failed',
                         'Not a valid person ID: ' + ', '.join(repr(p) for p in bad_shape)
                         + '. p-ids look like p-de957bcda1.'), None, None
        missing = _unresolvable_person_ids(archive_root, persons)
        if missing:
            return _notfound(
                result,
                'No person record for: ' + ', '.join(missing) + '. Mint a stub first with '
                '`fha person new "Name"`, or run `fha stubs --from-names` to create one for '
                'every unresolved name, then retry.',
                next_step='fha person new "Name"'), None, None
        # A person typed twice (`--persons P-a,P-a`) is kept once, in first-seen
        # order: no claim means to name one person twice, and writing the
        # repeat would only earn the claim a lint W135 tidy-up warning (#65).
        persons_norm = list(dict.fromkeys(normalize_id(p) for p in persons))

    return None, normalized_date, persons_norm


def _clear_problem(
    clear: list[str] | tuple[str, ...] | None,
    *,
    value: str | None,
    date: str | None,
    place: str | None,
    place_text: str | None,
    persons: list[str] | None,
    information: str | None,
    evidence: str | None,
    anchor: str | None,
    notes: str | None,
) -> tuple[tuple[str, ...], str | None]:
    """Check `--clear` and the empty-value cases of the edit verb (#273).

    `fha claim <C-id>` had no way to remove a field, and an empty free-text
    flag was written as `key: ''` - still present, just blank. `--value ""`
    went further and wrote a claim `fha lint` rejects (E010), because value
    is required. So "empty" and "remove" are kept apart: removing is
    `--clear FIELD`, limited to the fields SPEC §8.4 leaves optional
    (CLEARABLE_CLAIM_FIELDS), and an empty value for a flag is refused with
    the right next step. The workbench never sends a blank (its form drops
    them before sending), so this only ever speaks to a command-line caller.

    Returns `(fields, problem)`: the normalized, de-duplicated field names to
    clear (`place-text` is read as `place_text`), and None - or `()` and the
    plain refusal message to return."""
    if isinstance(clear, str):
        clear = [clear]   # one field name from a non-CLI caller, not its letters
    fields: list[str] = []
    for raw in clear or ():
        name = str(raw or '').strip().lower().replace('-', '_')
        if name in CLEARABLE_CLAIM_FIELDS:
            if name not in fields:
                fields.append(name)
            continue
        if name in _REQUIRED_FIELD_FLAG:
            flag = _REQUIRED_FIELD_FLAG[name]
            fix = (f'correct it with {flag} instead' if flag
                   else "it is the claim's own identity and never changes")
            return (), (f'--clear {raw}: {name} is required on every claim, so it cannot '
                        f'be removed - {fix}. The fields --clear can remove are: '
                        f'{", ".join(CLEARABLE_CLAIM_FIELDS)}. Nothing was changed.')
        return (), (f'--clear {raw!r} is not a field --clear can remove. Use one of: '
                    f'{", ".join(CLEARABLE_CLAIM_FIELDS)} (e.g. --clear place_text). '
                    'Nothing was changed.')

    given = {'date': date, 'place': place, 'place_text': place_text,
             'information': information, 'evidence': evidence,
             'anchor': anchor, 'notes': notes}
    for name in fields:
        if given[name] is not None:
            flag = '--' + name.replace('_', '-')
            return (), (f'{flag} and --clear {name} were both given - one sets {name}, '
                        'the other removes it. Keep the one you mean and retry. '
                        'Nothing was changed.')

    if value is not None and not value.strip():
        return (), ('--value cannot be empty - every claim needs its human-readable '
                    'summary, so value can be corrected but never removed. Pass the '
                    'corrected text, e.g. --value "farmer". Nothing was changed.')
    for key, flag in _FREE_TEXT_FLAGS:
        text = given[key]
        if text is not None and not text.strip():
            return (), (f'{flag} was empty - an empty value is never written (it would '
                        f'leave a blank {key}: line in the claim). To remove {key} from '
                        f'the claim, use --clear {key}; to change it, pass the new value. '
                        'Nothing was changed.')
    if persons is not None and not persons:
        return (), ('--persons was empty, but a claim must name at least one person. '
                    'Pass the p-ids it is about, comma-separated (e.g. --persons '
                    'p-de957bcda1), or leave --persons off to keep the list as it is. '
                    'Nothing was changed.')
    return tuple(fields), None


# Thin alias: the exception type itself lives in `_lib.ClaimEditRefused` -
# lifted there so `fha claim new`'s call into `_lib.append_claim_to_source`
# (which raises that shared type) can be caught with the same name this file's
# own `_apply_claim_review` refusals already use. Kept as a module-level name
# here so every existing `except _ClaimEditRefused` site, and the tests that
# assert on `claim._ClaimEditRefused`, are unchanged.
_ClaimEditRefused = ClaimEditRefused


# ── Locate the claim's source record ──────────────────────────────────────────

# The single-pass claim lookup is shared with `fha confirm` (#225), so it lives in
# `_lib`; these private names stay for the call sites and tests that use them.
_record_claims = record_claims_by_id
_locate_claims = locate_claim_records


def _find_claim_record(archive_root: Path, claim_id: str, *,
                       hint: Path | None = None) -> tuple[Path, dict] | None:
    """The source record whose `## Claims` block holds `claim_id`, as
    `(path, claim_dict)`, or None.

    The `.md` files are archive truth. The index may name the file, but the
    claim counts only when it is read there, and sources/ is searched when it
    is not, so the write goes to the right file even when the index is stale
    or has never been built (`_lib.locate_claim_records`).

    `hint` is a record a caller already located the claim in (a batch's
    existence gate, #225): that one file is re-read - so the claim dict is
    fresh even after an earlier write in the same batch - and the search
    runs only if the claim is no longer there.
    """
    target = normalize_id(claim_id)
    if hint is not None:
        claim = _record_claims(hint).get(target)
        if claim is not None:
            return hint, claim
    return _locate_claims(archive_root, [target]).get(target)


# ── Surgical edit of the one claim's YAML entry ───────────────────────────────

def _own_key_indent(item_lines: list[str], base_indent: str) -> str | None:
    """The exact column of one claim item's OWN mapping keys, or None.

    Sibling of `_lib.claim_item_key_indent`, with one deliberate difference:
    no conventional fallback. The write path wants a best-effort column to
    place a new key at (a wrong guess there is caught by the pre-write
    guard), but *ownership* testing wants certainty - a guessed column could
    bless a look-alike line inside quoted scalar content, which is exactly
    the wrong-claim edit this check exists to prevent. So: an inline first
    key on the dash line pins the column; else the first content line after
    the dash does; else the column is unknowable and the item owns nothing.
    Mirrors confirm.py - KEEP IN SYNC.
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
    column (`_own_key_indent`). Matching on shape alone edited the first item
    whose quoted evidence mentioned the target id - a wrong refusal here (the
    status guard caught it), a wrong WRITE in confirm.py's twin.
    Mirrors confirm.py - KEEP IN SYNC.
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


def _edit_drift(text: str, new_text: str, claim_id: str, *,
                set_keys: set[str], cleared: tuple[str, ...]) -> str | None:
    """What an edit changed beyond what it was asked to, or None (#273 review).

    `claims_edit_problem` proves the rewritten block still parses and still
    holds the claim once; it cannot see a line edit that quietly dropped a
    sibling key, left a cleared field behind, or bled into the next claim.
    This compares the parsed claims: in the target, every `cleared` key must
    be gone and every key outside `set_keys` must read exactly as before;
    every other claim must parse equal, in the same order. Returns a short
    phrase for the refusal ("leave notes on the claim", ...), else None."""
    before = claims_in_text(text)
    after = claims_in_text(new_text)
    if before is None or after is None or len(before) != len(after):
        return 'change how many claims the block holds'
    target = normalize_id(claim_id)

    def is_target(c: object) -> bool:
        return (isinstance(c, dict) and c.get('id') is not None
                and normalize_id(str(c['id'])) == target)

    for old, new in zip(before, after):
        if is_target(old) != is_target(new):
            return 'move the claim within the block'
        if not is_target(old):
            if old != new:
                return 'also change another claim in this record'
            continue
        for key in cleared:
            if key in new:
                return f'leave {key} on the claim'
        for key in set(old) | set(new):
            if key in set_keys or key in cleared:
                continue
            if (key in old) != (key in new) or old.get(key) != new.get(key):
                return f'also change its {key}'
    return None


def _quote_still_open(text: str, quote: str) -> bool:
    """Is a YAML quoted scalar that is open at the start of `text` still open
    at its end? `--clear` (#273) needs this to know which lines a multi-line
    `"..."` or `'...'` value owns: inside the quotes a line starting with
    `#` is text, not a comment. Double quotes escape with a backslash;
    single quotes escape a quote by doubling it (`''`)."""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == '\\':
            i += 2
            continue
        if ch == quote:
            if quote == "'" and text[i + 1:i + 2] == "'":
                i += 2
                continue
            return False
        i += 1
    return True


def _reviewed_by_problem(name: str) -> str | None:
    """Why `--reviewed-by NAME` cannot be written, or None when it can.

    It is one plain value on one line of the claim (SPEC §8.4 - `human`, or a
    researcher's name), so a blank name or one spanning lines is refused
    rather than written as something nobody could read back.
    """
    cleaned = name.strip()
    if not cleaned:
        return ('--reviewed-by needs a name, e.g. --reviewed-by "Ruth Cole" - or leave it '
                'out to record the decision as "human".')
    if '\n' in cleaned or '\r' in cleaned:
        return ('--reviewed-by must be a single line - just the reviewer\'s name, '
                'e.g. --reviewed-by "Ruth Cole".')
    return None


def _apply_claim_review(
    text: str,
    claim_id: str,
    *,
    status: str | None = None,
    reviewed: str | None = None,
    reviewed_by: str | None = None,
    value: str | None = None,
    date: str | None = None,
    type_: str | None = None,
    place: str | None = None,
    place_text: str | None = None,
    persons: list[str] | None = None,
    roles: RoleMap | None = None,
    confidence: str | None = None,
    information: str | None = None,
    evidence: str | None = None,
    anchor: str | None = None,
    notes: str | None = None,
    clear: tuple[str, ...] = (),
    person_names: dict[str, str] | None = None,
    find: Callable[[str], str | None] = lambda name: None,
    left_out: list[tuple[str, str]] | None = None,
) -> tuple[str, bool]:
    """Surgically set any of status/reviewed/value/date/type/place/persons/roles/
    confidence/information/evidence/anchor/notes on one claim, and remove the
    key lines named in `clear`.

    Only the claim whose `id:` matches `claim_id` (case-insensitive) inside the
    `## Claims` fenced YAML block is touched; every other line - sibling claims,
    key order, comments - is preserved. Returns `(new_text, changed)`; `changed`
    is False when the block or the claim isn't found (the caller reports a clean
    not-found rather than guessing).

    `status` is optional (2026-07 compatibility change): the caller (`run_claim`)
    guarantees at least one field is being set, but that field need not be
    status any more - a plain field correction is legal on its own. When
    `status` is None the existing `status:` line is located read-only, purely
    to anchor where any NEW keys land (a claim always has one; 0, the item's
    own first line, is the safe fallback if it somehow does not). `reviewed`
    is only ever passed together with `status` - the caller enforces that, so
    this function does not need to. `reviewed_by` (SPEC §8.4, who made the
    decision) rides with it and lands on the line right after `reviewed:`.

    `place`/`place_text` are independent keys (SPEC §15: the normalized link
    and the source-as-written wording legally coexist - elevation backfills
    `place:` while never altering `place_text:`), so each argument sets only
    its own key and never removes the other. `persons` REPLACES the whole
    `persons:` list (not append) - the caller pre-validates every P-id
    resolves to a record. A comment beside or above someone who stays on the
    list stays with them, also when the old list has them by name alone
    (`find` gives the p-id a name means); one written about someone taken off
    goes with them, and `left_out` collects each as `(who, comment)` so the
    caller can say what went. `roles` replaces the whole `roles:` map the same
    way; a comment written beside or under it is kept.

    Edits land at the item's OWN key column, derived from its lines
    (`claim_item_key_indent`): a claim legally written `-   value: farmer` keeps
    its keys at column 4, and writing at the conventional column 2 there would
    break the whole block's YAML. The caller re-parses the result before any
    write (`claims_edit_problem`), so a rewrite this function gets wrong is
    refused rather than saved.

    The claim is located by its OWN `id:` key line (`_own_id_key_line`), never
    by an id merely mentioned in its text - a block scalar quoting an
    `id: C-...` line used to draw the edit onto the quoting claim instead.

    Raises `_ClaimEditRefused` when an edit can't be made without risking
    corruption: `--value` against a multi-line block scalar (`value: >` /
    `value: |`), which a human edits by hand, and the belt-and-braces case
    where the located entry does not read back as the target claim when the
    block is parsed. `--notes` does NOT share `--value`'s block-scalar
    refusal (SPEC §8.4's own illustrative claim uses `notes: >` and a human
    correcting notes through this flag is the issue #50 use case) - the
    generic `set_scalar`/`_value_span_end` machinery below already replaces a
    key's FULL span, block-scalar continuation included, so no separate
    corruption guard is needed for it.

    `clear` (#273) names optional keys to REMOVE: the key line and its whole
    value (read the way YAML reads it - see `remove_key`) go, and every line
    outside that value stays as written. The caller (`run_claim`) has
    already limited it to CLEARABLE_CLAIM_FIELDS, refused a key that is both
    set and cleared, and passes only keys the parsed claim actually carries
    (a field the claim lacks is reported there, not here). So every key in
    `clear` must be found: one that is not (a quoted key, a space before the
    colon) raises `_ClaimEditRefused` rather than being skipped. Removal
    runs before any key is set, so no line index this function computes
    afterwards can go stale.

    A key this call sets or clears that the claim lists TWICE is refused
    too (`_ClaimEditRefused`): YAML keeps the last copy, so editing the
    first line would report success while the claim still reads the same.
    """
    target = normalize_id(claim_id)
    lines = text.splitlines()

    # 1. Locate the `## Claims` fenced YAML block.
    heading = None
    for i, ln in enumerate(lines):
        if re.match(r'^##\s+Claims\b', ln):
            heading = i
            break
    if heading is None:
        return text, False

    open_fence = None
    for i in range(heading + 1, len(lines)):
        if lines[i].strip() == '```yaml':
            open_fence = i
            break
        if lines[i].startswith('## '):  # next section before any fence
            return text, False
    if open_fence is None:
        return text, False

    close_fence = None
    for i in range(open_fence + 1, len(lines)):
        if lines[i].strip() == '```':
            close_fence = i
            break
    if close_fence is None:
        return text, False

    content_start, content_end = open_fence + 1, close_fence

    # 2. Split the block into top-level claim items (dashes at the base indent).
    dash_lines = [
        i for i in range(content_start, content_end)
        if re.match(r'^(\s*)-\s', lines[i])
    ]
    if not dash_lines:
        return text, False
    base_indent = re.match(r'^(\s*)-', lines[dash_lines[0]]).group(1)
    item_starts = [
        i for i in dash_lines
        if re.match(r'^' + re.escape(base_indent) + r'-\s', lines[i])
    ]
    bounds = item_starts + [content_end]

    target_span = None
    span_index = None
    for k, start in enumerate(item_starts):
        end = bounds[k + 1]
        own = _own_id_key_line(lines, start, end, base_indent)
        if own is not None and normalize_id(own[1]) == target:
            target_span = (start, end)
            span_index = k
            break
    if target_span is None:
        return text, False

    # Belt and braces: the k-th top-level dash is the k-th parsed list item,
    # so the parsed item's `id` must equal the target. A mismatch means the
    # line-level read and YAML disagree about which claim this is - the edit
    # has no safe landing place, so refuse rather than touch the wrong claim.
    try:
        parsed_items = safe_load_yaml('\n'.join(lines[content_start:content_end]))
    except yaml.YAMLError:
        parsed_items = None
    aligned = (
        isinstance(parsed_items, list) and len(parsed_items) == len(item_starts)
        and isinstance(parsed_items[span_index], dict)
        and normalize_id(str(parsed_items[span_index].get('id') or '')) == target
    )
    if not aligned:
        raise _ClaimEditRefused(
            f'the entry carrying the id line for {fmt_id_display(target)} does not '
            'read back as that claim when the block is parsed, so the edit has no '
            'safe landing place. Open the file, make the change by hand under '
            '## Claims, then run `fha lint` to check it.'
        )

    start, end = target_span
    item = lines[start:end]
    # The item's real key column comes from its own lines, never from a fixed
    # base_indent+2 assumption - see claim_item_key_indent for the why. The
    # dash prefix mirrors it so a first-key rewrite keeps the item's column.
    key_indent = claim_item_key_indent(item, base_indent)
    dash_prefix = base_indent + '-' + ' ' * max(1, len(key_indent) - len(base_indent) - 1)

    def find_key(key: str) -> tuple[int | None, str | None, str | None]:
        """Return (index, kind, raw-value) of a top-level item key, or (None, …)."""
        dash_re = re.compile(r'^' + re.escape(base_indent) + r'-\s+' + re.escape(key) + r':\s*(.*)$')
        key_re = re.compile(r'^' + re.escape(key_indent) + re.escape(key) + r':\s*(.*)$')
        for idx, ln in enumerate(item):
            m = dash_re.match(ln)
            if m:
                return idx, 'dash', m.group(1)
            m = key_re.match(ln)
            if m:
                return idx, 'key', m.group(1)
        return None, None, None

    def _value_span_end(idx: int) -> int:
        """Return the exclusive end of the block owned by the key at `item[idx]`:
        every following line up to (not including) the next sibling key written
        at this item's own `key_indent`, or the item's end.

        A flow-style `key: value` line has no continuation, so this only ever
        advances past a genuine block-style value a human wrote by hand - most
        commonly a `persons:` (or any other) key followed by an indented `- …`
        list. Without this, replacing such a key with a flow-style rewrite
        (`set_scalar`) or deleting it (`remove_key`) touched only the header
        line and left its orphaned continuation lines behind, corrupting the
        item's YAML - a block-style `persons:` list rewritten by `--persons`
        used to leave its old `- P-…` lines stranded under the new inline
        list, and the pre-write guard then refused the whole edit. The dashes
        of such a list may stand level with their key, which YAML reads the
        same; a comment level with it is inside the list only when another
        dash follows."""
        level_re = re.compile(r'^' + re.escape(key_indent) + r'\S')
        dash_re = re.compile(r'^' + re.escape(key_indent) + r'-(\s|$)')
        j = idx + 1
        while j < len(item):
            if level_re.match(item[j]) and not dash_re.match(item[j]):
                after = next((ln for ln in item[j:]
                              if ln.strip() and not ln.strip().startswith('#')), '')
                if not dash_re.match(after):
                    break
            j += 1
        return j

    def remove_key(key: str) -> None:
        """Delete one top-level key of the item, value span and all (#273).

        Only the key line and its real value lines go, read the way YAML
        reads them:
          - a `>`/`|` block scalar owns the lines at or past its content
            indent (from an indentation indicator like `|2`, else from its
            first non-blank line) - a `#` line there is text, not a comment,
            but a shallower `#` line is a real comment and stays;
          - a quoted scalar left open on the key line owns the lines up to
            the one that closes it, whatever they start with;
          - any other value owns the following lines indented deeper than
            the key column that are not comments (a wrapped plain scalar, a
            block-style list).
        Everything after the last value line - blank separators, a comment
        at any column, the next key - is kept as written (PR #284 review).

        When the key is the item's first (it sits on the `- ` dash line),
        the dash moves to the next remaining key, past any blank or comment
        lines between them, so the item still parses as one list entry.

        A key the claim carries that is not found here (a quoted key
        `"notes": ...`, a space before the colon) is refused rather than
        skipped: skipping it reported "already done" for a field still on
        the claim."""
        idx, kind, raw = find_key(key)
        if idx is None:
            raise _ClaimEditRefused(
                f'the {key}: line of {fmt_id_display(target)} is written in a form '
                'this edit cannot safely remove (a quoted key, or a space before '
                'the colon). Open the record file, delete that line by hand under '
                '## Claims, then run `fha lint` to check it. Nothing was written.')
        value = (raw or '').strip()
        block = re.match(r'^[|>][+-]?([1-9])?[+-]?(\s|#|$)', value)
        content_indent = None
        if block and block.group(1):
            content_indent = len(key_indent) + int(block.group(1))
        open_quote = None
        if value[:1] in ('"', "'") and _quote_still_open(value[1:], value[0]):
            open_quote = value[0]
        beside_it = '' if open_quote else split_yaml_comment(value)[1]
        if beside_it and left_out is not None:
            left_out.append((f'{key}:', beside_it))

        def depth(ln: str) -> int:
            return len(ln) - len(ln.lstrip(' '))

        end = idx + 1
        j = idx + 1
        while j < len(item):
            ln = item[j]
            if open_quote is not None:
                end = j + 1
                if not _quote_still_open(ln, open_quote):
                    break
                j += 1
                continue
            if ln.strip() == '':
                j += 1
                continue
            if depth(ln) <= len(key_indent):
                break   # at or above the key column: not this value any more
            if block:
                if content_indent is None:
                    content_indent = depth(ln)
                if depth(ln) < content_indent:
                    break   # shallower than the text: a real comment, kept
                end = j + 1
            elif not ln.strip().startswith('#'):
                end = j + 1
            j += 1
        del item[idx:end]
        if kind == 'dash':
            for k in range(idx, len(item)):
                ln = item[k]
                if ln.strip() == '' or ln.strip().startswith('#'):
                    continue
                if ln.startswith(key_indent):
                    item[k] = dash_prefix + ln[len(key_indent):]
                break

    def set_scalar(key: str, value_text: str, insert_after: int) -> int:
        idx, kind, _ = find_key(key)
        if idx is not None:
            end = _value_span_end(idx)
            if kind == 'dash':
                item[idx:end] = [f'{dash_prefix}{key}: {value_text}']
            else:
                item[idx:end] = [f'{key_indent}{key}: {value_text}']
            return idx
        odd_form = re.compile(r'^\s*(?:-\s+)?(?:["\']' + re.escape(key)
                              + r'["\']\s*|' + re.escape(key) + r'\s+):')
        if key in parsed_items[span_index] and any(odd_form.match(ln) for ln in item):
            # The claim HAS this key, written on a line this edit does not
            # read (a quoted key `"notes": hi`, a space before the colon).
            # Inserting a new line would leave the key twice - YAML keeps the
            # last one, so nothing would fail, and the record would silently
            # hold two (#273 review). Refuse, like remove_key does. Any other
            # miss falls through to the insert and the pre-write guards.
            raise _ClaimEditRefused(
                f'the {key}: line of {fmt_id_display(target)} is written in a form '
                'this edit cannot safely change (a quoted key, or a space before '
                'the colon). Open the record file, fix that line by hand under '
                '## Claims, then run `fha lint` to check it. Nothing was written.')
        pos = insert_after + 1
        item.insert(pos, f'{key_indent}{key}: {value_text}')
        return pos

    # `place:` and `place_text:` are DIFFERENT facts - the normalized
    # registry link and the place as the source wrote it - and a claim
    # legally carries both (SPEC §15: elevation backfills `place:` per
    # claim while "`place_text` itself is never altered"). Each flag below
    # therefore touches ONLY its own key. This replaces the earlier
    # switch-removes-the-other behavior, which made any `--place` edit
    # (including the workbench's untouched-fields claim edit, P2 codex
    # finding, round 4, PR #31) silently erase the source's own wording.
    # The only deletion is `clear` below, and it runs FIRST, before any line
    # index is computed (the 2026-07 stale-anchor corruption came from
    # deleting AFTER anchors were fixed).
    touched = {k for k, v in (
        ('status', status), ('reviewed', reviewed), ('reviewed_by', reviewed_by),
        ('value', value), ('date', date),
        ('type', type_), ('place', place), ('place_text', place_text),
        ('persons', persons), ('roles', roles),
        ('confidence', confidence), ('information', information),
        ('evidence', evidence), ('anchor', anchor), ('notes', notes),
    ) if v is not None} | set(clear)
    own_key_re = re.compile(r'^(?:' + re.escape(base_indent) + r'-\s+|'
                            + re.escape(key_indent) + r')([A-Za-z_][\w-]*):')
    seen_keys: list[str] = []
    for ln in item:
        m = own_key_re.match(ln)
        if m:
            seen_keys.append(m.group(1))
    for key in sorted(touched):
        if seen_keys.count(key) > 1:
            raise _ClaimEditRefused(
                f'{fmt_id_display(target)} lists {key}: {seen_keys.count(key)} times, '
                'and YAML reads only the last one - so this edit cannot tell which '
                'line holds the value. Open the record file, keep one '
                f'{key}: line under ## Claims, then run `fha lint` and retry. '
                'Nothing was written.')

    for key in clear:
        remove_key(key)

    # 3. status (required on every valid claim). status is now OPTIONAL here
    # (2026-07 compat change: a field-only edit is legal on its own) - when
    # given, it is replaced in place as before; when not, the EXISTING status
    # line is located read-only, purely as the insert point other new keys
    # insert after (0, the item's own first line, is the safe fallback).
    #
    # NAMING NOTE: this "where does the next new key land" tracker is called
    # `insert_pos`, deliberately NOT `anchor` - SPEC §8.4 also names a real
    # claim FIELD `anchor:` (the position-in-source pointer, issue #50's
    # --anchor), and reusing the word for both would shadow one with the
    # other the moment both are in scope.
    if status is not None:
        status_idx = set_scalar('status', status, insert_after=0)
    else:
        found_status_idx, _found_kind, _ = find_key('status')
        status_idx = found_status_idx if found_status_idx is not None else 0

    insert_pos = status_idx
    if reviewed is not None:
        insert_pos = set_scalar('reviewed', reviewed, insert_after=status_idx)
    if reviewed_by is not None:
        insert_pos = set_scalar('reviewed_by', _yaml_inline(reviewed_by),
                                insert_after=insert_pos)
    if date is not None:
        date_idx, date_kind, _ = find_key('date')
        if date_idx is not None:
            set_scalar('date', yaml_edtf(date), insert_after=date_idx)
        else:
            insert_pos = set_scalar('date', yaml_edtf(date), insert_after=insert_pos)
    if value is not None:
        _, _, raw = find_key('value')
        if raw is not None and (raw == '' or raw[:1] in ('>', '|')):
            raise _ClaimEditRefused(
                f'{fmt_id_display(target)} has a multi-line block-scalar value; '
                'edit the value by hand to avoid corrupting it.'
            )
        set_scalar('value', _yaml_inline(value), insert_after=status_idx)
    if type_ is not None:
        type_idx, _type_kind, _ = find_key('type')
        if type_idx is not None:
            set_scalar('type', type_, insert_after=type_idx)
        else:
            insert_pos = set_scalar('type', type_, insert_after=insert_pos)
    if place is not None:
        # Any existing place_text: stays untouched (SPEC §15).
        place_idx, _place_kind, _ = find_key('place')
        if place_idx is not None:
            set_scalar('place', place, insert_after=place_idx)
        else:
            insert_pos = set_scalar('place', place, insert_after=insert_pos)
    if place_text is not None:
        # Any existing place: link stays untouched (SPEC §15).
        pt_idx, _pt_kind, _ = find_key('place_text')
        if pt_idx is not None:
            set_scalar('place_text', _yaml_inline(place_text), insert_after=pt_idx)
        else:
            insert_pos = set_scalar('place_text', _yaml_inline(place_text), insert_after=insert_pos)
    if persons is not None:
        # Written one person per line with the name beside the ID (SPEC
        # §8.7): the key line goes in through set_scalar (which replaces any
        # old flow or block value, continuation lines and all), then the
        # `- "[[p-…|Name]]"` lines are spliced in under it.
        persons_idx, _persons_kind, _ = find_key('persons')
        before_len = len(item)
        # What a person wrote on the old list is kept: a display name they
        # chose for an entry, the comment beside it, and any comment on a line
        # of its own above it.
        written: dict[str, tuple[str | None, str, list[str]]] = {}
        gone: list[tuple[str, list[str]]] = []
        head_comment = ''
        above: list[str] = []
        gap: list[str] = []
        if persons_idx is not None:
            old_lines = item[persons_idx:_value_span_end(persons_idx)]
            while len(old_lines) > 1 and not old_lines[-1].strip():
                gap.append(old_lines.pop())
            head_comment = split_yaml_comment(old_lines[0].partition(':')[2].strip())[1]
            staying = {normalize_id(p) for p in persons}
            for ln in old_lines[1:]:
                if ln.strip().startswith('#'):
                    above.append(ln.strip())
                    continue
                m = re.match(r'^\s*-\s+(.*)$', ln)
                raw, comment = split_yaml_comment(m.group(1) if m else ln.strip())
                try:
                    entry = yaml.safe_load(raw) if m else None
                except yaml.YAMLError:
                    entry = None
                if entry is None:
                    # A list written across lines in brackets: its comments
                    # stay, under the new one.
                    above += [comment] if comment else []
                    continue
                named = strip_link_wrapper(str(entry)) if not isinstance(entry, list) \
                    else strip_link_wrapper(yaml_list_link_text(entry))
                pid = normalize_id(named) if is_valid_id(named) else (find(named) or named)
                if pid in staying and pid not in written:
                    written[pid] = (written_link_display(entry), comment, above)
                elif comment or above:
                    gone.append((pid if is_valid_id(named) else named,
                                 [*above, *([comment] if comment else [])]))
                above = []
        if persons_idx is not None:
            key_pos = set_scalar('persons', '', insert_after=persons_idx)
        else:
            key_pos = set_scalar('persons', '', insert_after=insert_pos)
        item[key_pos] = item[key_pos].rstrip() + (f'  {head_comment}' if head_comment else '')
        child = ' ' * (len(key_indent) + 2)
        entries = []
        for p in persons:
            pid = normalize_id(p)
            display, comment, own_lines = written.get(pid, (None, '', []))
            record_name = (person_names or {}).get(pid)
            entries += [child + ln for ln in own_lines]
            entries.append(f'{child}- {yaml_link_item(p, display or record_name)}'
                           + (f'  {comment}' if comment else ''))
        entries += [child + ln for ln in above] + gap
        if left_out is not None:
            left_out += [(pid, comment) for pid, comments in gone for comment in comments]
        item[key_pos + 1:key_pos + 1] = entries
        if persons_idx is not None:
            # The list can grow or shrink against what it replaced: any
            # insert_pos already past this key shifts by the same amount.
            delta = len(item) - before_len
            if delta and insert_pos > persons_idx:
                insert_pos += delta
        else:
            insert_pos = key_pos + len(entries)
    if roles is not None:
        before_len = len(item)
        roles_idx, _roles_kind, _ = find_key('roles')
        # Comments he wrote on the old map: one beside a part (or beside
        # `roles:` itself) stays there, any other goes on its own line under it.
        head_comment = ''
        beside: dict[str, str] = {}
        loose: list[str] = []
        blanks: list[str] = []
        if roles_idx is not None:
            old = item[roles_idx:_value_span_end(roles_idx)]
            while len(old) > 1 and not old[-1].strip():
                blanks.append(old.pop())
            word = ''
            for ln in old:
                bare = ln.strip()
                body, comment = split_yaml_comment(bare)
                m = re.match(r'^([^\s:\[{-][^:]*):', body)
                if ln is not old[0] and m:
                    word = clean_role_word(m.group(1)).lower()
                if comment and ln is old[0]:
                    head_comment = comment
                elif comment and body and word in roles and word not in beside:
                    beside[word] = comment
                elif comment:
                    loose.append(comment)
            key_pos = set_scalar('roles', '', insert_after=roles_idx)
        else:
            persons_idx, _persons_kind, _ = find_key('persons')
            at = insert_pos
            if persons_idx is not None:
                at = _value_span_end(persons_idx) - 1
                while at > persons_idx and not item[at].strip():
                    at -= 1
            key_pos = set_scalar('roles', '', insert_after=at)
        item[key_pos] = item[key_pos].rstrip() + (f'  {head_comment}' if head_comment else '')
        child = ' ' * (len(key_indent) + 2)
        # roles: values are bare p-ids (SPEC §8.7).
        body_lines = [
            f'{child}{word}: [{", ".join(fmt_id_display(p) for p in ids)}]'
            + (f'  {beside[word]}' if word in beside else '')
            for word, ids in roles.items()]
        item[key_pos + 1:key_pos + 1] = body_lines + [child + c for c in loose] + blanks
        delta = len(item) - before_len
        if insert_pos >= key_pos:
            insert_pos += delta
    if confidence is not None:
        conf_idx, _conf_kind, _ = find_key('confidence')
        if conf_idx is not None:
            set_scalar('confidence', confidence, insert_after=conf_idx)
        else:
            insert_pos = set_scalar('confidence', confidence, insert_after=insert_pos)
    if information is not None:
        info_idx, _info_kind, _ = find_key('information')
        if info_idx is not None:
            set_scalar('information', information, insert_after=info_idx)
        else:
            insert_pos = set_scalar('information', information, insert_after=insert_pos)
    if evidence is not None:
        evid_idx, _evid_kind, _ = find_key('evidence')
        if evid_idx is not None:
            set_scalar('evidence', evidence, insert_after=evid_idx)
        else:
            insert_pos = set_scalar('evidence', evidence, insert_after=insert_pos)
    if anchor is not None:
        anc_idx, _anc_kind, _ = find_key('anchor')
        if anc_idx is not None:
            set_scalar('anchor', _yaml_inline(anchor), insert_after=anc_idx)
        else:
            insert_pos = set_scalar('anchor', _yaml_inline(anchor), insert_after=insert_pos)
    if notes is not None:
        notes_idx, _notes_kind, _ = find_key('notes')
        if notes_idx is not None:
            before_len = len(item)
            set_scalar('notes', _yaml_inline(notes), insert_after=notes_idx)
            # Same block-collapse accounting as persons: above - a multi-line
            # `notes: >`/`notes: |` block scalar collapses to one flow-quoted
            # line, so any insert_pos already pointing past it must shift.
            delta = len(item) - before_len
            if delta and insert_pos > notes_idx:
                insert_pos += delta
        else:
            insert_pos = set_scalar('notes', _yaml_inline(notes), insert_after=insert_pos)

    new_lines = lines[:start] + item + lines[end:]
    trailing_nl = '\n' if text.endswith('\n') else ''
    return '\n'.join(new_lines) + trailing_nl, True


# Thin alias: the quoting rule itself lives in `_lib.yaml_inline` (shared by
# every surgical claim/frontmatter writer - see its docstring for the why).
# Kept as a module-level name here so existing call sites in this file (and
# any test importing `claim._yaml_inline`) do not need to change.
_yaml_inline = yaml_inline


def _echo_field_lines(**fields: str | None) -> list[str]:
    """Issue #54: one 'field: value' line per non-None free-text/vocabulary
    field, for the live-write success message.

    `--date`/`--type`/`--place`/`--persons`/`--confidence`/`--information`/
    `--evidence` already echo their new value INLINE in the one-line summary
    (`date -> 1880`, `persons -> [P-a, P-b]`, `information -> primary`, …) -
    closed-vocabulary or already-short values, so the summary line is
    legible either way - and are not repeated here. This covers the fields
    that used to say only "value updated"/"place_text updated" - identical
    whether the write landed correctly or a wrapper (a shell that ate a
    quote, a CI runner, an MCP bridge) mangled the argument first - plus the
    two new free-text SPEC §8.4 fields from issue #50 (`anchor`/`notes`),
    which would otherwise ship with the exact same blind spot on day one.
    Order is the caller's (`**fields` preserves insertion order in Python
    3.7+), so both call sites control which field prints first."""
    return [f'  {name}: {value}' for name, value in fields.items() if value is not None]


# ── Accepting a death: the person is no longer living (#246) ──────────────────

def _pronouns(meta: dict) -> tuple[str, str]:
    """(she, her) / (he, him) / (they, them), from `gender:`, else `sex:`
    (SPEC A.7, `_lib.person_pronouns`), so one plain line reads "she stays
    out", never "her stays out"."""
    return person_pronouns(meta)


def _stays_out(meta: dict) -> str:
    """"she stays out" / "they stay out" - of shared exports and the site."""
    subject, _obj = _pronouns(meta)
    return f'{subject} {"stay" if subject == "they" else "stays"} out'


def _effective_claim(claim: dict, *, claim_type: str | None = None,
                     persons: list[str] | None = None) -> dict:
    """The claim as it reads once this edit lands: the accept, plus any
    `--type`/`--persons` correction given in the same command, so
    `fha claim C-x --type death --status accepted` is judged as the death
    claim it has just become."""
    out = dict(claim)
    out['status'] = 'accepted'
    if claim_type is not None:
        out['type'] = claim_type
    if persons is not None:
        out['persons'] = list(persons)
    return out


def _claim_label(claim: dict) -> str:
    raw = str(claim.get('id') or '').strip()
    return fmt_id_display(normalize_id(raw)) if is_valid_id(raw) else 'this claim'


def _death_reading_of(claim: dict) -> tuple[str, DeceasedReading] | None:
    """(type, reading) for a non-negated death/burial claim, else None.

    Read with `_lib.claim_death_reading` and no alias map: this tool works
    without the index, so any name link in `persons:`/`roles:` makes the
    reading `unsure` rather than letting the person it names drop out."""
    ctype = str(claim.get('type') or '').strip().lower()
    if ctype not in DEATH_CLAIM_TYPES:
        return None
    if str(claim.get('negated')).strip().lower() == 'true':
        return None   # a confirmed absence of a death says nobody died
    return ctype, claim_death_reading(claim)


_EVENT_WORDS = {'birth': 'BIRTH', 'baptism': 'BAPTISM', 'death': 'DEATH',
                'burial': 'BURIAL', 'marriage': 'MARRIAGE', 'divorce': 'DIVORCE'}


def _event_subjects(claim: dict) -> tuple[str, list[str]] | None:
    """(type, the people the event is about) for an event claim, else None.
    One person and no roles: that person. Several: whoever carries the
    event's subject role (`vital_subjects`)."""
    ctype = str(claim.get('type') or '').strip().lower()
    if ctype not in VITAL_SUBJECT_ROLES:
        return None
    pairs = resolve_claim_persons_with_roles(claim, None)
    subjects = vital_subjects(ctype, pairs)
    if subjects is None:
        subjects = list(roles_by_person(pairs))
    return ctype, list(subjects)


def _accept_question(archive_root: Path, claim: dict, lead: str, offer: Offer,
                     find: Callable[[str], str | None], *, confirm_deceased: bool = False) -> _Ask | None:
    """Why this claim must not be accepted as it stands, or None (SPEC §8.3).
    `lead` begins the refusal ("c-… was not accepted").

    Accepting is the moment a record becomes fact, so it is where a record
    put on the wrong person is stopped: a son's death read as his father's, a
    living person recorded as dead. Two refusals, each with its way out:
      - an event claim naming several people that does not say whose event
        it is (`event_role_gaps`) - `offer` gives the exact line that says it
        and accepts;
      - a death or burial whose deceased is marked `living: true`
        (`_living_question`), until `--confirm-deceased` answers it."""
    ctype = str(claim.get('type') or '').strip().lower()
    gaps = event_role_gaps(ctype, resolve_claim_persons_with_roles(claim, None))
    if gaps is not None and (gaps[0] or not gaps[1]):
        unroled, _has = gaps
        who = (f'gives no part to {", ".join(fmt_id_display(p) for p in unroled)}'
               if unroled else f'names no one as the {VITAL_SUBJECT_ROLES[ctype]}')
        more, ways, roles = _who_is_who(archive_root, ctype, _claim_people(claim)[0],
                                        _written_roles(claim, find), offer)
        why = (f'{lead}: it names several people but {who}, so it does not say whose '
               f'{ctype} it is. That is how a record ends up on the wrong person. '
               'Nothing was written.')
        return _Ask(why + more, ways, roles=roles, page=why)
    return None if confirm_deceased else _living_question(archive_root, claim, lead, offer, find)


def _living_question(archive_root: Path, claim: dict, lead: str, offer: Offer,
                     find: Callable[[str], str | None], before: dict | None = None) -> _Ask | None:
    """The refusal of a death or burial that would be a fact about someone
    marked `living: true`, or None. The human has to check that the record
    really is their death and say so (`--confirm-deceased`), which also marks
    them as no longer living; if it is not, the record is about someone else.

    Asked when a claim is accepted, and when one that stays accepted is
    corrected onto somebody else; then `before` is how it read, and nobody it
    already recorded as dead is asked about again."""
    found = _death_subjects(claim)
    known = _death_subjects(before) if before else []
    stated = set(claim_death_reading(claim).named) if found else set()
    ctype = str(claim.get('type') or '').strip().lower()
    living: dict[str, str] = {}                 # p-id -> name, everyone one yes would mark
    for pid in found:
        _path, meta = _read_person(archive_root, pid)
        if pid not in known and meta and normalize_living(meta.get('living')) == 'true':
            living[pid] = str(meta.get('name') or '').strip() or fmt_id_display(pid)
    if not living:
        return None
    one = len(living) == 1
    names = _and(list(living.values()))
    of_whom = _and([f'of {name} ({fmt_id_display(pid)})' for pid, name in living.items()])
    event = f'the {ctype.upper()} {of_whom}, who {"is" if one else "are"} marked as living'
    roles = _written_roles(claim, find)
    said = f'it records {event}.'
    unstated = [pid for pid in living if pid not in stated]
    if unstated:
        # --confirm-deceased marks only a person the claim names `deceased:`,
        # so for anyone it only reads as the deceased the command says that too.
        said = f'the archive reads it as {event}, because {death_reading_why(claim, unstated[0])}.'
        roles['deceased'] = [*(pid for pid in living if pid in stated), *unstated]
    ways = offer(roles if unstated else None, confirm=True, when=(
        f'If you have checked that it really is the {ctype} of {names}, this records it '
        f'and marks {"them" if one else "each of them"} as no longer living:'))
    people, by_name = _claim_people(claim)
    if not by_name:
        def swapped(ids: list[str]) -> list[str]:
            return ['p-…' if p in living else p for p in ids]
        ways += offer({word: swapped(ids) for word, ids in roles.items()} or None,
                      people=swapped(people), when=(
            f'If it is about someone else, put them in place of {names} (p-… stands '
            'for their p-id):'))
    # A yes marks only someone named as the deceased; for anyone read as
    # the deceased some other way, who died has to be said as well.
    return _Ask(f'{lead}: {said} Nothing was written.', ways, living=True, tick=not unstated,
                roles=roles if unstated else {})


def _death_subjects(claim: dict) -> list[str]:
    """Who a death or burial claim is read as the death of; nobody for any
    other claim, or for one that says a searched-for death did not happen."""
    found = _event_subjects(claim)
    if (not found or found[0] not in DEATH_CLAIM_TYPES
            or str(claim.get('negated')).strip().lower() == 'true'):
        return []
    return found[1]


def _event_reading_line(archive_root: Path, claim: dict, *,
                        dry_run: bool = False) -> str | None:
    """'c-… records the DEATH of Thomas Edward Hartley (p-…).' - said on every
    accept of an event claim, and whenever who is on an accepted one changes,
    so whoever types it reads in plain words whose event is now a fact."""
    found = _event_subjects(claim)
    if not found or not found[1]:
        return None
    ctype, pids = found
    names = []
    for pid in pids:
        _path, meta = _read_person(archive_root, pid)
        name = str((meta or {}).get('name') or '').strip()
        names.append(f'{name} ({fmt_id_display(pid)})' if name else fmt_id_display(pid))
    who = " and ".join(names)
    lead = f'[dry-run] {_claim_label(claim)} would record' if dry_run else \
        f'{_claim_label(claim)} records'
    if str(claim.get('negated')).strip().lower() == 'true':
        return (f'{lead} that there was NO {_EVENT_WORDS[ctype]} '
                f'of {who} (a searched-for absence).')
    return f'{lead} the {_EVENT_WORDS[ctype]} of {who}.'


def _say_whose_event(archive_root: Path, result: Result, claim: dict, *,
                     dry_run: bool = False, new: bool = False) -> None:
    """Print `_event_reading_line`, or that the claim names several people
    and does not say whose birth, death or marriage it is. `new` for the
    preview of a claim that does not exist yet (`_role_command`)."""
    said = _event_reading_line(archive_root, claim, dry_run=dry_run)
    found = _event_subjects(claim)
    if said is None and found and len(_claim_people(claim)[0]) > 1:
        said = (f'{"[dry-run] " if dry_run else ""}{_claim_label(claim)} names several people and '
                f'does not say whose {found[0]} it is. Say who is who with '
                f'{_role_command(None if new else _claim_label(claim))}.')
    if said:
        result.add('info', said)


def _read_person(archive_root: Path, pid: str) -> tuple[Path | None, dict | None]:
    path = find_person_record_path(archive_root, pid)
    if path is None:
        return None, None
    try:
        return path, parse_frontmatter_strict(read_text_exact(path))
    except (OSError, UnicodeDecodeError):
        return path, None


# The living values an accepted death may change to false: unknown, or no
# value at all. Never true (someone recorded them as alive) or anything odd.
_MARKABLE_LIVING: tuple[str | None, ...] = (None, '', 'unknown')


def _mark_deceased_not_living(
    archive_root: Path, result: Result, claims: list[dict], *,
    dry_run: bool = False, keep_living: bool = False, confirm_deceased: bool = False,
    spared: Iterable[str] = (),
) -> None:
    """After the human accepts death/burial claims, mark who died as no longer living.

    WHY: a person whose death the archive has accepted (a death certificate,
    a grave, an obituary) but whose `living:` still reads `unknown` is
    treated as living (SPEC §19), so every shared export and the site leave
    them out, and nothing said so. One real archive had 27 such people
    (#246). Accepting the claim is the human's decision that the person
    died; recording that is part of the same decision.

    The ONE accept-side helper: `run_claim` (one claim), `run_claim_batch`
    (after its records are written, from the claims as written) and
    `run_claim_new` (minting an accepted claim) all call it, and `fha serve`
    reaches all three, so every way a human accepts a death behaves the same.
    Callers pass only claims that THIS command moved into `accepted`: a claim
    that was already accepted never changes anyone (#250 review - otherwise a
    rerun undid an earlier `--keep-living`); lint W136 still reports a
    leftover. The one exception is an accepted death corrected onto somebody
    else with `--confirm-deceased`: that is his decision about the person it now
    names. `spared` are the people it already named, who are left as they are.

    Who counts is `_lib.claim_death_reading` - the rule lint W136 reads: only
    a person the claim names `deceased:`, or the one person on a claim whose
    raw `roles:` is empty. The decision is per PERSON across every claim given:
    one claim naming them is enough, whatever order the claims came in. Only a
    person whose flag reads `unknown` (or is missing) is changed:
      - `living: false` already: nothing to do, and nothing said;
      - `living: true`: a person someone deliberately recorded as alive. A
        conflict, never overwritten - the warning names both ways out;
      - several people and no roles, a death read only by elimination, or a
        claim naming someone it cannot place on its own `persons:` list (a
        `roles:` entry for a person missing from it, any name link): nobody
        is changed, and the warning says what to check. The last kind never
        names a person to mark - the person it would name may be the widow;
      - a negated claim (SPEC §8.6, "we looked and this death did not
        happen") changes nobody.
    A merged record (SPEC §9 tombstone) is skipped, not followed: the claim
    should name the surviving record (lint W107), and the warning gives the
    `set-living` command for the survivor rather than guessing.

    `keep_living` (`--keep-living`) accepts without touching any flag.
    Messages go into `result`; a changed person record lands in
    `result.changed`, and `data['marked_not_living']` lists who was (or,
    under `dry_run`, would be) marked, so `fha serve` knows to rebuild the
    person rows too. The claim's own accept has already succeeded, so only a
    record that could not be written changes the exit code (1), and the warning
    gives the command that finishes the job.
    """
    marked: list[str] = result.data.setdefault('marked_not_living', [])
    named_by: dict[str, tuple[str, str]] = {}    # pid -> (claim, type) naming them
    elim_by: dict[str, tuple[str, str]] = {}     # pid -> (claim, type), by elimination
    elim_why: dict[str, str] = {}                # pid -> why it reads as theirs
    for claim in claims:
        if str(claim.get('status') or '').strip().lower() != 'accepted':
            continue
        read = _death_reading_of(claim)
        if read is None:
            continue
        ctype, reading = read
        cid = _claim_label(claim)
        if reading.unsure:
            result.add('warning',
                       f'{cid} names someone it cannot match to one of its own people '
                       f'({", ".join(reading.unsure)}) - a role for someone missing from '
                       'its persons: list, or a name rather than an ID - so it '
                       'cannot be told for sure who died, and nobody was marked as no '
                       'longer living. Run `fha lint` to see what to fix on the claim, '
                       'then mark the person who died with `fha person set-living '
                       '<P-id> false`.')
            continue
        if reading.unscoped:
            shown = ', '.join(fmt_id_display(p) for p in reading.unscoped)
            result.add('warning',
                       f'{cid} names {len(reading.unscoped)} people ({shown}) and does not '
                       'say which of them died, so nobody was marked as no longer living. '
                       'Mark each person who died with `fha person set-living <P-id> '
                       'false`, or add `roles: {deceased: [<P-id>]}` to the claim so the '
                       'archive knows (`fha lint` W132 lists these).')
            continue
        for pid in reading.named:
            named_by.setdefault(pid, (cid, ctype))
        for pid in reading.by_elimination:
            elim_by.setdefault(pid, (cid, ctype))
            elim_why.setdefault(pid, death_reading_why(claim, pid))

    spared = set(spared)
    for pid in list(named_by) + [p for p in elim_by if p not in named_by]:
        if pid in spared:
            continue
        named = pid in named_by
        cid, ctype = named_by[pid] if named else elim_by[pid]
        shown_pid = fmt_id_display(pid)
        path, meta = _read_person(archive_root, pid)
        if path is None or meta is None:
            result.add('warning',
                       f'{cid} is a {ctype} record for {shown_pid}, but '
                       + ('no person record was found for that id'
                          if path is None else f'{path.name} could not be read')
                       + ', so nobody was marked as no longer living. Check the id '
                       f'with `fha find {shown_pid}`.')
            continue
        name = str(meta.get('name') or '').strip() or shown_pid
        _subject, them = _pronouns(meta)
        if is_merged_meta(meta):
            survivor = normalize_id(str(meta.get('merged_into') or ''))
            where = (f'`fha person set-living {fmt_id_display(survivor)} false`'
                     if survivor and is_valid_id(survivor)
                     else f'`fha person set-living <P-id> false` on the surviving '
                          f'record (find it with `fha find {shown_pid}`)')
            result.add('warning',
                       f'{name} ({shown_pid}) was merged into another record, so '
                       f'{cid} should name the surviving record instead (`fha lint` '
                       'lists it as W107). Nobody was marked as no longer living; '
                       f'if this is the same person, run {where}.')
            continue
        def _left_alone(found: str | None) -> None:
            """The flag reads something other than unknown: say so, write nothing."""
            if found == 'true':
                result.add('warning',
                           f'{name} ({shown_pid}) is marked as living, but you accepted '
                           f'{cid}, a {ctype} record for {them}. {name} was left marked '
                           f'as living, so {_stays_out(meta)} of shared exports and the '
                           f'site. If {name} has died, run `fha person set-living '
                           f'{shown_pid} false`; if not, this record may be about someone '
                           f'else - look at {cid} again.')
            elif found != 'false':
                result.add('warning',
                           f'{name} ({shown_pid}) has living: {found!r}, which is not one '
                           'of true, false or unknown, so it was left alone. If '
                           f'{name} has died, run `fha person set-living {shown_pid} false`.')

        living = normalize_living(meta.get('living'))
        # --confirm-deceased: the human checked that a living-marked person's
        # death record really is theirs, so `true` may change too.
        confirmed_true = confirm_deceased and living == 'true'
        if living not in _MARKABLE_LIVING and not confirmed_true:
            _left_alone(living)   # false: already recorded, nothing to say
            continue
        if not named:
            result.add('warning',
                       f'{cid} does not name anyone as `deceased:`; the archive reads '
                       f'{name} ({shown_pid}) as the one who died, because '
                       f'{elim_why[pid]}. {name} was left as not known to '
                       f'have died, so {_stays_out(meta)} of shared exports and the '
                       f'site. If {name} did die, run `fha person set-living '
                       f'{shown_pid} false` (or add `roles: {{deceased: [{shown_pid}]}}` '
                       'to the claim); if not, give them their part on the claim.')
            continue
        if keep_living:
            result.add('info',
                       f'{name} ({shown_pid}) was left as living: unknown '
                       f'(--keep-living), so {_stays_out(meta)} of shared exports and '
                       'the site.')
            continue
        # Compare-and-set: the writer re-reads the flag and changes it only
        # if it STILL reads unknown, so a `living: true` saved since the look
        # above is left alone and reported, never overwritten (#250 review).
        sub = set_person_living(archive_root, pid, 'false', dry_run=dry_run,
                                only_from=_MARKABLE_LIVING + (('true',) if confirmed_true else ()))
        status = sub.data.get('status')
        if status == 'conflict':
            _left_alone(sub.data.get('old'))
        elif status == 'dry-run':
            marked.append(shown_pid)
            result.add('info',
                       f'[dry-run] Would mark {name} as no longer living ({ctype} '
                       f'claim {cid}); shared exports and the site could then include '
                       f'{them}.')
        elif status == 'ok':
            marked.append(shown_pid)
            for changed in sub.changed:
                result.note_changed(changed)
            result.add('info',
                       f'{name} is now marked as no longer living ({ctype} claim '
                       f'{cid}); shared exports and the site may now include {them}.',
                       path=path)
        elif status != 'already':
            why = ' '.join(m.text for m in sub.messages if m.level in ('error', 'warning'))
            result.exit_code = max(result.exit_code, EXIT_WARNINGS)
            result.add('warning',
                       f'{cid} is accepted, but {name} could not be marked as no '
                       f'longer living: {why} {_finish_marking(shown_pid)}')


def _finish_marking(shown_pid: str) -> str:
    return f'This finishes it: `{fha_launcher()} person set-living {shown_pid} false`.'


def _say_still_unmarked(archive_root: Path, result: Result, claim: dict, confirmed: bool) -> None:
    """A death accepted again: who it names and is still not marked (their
    record was locked the first time), and the command. Nobody is marked here."""
    read = _death_reading_of(claim)
    for pid in read[1].named if read else ():
        _path, meta = _read_person(archive_root, pid)
        if meta and not is_merged_meta(meta) and normalize_living(meta.get('living')) in (
                _MARKABLE_LIVING + (('true',) if confirmed else ())):
            shown = fmt_id_display(pid)
            result.add('warning', f'{meta.get("name") or shown} ({shown}) is still not marked as '
                                  f'no longer living. {_finish_marking(shown)}')


def _warn_still_marked(
    archive_root: Path, result: Result,
    changes: list[tuple[dict, dict | None]], new_status: str | None, *,
    dry_run: bool = False,
) -> None:
    """An accepted death/burial claim that stops naming someone: say if they
    are still marked as no longer living.

    Accepting the claim may have marked the person as no longer living. Two
    later moves stop the claim saying they died, and neither undoes the flag
    (owner decision, #250 review): the flag may have been set by hand, or rest
    on another record, and quietly hiding someone again is its own surprise.
    So the change is said plainly instead - for each person the claim named
    as the deceased who now reads `living: false`, one warning naming the
    command that puts them back, `fha person set-living <P-id> unknown`:

      - the claim leaves `accepted` (rejected/disputed/superseded, or
        parked back at suggested): `changes` holds `(claim as it was, None)`;
      - the claim stays accepted but an edit stops naming them - `--persons`
        drops them, `--type` moves away from death/burial, or the claim now
        reads as negated: `changes` holds `(claim as it was, claim as edited)`.
        Somebody the edit newly names (Ada -> Mary) is NOT marked unless
        `--confirm-deceased` says she died: only a move into accepted marks
        anyone unasked, and lint W136 reports Mary.
    """
    seen: set[str] = set()
    for before, after in changes:
        read = _death_reading_of(before)
        if read is None:
            continue
        ctype, reading = read
        still: set[str] = set()
        if after is not None:
            now = _death_reading_of(after)
            still = set(now[1].named) if now is not None else set()
        cid = _claim_label(before)
        for pid in reading.named:
            if pid in seen or pid in still:
                continue
            seen.add(pid)
            _path, meta = _read_person(archive_root, pid)
            if meta is None or is_merged_meta(meta):
                continue
            if normalize_living(meta.get('living')) != 'false':
                continue
            name = str(meta.get('name') or '').strip() or fmt_id_display(pid)
            shown = fmt_id_display(pid)
            if after is None:
                moved = 'would no longer be' if dry_run else 'is no longer'
                lead = f'{cid} {moved} accepted (now {new_status}), but {name} ({shown})'
            else:
                moved = 'would no longer name' if dry_run else 'no longer names'
                subject = _pronouns(meta)[0]
                lead = (f'{cid} {moved} {name} ({shown}) as the one who died, but '
                        f'{subject}')
            verb = 'are' if lead.endswith(' they') else 'is'
            result.add('warning',
                       f'{lead} {verb} still marked as no longer living, so shared exports '
                       f'and the site still include {_pronouns(meta)[1]}. If this '
                       f'{ctype} record was the only reason, run '
                       f'`fha person set-living {shown} unknown`.')


# ── Applying a relationship claim to the person records (SPEC §9) ─────────────

# Moving a claim to one of these takes it out of every `relationships:` entry
# that cites it: the tie no longer rests on it.
_UNCITE_STATUSES = ('disputed', 'rejected', 'superseded')


# A YAML escape that could spell part of an id another way inside a
# double-quoted scalar: `\x63`, `c` (`\U…` once lowercased), or a
# backslash ending a line, which joins it to the next with no space.
_YAML_ID_ESCAPE = re.compile(r'\\(?:x|u|$)', re.M)


def _people_may_cite(archive_root: Path, claim_ids: list[str]) -> bool:
    """Whether any person file might list one of these claims under
    `relationships:`. Disputing a claim used to parse every person record in
    the archive (seconds on a large one) to find the few that cite it; a
    record that cites it holds the id in its frontmatter (the only part
    `_lib.read_person_records` reads), so a plain text search answers
    first. A file that cannot be searched, or whose frontmatter holds an
    escape that could spell an id another way, counts as a maybe."""
    for path in walk_files(Path(archive_root) / 'people', suffix='.md'):
        try:
            text = path.read_bytes().decode('utf-8', 'replace').lower()
        except OSError:
            return True
        # Lines split as the reader splits them (`newline=''`).
        lines = [line.rstrip('\r\n') for line in
                 io.StringIO(text.removeprefix('﻿'), newline='')]
        if not lines or lines[0] != '---':
            continue   # no frontmatter: read_person_records leaves it out
        end = next((i for i, line in enumerate(lines[1:], 1) if line == '---'), None)
        if end is None:
            continue   # never closed: left out too
        front = '\n'.join(lines[1:end])
        if _YAML_ID_ESCAPE.search(front) or any(cid in front for cid in claim_ids):
            return True
    return False


# The claim fields that say who is tied to whom. A change to any of them on an
# accepted claim can move a tie.
_TIE_FIELDS = ('type', 'subtype', 'negated', 'persons', 'roles')


def _apply_relationships(
    archive_root: Path, result: Result, *,
    accepted: list[dict] = (), uncited: list[str] = (),
    corrected: tuple[dict, dict] | None = None,
    sources: dict[str, str] | None = None, dry_run: bool = False,
) -> None:
    """Keep the person records' `relationships:` lists in step with the decision.

    WHY: accepting a relationship, marriage or birth claim settles a tie in
    the family tree, and a person record that lists its ties (an opted-in
    `relationships:` block, SPEC §9) is incomplete until it lists this one.
    Writing those entries by hand, on two records per claim, is exactly the
    YAML a hand edit gets wrong; lint W115 reports every one left out.

    `accepted` are claims this command moved INTO accepted (as written). Each
    entry such a claim owes (`_lib.claim_owed_relationship_entries`, the rule
    lint W115 reads) is written on a person whose record already has a
    `relationships:` list: an entry for the same tie gains the claim in its
    `claims:` list, otherwise a new entry citing it is added, and a guess
    (`status: hypothesis`) is never rewritten. A record with no list is left
    alone, because a list, once there, must hold every tie the person has.

    `uncited` are claim ids this command moved to disputed, rejected or
    superseded, or from accepted back to suggested: each is taken out of
    every `claims:` list that cites it, and no entry is ever removed; one
    left citing no evidence is named in a plain line for the owner, with the
    command that takes it away.

    `corrected` is `(the claim as it was, as written)`, for one that was and
    stays accepted: only the ties it made and does not make now leave the
    records (`_lib.plan_relationship_corrections`). One line says it is still
    accepted and whose records changed. A batch only sets a status, so it
    corrects none. Either way, a tie another accepted claim makes stays, citing
    that one.
    `sources` maps a claim id to its source, so an entry citing that source
    with `source:` counts as already applying the claim.

    Every edit is worked out and checked in memory before any person record
    is written, and `dry_run` prints the same lines a live run would. The
    claim's own change stands whatever happens to a person record: one that
    could not be written, read or edited is a warning and exit 1.
    `data['relationships_updated']` lists the people whose records changed
    (or would), so `fha serve` rebuilds the person rows. On a dry run
    `data['ties']` has every tie of the claims in words, with what happens to
    each person's record (`_lib.relationship_plan_ties`), for the workbench to
    show in its preview."""
    uncited = [normalize_id(c) for c in uncited]
    was, now = corrected or ({}, {})
    named = [*accepted, was, now]
    people, aliases, plan = {}, {}, {'edits': {}, 'problems': []}
    links = None
    if any(str(c.get('type') or '') in KIN_CLAIM_TYPES for c in named) or (
            (uncited or corrected) and _people_may_cite(
                archive_root, uncited or [normalize_id(str(now.get('id') or ''))])):
        people = read_person_records(archive_root)
        aliases = person_alias_map(people)
        # The entries name people and claims as links: in the file-name form
        # when fha.yaml says links: obsidian (SPEC §18).
        links = link_writer(archive_root, people=people)
        links.note_claim_sources(sources or {})
        naming = functools.partial(accepted_claims_naming, archive_root, alias_map=aliases,
                                   read_all=True, written=result.changed)
        if corrected:
            plan = plan_relationship_corrections(*corrected, people, aliases, naming=naming,
                                                 claim_sources=sources, links=links)
        elif accepted:
            plan = plan_relationship_entries(accepted, people, aliases, claim_sources=sources,
                                             links=links)
        else:
            plan = plan_relationship_removals(uncited, people, aliases, naming=naming)
        for pid in sorted({p for c in named for p in claim_person_pids(c, aliases)} - set(people)):
            path = find_person_record_path(archive_root, pid)
            if path is not None:
                plan['problems'].append(
                    f'{path.name} could not be read, so what it lists under relationships: was '
                    'not looked at. `fha lint` says what is wrong with it; once it reads, '
                    '`fha lint --fix-applied` adds the ties missing there.')
        # Somebody named by name, whose record cannot be read.
        nobody = {person_name_key(strip_link_wrapper(ref)) for c in (*accepted, now)
                  for ref in link_field_refs(c.get('persons'))
                  if resolve_typed_ref(ref, aliases, want='P') is None} - {''}
        for path in people.unread if nobody else ():
            if _person_frontmatter(path, nobody) is None:
                plan['problems'].append(
                    f'{path.name} could not be read, so any tie this claim makes to that person '
                    'was left out. `fha lint` says what is wrong with it; once it reads, '
                    '`fha lint --fix-applied` adds the tie.')
    failed: dict[Path, Exception] = {}
    for path, edit in plan['edits'].items():
        edit['after'] = convert_written_links(edit['before'], edit['after'], links)
        if dry_run:
            continue
        try:
            # Atomic: a failed write leaves the person record as it was.
            write_text_exact_atomic(path, reapply_newline(edit['after'], edit['before']))
        except (OSError, ValueError) as e:
            failed[path] = e
            continue
        result.note_changed(path)
    shown = dict(plan, edits={p: e for p, e in plan['edits'].items() if p not in failed})
    if dry_run:
        result.data['ties'] = relationship_plan_ties(
            plan, [*accepted, now] if corrected else accepted, people, aliases, claim_sources=sources)
    pids = [edit['pid'] for edit in shown['edits'].values()]
    result.data.setdefault('relationships_updated', []).extend(map(fmt_id_display, pids))
    if corrected and (pids or any(was.get(f) != now.get(f) for f in _TIE_FIELDS)):
        lead, still, were, one = (('[dry-run] ', 'would still be', 'would be', 'would be')
                                  if dry_run else ('', 'is still', 'were', 'was'))
        said = f'{lead}{_claim_label(now)} {still} accepted.'
        if pids:
            said += f' These person records {were} changed to match it: ' + ', '.join(
                str(people[p][1].get('name') or '').strip() or fmt_id_display(p) for p in pids) + '.'
        elif not result.data.get('marked_not_living'):      # that changed one, and has been said
            said += f' No person record {one} changed.'
        result.add('info', said)
    for level, line, path in relationship_plan_lines(shown, people, dry_run=dry_run):
        result.add(level, ('[dry-run] ' if dry_run else '') + line, path=path)
    for path, error in failed.items():
        result.add('warning',
                   f'{path.name} could not be written ({error}), so it was left as it was. Check '
                   'that it is not open in another program or set to read-only, then run `fha lint`, '
                   'which lists what is left to put right there (`fha lint --fix-applied` adds the '
                   'missing entries).', path=path)
    if failed or plan['problems']:
        result.exit_code = max(result.exit_code, EXIT_WARNINGS)


def _say_events_still_naming(
    archive_root: Path, result: Result, before: dict, after: dict, *, dry_run: bool = False,
) -> None:
    """Name each event record that lists this claim and still names someone
    the claim no longer does.

    An event (SPEC §15a) lists everyone who was there, and he may have put
    them there for his own reasons, so it is never changed from here: he is
    told, with the command that takes them off. Whose event it is
    (`subjects:`) has no command, so that part names the file. Somebody
    another claim of the same event names is there on that claim's word."""
    was, now = (set((_event_subjects(c) or ('', []))[1]) for c in (before, after))
    written = [set(map(str.lower, link_field_refs(c.get('persons')))) for c in (before, after)]
    if written[0] <= written[1] and was <= now:
        return   # nobody has left it, so there is no event to look for
    cid = normalize_id(str(after.get('id') or before.get('id') or ''))
    events = []
    for path in event_files(archive_root):
        try:
            if cid.encode('ascii') not in path.read_bytes().lower():
                continue
        except OSError:
            continue
        found = read_event(path)
        if found.readable and cid in {normalize_id(str(ref)) for ref in found.claims}:
            events.append(found)
    if not events:
        return
    people = read_person_records(archive_root)
    aliases = person_alias_map(people)
    left = set(claim_person_pids(before, aliases)) - set(claim_person_pids(after, aliases))
    for found in events:
        others = [normalize_id(str(ref)) for ref in found.claims]
        located = locate_claim_records(archive_root, [c for c in others if c != cid]) \
            if left or was - now else {}
        there = {p for _path, c in located.values() for p in claim_person_pids(c, aliases)}
        named = {field: [(pid, normalize_id(ref) if is_valid_id(ref) else pid)
                         for ref in map(str, getattr(found, field))
                         for pid in [resolve_typed_ref(ref, aliases, want='P')] if pid]
                 for field in ('people', 'subjects')}
        gone = [(p, ref) for p, ref in named['people'] if p in left - there]
        whose = [(p, ref) for p, ref in named['subjects'] if p in (left | (was - now)) - there]
        if not gone and not whose:
            continue
        who = ' and '.join(dict.fromkeys(
            str(people.get(p, ('', {}))[1].get('name') or '').strip() or fmt_id_display(p)
            for p, _ref in gone + whose))
        said = (f'The event {found.title or fmt_id_display(found.id)} '
                f'({fmt_id_display(found.id)}) lists this claim and still names {who}. '
                f'It {"would not be" if dry_run else "was not"} changed.')
        if whose:
            said += (' It says whose event it is under subjects:, which is corrected by hand in '
                     f'{found.path.relative_to(archive_root).as_posix()}.')
        if gone:
            said += (f' {"After that, this" if whose else "If that is wrong, this"} takes them '
                     f'off it: `{fha_launcher()} event remove {fmt_id_display(found.id)} --person '
                     f'{",".join(fmt_id_display(ref) for _p, ref in gone)}`')
        result.add('warning', ('[dry-run] ' if dry_run else '') + said, path=found.path)


# ── Top-level operation ───────────────────────────────────────────────────────

def _cannot_write(record_path: Path, error: OSError) -> str:
    """The one wording for a record write that failed, single claim or batch."""
    return f'cannot write {record_path}: {error}'


_NOT_UTF8 = ('is not saved as UTF-8 text - re-save it as UTF-8 (`fha lint` names '
             'such files as W128)')


def _changed_meanwhile(record_path: Path, now: bytes) -> str:
    """Why a batch left a record alone: someone else wrote it while it ran.

    `now` is the record's bytes as just re-read. When the other editor also
    saved it in another encoding (a Windows editor's cp1252, most often), the
    human is told that too, in the words the archive's other tools use for
    it, because the rerun would otherwise refuse the file for a reason he
    has not been shown.
    """
    message = (f'{record_path} was changed by something else (another program, or a '
               'second fha session) while this batch ran, so the batch did not write '
               'it - nothing in it was changed by this batch, and the other edit is kept.')
    try:
        now.decode('utf-8')
    except UnicodeDecodeError:
        message += f' It also {_NOT_UTF8} before you rerun.'
    return message


@listing_people_once()
def run_claim(
    archive_root: Path,
    *,
    claim_id: str,
    status: str | None = None,
    reviewed: str | None = None,
    reviewed_by: str | None = None,
    value: str | None = None,
    date: str | None = None,
    claim_type: str | None = None,
    place: str | None = None,
    place_text: str | None = None,
    persons: list[str] | None = None,
    roles: RoleMap | None = None,
    confidence: str | None = None,
    information: str | None = None,
    evidence: str | None = None,
    anchor: str | None = None,
    notes: str | None = None,
    clear: list[str] | tuple[str, ...] | None = None,
    dry_run: bool = False,
    keep_living: bool = False,
    confirm_deceased: bool = False,
    _record_hint: Path | None = None,
    _pending: dict[Path, tuple[str, str]] | None = None,
    _in_batch: bool = False,
    _claims_read: dict[str, tuple[dict, dict]] | None = None,
    _alongside: Iterable[dict] = (),
    _kin_index: tuple[sqlite3.Connection | None, bool] | None = None,
    _trial: Callable[[str], str | None] | None = None,
) -> Result:
    """Edit one claim (status move and/or field corrections); return a Result.

    `data` is {'status': 'ok'|'already-done'|'invalid-id'|'invalid-status'|
    'invalid-type'|'no-op'|'not-found'|'refused'|'failed', 'claim_id', 'before_status',
    'after_status', 'reviewed', 'source', 'source_id'}. `source` is the record
    path (kept for backward compat); `source_id` is the canonical `S-…` id of
    the holding source, the field a downstream reindexer (`fha serve`) reads to
    know which source to refresh. On a real write the source `.md` is
    listed in `changed`; `--dry-run` previews the YAML change (a unified diff
    in the messages) and writes nothing. Before any write (or preview) the
    rewritten block is re-parsed (`claims_edit_problem`); a rewrite that would
    corrupt the block is a `refused` failure with nothing written, never a
    saved corruption - and when the problem predates the edit (the claim id
    already appears twice in the file, lint E001) the refusal names that
    repair instead of blaming the edit.

    `status` is OPTIONAL (2026-07 compatibility change - see the module
    docstring): at least one of status/value/date/claim_type/place/
    place_text/persons/confidence/information/evidence/anchor/notes/clear
    must be given, or the call is a plain `no-op` refusal.

    `clear` (#273) lists optional fields to REMOVE from the claim (one of
    CLEARABLE_CLAIM_FIELDS; `place-text` spelling accepted). An empty or
    whitespace-only `value` is refused - value is required, so it can never
    be cleared - and an empty `place_text`/`anchor`/`notes` is refused with
    a pointer to `clear`, so this verb never writes `key: ''`. An empty
    `persons` list is refused: a claim names at least one person. Clearing
    a field the claim does not have is not an error: the result says there
    was nothing to clear, and if nothing else was asked for the call ends
    `already-done` (exit 0, nothing written) like any other request the
    record already meets.
    `already-done` is the other "nothing happens" outcome, and the opposite
    kind: the edit asked for is already what the record says (the claim is
    already `accepted` with that `reviewed:` date - a rerun of a batch that
    stopped part way), so nothing is written and the call SUCCEEDS (exit 0,
    nothing in `changed`). `no-op` is a refusal of a call that asked for
    nothing; `already-done` is a request the archive had already met. Before
    #225's follow-up such a rerun rewrote the file with identical bytes, and
    on Windows every needless rewrite is another chance to collide with a
    scanner still reading the last one.
    `reviewed:` is stamped only together with a `status` move, exactly as
    before - passing `reviewed` without `status` is refused rather than
    silently ignored, so a human is never left wondering why a date they typed
    did not land. `reviewed_by:` (SPEC §8.4) rides with every such stamp:
    `human` unless `reviewed_by` names someone (`--reviewed-by`), and the same
    refusal without `status`. The one exception is a rerun that changes
    nothing - the claim already has that status and that `reviewed:` date -
    which stays `already-done` rather than back-filling `reviewed_by:` onto a
    decision this call did not make. `claim_type == 'relationship'` needs roles
    naming both sides of a tie (`_relationship_problem`); `roles` replaces the
    whole `roles:` map (`_settle_roles`); `place`/`place_text` are independent keys (SPEC
    §15) - each sets only its own, never removing the other, and both may be
    given together; `persons` REPLACES the whole
    list and every P-id must already resolve to a record (SPEC §9) or the call
    refuses naming the missing id and the fix; a replacement that would drop
    someone the claim's existing `roles:` map still names is refused too
    (#126/#173 follow-up: `_taken_off_the_list`), naming who would be orphaned
    and the fix. `information`/`evidence` are
    validated against SPEC §8.5's closed vocabularies; `anchor`/`notes` are
    free text (issue #50) - all four REPLACE their field, same as `value`/
    `place_text`. The success message names the re-index next step
    (`fha index`) and echoes each free-text/vocabulary field's new value on
    its own line (issue #54 - a wrapper that mangled the argument before this
    tool saw it is now visible at the point the write happened).

    `place_text` given with no `place` and the claim not already carrying
    one is looked up against the registry (issue #79 point 3) - an exact
    match auto-attaches `place:`, reported as ALREADY attached on a live
    write, or as something that WOULD be attached under `--dry-run` (Codex
    review, PR #150 - the two must never say contradictory things in one
    preview); a near match is only noted, never attached; a miss changes
    nothing. If `places/places.yaml` exists but could not be parsed, the
    lookup cannot run at all - the edit still applies with `place_text`
    unlinked, but a warning names the parse problem and points at `fha
    lint`, rather than looking like an ordinary miss.

    `_pending` is `run_claim_batch`'s in-memory buffer (#225 follow-up):
    path -> (the record's text as first read, its text-to-be). The first half
    lets the batch see, just before it writes, whether something else changed
    the file meanwhile. When given, the record is read from
    the buffer if an earlier claim in the batch already edited it, and the
    finished text is put back there INSTEAD of written - every check above
    still runs per claim, and the batch writes each record once at the end.
    Nothing lands in `changed` in that mode, because nothing has been written
    yet; the batch adds the path when its write succeeds.

    Accepting a `death`/`burial` claim also marks who died as no longer
    living (`_mark_deceased_not_living`, #246; `keep_living` skips that).
    Only a claim this call moves INTO accepted counts: re-accepting an
    accepted claim changes nobody (#250 review). An accepted death/burial
    claim this call moves OUT of accepted, or edits so it no longer names
    someone as the deceased, warns when that person still reads
    `living: false` (`_warn_still_marked`) - never reverted.
    `_in_batch` (set by `run_claim_batch`, live or dry run) leaves both steps
    to the batch, which runs them once for the claims it actually applied;
    `_claims_read` hands it each claim as `(read, written)` from the text
    this call edited. `_alongside` are the claims the batch is accepting with
    this one, so a marriage and the claim that says the two are father and
    daughter are not accepted together as a couple; `_kin_index` is the index
    the batch opened once to ask that of every marriage in it. `_trial` (the
    `_name_finder` in use) asks only whether this would be refused, and how the
    claim would read then, in `data['claim']` (`_offering`).
    """
    asked = dict(locals())
    result = Result(data={
        'status': None, 'claim_id': None, 'before_status': None,
        'after_status': status, 'reviewed': None, 'source': None,
        'source_id': None,
    })

    # Validate the C-id shape before touching the archive - a malformed id is a
    # plain refusal, never a traceback.
    if not (is_valid_id(claim_id) and id_type_of(claim_id) == 'C'):
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'invalid-id'
        result.add('error',
                   f'{claim_id!r} is not a valid claim ID. c-ids look like c-fd0000001a: '
                   'a c, a dash and 10 characters from the archive alphabet.')
        return result

    cid = normalize_id(claim_id)
    result.data['claim_id'] = fmt_id_display(cid)

    if (status is None and value is None and date is None and claim_type is None
            and place is None and place_text is None and persons is None
            and roles is None and confidence is None and information is None and evidence is None
            and anchor is None and notes is None and not clear):
        return _fail(result, 'no-op',
                     'Nothing to change - pass at least one of --status, --value, --date, '
                     '--type, --place, --place-text, --persons, --role, --confidence, '
                     '--information, --evidence, --anchor, --notes, or --clear FIELD.')

    clear_fields, problem = _clear_problem(
        clear, value=value, date=date, place=place, place_text=place_text,
        persons=persons, information=information, evidence=evidence,
        anchor=anchor, notes=notes)
    if problem is not None:
        return _fail(result, 'failed', problem)

    if status is not None and status not in REVIEW_STATUSES:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'invalid-status'
        result.add('error',
                   f'{status!r} is not a review status. Use one of: {", ".join(REVIEW_STATUSES)}.')
        return result

    if reviewed is not None and status is None:
        return _fail(result, 'failed',
                     '--reviewed only takes effect together with --status (it stamps the '
                     'review date on the status you are setting). Add --status, or drop '
                     '--reviewed if you are only editing another field.')
    if reviewed_by is not None and status is None:
        return _fail(result, 'failed',
                     '--reviewed-by only takes effect together with --status (it records '
                     'who made the review decision you are setting). Add --status, or drop '
                     '--reviewed-by if you are only editing another field.')
    if reviewed_by is not None:
        problem = _reviewed_by_problem(reviewed_by)
        if problem is not None:
            return _fail(result, 'failed', problem)
        reviewed_by = reviewed_by.strip()

    if claim_type is not None:
        problem = _claim_type_problem(claim_type)
        if problem is not None:
            return _fail(result, 'invalid-type', problem)

    # The place/place_text/confidence/date/persons/information/evidence checks
    # are shared verbatim with `run_claim_new` - one helper, identical wording
    # (SPEC §8.4/§8.5).
    refusal, normalized_date, persons_norm = _validate_field_args(
        result, archive_root, place=place, place_text=place_text,
        persons=persons, confidence=confidence, date=date,
        information=information, evidence=evidence)
    if refusal is not None:
        return refusal
    refusal, roles_norm = _checked_roles(archive_root, result, roles)
    if refusal is not None:
        return refusal
    typed_reviewed, typed_reviewed_by, typed_place = reviewed, reviewed_by, place

    # `reviewed:` is the human-review stamp, stamped only together with a
    # --status move (the combination without --status was already refused
    # above). The contract *requires* it for an accepted claim (lint E006);
    # for every review move we record when it happened, defaulting to today
    # when the human didn't pass one.
    if status is not None:
        if reviewed is None:
            reviewed = _today()
        else:
            try:
                datetime.date.fromisoformat(reviewed)
            except ValueError:
                return _fail(result, 'failed',
                             f'--reviewed {reviewed!r} is not a calendar date. Use YYYY-MM-DD, '
                             f'e.g. {_today()}.')
    result.data['reviewed'] = reviewed

    # `_record_hint`: where run_claim_batch's gate already found it (#225).
    found = _find_claim_record(archive_root, cid, hint=_record_hint)
    if found is None:
        result.ok = False
        result.exit_code = EXIT_WARNINGS
        result.data['status'] = 'not-found'
        result.add('warning',
                   f'No claim {fmt_id_display(cid)} found in any source record under '
                   f'{archive_root / "sources"}.',
                   next_step='fha find ' + fmt_id_display(cid))
        return result

    record_path, claim = found
    before_status = str(claim.get('status') or '')
    result.data['before_status'] = before_status

    # Who decided (SPEC §8.4): `human` by default on every status move. A
    # rerun the record already meets - same status, same reviewed: date - is
    # left as it is, so an older claim never gains a reviewed_by: it never had.
    if status is not None and reviewed_by is None:
        rerun = (before_status.strip().lower() == status
                 and str(claim.get('reviewed') or '').strip() == reviewed)
        if not rerun:
            reviewed_by = 'human'
    result.data['reviewed_by'] = reviewed_by
    result.data['source'] = str(record_path)

    # Publish the canonical `S-…` id of the holding source alongside its path.
    # A downstream reindexer (`fha serve`) reads `data['source_id']` to know
    # which source to refresh. Derived from the record's `_{S-id}.md` filename
    # suffix (`parse_filename`) rather than a second `read_record` parse of the
    # frontmatter: the suffix is the same identity convention
    # `locate_source_record` locates the file by, so it is both cheaper (pure
    # string work, no re-parse) and reliable for any file that lives under
    # `sources/` at all. A record with no S-id suffix leaves the field None.
    parsed_name = parse_filename(record_path)
    if parsed_name and parsed_name.get('id_type') == 'S':
        result.data['source_id'] = fmt_id_display(parsed_name['id_str'])

    try:
        # Exact read/write so a one-line status edit doesn't churn every line
        # ending of a CRLF-authored record on Linux (or an LF one on Windows) -
        # the claims-surgery byte-faithful contract (read_text_exact docstring).
        if _pending is not None and record_path in _pending:
            text = _pending[record_path][1]   # an earlier claim in this batch edited it
        else:
            text = read_text_exact(record_path)
    except OSError as e:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'failed'
        result.add('error', f'cannot read {record_path}: {e}')
        return result
    except UnicodeDecodeError:
        # A ValueError, not an OSError: without this it escaped as a
        # traceback (a record re-saved by another editor since it was found).
        return _fail(result, 'failed',
                     f'Nothing was changed: {record_path} {_NOT_UTF8}, then retry.')

    # Issue #79 point 3: only when this claim does not ALREADY carry a
    # place: - never let a place_text correction silently re-point an
    # existing, presumably human-verified link.
    place_match = None
    if not claim.get('place') and 'place' not in clear_fields:
        place_match = _resolve_place_text_for_write(archive_root, place, place_text)
        if place_match is not None and place_match['tier'] == 'exact':
            place = place_match['place_id']

    place_display = fmt_id_display(normalize_id(place)) if place is not None else None

    # --clear of a field this claim does not carry: nothing to remove, which
    # is said plainly below rather than refused (#273). Judged from the text
    # being edited (an earlier claim in a batch may have changed it).
    current = claim_in_text(text, cid) or claim
    to_clear = tuple(f for f in clear_fields if f in current)
    not_there = [f for f in clear_fields if f not in current]
    if 'evidence' in to_clear and str(current.get('negated')).strip().lower() == 'true':
        return _fail(result, 'refused',
                     f'{fmt_id_display(cid)} records a confirmed absence (negated: true), '
                     'which SPEC §8.6 pairs with evidence: negative - clearing evidence '
                     'would break that pair. If the claim is not a confirmed absence after '
                     'all, remove its negated: line by hand under ## Claims first (then run '
                     '`fha lint`), and retry. Nothing was written.')

    final_type = str(claim_type or current.get('type') or '').strip().lower()
    accepting = (status == 'accepted'
                 and str(current.get('status') or '').strip().lower() != 'accepted')

    retyped = claim_type is not None and final_type != str(current.get('type') or '').strip().lower()
    typed_roles = roles_norm
    # The word that said what kind of marriage it was goes when it is no marriage.
    stale = str(current.get('subtype') or '').strip() if retyped else ''
    if stale and claim_subtype_fits(final_type, stale):
        stale = ''
    if stale:
        to_clear += ('subtype',)

    def command(roles: RoleMap | None = None, *, people: list[str] | None = None,
                confirm: bool = False) -> str:
        return ' '.join(w for w in (
            fha_launcher(), 'claim', fmt_id_display(cid),
            _typed_flags(('--type', claim_type), ('--value', value), ('--date', date),
                         ('--place', typed_place), ('--place-text', place_text)),
            _persons_flag(persons if people is None else people),
            _role_flags((typed_roles if roles is None else roles) or {}),
            _typed_flags(('--confidence', confidence), ('--information', information),
                         ('--evidence', evidence), ('--anchor', anchor), ('--notes', notes),
                         ('--clear', list(clear_fields)), ('--status', status),
                         ('--reviewed', typed_reviewed), ('--reviewed-by', typed_reviewed_by),
                         ('--keep-living', keep_living),
                         ('--confirm-deceased', confirm_deceased or confirm),
                         ('--dry-run', dry_run)),
        ) if w)

    find = _trial or _name_finder(archive_root)
    offer = _offering(run_claim, {**asked, '_record_hint': record_path}, command, current,
                      final_type, find)
    settled = _settle_roles(
        archive_root, current, final_type, persons_norm, roles_norm,
        fill_couple=accepting or claim_type is not None or persons_norm is not None,
        retyped=retyped, offer=offer, find=find, kin=lambda a, b: recorded_kin_between(
            archive_root, a, b, [*_alongside, *(claims_in_text(text) or [])], index=_kin_index))
    if settled.problem is not None:
        return _refuse(result, settled.problem)
    persons_norm, roles_norm = settled.persons, settled.roles
    # The type it has already, given again, asks nothing: a date can be put right
    # on a claim that names one side only (lint W159 reports it).
    if final_type == 'relationship' and (retyped or roles_norm is not None):
        final = {**current, 'type': final_type}
        if stale:
            del final['subtype']
        if persons_norm is not None:
            final['persons'] = list(persons_norm)
        if roles_norm is not None:
            final['roles'] = roles_norm
        problem = _relationship_problem(archive_root, final, _claim_people(final)[0], offer, find)
        if problem is not None:
            return _refuse(result, problem)
    _say_what_makes_no_tie(result, typed_roles)

    # Names for the list and for what is said about it, looked up once and only
    # when who is on the claim changes: a big batch of accepts never needs them.
    names: dict[str, str] = {}
    if persons_norm is not None or roles_norm is not None:
        names = record_display_names(archive_root, [
            *(persons_norm or []), *_role_people(roles_norm), *_everyone_on(current, find)[0]])
    who = _naming(names)
    left_out: list[tuple[str, str]] = []
    try:
        new_text, changed = _apply_claim_review(
            text, cid, status=status, reviewed=reviewed, reviewed_by=reviewed_by,
            value=value, date=normalized_date, type_=claim_type,
            place=place_display, place_text=place_text, persons=persons_norm,
            roles=roles_norm, confidence=confidence, information=information, evidence=evidence,
            anchor=anchor, notes=notes, clear=to_clear,
            person_names=names, find=find, left_out=left_out,
        )
    except _ClaimEditRefused as e:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'refused'
        result.add('error', str(e))
        return result

    if not changed:
        # The record parsed with the claim but its raw `## Claims` text didn't -
        # an unusual shape lint should surface; refuse rather than guess.
        result.ok = False
        result.exit_code = EXIT_WARNINGS
        result.data['status'] = 'not-found'
        result.add('warning',
                   f'Found {fmt_id_display(cid)} in {record_path} but could not locate its '
                   'entry in the ## Claims block to edit. Check the block by hand.')
        return result

    # Pre-write guard: re-parse the rewritten block and refuse rather than save
    # text that would hide every claim in this source from lint/index/report.
    # Runs before the dry-run preview too, so preview and live run agree.
    # `expect_status=status` is fine when status is None - claims_edit_problem
    # skips that particular check whenever no status change was requested.
    problem = claims_edit_problem(new_text, cid, expect_status=status)
    if problem is not None:
        result.ok = False
        result.exit_code = EXIT_FAILURE
        result.data['status'] = 'refused'
        if claims_edit_problem(text, cid) is not None:
            # The same check already fails on the UNEDITED text, so this edit
            # did not cause the problem. The only pre-existing state that can
            # reach this point is a duplicate of this claim id (finding the
            # claim required the block to parse and the id to be present), so
            # the honest advice is the duplicate-id repair, not a warning that
            # this edit would hide claims.
            result.add('error',
                       f'Refusing to change {fmt_id_display(cid)}: this claim id appears '
                       f'more than once in {record_path} - a duplicate-id problem (lint '
                       'E001) that predates this edit. Fix the duplicate first: open the '
                       'file, give one of those claims a fresh id (mint one with '
                       '`fha id mint C`), then retry. Nothing was written.')
        else:
            result.add('error',
                       f'Refusing to change {fmt_id_display(cid)}: {problem}, so saving would '
                       f'hide every claim in {record_path} from the tools. Nothing was written. '
                       'Open that file, edit the claim under ## Claims by hand, then run '
                       '`fha lint` to check it.')
        return result

    # Second guard (#273 review): the block parsing is not enough - compare
    # every claim before and after. Only the keys this call sets may change,
    # every key it clears must be gone, and no other claim may move at all.
    set_keys = {k for k, v in (
        ('status', status), ('reviewed', reviewed if status is not None else None),
        ('reviewed_by', reviewed_by if status is not None else None),
        ('value', value), ('date', normalized_date), ('type', claim_type),
        ('place', place_display), ('place_text', place_text), ('persons', persons_norm),
        ('roles', roles_norm),
        ('confidence', confidence), ('information', information),
        ('evidence', evidence), ('anchor', anchor), ('notes', notes),
    ) if v is not None}
    drift = _edit_drift(text, new_text, cid, set_keys=set_keys, cleared=to_clear)
    if drift is not None:
        return _fail(result, 'refused',
                     f'Refusing to change {fmt_id_display(cid)}: the rewrite would {drift}, '
                     'which is more than was asked. Nothing was written. Open '
                     f'{record_path}, make the change by hand under ## Claims, then run '
                     '`fha lint` to check it.')

    if roles_norm is not None and _written_roles(claim_in_text(new_text, cid) or {}) != roles_norm:
        return _fail(result, 'refused',
                     f'Refusing to change {fmt_id_display(cid)}: its roles: would not read back '
                     f'as asked. Nothing was written. Open {record_path} and correct roles: '
                     'under ## Claims by hand, then run `fha lint` to check it.')

    changed_bits = []
    if status is not None:
        changed_bits.append(f'status {before_status or "(none)"} -> {status} (reviewed {reviewed})')
    if value is not None:
        changed_bits.append('value updated')
    if normalized_date is not None:
        changed_bits.append(f'date -> {normalized_date}')
    if claim_type is not None:
        changed_bits.append(f'type -> {claim_type}')
    if place is not None:
        changed_bits.append(f'place -> {place_display}')
    if place_text is not None:
        changed_bits.append('place_text updated')
    if persons_norm is not None:
        changed_bits.append('persons -> [' + ', '.join(map(who, persons_norm)) + ']')
    if roles_norm is not None:
        changed_bits.append('roles -> ' + _roles_text(roles_norm, who))
    if confidence is not None:
        changed_bits.append(f'confidence -> {confidence}')
    if information is not None:
        changed_bits.append(f'information -> {information}')
    if evidence is not None:
        changed_bits.append(f'evidence -> {evidence}')
    if anchor is not None:
        changed_bits.append('anchor updated')
    if notes is not None:
        changed_bits.append('notes updated')
    for field in to_clear:
        changed_bits.append(f'{field} removed')
    summary = f'{fmt_id_display(cid)}: ' + '; '.join(changed_bits)
    if not_there:
        result.add('info',
                   f'{fmt_id_display(cid)} has no {" or ".join(not_there)} line, so there '
                   'was nothing to clear there.')
    # Issue #54: every free-text field that could be silently mangled between
    # the human/agent typing it and this tool receiving it (value/place_text/
    # anchor/notes) gets its own echoed line on a live write - see
    # _echo_field_lines. information/evidence are closed-vocabulary, already
    # visible in the summary line above, so they are not repeated here.
    echo_lines = _echo_field_lines(value=value, place_text=place_text, anchor=anchor, notes=notes)
    # Who came off, and who lost a part they had: said as before and now.
    taken = _who_changed(current, persons_norm, roles_norm, who, find)
    if stale:
        taken.append(f'subtype was {stale}, now none: the word does not fit type {final_type}')
    taken += [f'the comment by {who(pid)} went too: {comment}' for pid, comment in left_out]

    # The registry-error warning names the write's OUTCOME ("was"/"would
    # still be written"), so its result.add() is deferred to the branch
    # that knows the outcome (Codex review, PR #150 follow-up) - built here,
    # emitted below, never up front where a live write that goes on to FAIL
    # would show the false-success wording in the same breath as the error.
    registry_error_note = None
    if place_match is not None:
        if place_match.get('registry_error'):
            registry_error_note = place_match['registry_error']
        note = _place_match_note(fmt_id_display(cid), place_match, dry_run=dry_run)
        if note is not None:
            result.add('info', note)

    # Nothing to change: the claim already says exactly this (a rerun of a
    # batch that stopped part way, or the same decision given twice). Writing
    # the same bytes back is not harmless - on Windows each rewrite can collide
    # with a scanner still reading the last one (#225 follow-up) - so this
    # writes nothing and says the claim was already done. It is a success, not
    # a refusal: the archive already holds what the human asked for.
    # The death-claim steps (#246). Only a move INTO accepted marks anyone:
    # a claim that was already accepted changes nobody, so a rerun cannot
    # undo an earlier --keep-living (#250 review). An accepted claim that
    # stops naming someone as the deceased - moved out of accepted, or
    # edited (--persons/--type) while it stays accepted - only warns
    # (`_warn_still_marked`). A batch (`_in_batch`) runs these itself.
    #
    # Judged from the TEXT being written - the claim as it read in `text`
    # and as it reads in `new_text` - never the `_find_claim_record`
    # snapshot taken before `text` was read, which an edit saved in between
    # (Ada -> Mary) would make stale (#250 review). The pre-write guard
    # above has already parsed both, so a None here cannot normally happen;
    # it falls back to the snapshot plus this call's own edits.
    read_claim = claim_in_text(text, cid) or claim
    written_claim = claim_in_text(new_text, cid) or _effective_claim(
        claim, claim_type=claim_type, persons=persons_norm)
    if _claims_read is not None and not _trial:
        _claims_read[cid] = (read_claim, written_claim)
    was_accepted = str(read_claim.get('status') or '').strip().lower() == 'accepted'
    if status == 'accepted' and not was_accepted:
        question = _accept_question(archive_root, _effective_claim(written_claim),
                                    f'{fmt_id_display(cid)} was not accepted', offer, find,
                                    confirm_deceased=confirm_deceased)
        if question is not None:
            return _refuse(result, question)
    accepted_now = None
    still_marked: tuple[dict, dict | None] | None = None
    # Who is on the claim, or what it records, changed.
    recast = any(read_claim.get(f) != written_claim.get(f) for f in _TIE_FIELDS)
    stays = was_accepted and status in (None, 'accepted')
    corrected = recast and stays
    if corrected and not confirm_deceased:
        question = _living_question(archive_root, _effective_claim(written_claim),
                                    f'{fmt_id_display(cid)} was not changed', offer, find,
                                    before=read_claim)
        if question is not None:
            return _refuse(result, question)
    if _trial:
        result.data['claim'] = written_claim
        return result

    def apply_ties(is_correction: bool) -> None:
        """What the person records list, in step with the claim (a batch does
        this itself, for the claims it wrote)."""
        if not _in_batch:
            _apply_relationships(
                archive_root, result, dry_run=dry_run,
                accepted=[accepted_now] if accepted_now is not None else [],
                uncited=[cid] if status in _UNCITE_STATUSES or (
                    status == 'suggested' and was_accepted) else [],
                corrected=(read_claim, written_claim) if is_correction else None,
                sources={cid: result.data['source_id']} if result.data.get('source_id') else {})

    if not _in_batch:
        if (status == 'accepted' and not was_accepted) or (corrected and confirm_deceased):
            accepted_now = _effective_claim(written_claim)
        if was_accepted:
            still_marked = (read_claim, written_claim if stays else None)
    # Whoever it was already the death of keeps the flag they have.
    spared = _death_subjects(read_claim) if was_accepted else []

    out_text = reapply_newline(new_text, text)
    if out_text == text:
        result.data['status'] = 'already-done'
        if status is not None and len(changed_bits) == 1:
            said = f'already {status} (reviewed {reviewed})'
        else:
            said = 'already reads that way'
        if dry_run:
            result.add('info', f'[dry-run] {fmt_id_display(cid)}: {said} - nothing would '
                               'change, so the file would not be rewritten.')
        else:
            result.add('info', f'{fmt_id_display(cid)}: {said} - nothing to change, so '
                               'the file was left as it was.', path=record_path)
        if registry_error_note is not None:
            result.add('warning', _place_registry_error_note(
                place_text, registry_error_note, already=True))
        # Already accepted: nobody is marked (#250 review), and nothing is
        # finished for him. What a locked record left undone is named.
        if stays and (claim_type, persons, roles) != (None, None, None):
            apply_ties(True)
        if stays and (status or confirm_deceased) and not keep_living:
            _say_still_unmarked(archive_root, result, written_claim, confirm_deceased)
        if dry_run:
            result.add('info', _DRY_RUN_TRAILER)
        return result

    if dry_run:
        result.data['status'] = 'ok'
        diff = difflib.unified_diff(
            text.splitlines(), new_text.splitlines(),
            fromfile=f'{record_path} (before)', tofile=f'{record_path} (after)',
            lineterm='',
        )
        result.add('info', f'[dry-run] Would set {summary}')
        for line in taken:
            result.add('info', f'[dry-run]   {line}')
        _say_parts(result, settled, final_type, who, fmt_id_display(cid), dry_run=True)
        for dline in diff:
            result.add('info', dline)
        if corrected or (status == 'accepted' and not was_accepted):
            _say_whose_event(archive_root, result, _effective_claim(written_claim), dry_run=True)
        if registry_error_note is not None:
            result.add('warning', _place_registry_error_note(place_text, registry_error_note, dry_run=True))
        if accepted_now is not None:
            _mark_deceased_not_living(archive_root, result, [accepted_now],
                                      dry_run=True, keep_living=keep_living,
                                      confirm_deceased=confirm_deceased, spared=spared)
        if still_marked is not None:
            _warn_still_marked(archive_root, result, [still_marked], status, dry_run=True)
        apply_ties(corrected)
        if recast:
            _say_events_still_naming(archive_root, result, read_claim, written_claim, dry_run=True)
        result.add('info', _DRY_RUN_TRAILER)
        return result

    if _pending is not None:
        # A batch writes each record once, after every claim in it is edited.
        first_read = _pending[record_path][0] if record_path in _pending else text
        _pending[record_path] = (first_read, out_text)
    else:
        try:
            # Atomic (temp + os.replace): a failed write must leave the record
            # exactly as it was. run_claim_batch tells the human, on a failed
            # write, "the rest were left as they were" and hands back a retry
            # command - a promise a truncating `write_text_exact` could not
            # keep, since a mid-write failure (disk full) would leave the
            # source torn and the advised retry would then read an unparseable
            # file.
            write_text_exact_atomic(record_path, out_text)
        except OSError as e:
            result.ok = False
            result.exit_code = EXIT_FAILURE
            result.data['status'] = 'failed'
            result.add('error', _cannot_write(record_path, e))
            return result
        result.note_changed(record_path)

    result.data['status'] = 'ok'
    result.add('info', f'Set {summary}', path=record_path)
    for line in taken:
        result.add('info', f'  {line}')
    _say_parts(result, settled, final_type, who, fmt_id_display(cid))
    if corrected or (status == 'accepted' and not was_accepted):
        _say_whose_event(archive_root, result, _effective_claim(written_claim))
    if registry_error_note is not None:
        result.add('warning', _place_registry_error_note(place_text, registry_error_note, dry_run=False))
    for line in echo_lines:
        result.add('info', line)
    if accepted_now is not None:
        _mark_deceased_not_living(archive_root, result, [accepted_now], keep_living=keep_living,
                                  confirm_deceased=confirm_deceased, spared=spared)
    if still_marked is not None:
        _warn_still_marked(archive_root, result, [still_marked], status)
    apply_ties(corrected)
    if recast:
        _say_events_still_naming(archive_root, result, read_claim, written_claim)
    result.add('info', _INDEX_REMINDER, next_step='fha index')
    return result


def _held_for_questions(archive_root: Path,
                        located: dict[str, tuple[Path, dict]]) -> dict[str, list[dict]]:
    """The claims of a batch accept that an open question touches: {claim id:
    [question, ...]}.

    A birth, death, burial or marriage claim is held back when an open
    question's `refs:` name one of the people it names and either its record
    or the claim itself (`_lib.identity_open_vitals`, the rule the site marks
    such a fact by). Accepting a namesake's death in a batch of twenty is
    how it reaches the family site as settled, so a batch never decides
    it; the owner accepts it on its own once he has looked. A question file
    that cannot be read holds nothing back (lint and the site name it)."""
    candidates = {cid: entry for cid, entry in located.items()
                  if str(entry[1].get('type') or '').strip().lower() in IDENTITY_QUESTION_TYPES}
    if not candidates:
        return {}
    try:
        questions = parse_questions(archive_root)
    except OSError:
        return {}
    if not questions:
        return {}
    sids: dict[Path, str] = {}
    # A merge leaves an old code where he wrote it, in the question or the claim.
    merged = scan_person_merge_survivors(archive_root)
    claims = []
    for cid, (path, item) in candidates.items():
        if path not in sids:
            try:
                meta = read_record(path)['meta']
                sids[path] = normalize_id(str(meta.get('id') or ''))
                merged.update(build_alias_map([meta]))
            except Exception:
                sids[path] = ''
        persons = sorted(question_ref_ids([str(item.get('persons') or '')]))
        claims.append((cid, item.get('type'), sids[path] or None,
                       [merged.get(p, p) for p in persons if p.startswith('p-')]))
    found = identity_open_vitals(questions, claims, merged)
    out: dict[str, list[dict]] = {}
    for cid, by_person in found.items():
        for infos in by_person.values():
            for info in infos:
                if info not in out.setdefault(cid, []):
                    out[cid].append(info)
    return out


@listing_people_once()
def run_claim_batch(
    archive_root: Path,
    *,
    claim_ids: list[str],
    status: str | None = None,
    reviewed: str | None = None,
    reviewed_by: str | None = None,
    value: str | None = None,
    date: str | None = None,
    claim_type: str | None = None,
    place: str | None = None,
    place_text: str | None = None,
    persons: list[str] | None = None,
    roles: RoleMap | None = None,
    confidence: str | None = None,
    information: str | None = None,
    evidence: str | None = None,
    anchor: str | None = None,
    notes: str | None = None,
    clear: list[str] | tuple[str, ...] | None = None,
    dry_run: bool = False,
    keep_living: bool = False,
    confirm_deceased: bool = False,
) -> Result:
    """The edit verb's front door: one C-id or several, one contract (TOOLING §3b).

    WHY this exists: the review gesture "accept 1, 2 and 4" is one human
    decision per claim delivered in one breath - during a review-claims
    session the human states a grouped verdict, and making him retype the
    command per claim adds friction to exactly the moment the whole pipeline
    is built around. So the batch form turns that one breath into one command,
    for ANY of the review statuses (batch-reject and batch-park-at-suggested
    are as legitimate as batch-accept).

    The status-only gate: with more than one distinct C-id, any field-edit
    argument (value/date/claim_type/place/place_text/persons/confidence/
    information/evidence/anchor/notes/clear) is a plain refusal - a field correction
    states a new fact about one particular claim, so it is inherently
    per-claim and keeps the surgical single-id form. With exactly one distinct
    id this function delegates straight to
    `run_claim` with every argument, so the single-id behavior (field edits
    included) is bit-for-bit the old contract - callers like `_cmd_claim` can
    route everything through here.

    ALL-OR-NOTHING validation: every id is checked up front - shape first,
    then existence (each looked up with the same `sources/` scan the single
    write uses; a handful of ids on a personal archive keeps that cheap) - and
    any bad id refuses the WHOLE batch before any write, naming the id and the
    fix. Half-applied grouped decisions are worse than refused ones: the human
    said one thing about the group, so the archive should record all of it or
    none of it. Duplicate ids are deduped preserving order (one decision,
    applied once) and the dedupe is said in the output.

    The live run edits each claim through `run_claim` - the ONE surgical
    edit path, with its roles guard, edit refusals and re-parse check per
    claim - but in memory (`_pending`), then writes each record ONCE, in the
    order the batch first touched it (#225 follow-up). One census record
    holding forty of the batch's claims used to be rewritten forty times a
    fraction of a second apart, and on Windows a rewrite can collide with
    antivirus still reading the last one. One write per record removes that,
    and makes the batch faster besides. The result is byte for byte what
    applying the claims one by one gives, because each claim is edited
    against the text the earlier ones left. Each claim's own messages are
    kept, with the per-claim `fha index` / dry-run trailers folded into a
    single closing line, and a claim's "Set ..." line appears only once its
    record is actually written.

    Two things stop a batch, and both name what was applied, what was not,
    and the exact command that finishes the rest. A claim `run_claim`
    refuses (possible even after validation: a duplicate C-id inside one
    file) stops the editing; the claims edited before it are still written,
    as they were when each was written as it went. A record that fails to
    write stops the writing: its claims are not applied, the records already
    written stay written, and nothing after it is written (no write after a
    known failure). So does a record that something else changed while the
    batch held its edits: it is left alone rather than overwritten, so the
    other edit survives. Under `--dry-run` nothing is held or written: each claim
    previews against the file as it stands, the same preview as ever.

    A claim that already has the requested status and review date
    (`run_claim`'s `already-done`) counts as applied: nothing is written for
    it, and the closing lines say how many were already done. That is what
    makes rerunning a stopped batch with the same ids safe and quiet - only
    the claims that still need the change touch their files.

    `data` for a real batch is {'status': 'ok'|'refused'|'no-op'|
    'invalid-id'|'invalid-status'|'not-found'|'failed', 'claim_ids' (the
    deduped display list), 'applied' (ids written or already done, or
    previewed under dry-run), 'reviewed', 'results' (each `run_claim` data
    dict, in order; a claim whose edit was ready but whose record failed to
    write says 'failed', and one in a record the batch stopped before writing
    says 'not-written')};
    the single-id delegation returns `run_claim`'s data shape unchanged.
    """
    result = Result(data={
        'status': None, 'claim_ids': [], 'applied': [],
        'reviewed': None, 'results': [],
    })

    # Dedupe preserving order. A repeated id inside one grouped verdict is
    # still one decision about one claim - apply it once and say so, rather
    # than refusing a harmless slip of the tongue.
    seen: set[str] = set()
    deduped: list[str] = []
    duplicates: list[str] = []
    for raw in claim_ids:
        key = raw.strip().lower()
        if key in seen:
            if raw not in duplicates:
                duplicates.append(raw)
            continue
        seen.add(key)
        deduped.append(raw)

    if not deduped:
        return _fail(result, 'failed',
                     'No claim id given. Pass at least one c-id (e.g. c-fd0000001a).')

    if len(deduped) == 1:
        # One distinct claim: the exact single-id contract, field edits and
        # all - run_claim owns every check, and its data/messages shape is
        # preserved so existing callers see no difference.
        single = run_claim(
            archive_root, claim_id=deduped[0], status=status, reviewed=reviewed,
            reviewed_by=reviewed_by,
            value=value, date=date, claim_type=claim_type, place=place,
            place_text=place_text, persons=persons, roles=roles, confidence=confidence,
            information=information, evidence=evidence, anchor=anchor, notes=notes,
            clear=clear, dry_run=dry_run, keep_living=keep_living, confirm_deceased=confirm_deceased)
        if duplicates:
            # Surface the dedupe first, so the human sees why one id "went
            # missing" before reading the edit itself (add-then-move keeps
            # Message construction inside Result.add).
            shown = (fmt_id_display(normalize_id(deduped[0]))
                     if is_valid_id(deduped[0]) and id_type_of(deduped[0]) == 'C'
                     else deduped[0])
            single.add('info', f'{shown} was given more than once - applying it once.')
            single.messages.insert(0, single.messages.pop())
        return single

    field_args = (('--value', value), ('--date', date), ('--type', claim_type),
                  ('--place', place), ('--place-text', place_text),
                  ('--persons', persons), ('--role', roles),
                  ('--confidence', confidence),
                  ('--information', information), ('--evidence', evidence),
                  ('--anchor', anchor), ('--notes', notes),
                  ('--clear', clear or None))
    given = [name for name, val in field_args if val is not None]
    if given:
        return _fail(result, 'refused',
                     f'{"/".join(given)} cannot be combined with more than one claim id - '
                     'a field correction is inherently per-claim (each claim states its own '
                     'fact), so it takes exactly one C-id. Run '
                     f'`fha claim <C-id> {given[0]} ...` once per claim that needs the '
                     'correction, or drop the field flags to change just the status on all '
                     f'{len(deduped)} claims. Nothing was changed.')

    if status is None:
        return _fail(result, 'no-op',
                     f'{len(deduped)} claim ids but no --status. Moving several claims at '
                     'once is a status move (e.g. `fha claim C-a C-b --status accepted`) - '
                     'add --status, or edit fields one claim at a time with '
                     '`fha claim <C-id> ...`.')

    if status not in REVIEW_STATUSES:
        return _fail(result, 'invalid-status',
                     f'{status!r} is not a review status. Use one of: '
                     f'{", ".join(REVIEW_STATUSES)}. Nothing was changed.')

    if reviewed is not None:
        try:
            datetime.date.fromisoformat(reviewed)
        except ValueError:
            return _fail(result, 'failed',
                         f'--reviewed {reviewed!r} is not a calendar date. Use YYYY-MM-DD, '
                         f'e.g. {_today()}.')
    if reviewed_by is not None:
        problem = _reviewed_by_problem(reviewed_by)
        if problem is not None:
            return _fail(result, 'failed', problem + ' Nothing was changed.')

    # All-or-nothing gate, part 1: every id must LOOK like a claim id before
    # anything is touched, so a typo refuses the batch, not half of it.
    for raw in deduped:
        if not (is_valid_id(raw) and id_type_of(raw) == 'C'):
            return _fail(result, 'invalid-id',
                         f'{raw!r} is not a valid claim ID. c-ids look like c-fd0000001a: '
                         'a c, a dash and 10 characters from the archive '
                         'alphabet. The whole batch was left unwritten - fix that id and '
                         're-run.')

    ids = [normalize_id(raw) for raw in deduped]
    result.data['claim_ids'] = [fmt_id_display(cid) for cid in ids]

    # All-or-nothing gate, part 2: every id must EXIST. One scan of sources/
    # finds them all (#225: one scan per id, and again per write, made a
    # 119-claim batch take ~36 minutes); each write is then handed the file its
    # claim was found in, which it re-reads for a fresh copy.
    located = _locate_claims(archive_root, ids)
    together = [{**c, 'status': 'accepted'} for _path, c in located.values()]
    missing = [cid for cid in ids if cid not in located]
    if missing:
        shown = ', '.join(fmt_id_display(cid) for cid in missing)
        return _notfound(
            result,
            f'No claim found for: {shown} (searched every source record under '
            f'{archive_root / "sources"}). The whole batch was left unwritten - check '
            'the id, then re-run.',
            next_step='fha find ' + fmt_id_display(missing[0]))

    # One note per distinct claim, however many times (and in whatever case
    # mix) it was repeated on the command line.
    noted: set[str] = set()
    for raw in duplicates:
        dup_id = normalize_id(raw)
        if dup_id in noted:
            continue
        noted.add(dup_id)
        result.add('info',
                   f'{fmt_id_display(dup_id)} was given more than once - '
                   'applying it once.')

    # A batch accept never decides a birth, death, burial or marriage an open
    # question says may be another person's (`_held_for_questions`): those
    # are listed apart, each with the command that accepts it on its own.
    held = _held_for_questions(archive_root, located) if status == 'accepted' else {}
    result.data['held'] = [fmt_id_display(cid) for cid in ids if cid in held]
    if held:
        ids = [cid for cid in ids if cid not in held]
        for cid in [c for c in located if c in held]:
            item = located[cid][1]
            asked = '; '.join(f'"{q["heading"].strip()}" ({q["file"]})' for q in held[cid])
            result.add('warning', (
                f'{fmt_id_display(cid)} ({str(item.get("type") or "").strip()}) was not accepted '
                f'with the others: an open question asks whether it belongs to this person: '
                f'{asked}. When you have decided, accept it on its own with '
                f'`fha claim {fmt_id_display(cid)} --status accepted`.'))
        result.exit_code = EXIT_WARNINGS
        if not ids:
            result.data['status'] = 'held'
            return result

    # Edit every claim in memory first, then write each record ONCE (#225
    # follow-up). A batch accepting several claims in one census record used
    # to rewrite that file once per claim, a fraction of a second apart, and
    # on Windows a rewrite can find antivirus still reading the last one. Each
    # claim still goes through `run_claim` - the one surgical edit path, with
    # every per-claim check and message - which hands its finished text to
    # `pending` instead of writing it. A dry run never fills `pending`: each
    # claim previews against the file as it stands, exactly as before.
    pending: dict[Path, tuple[str, str]] | None = None if dry_run else {}
    planned: list[tuple[str, Result]] = []
    stopped: Result | None = None
    claims_read: dict[str, tuple[dict, dict]] = {}
    # The index a marriage of two is checked against, opened once: asking
    # whether it is current walks every record.
    kin_index = open_index_quietly(archive_root, KIN_INDEX_TABLES) if status == 'accepted' and any(
        str(located[c][1].get('type') or '').strip().lower() in _COUPLE_CLAIM_TYPES
        for c in ids) else None
    try:
        for cid in ids:
            sub = run_claim(archive_root, claim_id=cid, status=status,
                            reviewed=reviewed, reviewed_by=reviewed_by, dry_run=dry_run,
                            _record_hint=located[cid][0], _pending=pending,
                            confirm_deceased=confirm_deceased, _in_batch=True,
                            _claims_read=claims_read, _alongside=together, _kin_index=kin_index)
            result.data['results'].append(sub.data)
            if sub.exit_code != EXIT_CLEAN:
                # Stop at the first refusal - never edit past a known problem.
                stopped = sub
                break
            planned.append((cid, sub))
    finally:
        if kin_index and kin_index[0] is not None:
            kin_index[0].close()

    # Write each edited record once, in the order the batch first touched it.
    # After a refusal above this still writes the claims edited BEFORE it, the
    # same outcome as when each claim was written as it went. A failed write
    # stops here: that record's claims are not applied, records already
    # written stay written, and nothing after it is written.
    #
    # Holding the edits in memory opens a window (seconds, on a big batch)
    # between reading a record and writing it. If the human saves a note in
    # that file meanwhile, or a second session's `fha claim` writes it,
    # writing our copy would silently throw their edit away. So each record
    # is read again just before its write and must still match what the batch
    # first read; if it does not, it is left alone and the batch stops there,
    # exactly as for a failed write, so a rerun picks up the claims left.
    #
    # The check compares BYTES (the first read was strict UTF-8 with no
    # newline translation, so encoding it gives back the file's exact bytes)
    # and never decodes: another editor may have saved the file in cp1252,
    # and a decode error there is a ValueError that would escape this loop
    # and lose the report of the records already written. For the same
    # reason the write catches ValueError (an encode error) beside OSError -
    # every way out of this loop is the plain stop-and-report.
    written: set[Path] = set()
    write_failed: tuple[Path, str] | None = None
    for path, (first_read, out_text) in (pending or {}).items():
        try:
            now = Path(path).read_bytes()
        except OSError as e:
            write_failed = (path, _cannot_write(path, e))
            break
        if now != first_read.encode('utf-8'):
            write_failed = (path, _changed_meanwhile(path, now))
            break
        try:
            write_text_exact_atomic(path, out_text)
        except (OSError, ValueError) as e:
            write_failed = (path, _cannot_write(path, e))
            break
        written.add(path)
        result.note_changed(path)

    applied: list[str] = []
    accepted_claims: list[dict] = []
    unaccepted_claims: list[dict] = []
    as_written: dict[Path, dict[str, dict]] = {}
    unreadable: list[str] = []
    for cid, sub in planned:
        if (dry_run or sub.data.get('status') == 'already-done'
                or Path(sub.data['source']) in written):
            applied.append(fmt_id_display(cid))
            # The death-claim steps (#246) read each claim as it now stands
            # on disk - re-read after the write - never the `located`
            # snapshot from before the batch, which a correction saved
            # meanwhile (Ada -> Mary) would make stale (#250 review). A dry
            # run reads the claim as `run_claim` just read it. Only a claim
            # this batch moved into (or out of) accepted counts.
            read_claim, written_claim = claims_read.get(cid, (None, None))
            was_accepted = str((read_claim or {}).get('status') or '').strip().lower() \
                == 'accepted'
            moved = sub.data.get('status') != 'already-done' and (
                (status == 'accepted') != was_accepted)
            if moved:
                if dry_run:
                    now = written_claim
                else:
                    path = Path(sub.data['source'])
                    if path not in as_written:
                        as_written[path] = _record_claims(path)
                    now = as_written[path].get(cid)
                if now is None:
                    # The claim was written, but its record would not read
                    # back, so nobody's flag was looked at - said below
                    # rather than skipped silently (#250 review). Only a
                    # death/burial claim (as this batch wrote it) matters.
                    wtype = str((written_claim or {}).get('type') or 'death').strip().lower()
                    if wtype in DEATH_CLAIM_TYPES:
                        unreadable.append(fmt_id_display(cid))
                else:
                    (accepted_claims if status == 'accepted' else unaccepted_claims).append(
                        _effective_claim(now) if status == 'accepted' else now)
            for msg in sub.messages:
                # The per-claim trailers collapse into one closing line below.
                if msg.text not in (_INDEX_REMINDER, _DRY_RUN_TRAILER):
                    result.messages.append(msg)
        else:
            # Its edit was ready, but its record was never written.
            failed_here = write_failed is not None and Path(sub.data['source']) == write_failed[0]
            sub.data['status'] = 'failed' if failed_here else 'not-written'

    # Every death the batch accepted (and actually wrote) marks who died as no
    # longer living - the same step a single accept takes (#246), run once
    # here rather than per claim so one person on two records is said once.
    if accepted_claims:
        _mark_deceased_not_living(archive_root, result, accepted_claims,
                                  dry_run=dry_run, keep_living=keep_living, confirm_deceased=confirm_deceased)
    if unreadable:
        one = len(unreadable) == 1
        result.add('warning',
                   f'{", ".join(unreadable)} {"was" if one else "were"} saved as {status}, '
                   'but the record could not be read back afterwards, so nobody\'s living '
                   f'flag was checked for {"it" if one else "them"}. Run `fha lint`: W136 '
                   'lists anyone with an accepted death still treated as living (fix each '
                   'with `fha person set-living <P-id> false`).')
    if unaccepted_claims:
        _warn_still_marked(archive_root, result, [(c, None) for c in unaccepted_claims],
                           status, dry_run=dry_run)
    # The relationships: entries, for the claims this batch actually wrote
    # (or, under dry-run, previewed): every edit worked out before any person
    # record is written, as for a single claim. Parked again after being
    # accepted, a claim no longer backs a tie either.
    uncited = applied if status in _UNCITE_STATUSES else [
        str(c.get('id') or '') for c in unaccepted_claims]
    _apply_relationships(
        archive_root, result, accepted=accepted_claims, uncited=uncited,
        sources={normalize_id(str(d.get('claim_id') or '')): d.get('source_id')
                 for d in result.data['results'] if d.get('source_id')},
        dry_run=dry_run)

    if stopped is not None or write_failed is not None:
        # Name what was applied, what was not, and the exact command that
        # finishes the rest. Under dry-run nothing was WRITTEN, only previewed,
        # so the message says "previewed" and the re-run command carries EVERY
        # id (the live-run wording would instruct a decision-dropping recovery:
        # the previewed-but-unwritten claims would silently never apply). An
        # explicit --reviewed rides along either way, so a finished batch
        # never ends up split across two review dates.
        if write_failed is not None:
            result.add('error', write_failed[1])
            exit_code, status_word = EXIT_FAILURE, 'failed'
        else:
            exit_code = stopped.exit_code
            status_word = stopped.data.get('status') or 'failed'
        if stopped is not None:
            for msg in stopped.messages:
                if msg.text not in (_INDEX_REMINDER, _DRY_RUN_TRAILER):
                    result.messages.append(msg)
        applied_set = set(applied)
        not_done = [fmt_id_display(c) for c in ids if fmt_id_display(c) not in applied_set]
        reviewed_part = f' --reviewed {reviewed}' if reviewed else ''
        if reviewed_by is not None:
            reviewed_part += f' --reviewed-by "{reviewed_by.strip()}"'
        # --keep-living rides along too: a recovery command that dropped it
        # would mark the people the human chose to keep private (#250 review).
        if keep_living:
            reviewed_part += ' --keep-living'
        if confirm_deceased:
            reviewed_part += ' --confirm-deceased'
        level = 'warning' if exit_code == EXIT_WARNINGS else 'error'
        result.ok = False
        result.exit_code = exit_code
        result.data['status'] = status_word
        result.data['applied'] = applied
        if dry_run:
            all_ids = ' '.join(fmt_id_display(c) for c in ids)
            result.add(level,
                       f'Stopped at {not_done[0]}: {len(applied)} of '
                       f'{len(ids)} claims previewed - nothing was written '
                       '(dry-run). Fix the problem above, then re-run '
                       f'`fha claim {all_ids} --status {status}{reviewed_part} '
                       '--dry-run` to re-preview the whole batch.')
        else:
            done_text = ', '.join(applied) if applied else 'none'
            result.add(level,
                       f'Stopped at {not_done[0]}: {len(applied)} of {len(ids)} '
                       f'claims applied ({done_text}), the rest left as they were. Fix the '
                       'problem above, then re-run '
                       f'`fha claim {" ".join(not_done)} --status {status}{reviewed_part}` '
                       'for the rest.')
        return result

    result.data['status'] = 'ok'
    result.data['applied'] = applied
    if result.data['results']:
        result.data['reviewed'] = result.data['results'][0].get('reviewed')
    already = sum(1 for d in result.data['results'] if d.get('status') == 'already-done')
    if already:
        # Counted as applied (the archive already says what was asked), and
        # said plainly, so a rerun after a stopped batch reads as finished
        # rather than as a second round of edits.
        one = already == 1
        if already == len(ids):
            lead = f'All {already} claims'
        else:
            lead = f'{already} of the {len(ids)} claims'
        if dry_run:
            verb, outcome = ('is' if one else 'are'), 'would be'
        else:
            verb, outcome = ('was' if one else 'were'), 'was'
        result.add('info',
                   f'{lead} {verb} already {status} with that review date - '
                   f'nothing {outcome} rewritten for {"it" if one else "them"}.')
    if dry_run:
        result.add('info',
                   f'[dry-run] {len(ids)} claims previewed. No file written. '
                   'Re-run without --dry-run to apply.')
    elif result.changed:
        result.add('info',
                   'Reminder: run `fha index` so the new statuses enter the query surface.',
                   next_step='fha index')
    return result


# ── Top-level operation: fha claim new ──────────────────────────────────────────

def _render_new_claim_lines(
    cid: str, claim_type: str, value: str, *,
    persons: list[str], date: str | None, place: str | None, place_text: str | None,
    subtype: str | None, status: str, reviewed: str | None, confidence: str,
    negated: bool = False, information: str | None = None, evidence: str | None = None,
    anchor: str | None = None, notes: str | None = None, reviewed_by: str | None = None,
    person_names: dict[str, str] | None = None, roles: RoleMap | None = None,
) -> list[str]:
    """Build the YAML lines for one brand-new claim item (SPEC §8.4 field order).

    Field order mirrors SPEC §8.4's illustrative block (value, id, type,
    persons, date, place, status, confidence, reviewed, notes), with `subtype`
    moved into its natural slot right after `type` - SPEC lists subtype among
    the "other optional fields" at the end of the block, but it qualifies
    type, so a human skimming the item reads it more naturally there.
    `negated: true` sits there too, for the same reason: it inverts what the
    type asserts (a negated marriage claim means "confirmed never married"),
    so it must be visible before the reader reaches the value's details.
    `information` (issue #50) lands where SPEC §8.4's own illustrative block
    lists it, among the "other optional fields" right after `place_text`.
    `evidence` keeps its PRE-EXISTING slot right after `confidence` (where
    the negated-absence case already wrote `evidence: negative` before this
    issue) rather than moving to its SPEC-illustrated spot - the two cases
    (an explicit `--evidence`, an implicit one from `--negated`) render
    through the same line, so there is only one slot to place. `anchor`
    lands right after `evidence`, `reviewed_by` (who decided, SPEC §8.4) right
    after the `reviewed` date it belongs to, and `notes` in its
    SPEC-illustrated slot after those.

    `confidence` is always written: SPEC §8.5 marks it required on every claim
    (lint E010, the same required set as `persons`), and the same section
    directs tooling to DEFAULT it from source_type rather than leave it
    missing - `run_claim_new` resolves the default (`_lib.default_confidence`)
    or takes the human's --confidence override, so by the time this renderer
    runs the value is settled. `information`/`notes` are SPEC-legal fields
    this verb used to always leave unset (lint only pings them
    informationally) and now write when the caller supplies them (issue #50).
    `evidence` is set whenever the caller supplies one, OR whenever `negated`
    is true - SPEC §8.6 pairs a confirmed absence with `evidence: negative`,
    and writing one without the other would be a half-recorded conclusion;
    `run_claim_new` refuses an `--evidence` that contradicts `--negated`
    before this renderer ever runs, so the two never disagree here.
    """
    lines = [
        f'- value: {_yaml_inline(value)}',
        f'  id: {fmt_id_display(cid)}',
        f'  type: {claim_type}',
    ]
    if subtype:
        lines.append(f'  subtype: {_yaml_inline(subtype)}')
    if negated:
        lines.append('  negated: true')
    if persons:
        # One person per line with the name beside the ID (SPEC §8.7), so
        # the claim says who it is about to a reader without the tools.
        lines += link_list_lines('persons', persons, person_names, indent='  ')
    if roles:
        # Who is who, straight under who is there. Bare p-ids (SPEC §8.7).
        lines.append('  roles:')
        lines += [f'    {word}: [{", ".join(fmt_id_display(p) for p in ids)}]'
                  for word, ids in roles.items()]
    if date:
        lines.append(f'  date: {yaml_edtf(date)}')
    if place:
        lines.append(f'  place: {fmt_id_display(normalize_id(place))}')
    if place_text:
        # Not an elif: the registry link and the source-as-written wording
        # are different facts and legally coexist on one claim (SPEC §15).
        lines.append(f'  place_text: {_yaml_inline(place_text)}')
    if information:
        lines.append(f'  information: {information}')
    lines.append(f'  status: {status}')
    lines.append(f'  confidence: {confidence}')
    effective_evidence = evidence if evidence is not None else ('negative' if negated else None)
    if effective_evidence:
        lines.append(f'  evidence: {effective_evidence}')
    if anchor:
        lines.append(f'  anchor: {_yaml_inline(anchor)}')
    if status == 'accepted' and reviewed:
        lines.append(f'  reviewed: {reviewed}')
        if reviewed_by:
            lines.append(f'  reviewed_by: {_yaml_inline(reviewed_by)}')
    if notes:
        lines.append(f'  notes: {_yaml_inline(notes)}')
    return lines


@dataclasses.dataclass
class SourceInHand:
    """One source `fha claim new --from-file` is adding facts to, and what that
    run looks up once for all its records. Each fact is added to `text`, and
    the run writes the record when all of them are in it."""
    path: Path
    text: str
    ids: IdsInUse                                   # every id in the archive, and those drawn since
    index: Callable[[], tuple]                      # `open_index_quietly`, for `recorded_kin_between`
    places: Callable[[], dict]                      # the arguments of `match_place_text_to_registry`
    kin_facts: Callable[[str, str], list[dict]]     # what the whole file says of who is a child of whom, for two people


@listing_people_once()
def run_claim_new(
    archive_root: Path,
    *,
    source_id: str,
    claim_type: str,
    value: str,
    date: str | None = None,
    place: str | None = None,
    place_text: str | None = None,
    persons: list[str] | None = None,
    subtype: str | None = None,
    status: str = 'accepted',
    confidence: str | None = None,
    negated: bool = False,
    information: str | None = None,
    evidence: str | None = None,
    anchor: str | None = None,
    notes: str | None = None,
    dry_run: bool = False,
    claim_id: str | None = None,
    keep_living: bool = False,
    confirm_deceased: bool = False,
    reviewed_by: str | None = None,
    roles: RoleMap | None = None,
    _trial: Callable[[str], str | None] | None = None,
    _in_hand: SourceInHand | None = None,
) -> Result:
    """Mint a brand-new claim onto an existing source's `## Claims` block.

    `negated=True` mints a SPEC §8.6 confirmed absence - "we researched and it
    did not happen" - writing `negated: true` plus its §8.6 pairing
    `evidence: negative` (e.g. `--type marriage --negated --value "no marriage
    found"` = confirmed never married). This is the authoring path the BACKLOG
    long noted was missing: the negative fact is a normal claim of its type,
    so everything downstream already understands it (lint counts a negated
    marriage toward vitals completeness, xref treats opposite polarity as a
    contradiction candidate, cooccur/find exclude negated claims from
    positive-evidence surfaces). `--evidence` that contradicts `--negated`
    (anything but `negative`) is refused before any write - SPEC §8.6's
    pairing is mandatory, not a default that a conflicting override silently
    wins over.

    `information`/`evidence`/`anchor`/`notes` (issue #50) are the Mills
    analysis fields and free-text context SPEC §8.4 already allows on every
    claim; before this build `fha claim new` never wrote them, so every claim
    minted this way landed missing them and - for `notes` on a substantive or
    low-confidence-vital claim - immediately tripped the linter's own W109.
    `information`/`evidence` are validated against SPEC §8.5's closed
    vocabularies (shared with the edit verb via `_validate_field_args`);
    `anchor`/`notes` are free text, quoted the same way `place_text` is.

    `claim_id` is NOT a CLI flag - `fha claim new` always mints its own id,
    same as before. It exists for a caller (`fha serve`'s claim.new verb)
    that already ran this SAME function once as a dry run and is now re-
    running it live: reusing that earlier call's minted id here means the
    apply commits exactly the claim the human previewed, instead of
    `mint_ids` drawing a fresh random id on the second call (P2 codex
    finding, round 5, PR #30 - the workbench's two-step preview/apply flow
    otherwise shows one id and creates another). Still collision-checked
    against the whole tree, same as a freshly-minted id would be - a stale
    preview (something else changed the archive in between) is refused, not
    silently reused.

    `data` is {'status': 'ok'|'invalid-id'|'invalid-type'|'invalid-status'|
    'refused'|'failed'|'not-found', 'claim_id', 'source_id'}. On a real write
    the source `.md` is listed in `changed`; `--dry-run` previews the exact
    block that would be appended and writes nothing.

    Default `status='accepted'` is deliberate, and is NOT the same kind of
    optional as `run_claim`'s status (that one is optional because a
    field-only edit needs no status move at all): here a human typing this
    command IS the review gate AGENTS.md requires, so directing this tool at
    the default needs no extra ceremony - `reviewed:` is stamped to today
    automatically, with `reviewed_by: human` beside it (or the name given as
    `reviewed_by`, SPEC §8.4). A `suggested` claim gets neither: it is a
    draft awaiting that decision, and `reviewed_by` is refused with it. An AI caller is bound by the same AGENTS.md contract to
    pass `status='suggested'` explicitly; this function cannot tell who is
    calling it, so the default assumes the human case and lets an automated
    caller opt out.

    `roles` (`--role`) says who is who, and a `relationship` claim needs it
    (`_relationship_problem`). `--persons`
    is OPTIONAL: a claim may legitimately be minted before its persons are
    linked (a source often names one, then more get attached during review),
    but the result carries a warning naming the follow-up command so the gap
    does not go unnoticed. `confidence` (required on every claim, SPEC §8.5)
    is defaulted from the source's `source_type` when not given - the
    spec-directed behavior ("Tooling defaults confidence from source_type") -
    with a message saying what was chosen and how to override.

    Every write funnels through `_lib.append_claim_to_source`, which raises
    `ClaimEditRefused` (caught here as `_ClaimEditRefused`) rather than ever
    saving a rewrite that would corrupt the block - the same insurance
    `run_confirm_cooccur` relies on for the identical append step.

    `place_text` given with no `place` is looked up against the registry
    before the claim is rendered (issue #79 point 3) - an exact match mints
    the claim with `place:` already attached, reported as ALREADY attached
    on a live write, or as something that WOULD be attached under
    `--dry-run` (Codex review, PR #150 - the two must never say
    contradictory things in one preview); a near match is only noted, never
    attached; a miss mints exactly as before, `place_text:` alone. If
    `places/places.yaml` exists but could not be parsed, the lookup cannot
    run at all - the claim still mints with `place_text` unlinked, but a
    warning names the parse problem and points at `fha lint`, rather than
    looking like an ordinary miss. `_trial` is `run_claim`'s.

    With `_in_hand` (a suggested claim of `--from-file`) the claim goes into
    the text held there and nothing is written; `data['claim']` is the claim
    as it stands in it. A refusal then prints no command, which would write
    one fact of the file by itself.
    """
    asked = dict(locals())
    result = Result(data={'status': None, 'claim_id': None, 'source_id': None})

    if not (is_valid_id(source_id) and id_type_of(source_id) == 'S'):
        return _fail(result, 'invalid-id',
                     f'{source_id!r} is not a valid source ID. s-ids look like s-fa1234567b.')

    sid = normalize_id(source_id)
    result.data['source_id'] = fmt_id_display(sid)

    if not value or not value.strip():
        return _fail(result, 'failed',
                     '--value cannot be empty - a claim needs its human-readable summary.')

    problem = _claim_type_problem(claim_type)
    if problem is not None:
        return _fail(result, 'invalid-type', problem)

    if status not in NEW_CLAIM_STATUSES:
        return _fail(result, 'invalid-status',
                     f'{status!r} is not a status `fha claim new` can mint at. Use one of: '
                     f'{", ".join(NEW_CLAIM_STATUSES)}. (Review moves a claim on to disputed/'
                     'rejected/superseded later, with `fha claim <C-id> --status …`.)')
    if reviewed_by is not None:
        if status != 'accepted':
            return _fail(result, 'failed',
                         '--reviewed-by records who accepted the claim, and a suggested '
                         'claim has not been reviewed yet. Drop --reviewed-by, or mint it '
                         'accepted (the default) if this is your decision.')
        problem = _reviewed_by_problem(reviewed_by)
        if problem is not None:
            return _fail(result, 'failed', problem)
        reviewed_by = reviewed_by.strip()

    if negated and evidence is not None and evidence != 'negative':
        return _fail(result, 'refused',
                     f'--negated records a confirmed absence, which SPEC §8.6 pairs with '
                     f'evidence: negative - --evidence {evidence!r} contradicts that. Drop '
                     '--evidence to let --negated set it automatically, or drop --negated '
                     'if this is not a confirmed-absence claim.')

    # The place/place_text/confidence/date/persons/information/evidence checks
    # are shared verbatim with `run_claim`'s edit verb - one helper, identical
    # wording (SPEC §8.4/§8.5).
    refusal, normalized_date, persons_norm = _validate_field_args(
        result, archive_root, place=place, place_text=place_text,
        persons=persons, confidence=confidence, date=date,
        information=information, evidence=evidence)
    if refusal is not None:
        return refusal
    # This verb builds a fresh claim, so an unset persons list is the empty
    # list (a claim minted before its people are linked), not "leave it alone".
    if persons_norm is None:
        persons_norm = []
    refusal, roles_norm = _checked_roles(archive_root, result, roles)
    if refusal is not None:
        return refusal

    source_path = _in_hand.path if _in_hand else locate_source_record(archive_root, sid)
    if source_path is None:
        return _notfound(
            result, _no_source(archive_root, sid),
            next_step='fha find ' + fmt_id_display(sid))
    try:
        before = _in_hand.text if _in_hand else read_text_exact(source_path)
    except OSError as e:
        return _fail(result, 'failed', f'cannot read {source_path}: {e}',
                     next_step='Check the file is not open in another program and try again.')

    typed_place, typed_confidence, typed_reviewed_by = place, confidence, reviewed_by
    typed_persons, typed_roles = persons_norm, roles_norm

    def command(roles: RoleMap | None = None, *, people: list[str] | None = None,
                confirm: bool = False) -> str:
        roles = (typed_roles if roles is None else roles) or {}
        people = typed_persons if people is None else people
        return ' '.join(w for w in (
            fha_launcher(), 'claim new',
            _typed_flags(('--source', fmt_id_display(sid)), ('--type', claim_type),
                         ('--value', value), ('--date', date),
                         ('--place', typed_place), ('--place-text', place_text)),
            # Anyone with a part is on the new claim without being listed too.
            _persons_flag(people) if set(people) - set(_role_people(roles)) else '',
            _role_flags(roles),
            _typed_flags(('--subtype', subtype), ('--negated', negated),
                         ('--confidence', typed_confidence), ('--information', information),
                         ('--evidence', evidence), ('--anchor', anchor), ('--notes', notes),
                         ('--reviewed-by', typed_reviewed_by), ('--keep-living', keep_living),
                         ('--confirm-deceased', confirm_deceased or confirm), ('--status', status),
                         ('--dry-run', dry_run)),
        ) if w)

    find = _trial or _name_finder(archive_root)
    offer = _offering(run_claim_new, asked, command, {}, claim_type, find)
    if _in_hand:
        def offer(*_parts: object, **_more: object) -> tuple[Way, ...]:
            return ()
    settled = _settle_roles(
        archive_root, {'negated': negated}, claim_type, persons_norm, roles_norm, fill_couple=True,
        retyped=False, offer=offer, find=find,
        kin=lambda a, b: recorded_kin_between(
            archive_root, a, b, [*(claims_in_text(before) or []), *(_in_hand.kin_facts(a, b) if _in_hand else ())],
            index=_in_hand.index() if _in_hand else None))
    if settled.problem is not None:
        return _refuse(result, settled.problem)
    persons_norm, roles_norm = settled.persons or [], settled.roles
    if claim_type == 'relationship':
        problem = _relationship_problem(
            archive_root, {'type': claim_type, 'subtype': subtype, 'persons': persons_norm,
                           'roles': roles_norm}, persons_norm, offer, find)
        if problem is not None:
            return _refuse(result, problem)
    _say_what_makes_no_tie(result, typed_roles)

    # Issue #79 point 3 - "resolve at write time": a brand-new claim has no
    # place: yet by definition, so this is the primary case the feature
    # targets. Only an exact registry match auto-attaches; see
    # _resolve_place_text_for_write / match_place_text_to_registry.
    place_match = _resolve_place_text_for_write(
        archive_root, place, place_text, known=_in_hand and _in_hand.places)
    if place_match is not None and place_match['tier'] == 'exact':
        place = place_match['place_id']

    if claim_id:
        if not (is_valid_id(claim_id) and id_type_of(claim_id) == 'C'):
            return _fail(result, 'invalid-id', f'{claim_id!r} is not a valid c-id. c-ids look like c-fd0000001a.')
        cid = normalize_id(claim_id)
        if not _in_hand and ids_in_use(archive_root, [cid]):
            return _fail(
                result, 'refused',
                f'{fmt_id_display(cid)} already exists in the archive - the earlier '
                'preview is stale (something else changed since). Preview again, '
                'then apply.')
    else:
        cid = 'c-0000000000' if _trial else mint_ids(
            'C', 1, archive_root, used=_in_hand and _in_hand.ids)[0]
    result.data['claim_id'] = fmt_id_display(cid)

    # Confidence is required on every claim (SPEC §8.5) and the same section
    # directs tooling to default it from the source's type rather than leave
    # the field missing. Read the source's own record for its source_type; a
    # record that will not parse still gets the conservative 'medium'.
    if confidence is None:
        try:
            source_meta = read_record(source_path).get('meta') or {}
        except Exception:
            source_meta = {}
        source_type = source_meta.get('source_type')
        confidence = default_confidence(source_type)
        described = f'from source type {source_type!r}' if source_type else \
            'no source_type on the record, so the conservative middle'
        result.add('info',
                   f'confidence defaulted to {confidence} ({described} - SPEC §8.5 rubric). '
                   'Pass --confidence high|medium|low to override.')

    reviewed = _today() if status == 'accepted' else None
    if status == 'accepted' and reviewed_by is None:
        reviewed_by = 'human'
    if negated:
        result.add('info',
                   f'Minting a confirmed ABSENCE (SPEC §8.6): this records that the {claim_type} '
                   'did NOT happen, after research - written as `negated: true` with '
                   '`evidence: negative`. Put the searches that justify it in the source record '
                   '(a proof-argument source is the usual home).')
    names = record_display_names(archive_root, [*persons_norm, *_role_people(roles_norm)])
    who = _naming(names)
    item_lines = _render_new_claim_lines(
        cid, claim_type, value, persons=persons_norm, date=normalized_date,
        place=place, place_text=place_text, subtype=subtype, status=status, reviewed=reviewed,
        confidence=confidence, negated=negated, information=information, evidence=evidence,
        anchor=anchor, notes=notes, reviewed_by=reviewed_by,
        person_names=names,
        roles=roles_norm,
    )

    try:
        after, changed = append_claim_to_source(before, item_lines)
    except ClaimEditRefused as e:
        return _fail(result, 'refused',
                     f'{fmt_id_display(cid)} in {source_path}: {e} Nothing was written.')

    if not changed:
        return _notfound(
            result,
            f'{source_path} has no `## Claims` block to append to. Add the block by hand '
            '(see SPEC.md §14 for the shape), then retry.')

    if not persons_norm:
        result.add('warning',
                   f'{fmt_id_display(cid)} has no persons: yet - `fha lint` will flag it until '
                   f'you link one: `fha claim {fmt_id_display(cid)} --persons P-id[,P-id...]`.')
    # The registry-error warning names the write's OUTCOME ("was"/"would
    # still be written"), so its result.add() is deferred to the branch
    # that knows the outcome (Codex review, PR #150 follow-up) - built here,
    # emitted below, never up front where a live write that goes on to FAIL
    # would show the false-success wording in the same breath as the error.
    registry_error_note = None
    if place_match is not None:
        if place_match.get('registry_error'):
            registry_error_note = place_match['registry_error']
        note = _place_match_note(fmt_id_display(cid), place_match, dry_run=dry_run)
        if note is not None:
            result.add('info', note)
    if place is not None and not _place_known_in_index(archive_root, place):
        result.add('warning',
                   f'--place {fmt_id_display(normalize_id(place))} was not found in the place '
                   'index (it may be new, or `.cache/index.sqlite` may be stale) - the claim '
                   'was still created. Run `fha index` to refresh, or check the id with '
                   f'`fha find {fmt_id_display(normalize_id(place))}`.')

    kind = f'negated {claim_type} (confirmed absence)' if negated else claim_type
    summary = f'{fmt_id_display(cid)}: {kind} ({status}) on {fmt_id_display(sid)}'
    # information/evidence are closed-vocabulary (like run_claim's own
    # changed_bits), so they are named inline here too rather than through
    # _echo_field_lines - without this, a caller passing --information/
    # --evidence to `claim new` never saw what was actually minted, the
    # exact issue #54 blind spot this verb otherwise closes.
    if information is not None:
        summary += f'; information -> {information}'
    if evidence is not None:
        summary += f'; evidence -> {evidence}'
    if set(persons_norm) - set(_role_people(roles_norm)):
        summary += '; persons -> [' + ', '.join(map(who, persons_norm)) + ']'
    if roles_norm is not None:
        summary += f'; roles -> {_roles_text(roles_norm, who)}'

    # Minting an accepted death is accepting it: the same step as `fha claim
    # C-x --status accepted` (#246).
    accepted_now = None
    # The claim exactly as it is appended (#250 review: judge what is
    # written), falling back to the fields this call rendered.
    minted = claim_in_text(after, cid) or {
        'id': cid, 'type': claim_type, 'persons': list(persons_norm or []),
        'status': status, 'negated': bool(negated)}
    if status == 'accepted':
        accepted_now = minted
        question = _accept_question(archive_root, accepted_now,
                                    f'This {claim_type} was not recorded', offer, find,
                                    confirm_deceased=confirm_deceased)
        if question is not None:
            return _refuse(result, question)
    if _trial:
        result.data['claim'] = minted
        return result
    if _in_hand:
        _in_hand.text = reapply_newline(after, before)
        result.data.update(status='ok', claim=minted)
        _say_parts(result, settled, claim_type, who, None if dry_run else fmt_id_display(cid),
                   dry_run=dry_run)
        _say_whose_event(archive_root, result, minted, dry_run=dry_run, new=dry_run)
        if registry_error_note is not None:
            result.add('warning', _place_registry_error_note(
                place_text, registry_error_note, dry_run=dry_run))
        return result

    if dry_run:
        result.data['status'] = 'ok'
        result.add('info', f'[dry-run] Would mint {summary}')
        _say_parts(result, settled, claim_type, who, None, dry_run=True)
        _say_whose_event(archive_root, result, minted, dry_run=True, new=True)
        for dline in difflib.unified_diff(
            before.splitlines(), after.splitlines(),
            fromfile=f'{source_path} (before)', tofile=f'{source_path} (after)', lineterm='',
        ):
            result.add('info', dline)
        if registry_error_note is not None:
            result.add('warning', _place_registry_error_note(place_text, registry_error_note, dry_run=True))
        if accepted_now is not None:
            _mark_deceased_not_living(archive_root, result, [accepted_now],
                                      dry_run=True, keep_living=keep_living, confirm_deceased=confirm_deceased)
            _apply_relationships(archive_root, result, accepted=[accepted_now],
                                 sources={cid: sid}, dry_run=True)
        result.add('info', '[dry-run] No file written. Re-run without --dry-run to apply.')
        return result

    try:
        # Atomic, same as run_claim: a source record is often the sole copy of
        # its evidence, so a failed mint must leave it untouched, not truncated.
        write_text_exact_atomic(source_path, reapply_newline(after, before))
    except OSError as e:
        return _fail(result, 'failed', f'cannot write {source_path}: {e}',
                     next_step='Check the file is not open elsewhere and the folder is writable, then retry.')

    if registry_error_note is not None:
        result.add('warning', _place_registry_error_note(place_text, registry_error_note, dry_run=False))
    result.data['status'] = 'ok'
    result.note_changed(source_path)
    result.add('info', f'Minted {summary}', path=source_path)
    # Issue #54, extended to the mint path: a live write's summary line never
    # showed the free-text values it just wrote, so the same silent-mangling
    # blind spot existed here too (a mint is a write like any other). value
    # is always given (required); place_text/anchor/notes are optional.
    for line in _echo_field_lines(value=value, place_text=place_text, anchor=anchor, notes=notes):
        result.add('info', line)
    _say_parts(result, settled, claim_type, who, fmt_id_display(cid))
    _say_whose_event(archive_root, result, minted)
    if accepted_now is not None:
        _mark_deceased_not_living(archive_root, result, [accepted_now],
                                  keep_living=keep_living, confirm_deceased=confirm_deceased)
        _apply_relationships(archive_root, result, accepted=[accepted_now], sources={cid: sid})
    if status == 'suggested':
        result.add('info',
                   'Minted as `suggested` - review it with '
                   f'`fha claim {fmt_id_display(cid)} --status accepted` before treating it as fact.',
                   next_step=f'fha claim {fmt_id_display(cid)} --status accepted')
    result.add('info', 'Reminder: run `fha index` so the new claim enters the query surface.',
               next_step='fha index')
    return result


# ── CLI ───────────────────────────────────────────────────────────────────────

def _cmd_claim(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    # `--persons ""` is kept as an EMPTY list, not dropped: dropping it made
    # the engine say "pass at least one of ... --persons" to someone who had
    # just passed it (#273). run_claim refuses the empty list in plain words.
    persons = None
    if getattr(args, 'persons', None) is not None:
        persons = [p.strip() for p in args.persons.split(',') if p.strip()]

    roles, problem = _parse_role_args(getattr(args, 'roles', None))
    if problem is not None:
        print(f'ERROR: {problem}', file=sys.stderr)
        return EXIT_FAILURE

    # One front door for one id or several: run_claim_batch delegates a single
    # distinct id straight to run_claim, so the old single-claim behavior
    # (field edits included) is unchanged, and a batch gets the status-only
    # gate plus all-or-nothing validation.
    result = run_claim_batch(
        archive_root,
        claim_ids=list(args.claim_ids),
        status=getattr(args, 'status', None),
        reviewed=getattr(args, 'reviewed', None),
        reviewed_by=getattr(args, 'reviewed_by', None),
        value=getattr(args, 'value', None),
        date=getattr(args, 'date', None),
        claim_type=getattr(args, 'claim_type', None),
        place=getattr(args, 'place', None),
        place_text=getattr(args, 'place_text', None),
        persons=persons,
        roles=roles,
        confidence=getattr(args, 'confidence', None),
        information=getattr(args, 'information', None),
        evidence=getattr(args, 'evidence', None),
        anchor=getattr(args, 'anchor', None),
        notes=getattr(args, 'notes', None),
        clear=getattr(args, 'clear', None),
        dry_run=bool(getattr(args, 'dry_run', False)),
        keep_living=bool(getattr(args, 'keep_living', False)),
        confirm_deceased=bool(getattr(args, 'confirm_deceased', False)),
    )
    # A batch is one write, so the index catches up once for all its claims.
    result = index_after_write(result, archive_root, command='fha claim',
                               dry_run=bool(getattr(args, 'dry_run', False)))
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


FILE_RUN_LOCK = 'claim-file.lock'    # beside heavy-run.lock in .cache/


def _cmd_claim_new_from_file(args: argparse.Namespace) -> int:
    """`fha claim new --from-file`: many records at once (claim_file.py).

    One run at a time on an archive, from before the file is read until the
    index is up to date: a second run of the same file then finds the ids the
    first one noted in it, and makes nobody twice. The lock is its own, so a
    build of the site that takes hours holds up no filing. A preview writes
    nothing and waits for nobody."""
    from claim_file import run_claims_from_file     # only here: one fact by itself needs none of it
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    turn = contextlib.nullcontext() if args.dry_run else heavy_run_lock_or_refusal(
        archive_root, 'fha claim new --from-file', wait=not args.no_wait, name=FILE_RUN_LOCK)
    with turn as refused:
        if refused:
            result = result_fail(Result(data={'status': None, 'dry_run': False, 'records': []}), 'busy', refused)
        else:
            result = run_claims_from_file(archive_root, args.from_file, new_claim=run_claim_new,
                                          in_hand=SourceInHand, dry_run=args.dry_run)
            let_others_in()                     # the index takes a while, and no record is written any more
            result = index_after_write(result, archive_root, command='fha claim new', dry_run=args.dry_run,
                                       also=result.data.get('index_behind') or ())
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
        return result.exit_code
    for msg in result.messages:
        print(msg.text, file=sys.stderr if msg.level == 'error' else sys.stdout)
    return result.exit_code


def _cmd_claim_new(args: argparse.Namespace) -> int:
    if args.from_file is not None:
        alone = [f'--{_FLAG_NAMES.get(name, name).replace("_", "-")}' for name in _ONE_FACT_ARGS
                 if getattr(args, name) not in (None, False)]
        if alone:
            args.usage_error(f'--from-file takes everything from the file, so leave out {", ".join(alone)}')
        return _cmd_claim_new_from_file(args)
    missing = [flag for flag, value in (('--source', args.source_id), ('--type', args.claim_type),
                                        ('--value', args.value)) if value is None]
    if missing:
        args.usage_error(f'the following arguments are required: {", ".join(missing)} (or --from-file)')
    for flag, given in (('--json', args.json), ('--no-wait', args.no_wait)):
        if given:
            args.usage_error(f'{flag} goes with --from-file')
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    persons = None
    if getattr(args, 'persons', None):
        persons = [p.strip() for p in args.persons.split(',') if p.strip()]
    roles, problem = _parse_role_args(getattr(args, 'roles', None))
    if problem is not None:
        print(f'ERROR: {problem}', file=sys.stderr)
        return EXIT_FAILURE

    result = run_claim_new(
        archive_root,
        source_id=args.source_id,
        claim_type=args.claim_type,
        value=args.value,
        date=getattr(args, 'date', None),
        place=getattr(args, 'place', None),
        place_text=getattr(args, 'place_text', None),
        persons=persons,
        subtype=getattr(args, 'subtype', None),
        status=args.status or 'accepted',
        confidence=getattr(args, 'confidence', None),
        negated=bool(getattr(args, 'negated', False)),
        information=getattr(args, 'information', None),
        evidence=getattr(args, 'evidence', None),
        anchor=getattr(args, 'anchor', None),
        notes=getattr(args, 'notes', None),
        dry_run=bool(getattr(args, 'dry_run', False)),
        keep_living=bool(getattr(args, 'keep_living', False)),
        confirm_deceased=bool(getattr(args, 'confirm_deceased', False)),
        reviewed_by=getattr(args, 'reviewed_by', None),
        roles=roles,
    )
    result = index_after_write(result, archive_root, command='fha claim new',
                               dry_run=bool(getattr(args, 'dry_run', False)))
    for msg in result.messages:
        stream = sys.stderr if msg.level == 'error' else sys.stdout
        prefix = 'ERROR: ' if msg.level == 'error' else ''
        print(f'{prefix}{msg.text}', file=stream)
    return result.exit_code


# ── fha claim list: the open facts ─────────────────────────────────────────────

# An open fact: drafted (`status: suggested`), and nobody has said yes or no.
# "Looked at" is one with a `reviewed:` date (SPEC §8.1): he read it and left it
# open. Written with the status as a plain comparison, so that SQLite reads the
# lookup that holds only these (`idx_claims_open`) and not every claim.
_OPEN_SQL = "c.status = 'suggested'"
_LOOKED_AT_SQL = "COALESCE(c.reviewed, '') != ''"

# "One of these ids", as one parameter however many there are.
_AMONG_IDS = 'IN (SELECT value FROM json_each(?))'


# What a claim that says "researched, and it did not happen" (`negated: true`, SPEC
# §8.6) is shown with. Its own wording need not say it ("Service in the war"), and
# without this it could be accepted as something that happened.
DID_NOT_HAPPEN = 'searched for, and it did not happen'


def _open_where(looked_at: bool | None, people: Iterable[str] | None,
                sources: Iterable[str] | None) -> tuple[str, list[str]]:
    """The WHERE clause and its parameters for `read_open_facts`."""
    where, args = _OPEN_SQL, []
    if looked_at is not None:
        where += f" AND {'' if looked_at else 'NOT '}({_LOOKED_AT_SQL})"
    if people is not None or sources is not None:
        where += (f' AND (c.source_id {_AMONG_IDS} OR c.id IN '
                  f'(SELECT claim_id FROM claim_persons WHERE person_id {_AMONG_IDS}))')
        args = [json.dumps(sorted(sources or ())), json.dumps(sorted(people or ()))]
    return where, args


def count_open_facts(conn: sqlite3.Connection, *, looked_at: bool | None = None,
                     people: Iterable[str] | None = None,
                     sources: Iterable[str] | None = None) -> tuple[int, int, int]:
    """(open facts, the records they are on, how many he looked at and left open)."""
    where, args = _open_where(looked_at, people, sources)
    facts, records, looked = conn.execute(
        f'SELECT COUNT(*), COUNT(DISTINCT c.source_id), TOTAL({_LOOKED_AT_SQL}) '
        f'FROM claims c WHERE {where}', args).fetchone()
    return facts, records, int(looked)


def read_open_facts(conn: sqlite3.Connection, *, looked_at: bool | None = None,
                    people: Iterable[str] | None = None,
                    sources: Iterable[str] | None = None,
                    limit: int | None = None) -> list[dict]:
    """The open facts, record by record: every one, or only those he has
    (`looked_at=True`) or has not (`False`) looked at, naming one of `people` or
    on one of `sources`, the first `limit` of them.

    Each is the claim's own columns (`id`, `type`, `value`, `date_edtf`, ...)
    with `source_title`, `place_name` (the registered place's name),
    `people`: [(p-id, name or None)] in the claim's own order, and `roles`: who
    is who on it (`_lib.claim_role_lines`). The one reader of them, so the list
    in the terminal and the Review page cannot differ."""
    where, args = _open_where(looked_at, people, sources)
    facts = [dict(zip(_OPEN_FACT_COLUMNS, row)) for row in conn.execute(
        'SELECT c.id, c.source_id, s.title, c.type, c.subtype, c.value, c.date_edtf, '
        'c.place_id, c.place_text, p.name, c.negated, c.confidence, c.information, '
        'c.evidence, c.anchor, c.notes, c.reviewed '
        'FROM claims c LEFT JOIN sources s ON s.id = c.source_id '
        'LEFT JOIN places p ON p.id = c.place_id '
        f'WHERE {where} ORDER BY c.source_id, c.id LIMIT ?',
        [*args, -1 if limit is None else limit])]
    named: dict[str, list[tuple[str, str | None]]] = {fact['id']: [] for fact in facts}
    parts: dict[str, list[tuple[str, str | None]]] = {fact['id']: [] for fact in facts}
    for cid, pid, name, role in conn.execute(
            'SELECT cp.claim_id, cp.person_id, n.name, cp.role FROM claim_persons cp '
            f'LEFT JOIN persons n ON n.id = cp.person_id WHERE cp.claim_id {_AMONG_IDS} '
            'ORDER BY cp.rowid', (json.dumps(list(named)),)):
        named[cid].append((pid, name or None))
        parts[cid].append((pid, role))
    for fact in facts:
        fact['people'] = named[fact['id']]
        fact['roles'] = claim_role_lines(parts[fact['id']])
    return facts


_OPEN_FACT_COLUMNS = (
    'id', 'source_id', 'source_title', 'type', 'subtype', 'value', 'date_edtf',
    'place_id', 'place_text', 'place_name', 'negated', 'confidence', 'information',
    'evidence', 'anchor', 'notes', 'reviewed')


def run_claim_list(archive_root: Path, *, around: list[str] | None = None,
                   limit: int | None = None) -> Result:
    """Every open fact, from the index alone: no record file is opened and
    nothing is written.

    `around` (person or source ids, a merged one followed to the record that
    stays) keeps the facts that name one of those people or are on one of those
    records. `data` is {'total', 'records', 'looked_at', 'shown', 'more',
    'around', 'facts'}: the first three count every fact that fits, `more` is how
    many `limit` left off, and `around` is what was asked about, {'id', 'name'}."""
    result = Result(data={'total': 0, 'records': 0, 'looked_at': 0, 'shown': 0,
                          'more': 0, 'around': [], 'facts': []})
    conn = open_index_db(archive_root, ('persons', 'sources', 'claims', 'claim_persons'))
    if conn is None:
        # open_index_db has already said why.
        result.ok, result.exit_code = False, EXIT_FAILURE
        return result
    try:
        people = sources = None
        if around is not None:
            people, sources = set(), set()
            for raw in around:
                given = normalize_id(raw)
                record = index_person_survivor(conn, given)
                name = conn.execute('SELECT name FROM persons WHERE id = ?', (record,)).fetchone()
                if name:
                    people.add(record)
                else:
                    if not conn.execute('SELECT 1 FROM sources WHERE id = ?', (record,)).fetchone():
                        record = merged_source_holder(conn, given)
                    if record is None:
                        return _fail(
                            result, 'not-found',
                            f'{raw} is not a person or a source in the index. Check the '
                            'ID with `fha find`; if the record is new, run `fha index` first.')
                    sources.add(record)
                    name = conn.execute('SELECT title FROM sources WHERE id = ?', (record,)).fetchone()
                result.data['around'].append({'id': fmt_id_display(record), 'name': name[0]})
                if record != given:
                    result.add('info', f'{fmt_id_display(given)} was merged into '
                                       f'{fmt_id_display(record)}; showing the facts around '
                                       f'{fmt_id_display(record)}.')
        total, records, looked_at = count_open_facts(conn, people=people, sources=sources)
        facts = read_open_facts(conn, people=people, sources=sources, limit=limit)
    except sqlite3.Error:
        return _fail(result, 'failed', '.cache/index.sqlite cannot be read. Run `fha index` to '
                                       'rebuild it, then ask again.')
    finally:
        conn.close()
    result.data.update(total=total, records=records, looked_at=looked_at, shown=len(facts),
                       more=total - len(facts), facts=[_open_fact_json(f) for f in facts])
    return result


def _open_fact_json(fact: dict) -> dict:
    """One open fact as `--json` gives it: ids as they are shown elsewhere,
    every field, null where the claim says nothing."""
    out: dict = {key: fact[key] or None for key in _OPEN_FACT_COLUMNS}
    for key in ('id', 'source_id', 'place_id'):
        out[key] = fmt_id_display(out[key]) if out[key] else None
    out['negated'] = bool(fact['negated'])
    out['people'] = [{'id': fmt_id_display(pid), 'name': name} for pid, name in fact['people']]
    return out


def _open_fact_lines(fact: dict) -> list[str]:
    """One open fact in the terminal, under its record's heading."""
    kind = fact['type'] + (f" ({fact['subtype']})" if fact['subtype'] else '')
    said = f"  {fact['id']}  {kind}: {fact['value'] or '(no wording)'}"
    if fact['negated']:
        said += f'  [{DID_NOT_HAPPEN}]'
    people = ', '.join(p['name'] or p['id'] for p in fact['people'])
    place = fact['place_text'] or fact['place_name'] or fact['place_id']
    details = [f'{label}: {text}' for label, text in (
        ('date', fact['date_edtf']), ('place', place), ('people', people),
        ('confidence', fact['confidence'])) if text]
    lines = [said, '      ' + '  |  '.join(details)] if details else [said]
    if fact['notes']:
        lines.append('      note: ' + ' '.join(str(fact['notes']).split()))
    if fact['reviewed']:
        lines.append(f"      looked at on {fact['reviewed']}, left open")
    return lines


def _count(n: int, one: str) -> str:
    return f"{n} {one}{'' if n == 1 else 's'}"


def _cmd_claim_list(args: argparse.Namespace) -> int:
    """The only layer that prints `fha claim list`. `--json`: one object on
    stdout, `more` in it above 0 when a limit cut the list, which is also said on
    stderr, where every message goes so that stdout holds nothing else."""
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    if args.limit is not None and args.limit < 1:
        print('ERROR: --limit must be 1 or more, for example --limit 50.', file=sys.stderr)
        return EXIT_FAILURE
    result = run_claim_list(archive_root, around=args.around, limit=args.limit)
    for msg in result.messages:
        print(f"{'ERROR: ' if msg.level == 'error' else ''}{msg.text}",
              file=sys.stderr if args.use_json or msg.level == 'error' else sys.stdout)
    if not result.ok:
        return result.exit_code
    data = result.data
    if args.use_json:
        print(json.dumps(data))
        if data['more']:
            print(f"NOTE: {data['more']} more left off. Add --limit {data['total']} to get "
                  'them all.', file=sys.stderr)
        return EXIT_CLEAN

    where = ' around ' + ' and '.join(
        f"{a['name']} [{a['id']}]" if a['name'] else a['id'] for a in data['around']) if args.around else ''
    if not data['total']:
        print(f'No open facts{where}: nothing is waiting for a yes or a no.')
        return EXIT_CLEAN
    looked = f", {data['looked_at']} of them looked at and left open" if data['looked_at'] else ''
    print(f"{_count(data['total'], 'open fact')} from {_count(data['records'], 'record')}{where}{looked}.")
    for sid, facts in itertools.groupby(data['facts'], key=lambda f: f['source_id']):
        facts = list(facts)
        print(f"\n{facts[0]['source_title'] or '(no title)'}  [{sid}]")
        for fact in facts:
            print('\n'.join(_open_fact_lines(fact)))
    if data['more']:
        print(f"\n{data['more']} more not shown. Add --limit {data['total']} to see them all.")
    print('\nSay yes to one with `fha claim c-... --status accepted`, or see them side by side '
          'with what other records say on the Review page of `fha serve`.')
    return EXIT_CLEAN


_ROLE_HELP = (
    'Say who is who on the record, once for each part: --role child:p-… '
    '--role parent:p-…,p-…. The parts are ' + _role_words() + '; mother, father, son, '
    'daughter, husband and wife are read as parent, child and spouse (SPEC §8.3). The two '
    'people on a marriage are both spouses without it, unless the archive already has them '
    'as parent and child, or brother and sister: then you are asked. Each marriage is a '
    'claim of its own, so more than two spouses are refused.')


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('claim_ids', metavar='c-id', nargs='+',
                   help='The claim(s) to review (e.g. c-fd0000001a). Several c-ids apply '
                        'one status move to each. Batches are status-only, and any bad id '
                        'stops the whole batch before anything is written.')
    p.add_argument('--status', choices=REVIEW_STATUSES,
                   help='The review status to set; `suggested` parks a claim you looked at but '
                        'cannot settle yet (it stays suggested, dated today). At least one of '
                        '--status/--value/--date/'
                        '--type/--place/--place-text/--persons/--role/--confidence/--information/'
                        '--evidence/--anchor/--notes/--clear is required.')
    p.add_argument('--reviewed', metavar='DATE',
                   help='Review date (YYYY-MM-DD); defaults to today. Only takes effect '
                        'together with --status.')
    p.add_argument('--reviewed-by', metavar='NAME', dest='reviewed_by',
                   help='Who made this review decision, written as reviewed_by: on the '
                        'claim (SPEC §8.4). Defaults to "human"; give a name when several '
                        'researchers share the archive. Only takes effect together with '
                        '--status.')
    p.add_argument('--value', metavar='TEXT',
                   help='Optionally correct the claim value (single-line scalar only).')
    p.add_argument('--date', metavar='EDTF',
                   help="Optionally correct the claim's date (EDTF, e.g. 1880 or 1880-06-15).")
    p.add_argument('--type', dest='claim_type', metavar='TYPE', choices=sorted(CLAIM_TYPES),
                   help='Optionally correct the claim type (SPEC §8.2). A relationship '
                        'claim must say who is who, with --role. A subtype: that means '
                        'nothing on the new type is taken off, and you are told which.')
    p.add_argument('--place', metavar='l-id',
                   help='Optionally set the normalized place link. An existing '
                        'place_text: (the place as the source wrote it) is left '
                        'untouched; the two coexist (SPEC §15).')
    p.add_argument('--place-text', metavar='TEXT', dest='place_text',
                   help='Optionally set the place as written in the source. An '
                        'existing place: link is left untouched.')
    p.add_argument('--persons', metavar='p-id[,p-id...]',
                   help='Optionally replace the whole persons: list, comma-separated p-ids '
                        '(every id must already have a person record).')
    p.add_argument('--role', metavar='PART:p-id[,p-id...]', dest='roles', action='append',
                   help=_ROLE_HELP + ' On a claim that already says who is who this '
                        'replaces every part, so give them all.')
    p.add_argument('--confidence', choices=CONFIDENCE_VALUES,
                   help='Optionally set the evidence-quality level (SPEC §8.5; separate '
                        'from --status, the review state).')
    p.add_argument('--information', choices=INFORMATION_VALUES,
                   help='Optionally set the Mills information value (SPEC §8.5): was the '
                        'informant behind this assertion there at the time (primary), '
                        'reporting secondhand (secondary), or unknown.')
    p.add_argument('--evidence', choices=EVIDENCE_VALUES,
                   help='Optionally set the Mills evidence value (SPEC §8.5): does the '
                        'source answer the question directly (direct), only through '
                        'correlation (indirect), or is it evidence of an absence (negative).')
    p.add_argument('--anchor', metavar='TEXT',
                   help='Optionally set the position inside the source this claim rests on '
                        '(a timestamp, page, or line, e.g. "00:14:32" or "p. 12").')
    p.add_argument('--notes', metavar='TEXT',
                   help='Optionally replace the claim\'s notes: (the context or detail behind '
                        'it). Safe even when the existing notes: is a multi-line block '
                        '(notes: > or notes: |); the whole field is replaced, never appended.')
    p.add_argument('--clear', metavar='FIELD', action='append',
                   help='Remove an optional field from the claim (repeatable): one of '
                        + ', '.join(CLEARABLE_CLAIM_FIELDS) + '. The field goes whole (a '
                        'multi-line value with it); comments and the other keys stay as '
                        'written. Required fields '
                        '(value, type, persons, status, confidence) cannot be cleared; '
                        'correct them with their own flag.')
    p.add_argument('--confirm-deceased', action='store_true', dest='confirm_deceased',
                   help='Accept a death or burial claim for a person marked living: true, or '
                        'correct an accepted one onto them, after you have checked the '
                        'record really is their death. The person is marked as no longer '
                        'living too. Without it such a claim is refused, so a record put on '
                        'the wrong person never marks someone living as dead.')
    p.add_argument('--keep-living', action='store_true', dest='keep_living',
                   help='Accepting a death or burial claim normally marks the person who '
                        'died as no longer living (living: false), so shared exports and '
                        'the site can include them. Pass this to accept the claim and leave '
                        'their living flag as it is.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                   help='Preview the YAML change without writing.')


# What says one fact, by the names argparse keeps it under.
_ONE_FACT_ARGS = ('source_id', 'claim_type', 'value', 'date', 'place', 'place_text', 'persons',
                  'roles', 'negated', 'subtype', 'status', 'confidence', 'information', 'evidence',
                  'anchor', 'notes', 'confirm_deceased', 'keep_living', 'reviewed_by')
_FLAG_NAMES = {'source_id': 'source', 'claim_type': 'type', 'roles': 'role'}


def _add_new_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('--from-file', metavar='PATH', dest='from_file',
                   help='Write the new people and facts of many records in one go, from a YAML '
                        'file (above). Every fact is written as suggested. A record with a '
                        'mistake waits and the others go in. The new ids are noted in the file, '
                        'so the same command again finishes a stopped run and writes nothing twice.')
    p.add_argument('--json', action='store_true',
                   help='With --from-file: print what was done as JSON.')
    add_no_wait_argument(p)
    p.add_argument('--source', metavar='s-id', dest='source_id',
                   help='The source this claim is cited to (e.g. s-fa1234567b).')
    p.add_argument('--type', dest='claim_type', metavar='TYPE',
                   choices=sorted(CLAIM_TYPES),
                   help='The claim type (SPEC §8.2). A relationship claim must say who is '
                        'who, with --role.')
    p.add_argument('--value', metavar='TEXT',
                   help='The human-readable summary of the assertion.')
    p.add_argument('--date', metavar='DATE',
                   help='When it happened: EDTF (1880-06-15) or plain words like "about 1880".')
    p.add_argument('--place', metavar='l-id',
                   help='The place, by its registry id (e.g. l-baba9801fa).')
    p.add_argument('--place-text', metavar='TEXT', dest='place_text',
                   help='The place as written in the source: alone when it has no '
                        'l-id yet, or beside --place to keep the wording too.')
    p.add_argument('--persons', metavar='p-id[,p-id...]',
                   help='Who the claim is about, comma-separated p-ids. Optional, but lint '
                        'will flag the claim until at least one is linked. Anyone given a '
                        '--role is added for you.')
    p.add_argument('--role', metavar='PART:p-id[,p-id...]', dest='roles', action='append',
                   help=_ROLE_HELP)
    p.add_argument('--negated', action='store_true',
                   help='Mint a confirmed absence (SPEC §8.6): "we researched and it did not '
                        'happen". For example --type marriage --negated --value "no marriage found" '
                        'records confirmed-never-married. Writes negated: true and its pairing '
                        'evidence: negative on the claim.')
    p.add_argument('--subtype', metavar='WORD',
                   help='Free-text refinement of the type (e.g. deacon for occupation).')
    p.add_argument('--status', choices=NEW_CLAIM_STATUSES,
                   help='Review state to mint at (default: accepted, because a person typing this '
                        'command is the review; AI callers must pass --status suggested).')
    p.add_argument('--confidence', choices=CONFIDENCE_VALUES,
                   help='Evidence-quality level (SPEC §8.5). Defaults from the source\'s '
                        'source_type (vital-record: high, interview: low, else medium).')
    p.add_argument('--information', choices=INFORMATION_VALUES,
                   help='Mills information value (SPEC §8.5): was the informant behind '
                        'this assertion there at the time (primary), reporting secondhand '
                        '(secondary), or unknown. Optional; omit if undetermined.')
    p.add_argument('--evidence', choices=EVIDENCE_VALUES,
                   help='Mills evidence value (SPEC §8.5): does the source answer the '
                        'question directly (direct), only through correlation (indirect), '
                        'or is it evidence of an absence (negative). --negated sets this to '
                        'negative automatically, and --evidence must agree if both are given.')
    p.add_argument('--anchor', metavar='TEXT',
                   help='Position inside the source this claim rests on (a timestamp, '
                        'page, or line, e.g. "00:14:32" or "p. 12").')
    p.add_argument('--notes', metavar='TEXT',
                   help='The context or detail behind the claim. Expected, though not required, on '
                        'a substantive or low-confidence vital claim (lint W109 flags an '
                        'accepted one with none).')
    p.add_argument('--confirm-deceased', action='store_true', dest='confirm_deceased',
                   help='Accept a death or burial claim for a person marked living: true, '
                        'after you have checked the record really is their death. The '
                        'claim is accepted and the person marked as no longer living. '
                        'Without it such a claim is refused, so a record put on the wrong '
                        'person never marks someone living as dead.')
    p.add_argument('--keep-living', action='store_true', dest='keep_living',
                   help='Accepting a death or burial claim normally marks the person who '
                        'died as no longer living (living: false), so shared exports and '
                        'the site can include them. Pass this to accept the claim and leave '
                        'their living flag as it is.')
    p.add_argument('--reviewed-by', metavar='NAME', dest='reviewed_by',
                   help='Who accepted the claim, written as reviewed_by: (SPEC §8.4). '
                        'Defaults to "human" on an accepted claim; give a name when several '
                        'researchers share the archive. Refused with --status suggested.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                   help='Preview the claim block that would be appended, without writing.')


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Record your verdict on a suggested fact.

  fha claim <c-id> --status accepted   Confirm a fact (stamps today's date)
  fha claim <c-id> --status disputed|rejected|superseded
  fha claim <c-id> --status suggested  Looked at it, cannot settle it yet
                                       (stays suggested, dated today)
  fha claim c-a c-b c-c --status accepted   One verdict for several claims at once
  fha claim <c-id> --place l-baba9801fa   Correct a field without touching status
  fha claim <c-id> --clear place_text     Remove an optional field (repeatable)
  fha claim <c-id> --role child:p-a --role parent:p-b,p-c --status accepted
                                       Say who is who on it, and accept it

Only you move a claim to accepted. Nothing becomes a fact until you decide here.
Accepting a death or burial claim also marks the person who died as no longer
living, so shared exports and the site can include them (--keep-living to
leave the flag alone); someone marked as living is never changed.
Correcting who is on an accepted claim moves its family ties too: person
records that list them are changed to match, and each one is named.
At least one of --status/--value/--date/--type/--place/--place-text/--persons/
--role/--confidence/--information/--evidence/--anchor/--notes/--clear is required.
--clear FIELD removes an optional field (place, place_text, date, information,
evidence, anchor, notes); an empty --place-text/--anchor/--notes is refused
rather than written as an empty line, and --value can be corrected but never
emptied (every claim needs one). Several
c-ids at once move status only: every id is checked first, and one bad id
stops the whole batch before anything is written; field corrections take
exactly one claim. Preview any change first with --dry-run.

To mint a brand-new claim onto a source, use `fha claim new` (`fha claim new --help`).
To see every fact still waiting for your verdict, use `fha claim list`."""

_LIST_CLI_DESCRIPTION = """\
Show every open fact: drafted for you, and not yet answered with a yes or a no.

  fha claim list                   All of them, record by record
  fha claim list --around p-...    Only those that name one person
  fha claim list --around s-...    Only those from one record

Each fact comes with its id, what it says, the date, the place and the people, how
sure the draft is, and its note. One you looked at and left open says so, with the
date. It reads the search index, opens no record and changes nothing. Answer with
`fha claim <c-id> --status accepted` (or rejected, or disputed)."""

_NEW_CLI_DESCRIPTION = """\
Mint a brand-new claim onto an existing source record.

  fha claim new --source s-… --type occupation --value "Bookkeeper, 1874 directory" \\
      --persons p-… --date 1874 --status accepted
  fha claim new --source s-… --type birth --value "Born to Thomas and Margaret" \\
      --role child:p-… --role parent:p-…,p-… --date 1888-03-02

Defaults to --status accepted (typing this command is the review). Pass
--status suggested for an AI-drafted claim awaiting human review.
--role says who is who, so a birth or a relationship puts the parents in the family
tree; the two people on a marriage are both spouses without it, unless the archive
already has them as parent and child, or brother and sister. For a tie you only
suspect, use `fha person relate`. --information/--evidence/--anchor/--notes (SPEC §8.4/§8.5) mint the
Mills analysis fields and context note in the same step, instead of needing a
hand-edit right after minting. Preview any change first with --dry-run.

Many records at once, from a YAML file:

  fha claim new --from-file drafts.yaml --dry-run
  fha claim new --from-file drafts.yaml

  - source: s-4f5f215e60
    new_people:
      bride: {name: Margaret A. Cole, sex: F, birth: about 1850}
    facts:
      - type: marriage
        value: Thomas Hartley married Margaret A. Cole in Fairview
        date: February 1871
        role: {spouse: [p-de957bcda1, bride]}
        anchor: line 3
    ai_pass: {by: the model, note: read from the scan}

A fact has the keys of the flags below, and a new person those of `fha person new`
(`force: true` for somebody else of a name the archive has). The word before a new
person stands for them in the facts of that record; a later record calls them
s-4f5f215e60/bride. A new person whose name is only close to somebody's, in the
archive or in the file, is written, and a line names the other one. ai_pass
(optional) is noted in the source's ai_passes:. The new ids are noted in the file as
`id:`; leave them there."""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'claim' onto the main fha parser.

    Only the flat review verb (`fha claim <C-id> …`) is registered here.
    `fha claim new …` and `fha claim list` are NOT reachable through this
    subparser tree - its positional-C-id shape would misparse `new` as a claim
    id - they are routed instead by `fha.py`'s `_intercept_claim_new`, the same early-interception
    pattern `fha gedcom import` uses (TOOLING §13a2)."""
    p = subs.add_parser(
        'claim',
        help='Accept, dispute or correct one or more claims (your decision, written to the record)',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_cmd_claim)
    return p


def build_claim_new_parser() -> argparse.ArgumentParser:
    """Build the standalone parser for `fha claim new` / `python tools/claim.py new`.

    A separate parser (not a subparser of `register()`'s flat `claim` parser)
    because `fha.py`'s `_intercept_claim_new` builds and runs this BEFORE the
    main dispatcher's flat parser ever sees the argv - the same reason
    `gedcom_import.py` keeps its own standalone parser rather than nesting
    under `gedcom`'s positional-P-id parser.
    """
    parser = argparse.ArgumentParser(
        prog='fha claim new',
        description=_NEW_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_new_arguments(parser)
    parser.set_defaults(func=_cmd_claim_new, usage_error=parser.error)
    return parser


def build_claim_list_parser() -> argparse.ArgumentParser:
    """The parser for `fha claim list`, separate for the same reason
    `build_claim_new_parser`'s is."""
    parser = argparse.ArgumentParser(
        prog='fha claim list',
        description=_LIST_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--around', nargs='+', metavar='ID',
                        help='Show only the open facts that name these people (p-...) or are '
                             'on these sources (s-...).')
    parser.add_argument('--limit', type=int, metavar='N',
                        help='Show only the first N, and say how many more there are '
                             '(default: all of them).')
    parser.add_argument('--json', action='store_true', dest='use_json',
                        help='Machine-readable: one object with the counts and the same facts, '
                             'every field. "more" is how many a --limit left off.')
    parser.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    parser.set_defaults(func=_cmd_claim_list)
    return parser


# The words that are a command of their own, not a claim id, after `fha claim`.
SUBCOMMAND_PARSERS = {'new': build_claim_new_parser, 'list': build_claim_list_parser}


def _standalone_main(argv: list[str] | None = None) -> int:
    """Entry point for `python tools/claim.py …`.

    Mirrors `fha.py`'s `_intercept_claim_new`: when the first token is `new` or
    `list`, route to its own parser instead of the flat review parser, so
    `python tools/claim.py new --source … …` works the same as `fha claim new`.
    """
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    if argv_list and argv_list[0] in SUBCOMMAND_PARSERS:
        args = SUBCOMMAND_PARSERS[argv_list[0]]().parse_args(argv_list[1:])
        return args.func(args)

    parser = argparse.ArgumentParser(
        prog='fha claim',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(parser)
    args = parser.parse_args(argv_list)
    return _cmd_claim(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
