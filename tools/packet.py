#!/usr/bin/env python3
"""
packet.py - fha packet: build a person data-export packet.

  fha packet <p-id> [-o out/] [--include-research] [--include-restricted]
                     [--include-dna] [--no-photos] [--dry-run] [--overwrite]
                     [--root PATH]

ARCHITECTURE OVERVIEW
----------------------
A packet is a private, family-facing export of everything the archive knows
about one curated person: their profile, a freshly generated timeline,
every source that cites them, those sources' asset files, and (unless
suppressed) every photo of them the photo index can find. It is gathered as
**copies** into a working directory, then zipped (TOOLING §8). The archive
itself is never touched.

This is explicitly NOT the public/standalone export path (`fha site
--standalone`, TOOLING §12) - the packet's README says so. A packet may
include `living: false` people's full prose and cite other people who are
still living, with a caution in the README. The packet subject is different:
SPEC §21 binds person packets to their own subject rule (separate from the
public-output redaction rules `fha site` follows), so `living: true` and
`living: unknown` subjects are refused unless a future SPEC/TOOLING change
adds an explicit packet opt-in.

PRIVACY RULES (TOOLING §8 - apply at gather time, not as a post-filter):
  - `living: unknown` is treated the same as `living: true`.
  - The packet subject must be `living: false`; packets for living/unknown
    subjects are refused before any output directory is created. A restricted
    subject is refused too - absolutely for `restricted: by-request`, otherwise
    unless --include-restricted (and, for `restricted: dna`, --include-dna too).
  - The `restricted` marker (SPEC §19) is honored wherever it appears - a
    source, a single claim, the subject, or an event. The value is read from
    the record file, not just the index's 0/1, so a free-text type is
    recognized. Plain restrictions open with --include-restricted;
    `restricted: dna` needs --include-dna as well (DNA is always restricted,
    lint E017); `restricted: by-request` never opens under any flag.
  - A MARKER THAT COULD NOT BE READ IS TREATED AS RESTRICTED, under every flag
    (`_record_restriction`). Reading the value from the file is what makes the
    free-text types work, and it is also what makes a failed read look exactly
    like a person or a source that carries no marker at all. The subject is
    refused (`restricted-subject`) and an unreadable source is excluded with its
    files, both saying which file and how to repair it. Under every flag,
    because `restricted: by-request` is the thing that cannot be ruled out and
    it is the one type no flag opens. Note what does NOT raise here:
    `_lib.read_record` reports a gone file, a permission error and malformed
    YAML as an E010 entry in `parse_errors` rather than an exception, and a
    record with no frontmatter block at all produces neither - just an empty
    `meta` that reads as "no marker".
  - A restricted claim inside an otherwise-included source is withheld from the
    timeline AND cut from the copied source record
    itself (the README counts what was left out, in plain words) - the withhold
    never requires the claim to carry an `id:`, because id-less claims are a
    valid hand-authored state. The profile copy likewise drops withheld
    names (a restricted entry in `name_variants`, `name_at_birth`,
    `married_name` or `also_known_as`) and their `aliases:` mirrors, matching mirrors
    through wikilink wrappers and the nested list an unquoted `[[name]]`
    YAML-parses to, the same forgiving forms every alias consumer resolves.
    A record that cannot be redacted safely - or whose claims cannot even be
    read - is never shipped verbatim: a source is left out of the packet with
    a warning (and its indexed claims are kept off the timeline), and a
    profile (which the packet cannot ship without) fails the build.
  - Unaccepted AI-draft prose (`<!-- AI-DRAFT ... -->`, the AGENTS.md AI-pass
    contract) is withheld from the profile copy. No packet flag opens it -
    the flags govern `restricted`, a different promise; acceptance is
    `fha confirm draft`. A damaged marker fails the build (draft can no
    longer be told from accepted prose, and the centerpiece cannot ship
    verbatim). Research copies stay byte copies by the documented round-2
    scope decision; one carrying a draft marker gets a README caution line.
    Source records keep their drafts too (a proof argument the AI drafted
    for his review, say), and the README names each copied source that
    still carries draft text.
  - #75's visible purpose block, and (for a profile) #76's `## Sources`
    region, never reach a shipped copy either (`_strip_scaffolding_blocks`) -
    they are instructions for whoever works in the *archive*, and the
    `## Sources` region names every source that touches this person by
    archive-relative path without the packet's own privacy filtering, so it
    is dropped rather than shipped verbatim. Nothing replaces it: the
    included source records/files carry the same information already
    privacy-filtered. A §16 section nobody has written yet goes with them
    (#125): "Write their story in plain sentences..." under `## Biography`
    is the template addressing the archive owner, and a relative reading the
    packet has no way to tell it from what the family actually wrote.
  - Excluded sources are still named (ID + reason, no title) in the README so
    the human knows material exists but was withheld, not silently dropped -
    and the reason distinguishes restricted / DNA / could-not-be-read, because
    an absence reported under the wrong cause sends him looking in the wrong
    place.
  - Any *other* person named in the packet's included claims/sources who is
    themselves `living`/`unknown` gets a README caution (their prose/facts
    are still included - packets are private, not for redistribution).
  - A person the packet leaves out (`by-request` always, another
    restriction unless the flags open it) vanishes from every copy
    (`_LeftOut`): a link to them in the profile, research file or a copied
    source record's prose reads `[Restricted Person]`, as in an event's
    story; a census `## Household` row, a `people:` entry and a profile
    `relationships:` entry naming them are left out with no placeholder; a
    claim that is their own event is withheld whole and any other claim
    naming them is copied without them (`_left_out_claim`); the README's
    living caution never names them. The README counts the rewritten links
    and names nobody.
  - Events (events.md) are never decided here: each is the shared reader's
    packet-mode view (`_lib.public_event_view`), fed this build's own
    sources, claims and person markers (`_packet_event_rules`), so an event
    can never carry what the rest of the packet withholds.

ALL THERE OR NOT AT ALL: the finished folder is walked with an error seam
before it is zipped (`_zip_directory`). `os.walk` and `rglob` both read a
folder they cannot list as an empty one, so a zip could go out missing the
very source a claim rests on while the run said "packet written" - and the
packet is handed to a relative who has no way to check it against the
archive. A folder that will not open therefore fails the build onto the
write-failed arm, which clears the half-built folder and names the cause.

PHOTO GATHERING (TOOLING §8's "all photos of grandma" union):
  (a) photos carrying the bare P-id keyword           - photo_people via='pid-keyword'
  (b) photos whose face-region tags matched exactly    - photo_people via='face-tag'
  (c) photos matched by name/name_variants (unverified) - photo_people via='name-match'
  (d) image files attached to the *included* sources (whether or not the
      photoindex separately resolved them to this person)
  `photo_people` already computes the union of (a)-(c) per photoindex.py's
  `_resolve_photo_people`; this tool only adds (d) and then expands every
  matched path to its full variation group (front+back+crop, etc.) via
  `photo_groups`/`photos.group_id` so a person's photo entry never ships
  the front scan without its back.
  A photo the catalog still knows but disk no longer has (reconcile's
  'MISSING:' key) is never copied - a packet is a physical bundle - but it
  IS named in the README's missing-files list and warned about with the
  command that re-links it. Its tags and its unverified-name-match status
  still count, because they describe the physical photo rather than the one
  scan of it: whenever a live variant of that photo ships, the vanished
  side's living-person caution and "matched by name only" caution ship with
  it. Both cautions are computed from the files actually copied, so a group
  that contributed nothing to the bundle contributes no cautions either.

WHY A LIBRARY FUNCTION (`run_packet`): mirrors the xref/cooccur/report
convention of a testable `run_*(archive_root, ...) -> dict` core, separate
from the CLI handler that turns the dict into exit codes and stdout text.

CODE MAP
--------
  The `restricted` marker
    _restricted_type              - a raw `restricted:` value → its type, or None
    _restricted_included          - does a record carrying this value belong in the export?
    _record_restriction           - one record's own marker, or why it could NOT be read
                                     (the four ways that happens, and why a failed read
                                     must never be taken for "no marker")

  Helpers
    _today                         - packet directory/README date stamp
    _curated_person                - lookup + curated-tier gate
    _source_ids_for_person        - claim_persons ∪ source_people union (views.py's pattern,
                                     duplicated per-tool per TOOLING §15 "tools never import tools")
    _source_restricted_value      - one source's marker, index fallback, or unreadable
    _classify_sources             - split source ids into included/excluded/unreadable by
                                     the privacy rules
    _other_named_persons          - living/unknown persons named by included sources, for the
                                     README caution
    _living_caution_people        - those rows, merges followed, named by the survivor (#237)
    _resolve_source_files        - source_files rows → resolved paths + missing/unresolvable notes
    _is_image_path                - extension sniff for photo-type asset files

  Privacy redaction of copied records
    (read_text_exact / write_text_exact_atomic - the newline-preserving,
                                     crash-safe IO that keeps a redacted copy
                                     byte-faithful outside the cuts - now live in
                                     _lib, shared with claims surgery)
    _yaml_list_item_spans         - map a YAML list's entries to their line spans
    _redact_source_record_text    - cut the flag-withheld claims from a source record copy
                                     (decided per parsed entry, never by claim id)
    _redact_source_record_files_field - rewrite a non-portable files: entry's own
                                     path (the same leak _redact_asset_path closes in
                                     README.txt, but inside the copied record itself)
    _strip_frontmatter_list_entries - surgical removal from a top-level frontmatter list
    _flatten_alias_strings        - strings inside a nested-list alias entry
    _redact_profile_text          - drop withheld name variants + their alias mirrors,
                                    and guessed (status: hypothesis) relationships
    _drop_private_fences          - withhold `<!-- private -->` fenced prose from any
                                     record copy (profile, research file, source record)
    _strip_emptied_sections       - drop profile sections the fence/draft passes emptied
    _strip_profile_drafts         - withhold unaccepted AI-draft prose from the profile copy
    _strip_scaffolding_blocks     - drop #75's purpose block (+ #76's `## Sources`
                                     region and #125's never-written §16 sections,
                                     for a profile) before a copy ships
    _source_copy_plan             - per-source copy mode (byte/redact/unsafe) + timeline excludes

  Photo gathering
    _live_alias                   - the real path under a reconcile 'MISSING:' key
    _is_missing_key               - is this catalog key a photo that is not on disk?
    _photo_people_paths           - photo_people rows for this pid (a/b/c union, already resolved)
    _expand_photo_groups          - path set → full variation-group path set
    _name_only_group_aliases      - paths whose whole photo group is an unverified name match
    _left_out_photo_groups        - photo groups that show or name someone the packet leaves
                                     out, or are kept home for someone set aside
    _set_aside_photos             - the photos kept home for someone set aside whose record
                                     the packet leaves out (SPEC §9, §21)

  Timeline
    _build_timeline_text          - self-contained fresh timeline.md content, filtered to the
                                     packet's included sources (no GENERATED header - this is an
                                     export copy, not a tracked archive view file)

  Events (SPEC §21a; the decision is _lib.public_event_view's, packet audience)
    _packet_event_rules           - THE packet's rules for the shared reader: only shipped
                                     sources and claims, person markers read from their records
    _packet_events                - the shown events that have this person on them, oldest first
    _event_date_order             - an event date's sort position (its known bound, undated last)
    _event_place_text             - an event's place in words
    _build_events_text            - events.md, laid out like timeline.md, from the views only

  Packaging
    _unique_dest_path             - collision-safe copy destination inside a packet subdirectory
    _copy_into                    - copy one file, returning the dest path or None on a missing src
    _copy_text_file_for_sharing   - a typed text file, its working notes and private fences left home
    _kept_recordings              - recordings (and files that may be) SPEC §19 keeps out of files/
    _recording_kept_note          - the README line for a recording kept home, and why
    _plural_note                  - one plain "left out for privacy" README line
    _draft_note                   - one plain "draft awaiting your review left out" README line
    _private_fence_note           - one plain "notes you marked private left out" README line
    _LeftOut                      - who the packet leaves out, and the test for naming them
    _left_out_claim               - a claim naming them: kept, withheld whole, or copied without them
    _claim_entry_text             - an unworded claim written back as its `- ` entry
    _strip_left_out_people        - a record copy's `people:` and `named_as:` lists minus
                                    left-out people
    _anonymize_source_links       - a source copy's links to left-out people as [Restricted Person]
    _keeping_spacing              - the shared anonymizer, keeping a piece's own blank space
    _drop_household_rows          - a `## Household` block minus the rows of left-out people
    _anonymized_links_note        - one plain "links now read [Restricted Person]" README line
    _copy_redacted_source         - like _copy_into, but with the withheld claims cut out
    _copy_source_with_scaffolding_stripped - like _copy_into, but with #75's purpose
                                     block cut out (the ordinary-source sibling of
                                     _copy_redacted_source, for when no claim needs cutting)
    _write_readme                 - manifest + disclaimer + privacy captions
    _zip_directory                - zip the finished packet directory

  Core / CLI
    _display_path                 - print paths relative to archive when possible
    run_packet                    - library entry point: gather, copy, write, zip
    _cmd_packet, register, _standalone_main
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime
import re
import shutil
import sqlite3
import sys
import unicodedata
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).parent))

import yaml

from _lib import (
    CLAIM_SUBTYPE_WORDS,
    CLAIM_WITHHELD,
    PICTURE_SUFFIXES,
    claim_date_order_sql,
    claim_people_verdict,
    claim_subjects,
    resolve_claim_persons_with_roles,
    PERSON_OTHER_NAME_FIELDS,
    name_items,
    person_other_name_entries,
    PARKED_CLAIM_SQL,
    # _AI_DRAFT_MARK_RE is _lib-private on purpose (the marker grammar has ONE
    # home, kept in sync with confirm.py's flip grammar); packet imports it for
    # the README draft count only, so the count can never drift from what
    # strip_unaccepted_drafts actually cut. The strip itself is the public API.
    _AI_DRAFT_MARK_RE,
    # Same reasoning for the private-fence marker: imported for the no-op
    # check only; the cut itself is apply_private_fence.
    _PRIVATE_MARK_RE,
    LEGACY_RESEARCH_NOTES_FENCE_EXAMPLE,  # the old scaffold's example fence (not a real note)
    CLAIMS_RE,
    EVENT_AUDIENCE_PACKET,
    EventPrivacyRules,
    PublicEvent,
    RESTRICTED_PERSON_LABEL,
    prose_person_anonymizer,
    event_privacy_rules,
    public_events,
    read_events,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    FRONT_RE,
    fm_key_pattern,
    FhaConfigError,
    Result,
    apply_private_fence,
    configure_utf8_stdout,
    extract_tokens,
    links_to_id_form,
    count_private_fences,
    edtf_bounds_strict,
    extract_wikilinks,
    has_unfenced_draft_text,
    id_type_of,
    private_fence_spans,
    resolve_ref,
    split_transcript_notes,      # a transcript's working notes stay home (SPEC 16c)
    TRANSCRIPT_TEXT_SUFFIXES,    # the typed-text files a source's words are read from
    withhold_private_and_drafts,
    file_path_key,
    fmt_id_display,
    held_photos_trouble,
    lost_held_photos_warning,
    is_placeholder_name,
    is_working_copy,
    load_fha_yaml,
    index_merge_survivors,
    parse_frontmatter_strict,
    SurvivorAliasMap,
    merge_survivor,
    merged_into_survivor,
    no_held_photos_warning,
    normalize_id,
    open_index_db,
    open_photo_catalog,
    path_to_alias,
    carried_living_message,
    export_privacy,
    copy_recording_without_tags,
    is_recording_path,
    may_be_recording,
    link_field_refs,
    living_carried_to_survivors,
    person_is_living,
    person_withheld,
    public_source_sql,
    recording_verdict,
    resolve_typed_ref,
    person_merge_chain,
    photoindex_status,
    read_held_photos,
    read_record,
    read_restriction_marker,
    read_set_aside,
    read_text_exact,
    related_keyword_target,
    resolve_path,
    resolve_root_arg,
    set_aside_people,
    set_aside_photo_people,
    strip_generational_suffix,
    strip_link_wrapper,
    strip_unaccepted_drafts,
    strip_purpose_block,
    strip_unfilled_person_sections,
    strip_generated_region,  # cut the profile's generated summary region (SPEC §16)
    SUMMARY_REGION,
    unreadable_dir_recorder,
    walk_files,
    write_text_exact_atomic,
    yaml_inline,
    safe_load_yaml,
    same_name_key,
    same_photo_key,
)

configure_utf8_stdout()


# ── The `restricted` marker (SPEC §19, TOOLING §1) ─────────────────────────────
# `restricted` may sit on a source, a claim, a person, or a name. It defaults to
# the boolean `true` but may carry a free-text type instead; two types never
# open under any flag. These helpers are duplicated per export tool (tools never
# import tools, TOOLING §15) and agree exactly on the contract.

def _restricted_type(value) -> str | None:
    """Normalize a raw `restricted:` value to its type, or None when unrestricted.

    `read_record` coerces booleans to the strings `'true'`/`'false'`, so the
    plain boolean arrives as `'true'`. An absent/false value is unrestricted; a
    plain truthy value is the type `'plain'`; any other string is its own type
    (`'dna'`, `'by-request'`, `'deadname'`, …), lowercased."""
    if value in (None, False, '', 'false'):
        return None
    if value in (True, 'true'):
        return 'plain'
    return str(value).strip().lower() or 'plain'


def _restricted_included(value, *, include_restricted: bool, include_dna: bool) -> bool:
    """Does a record carrying this `restricted:` value belong in the export?

    Unrestricted material is always included. `dna` opens only when
    `--include-dna` is passed as well as `--include-restricted` (SPEC §21:
    DNA "stays excluded until --include-dna is also passed"), so a DNA result
    never reaches a cousin's packet because one flag was typed; `by-request`
    never opens under any flag; every other type (and the plain boolean)
    opens only with `--include-restricted`. Public paths pass both flags
    False, so anything restricted is excluded. `_lib.public_event_view`
    applies the same rule to events.

    This answers a question about a VALUE, so it has no way to tell a record
    that said nothing from a record nobody could read - both arrive as None and
    both read as "include". Every caller that gets its value by reading a file
    must therefore ask `_record_restriction` first and handle its `trouble`
    before consulting this function."""
    rtype = _restricted_type(value)
    if rtype is None:
        return True
    if rtype == 'dna':
        return include_restricted and include_dna
    if rtype == 'by-request':
        return False
    return include_restricted


def _open_flags(rtype: str | None) -> str:
    """The flags that open a restriction of this type, for a refusal message."""
    if rtype == 'dna':
        return '--include-restricted and --include-dna'
    return '--include-restricted'


def _record_restriction(path: Path) -> tuple[object, str | None]:
    """Read one record's own `restricted:` marker. Returns (value, trouble).

    `_lib.read_restriction_marker`, the one rule every exporter shares (#267
    review): a non-None `trouble` means the marker could NOT be read - the
    file will not open or decode, has no frontmatter block, its frontmatter is
    not valid YAML, or it is not a block of fields - and every caller here
    treats that as "restricted", never as "no marker". See that function for
    why it reads the frontmatter itself rather than trusting `read_record`'s
    `parse_errors`, and why a claims-block failure does not count.

    Refusing a frontmatter-less subject costs nothing a correct archive would
    have wanted: `tier:` and `living:` live in that same frontmatter, so a
    person whose block is gone indexes as a non-living stub on the next
    `fha index` and could not be a packet subject anyway."""
    return read_restriction_marker(path)


# ── Privacy redaction of copied records ────────────────────────────────────────
# A packet ships COPIES of record files, and a copy can leak what the gather
# filters withheld: a restricted claim's YAML inside an otherwise-included
# source, or a restricted name (a private prior name, in any of the person's
# name fields) in the profile's frontmatter. These helpers cut exactly those entries out of the
# copy - a surgical line-span removal, so the rest of the file stays
# byte-faithful - and every doubt fails CLOSED: a copy that cannot be redacted
# is not written at all.
# The newline-preserving IO pair these cuts depend on (read_text_exact /
# write_text_exact_atomic) moved to _lib so the claims-surgery tools share the cure.

def _yaml_list_item_spans(block: str) -> list[tuple[int, int]] | None:
    """Offsets of each top-level `- ` entry in a YAML list block.

    Line surgery has to know exactly which characters belong to which entry.
    An entry starts at a bullet line at the list's own indent (the first
    bullet's indent) and owns every following line - continuations, nested
    lists, blanks, comments - until the next such bullet. Returns None when
    non-comment content precedes the first bullet: the block is then not a
    plain list, and cutting lines out of it would not be safe."""
    spans: list[list[int]] = []
    bullet_indent: int | None = None
    pos = 0
    for line in block.splitlines(keepends=True):
        end = pos + len(line)
        stripped = line.lstrip(' ')
        indent = len(line) - len(stripped)
        content = stripped.rstrip('\r\n')
        is_bullet = content == '-' or content.startswith('- ')
        if is_bullet and (bullet_indent is None or indent == bullet_indent):
            bullet_indent = indent
            spans.append([pos, end])
        elif spans:
            spans[-1][1] = end
        elif content and not content.startswith('#'):
            return None
        pos = end
    return [(s, e) for s, e in spans]


@dataclasses.dataclass(frozen=True)
class _LeftOut:
    """Who this packet leaves out, and how a claim naming them is copied.

    A person the packet leaves out is one whose `restricted:` marker the
    build's flags keep closed: `by-request` always, `dna` without both flags,
    any other type without `--include-restricted` (SPEC §19, §21). They vanish
    from packet content: never named, linked or listed.

    `anonymize` is `_lib.prose_person_anonymizer` in packet mode with this
    build's flags; a piece of text names a left-out person when it turns any
    of it into `[Restricted Person]`. That one test covers an ID, an ID link,
    a name link and a file-stem link, resolved the way an event's story is.
    `alias_map` resolves a claim's people as `fha index` does, and `names`
    gives each person's indexed name, for the wording an unworded claim gets
    and for the last check on a rewritten claim."""
    anonymize: Callable[[str], str]
    alias_map: dict
    names: dict

    def names_one(self, value: Any) -> bool:
        """Does this value (an entry, a role's value, a line of text) name or
        link a person the packet leaves out?"""
        if value is None:
            return False
        if isinstance(value, (list, tuple)):
            return any(self.names_one(v) for v in value)
        if isinstance(value, dict):
            return any(self.names_one(v) for v in value.values())
        return RESTRICTED_PERSON_LABEL in self.anonymize(str(value))

    def names_person(self, value: Any) -> bool:
        """`names_one` for a field that names people. A plain name there
        (`Calvin Hartley`) is read as a link to him is, so one that two people
        go by counts as naming the one the packet leaves out."""
        return self.names_one(value) or any(
            self.names_one(f'[[{ref}]]') for ref in link_field_refs(value))


# What a claim kept without a left-out relative keeps (`_left_out_claim`):
# its structured fields only. Every free-text field can name him.
_UNWORDED_CLAIM_KEYS = frozenset({
    'id', 'type', 'persons', 'roles', 'date', 'place', 'status', 'reviewed',
    'reviewed_by', 'confidence', 'information', 'evidence', 'corroborates',
    'contradicts', 'negated', 'subtype',
})


def _left_out_claim(claim: dict, left: _LeftOut) -> tuple[str, dict | None]:
    """How a claim naming someone the packet leaves out is copied (owner
    decision on SPEC §21's "vanishes from packet content").

    Returns ('keep', None) when the claim names nobody left out;
    ('withhold', None) when the claim is left out whole; ('unword', claim)
    with a copy of the claim that no longer names them.

    The rule is the one the shared site applies to a living person on
    someone else's record (`_lib.claim_people_verdict`, the left-out people
    standing for the living): a claim that is their own event (`child:` on
    a birth or baptism, `deceased:` on a death or burial, `spouse:` on a
    marriage or divorce, or anyone such a claim leaves unroled) is withheld
    whole, since its date and place are theirs; so is a `relationship`
    claim naming them, which is the tie itself, and any other claim about
    nobody but them. Any other claim stays, with them taken out of
    `persons:` and `roles:`, its wording replaced by the people it is about
    (its `value:` usually names everyone on the record), and its `notes:`
    dropped, as is every other field that is not structured (`anchor:`,
    `place_text:`, `value_org:`, a `subtype:` off SPEC §8.2's lists; see
    `_UNWORDED_CLAIM_KEYS`). Every doubt withholds the claim: a left-out person named in a
    way the resolver cannot pair with a role, or any trace of their name or
    ID left in the rewritten claim."""
    persons = claim.get('persons')
    persons = persons if isinstance(persons, list) else ([] if persons is None else [persons])
    roles = claim.get('roles')
    role_refs = [w for who in (roles.values() if isinstance(roles, dict) else (roles,))
                 for w in (who if isinstance(who, list) else [who])]
    pairs = resolve_claim_persons_with_roles(claim, left.alias_map)
    # A name that stands once under `roles:` tells the part of the one person of
    # that name `persons:` links, when he has none yet: it is then not a
    # namesake who is left out (`_lib.open_name_people`).
    linked = [str(left.names.get(pid) or '').strip().lower() for pid, _role in pairs]
    given = [ref.strip().lower() for ref in link_field_refs(role_refs)]
    his_part = {name for (pid, role), name in zip(pairs, linked)
                if role is None and linked.count(name) == given.count(name) == 1
                and not left.names_one(pid)}
    role_refs = [w for w in role_refs
                 if not {r.strip().lower() for r in link_field_refs([w])} & his_part]
    in_people = left.names_person(persons) or left.names_person(role_refs)
    named = (in_people or left.names_one(claim.get('value'))
             or left.names_one(claim.get('notes')))
    if not named:
        return 'keep', None
    hidden = {pid for pid, _role in pairs if left.names_one(pid)}
    if in_people and not hidden:
        return 'withhold', None
    # Named beside him by a name two people go by: which part is his is not known.
    if any(left.names_person([ref]) and not resolve_typed_ref(ref, left.alias_map, want='P')
           for ref in link_field_refs(persons) + link_field_refs(role_refs)):
        return 'withhold', None
    verdict = claim_people_verdict(claim.get('type'), pairs,
                                   withheld=lambda p: p in hidden,
                                   restricted=lambda p: False)
    if verdict == CLAIM_WITHHELD:
        return 'withhold', None
    # Only the structured fields go with it: free text (`anchor:` quoting
    # the record's line, `place_text:`, `value_org:`, a free `subtype:`)
    # can name him as easily as `value:` does.
    new = {k: v for k, v in claim.items() if k in _UNWORDED_CLAIM_KEYS}
    if str(new.get('subtype') or '').strip().lower() not in CLAIM_SUBTYPE_WORDS:
        new.pop('subtype', None)
    new['persons'] = [p for p in persons if not left.names_person([p])]
    if isinstance(roles, dict):
        kept_roles: dict = {}
        for role, who in roles.items():
            if isinstance(who, list):
                who = [w for w in who if not left.names_person([w])]
                if who:
                    kept_roles[role] = who
            elif not left.names_person(who):
                kept_roles[role] = who
        if kept_roles:
            new['roles'] = kept_roles
        else:
            new.pop('roles', None)
    about = [pid for pid in claim_subjects(claim.get('type'), pairs) if pid not in hidden]
    wording = ' and '.join(f'[[{pid}|{left.names.get(pid) or pid}]]' for pid in about)
    new = {'value': wording or str(claim.get('type') or 'record'), **new}
    trace = yaml.safe_dump(new, allow_unicode=True, sort_keys=False).casefold()
    for pid in hidden:
        name = str(left.names.get(pid) or '').strip().casefold()
        # His surname alone is not tested: the people the claim is about
        # often share it, and only structured fields are left to carry it.
        if pid.casefold() in trace or (name and name in trace) or left.names_one(trace):
            return 'withhold', None
    return 'unword', new


def _claim_entry_text(claim: dict, original: str) -> str:
    """One claim written back as a `- ` entry in the original's indentation
    and line ending, for an unworded claim's copy."""
    indent = original[:len(original) - len(original.lstrip(' '))]
    nl = '\r\n' if '\r\n' in original else '\n'
    dumped = yaml.safe_dump([claim], allow_unicode=True, sort_keys=False,
                            default_flow_style=False, width=4096)
    lines = [indent + line for line in dumped.splitlines()]
    trailing = original[len(original.rstrip('\r\n ')):]
    blank_after = trailing.count('\n') - 1
    return nl.join(lines) + nl + nl * max(blank_after, 0)


def _redact_source_record_text(
    text: str, *, include_restricted: bool, include_dna: bool,
    left: _LeftOut | None = None,
) -> tuple[str, int] | None:
    """Cut every claim entry the flags withhold out of a source record's fenced
    `## Claims` block, leaving every other character untouched.

    Surgery instead of re-serializing because the copy should stay recognizably
    the human's own file. Withheld-ness is decided HERE, per parsed entry, on
    the very parse that maps entries to their line spans - claim ids play no
    part. Round-2 finding 1: the previous design collected withheld C-ids up
    front and cut by id, so a restricted claim with no `id:` (a lint-blessed
    state - the quickstart teaches id-less claims) never entered the set and
    shipped verbatim. One parse for both decision and cut also removes the old
    two-read race where the id set and the splice could disagree.

    Any doubt returns None so the caller fails CLOSED - the record is left out
    of the packet, never shipped verbatim: no fenced block (an unfenced Claims
    section still parses through read_record, but line surgery on it is not
    safe), unparseable YAML, a non-list block, bullet spans that do not align
    with the parsed entries, or an entry that is not a mapping (a stray prose
    bullet cannot even be checked for a `restricted:` marker). An empty `- `
    bullet parses to None and is kept: it has no content to withhold.

    Returns (new_text, claims_removed). An emptied block stays a valid record:
    a bare ```` ```yaml ``` ```` fence parses as an empty claims list."""
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    m = CLAIMS_RE.search(text[body_start:])
    if not m:
        return None
    start = body_start + m.start(1)
    end = body_start + m.end(1)
    block = text[start:end]
    try:
        parsed = safe_load_yaml(block)
    except yaml.YAMLError:
        return None
    if parsed is None:
        parsed = []
    if not isinstance(parsed, list):
        return None
    spans = _yaml_list_item_spans(block)
    if spans is None or len(spans) != len(parsed):
        return None
    # (start, end, replacement): '' cuts the entry, text rewrites it.
    edits: list[tuple[int, int, str]] = []
    removed = 0
    for item, span in zip(parsed, spans):
        if item is None:
            continue
        if not isinstance(item, dict):
            return None
        if not _restricted_included(
            item.get('restricted'),
            include_restricted=include_restricted, include_dna=include_dna,
        ):
            edits.append((span[0], span[1], ''))
            removed += 1
            continue
        if left is None:
            continue
        how, new = _left_out_claim(item, left)
        if how == 'withhold':
            edits.append((span[0], span[1], ''))
            removed += 1
        elif how == 'unword':
            edits.append((span[0], span[1], _claim_entry_text(new, block[span[0]:span[1]])))
    if not edits:
        return text, 0
    for s, e, new_text in reversed(edits):
        block = block[:s] + new_text + block[e:]
    return text[:start] + block + text[end:], removed


# A source record's `files:` entry always opens with `file:` as its very
# first key, at the bullet line itself (`  - file: <alias>`, what
# `process.py`'s `_render_scaffold_file_entry` always writes) - but a hand
# edit is free to reorder an entry's keys onto later lines, so this matches
# a `file:` key at EITHER position: the bullet line (`-\s*file\s*:`) or a
# plain indented continuation line (`\s*file\s*:`). Used only inside a
# single already-located entry span (`_redact_frontmatter_files_field`
# below), never across a whole record, so a `file:` line belonging to a
# DIFFERENT entry is never in scope to be matched by mistake.
_FILE_KEY_LINE_RE = re.compile(r'(?m)^([ \t]*(?:-[ \t]+)?file[ \t]*:[ \t]*)([^\r\n]*)(\r?\n|$)')

# A YAML literal (`file: |`) or folded (`file: >`) block scalar puts its
# real value on the FOLLOWING indented lines, not on the `file:` line
# itself - `yaml.safe_load` joins those lines into the parsed value just
# fine, but this line-surgery function only ever rewrites the ONE line
# `_FILE_KEY_LINE_RE` matched. Recognizing the indicator here lets
# `_rewrite_file_key_in_entry` refuse the rewrite instead of silently
# leaving the continuation lines - and the raw path they still hold -
# untouched (issue #170 finding 1, round-10 audit: the fourth bypass a
# single post-merge review pass found after six already-patched rounds on
# this redaction surface). An optional explicit indentation indicator
# digit and/or chomping indicator (`|-`, `|2+`, …) and a trailing comment
# are all valid YAML here, so all three are allowed - and (round-11 audit,
# post-merge Codex review of #197, finding 1) EITHER ORDER of the two
# modifiers is valid YAML too (`|2-` and `|-2` are both the same literal
# block scalar, indentation-2 chomp-strip): the previous pattern only
# accepted chomping-then-digit and silently fell through to treating
# `|2-` as an ordinary one-line scalar VALUE instead - meaning
# `_rewrite_file_key_in_entry` didn't refuse the rewrite at all, it
# "succeeded", replacing the `file: |2-` header with the redacted value
# while leaving the real path sitting untouched on the continuation line
# right below it. Matching both orders explicitly closes that gap; every
# case this used to catch is still caught (the two orders are simply two
# branches of the same alternation).
_BLOCK_SCALAR_VALUE_RE = re.compile(r'^[|>](?:[+-]?\d?|\d?[+-]?)\s*(#.*)?$')


def _rewrite_file_key_in_entry(entry_text: str, new_value: str) -> tuple[str, int]:
    """Replace the VALUE on one `files:` entry's own `file:` line with
    `new_value`, wherever that line sits inside `entry_text` - every other
    character in the entry (role, comments, indentation, line endings)
    is untouched. Returns (new_entry_text, substitutions_made); a caller
    that gets back anything other than exactly 1 must not trust the
    result (issue #170 finding 1, P1 follow-up - post-merge Codex review
    of #176, round-9 audit).

    Refuses the rewrite - returning `(entry_text, 0)`, the same "could not
    trust it" signal the caller already treats as fail-closed - in two
    cases neither of which a caller should ever try to paper over with a
    partial edit: more than one line in this entry matches `file:` shaped
    syntax at all (ambiguous - which one is the real key is not this
    function's call to make), or the matched line's value is a YAML block
    scalar indicator (`_BLOCK_SCALAR_VALUE_RE`, round-10 audit) - the real
    value then lives on continuation lines this function does not attempt
    to locate and cut. Both read as "cannot safely rewrite this line", not
    "nothing to rewrite" - it is the CALLER's job (`_redact_frontmatter_
    files_field`) to fail the whole record closed on a 0, never to assume
    a 0 means the entry was already clean."""
    matches = list(_FILE_KEY_LINE_RE.finditer(entry_text))
    if len(matches) != 1:
        return entry_text, 0
    m = matches[0]
    if _BLOCK_SCALAR_VALUE_RE.match(m.group(2).strip()):
        return entry_text, 0
    new_text = entry_text[:m.start()] + m.group(1) + yaml_inline(new_value) + m.group(3) + entry_text[m.end():]
    return new_text, 1


def _redact_frontmatter_files_field(fm_text: str) -> tuple[str, int] | None:
    """Redact any non-portable `file:` value inside a `files:` frontmatter
    list, in place - the companion to `_strip_frontmatter_list_entries`,
    but REWRITING one field within each entry instead of removing the
    entry outright (a `files:` entry also carries `role:`/`copy:`/
    `is_primary:`/`original_filename:` the packet still needs - dropping
    the whole entry would silently un-list an asset the packet actually
    ships in files/).

    This is the fix for issue #170 finding 1's other half (P1, post-merge
    Codex review of #176, round-9 audit): `_redact_asset_path` already hid
    a foreign `files:` entry's raw path from the missing-asset SENTENCE in
    README.txt, but the packet build separately copies each included
    source's own RECORD into the exported packet's `sources/` folder
    (`_copy_redacted_source`/`_copy_source_with_scaffolding_stripped`), and
    neither of those touched the record's own frontmatter `files:` field -
    so a `files:` entry naming a real local path off the archive owner's
    machine (`C:\\Users\\andrew\\Secret Folder\\private-scan.tif`) still
    shipped verbatim inside the exported packet's copied source record,
    disclosing the owner's username and drive layout to whoever the packet
    is handed to, even though the SAME entry's mention in README.txt was
    already correctly redacted. This function is `_redact_asset_path`
    applied to the OTHER surface: every included source's own copy of its
    `files:` list, not just the README's summary of it.

    Handles the same two shapes `_strip_frontmatter_list_entries` does: a
    block list under `files:` (what `process.py`'s
    `_render_scaffold_file_entry` always writes) and an inline flow list
    (`files: [{file: ..., role: ...}]` - legal YAML nothing here ever
    generates, but a hand edit could).

    Returns (new_fm_text, redacted_count); (fm_text, 0) when the key is
    absent (or present with an explicitly empty/null value - `files:` with
    nothing after it and no indented list under it) or holds a list but no
    entry's `file` value is foreign. Returns None - the caller's fail-
    closed signal - in three cases: the key is present but its value is
    not a list at all (round-10 audit, issue #170 finding 1: a hand edit
    like `files: {file: /Users/alice/private.pdf}`, a mapping rather than
    the expected list, used to read identically to "no files: key" and
    pass straight through unredacted - a PRESENT malformed value can never
    be proven clean the way a genuinely absent key can); at least one
    entry's `file` value IS foreign and cannot be safely mapped back to
    its own line (a multiline block-scalar `file:` value is one such case,
    round-10 audit - see `_rewrite_file_key_in_entry`); or the bullet spans
    don't line up with the parsed entries at all. A missing record in a
    packet is recoverable, a
    leaked local path is not (the same posture `_redact_source_record_text`
    already takes for an unparseable Claims block).

    The key line is matched as EITHER bare `files:` or quoted `"files":`/
    `'files':` (round-11 audit, post-merge Codex review of #197, finding
    4): `yaml.safe_load` resolves a quoted scalar key to the identical
    plain string `'files'`, so a hand edit that quotes the key changes
    nothing about how the record actually parses - but this function finds
    the key line itself by textual search BEFORE handing anything to
    PyYAML, and the old search only ever looked for the bare spelling. A
    quoted key therefore looked like "no `files:` key present at all",
    which reads identically to the genuinely-absent case above and passed
    the whole entry through uninspected, non-portable path included."""
    key_re = re.compile(r'^(?:"files"|\'files\'|files)\s*:\s*(.*)$')
    lines = fm_text.splitlines(keepends=True)
    key_idx = None
    key_start = 0
    inline_rest = ''
    offset = 0
    for i, line in enumerate(lines):
        if not line.startswith((' ', '\t')):
            m = key_re.match(line.rstrip('\r\n'))
            if m:
                key_idx = i
                key_start = offset
                inline_rest = m.group(1).strip()
                break
        offset += len(line)
    if key_idx is None:
        return fm_text, 0
    key_line = lines[key_idx]
    key_end = key_start + len(key_line)

    if inline_rest and not inline_rest.startswith('#'):
        # Inline flow form: the whole list lives on the key line, so it is
        # simplest to re-dump the whole line (same shape
        # `_strip_frontmatter_list_entries` uses for its own inline arm).
        try:
            doc = safe_load_yaml(key_line)
        except yaml.YAMLError:
            return None
        value = doc.get('files') if isinstance(doc, dict) else None
        if value is None:
            return fm_text, 0
        if not isinstance(value, list):
            # A `files:` key IS present here but its value is not the list
            # shape every reader downstream expects (a mapping, a bare
            # string, a number, …) - round-10 audit, issue #170 finding 1:
            # the OLD check here read this identically to "no files: key
            # at all" and returned the frontmatter completely unchanged,
            # so a hand edit like `files: {file: /Users/alice/private.pdf}`
            # shipped its raw path straight through, unredacted, in both
            # README.txt and the copied source record. A present-but-
            # malformed value cannot be proven clean without knowing what
            # shape it actually is, so this fails CLOSED the same way an
            # unparseable Claims block already does, rather than treating
            # "malformed" as a synonym for "absent".
            return None
        redacted = 0
        new_value = []
        for item in value:
            if not isinstance(item, dict):
                # A list entry that is not a `{file: ..., role: ...}`
                # mapping at all - a bare scalar (`files: [/Users/alice/
                # Secret/private.pdf]`) is the shape round-11 audit finding
                # 2 names, but any other non-mapping shape (a nested list,
                # say) is just as unreadable here - is silently skipped by
                # every check below, which only ever inspects `item.get(...)`
                # after already confirming `isinstance(item, dict)`. That
                # skip is not "nothing to redact", it is "never even
                # looked": a raw path spelled directly as a list element
                # instead of wrapped in a `file:` mapping shipped completely
                # unexamined, in both README.txt and the copied record. Fail
                # CLOSED the same way an unparseable Claims entry already
                # does (`_redact_source_record_text`) rather than trusting a
                # shape this function cannot even check for a `file:` key.
                return None
            if isinstance(item.get('file'), str):
                new_file = _redact_asset_path(item['file'])
                if new_file != item['file']:
                    item = {**item, 'file': new_file}
                    redacted += 1
            new_value.append(item)
        if not redacted:
            return fm_text, 0
        eol = '\r\n' if key_line.endswith('\r\n') else ('\n' if key_line.endswith('\n') else '')
        dumped = yaml.safe_dump(
            new_value, default_flow_style=True, sort_keys=False, allow_unicode=True,
            width=10 ** 6,
        ).strip()
        new_line = f'files: {dumped}{eol}'
        return fm_text[:key_start] + new_line + fm_text[key_end:], redacted

    # Block form - the shape every scaffolded record actually uses.
    block_end = key_end
    for line in lines[key_idx + 1:]:
        content = line.strip()
        if (line.startswith((' ', '\t')) or not content
                or content == '-' or content.startswith('- ') or content.startswith('#')):
            block_end += len(line)
            continue
        break
    block = fm_text[key_end:block_end]
    try:
        doc = safe_load_yaml(fm_text[key_start:block_end])
    except yaml.YAMLError:
        return None
    value = doc.get('files') if isinstance(doc, dict) else None
    if value is None:
        return fm_text, 0
    if not isinstance(value, list):
        # Same present-but-malformed shape as the inline arm above (round-
        # 10 audit, issue #170 finding 1) - a block-form `files:` whose
        # value parses to a mapping rather than a list (`files:` followed
        # by an indented `file: /Users/alice/private.pdf` with no leading
        # `- `, say) used to fall through this check exactly like an
        # absent key and ship unredacted. Fail closed instead of passing
        # it through: a value this cannot classify as a proper list is not
        # provably clean.
        return None
    spans = _yaml_list_item_spans(block)
    if spans is None or len(spans) != len(value):
        return None
    redacted = 0
    cursor = 0
    parts: list[str] = []
    for item, (s, e) in zip(value, spans):
        entry_text = block[s:e]
        if not isinstance(item, dict):
            # The block-form twin of the inline-form check above (round-11
            # audit, finding 2): a bullet entry that is not a `{file: ...}`
            # mapping at all - `files:\n  - /Users/alice/Secret/private.pdf`
            # (a bare scalar bullet, no `file:` key) - has no `.get('file')`
            # for the check below to even ask, so it always fell through
            # silently unexamined, raw path and all. Fail closed rather
            # than ship an entry this function never actually inspected.
            return None
        if isinstance(item.get('file'), str):
            raw_file = item['file']
            new_file = _redact_asset_path(raw_file)
            if new_file != raw_file:
                new_entry_text, n = _rewrite_file_key_in_entry(entry_text, new_file)
                if n != 1:
                    return None
                entry_text = new_entry_text
                redacted += 1
        parts.append(block[cursor:s])
        parts.append(entry_text)
        cursor = e
    if not redacted:
        return fm_text, 0
    parts.append(block[cursor:])
    new_block = ''.join(parts)
    return fm_text[:key_end] + new_block + fm_text[block_end:], redacted


_NEEDS_INFO_KEY_RE = re.compile(f'{fm_key_pattern("needs_info")}|{fm_key_pattern("needs_info_reason")}')
_ORIGINAL_KEY_RE = re.compile(fm_key_pattern('original'))
_EXTERNAL_NOTES_KEY_RE = re.compile(
    f'{fm_key_pattern("external_reviewed")}|{fm_key_pattern("external_duplicates")}')


def _strip_external_notes(text: str) -> str:
    """Leave `external_reviewed:` and `external_duplicates:` (SPEC A.7) out of
    the profile copy: the days he last looked at other sites, and the second
    pages he means to clean up there, are his research notes and mean nothing
    to the relative who gets the packet."""
    return _strip_top_level_key(text, _EXTERNAL_NOTES_KEY_RE)


def _strip_source_original(text: str) -> str:
    """Leave a source's `original:` (SPEC A.6) out of the packet copy.

    For the owner: that field is his note on where to order the original and
    what it costs, and may name the cousin who is paying; a relative's packet
    carries the record, not his shopping list."""
    return _strip_top_level_key(text, _ORIGINAL_KEY_RE)


def _strip_needs_info(text: str) -> str:
    """Leave `needs_info:` and its reason (SPEC §14) out of the packet copy: a
    reminder to himself to describe the source, not something about it."""
    return _strip_top_level_key(text, _NEEDS_INFO_KEY_RE)


def _strip_top_level_key(text: str, key_re: re.Pattern) -> str:
    """Take one top-level frontmatter key out of a record copy. Only the
    frontmatter is touched, and only that key with the lines under it
    (indented lines, a `- ` list, blank and `#` comment lines, so a note
    on the cost never ships on its own); every other byte, line
    endings included, is kept. A record with no such key is returned as is."""
    fm = FRONT_RE.match(text)
    if not fm:
        return text
    lines = fm.group(1).splitlines(keepends=True)
    kept: list[str] = []
    skipping = False
    for line in lines:
        if skipping:
            if (not line.strip() or line[:1] in (' ', '\t', '#')
                    or line.startswith('-')):
                continue
            skipping = False
        if key_re.match(line):
            skipping = True
            continue
        kept.append(line)
    if len(kept) == len(lines):
        return text
    new_fm = ''.join(kept)
    # FRONT_RE's group ends without its last line break; keep that shape.
    if new_fm.endswith('\n'):
        new_fm = new_fm[:-2] if new_fm.endswith('\r\n') else new_fm[:-1]
    if not new_fm:
        # It was the only key: leave an empty mapping, not a broken fence.
        return text[:fm.start(1)] + '{}' + text[fm.end(1):]
    return text[:fm.start(1)] + new_fm + text[fm.end(1):]


def _redact_source_record_files_field(text: str) -> tuple[str, int] | None:
    """Redact any non-portable `files:` entry in a source record's own
    frontmatter before it is copied into a packet - the record-level
    companion to `_redact_asset_path`'s README-line redaction (issue #170
    finding 1, P1 follow-up; see `_redact_frontmatter_files_field`'s
    docstring for the leak this closes and why it is separate from the
    README's own redaction).

    Same shape as `_redact_source_record_text`: locate the frontmatter with
    `FRONT_RE`, hand the inner YAML text to the field-level redactor, and
    splice the result back in. Returns (text, 0) when there is no
    frontmatter at all (nothing structured to redact - matches
    `_redact_profile_text`'s same no-op reading for a record that somehow
    has none) or nothing needed redacting; None when something did and
    could not be safely edited, so the caller fails closed."""
    fm = FRONT_RE.match(text)
    if not fm:
        return text, 0
    fm_start, fm_end = fm.start(1), fm.end(1)
    fm_text = text[fm_start:fm_end]
    result = _redact_frontmatter_files_field(fm_text)
    if result is None:
        return None
    new_fm_text, redacted = result
    if not redacted:
        return text, 0
    return text[:fm_start] + new_fm_text + text[fm_end:], redacted


def _strip_frontmatter_list_entries(
    fm_text: str, key: str, should_strip,
) -> tuple[str, int, list] | None:
    """Remove the entries `should_strip` matches from a top-level frontmatter list.

    Handles the two shapes hand-written frontmatter uses: a block list under
    `key:` (each entry a `- …` bullet, possibly spanning lines) and an inline
    flow list (`key: [a, b]`) on the key line itself. Only the removed entries'
    own lines are touched; when every entry goes, the then-empty `key:` line
    goes too (block form) so the copy doesn't carry a dangling key.

    Returns (new_fm_text, removed_count, removed_items); (fm_text, 0, []) when
    the key is absent, holds no list, or nothing matches; None when a list is
    present but its entries cannot be safely matched to their lines - the
    caller must fail closed."""
    lines = fm_text.splitlines(keepends=True)
    key_re = re.compile(rf'^{fm_key_pattern(key)}\s*(.*)$')
    key_idx = None
    key_start = 0
    inline_rest = ''
    offset = 0
    for i, line in enumerate(lines):
        if not line.startswith((' ', '\t')):
            m = key_re.match(line.rstrip('\r\n'))
            if m:
                key_idx = i
                key_start = offset
                inline_rest = m.group(1).strip()
                break
        offset += len(line)
    if key_idx is None:
        return fm_text, 0, []
    key_line = lines[key_idx]
    key_end = key_start + len(key_line)

    if inline_rest and not inline_rest.startswith('#'):
        # Inline flow form: the whole list lives on the key line, so the
        # "surgery" is rewriting that one line (or dropping it entirely).
        try:
            doc = safe_load_yaml(key_line)
        except yaml.YAMLError:
            return None
        value = doc.get(key) if isinstance(doc, dict) else None
        if not isinstance(value, list):
            return fm_text, 0, []
        kept: list = []
        removed_items: list = []
        for item in value:
            (removed_items if should_strip(item) else kept).append(item)
        if not removed_items:
            return fm_text, 0, []
        eol = '\r\n' if key_line.endswith('\r\n') else ('\n' if key_line.endswith('\n') else '')
        if kept:
            dumped = yaml.safe_dump(
                kept, default_flow_style=True, sort_keys=False, allow_unicode=True,
                width=10 ** 6,
            ).strip()
            new_line = f'{key}: {dumped}{eol}'
        else:
            new_line = ''
        return (
            fm_text[:key_start] + new_line + fm_text[key_end:],
            len(removed_items),
            removed_items,
        )

    # Block form: the list is the indented (or bulleted) lines that follow.
    block_end = key_end
    for line in lines[key_idx + 1:]:
        content = line.strip()
        if (line.startswith((' ', '\t')) or not content
                or content == '-' or content.startswith('- ') or content.startswith('#')):
            block_end += len(line)
            continue
        break
    block = fm_text[key_end:block_end]
    try:
        doc = safe_load_yaml(fm_text[key_start:block_end])
    except yaml.YAMLError:
        return None
    value = doc.get(key) if isinstance(doc, dict) else None
    if value is None or not isinstance(value, list):
        # A bare `key:` or a non-list value carries no list entries to strip
        # (consumers iterate these fields as lists; anything else reads as
        # nothing, so nothing can leak from it either).
        return fm_text, 0, []
    spans = _yaml_list_item_spans(block)
    if spans is None or len(spans) != len(value):
        return None
    remove: list[tuple[int, int]] = []
    removed_items = []
    for item, span in zip(value, spans):
        if should_strip(item):
            removed_items.append(item)
            remove.append(span)
    if not remove:
        return fm_text, 0, []
    for s, e in reversed(remove):
        block = block[:s] + block[e:]
    if len(remove) == len(value):
        return fm_text[:key_start] + block + fm_text[block_end:], len(removed_items), removed_items
    return fm_text[:key_end] + block + fm_text[block_end:], len(removed_items), removed_items


def _flatten_alias_strings(value) -> list[str]:
    """Depth-first strings inside a nested-list alias entry.

    An unquoted `[[Old Name]]` YAML-parses to nested lists, and the nesting
    depth differs between a block-form bullet (`- [[Old Name]]` gives a list
    in a list) and a flow-form list (`aliases: [[Old Name]]` gives one level
    less), so flatten all the way down rather than guess the depth."""
    if isinstance(value, list):
        out: list[str] = []
        for v in value:
            out.extend(_flatten_alias_strings(v))
        return out
    if value is None or isinstance(value, dict):
        return []
    return [str(value)]


def _strip_frontmatter_scalar_key(fm_text: str, key: str, should_strip) -> tuple[str, list] | None:
    """Remove a top-level frontmatter key whose single value `should_strip`
    matches: `name_at_birth: {value: …, restricted: true}`, or the same
    mapping written as indented lines below the key. A list value is left
    for `_strip_frontmatter_list_entries`.

    Returns (new_fm_text, removed_values); (fm_text, []) when the key is
    absent or kept; None when the key's lines do not read as YAML (the
    caller fails closed)."""
    lines = fm_text.splitlines(keepends=True)
    key_re = re.compile(rf'^{fm_key_pattern(key)}')
    offset = 0
    for i, line in enumerate(lines):
        if not line.startswith((' ', '\t')) and key_re.match(line):
            start = offset
            end = offset + len(line)
            for nxt in lines[i + 1:]:
                if nxt.startswith((' ', '\t')) or not nxt.strip():
                    end += len(nxt)
                    continue
                break
            try:
                doc = safe_load_yaml(fm_text[start:end])
            except yaml.YAMLError:
                return None
            value = doc.get(key) if isinstance(doc, dict) else None
            if isinstance(value, list) or not should_strip(value):
                return fm_text, []
            return fm_text[:start] + fm_text[end:], [value]
        offset += len(line)
    return fm_text, []


def _redact_profile_text(
    text: str, *, include_restricted: bool, include_dna: bool,
    left_out: Callable[[Any], bool] | None = None,
) -> tuple[str, int] | None:
    """Strip withheld names (a restricted entry in `name_variants`,
    `name_at_birth`, `married_name` or `also_known_as`, its `aliases:`
    mirrors, and any plain copy of it in another name field) and guessed `relationships:` entries (`status: hypothesis`) from
    a profile copy's frontmatter.

    A `{value:, restricted: …}` name variant is a private prior name (SPEC
    §19); TOOLING §8 applies the shared flag logic to a NAME like anything
    else, so a plain restriction opens with --include-restricted, dna with
    that and --include-dna, and by-request never ships. The alias mirror matters
    because owners copy variant values into `aliases:` for link resolution -
    stripping one carrier but not the other would still print the name. A
    mirror may be authored in any of the forgiving forms the alias consumers
    resolve (_lib.link_field_refs' catalogue): a plain string, a quoted
    wikilink (`"[[Old Name]]"`), or an unquoted `[[Old Name]]` that
    YAML-parses to a nested list - all three are matched through
    strip_link_wrapper (round-2 finding 5: matching only the plain form left
    the wrapped mirrors printing the very name the README said was removed).
    Body prose is untouched: the packet is a private export, and the
    structured entries are the only spec'd carriers of a withheld name.

    Returns (new_text, names_removed, guesses_removed) - (text, 0, 0) when there is nothing to
    strip - or None when a variants list exists but cannot be safely edited;
    the profile is the packet's required centerpiece, so the caller treats
    None as a structural build failure rather than shipping it unredacted.

    The no-frontmatter arm below reads as "nothing to strip", which is the
    right answer to the question this function asks (there are no structured
    name carriers) and the WRONG answer to the privacy question, since a
    profile with no frontmatter cannot state its `restricted:` marker either.
    That is why the subject gate in `_packet_payload` settles the marker
    through `_record_restriction` FIRST and refuses: by the time this runs, the
    profile is known to have a frontmatter block. Keep it that way round - a
    reader who moves the gate later re-opens the hole this arm cannot see."""
    fm = FRONT_RE.match(text)
    if not fm:
        return text, 0, 0
    fm_start, fm_end = fm.start(1), fm.end(1)
    fm_text = text[fm_start:fm_end]

    def _strip_variant(item) -> bool:
        return isinstance(item, dict) and not _restricted_included(
            item.get('restricted'),
            include_restricted=include_restricted, include_dna=include_dna,
        )

    # A relationship he only guesses at (`status: hypothesis`, SPEC §9/§17a)
    # stays home: a cousin reading the packet must not take "Walter Doe was
    # his father" for a finding when it is a hunch not yet sourced.
    guesses = _strip_frontmatter_list_entries(
        fm_text, 'relationships',
        lambda item: isinstance(item, dict)
        and str(item.get('status') or '').strip().lower() == 'hypothesis')
    if guesses is None:
        return None
    fm_text, guess_count = guesses[0], guesses[1]

    # A tie to a relative the packet leaves out goes too, uncounted: they
    # vanish from packet content (SPEC §21), and a count would hint at them.
    if left_out is not None:
        ties = _strip_frontmatter_list_entries(
            fm_text, 'relationships',
            lambda item: isinstance(item, dict) and left_out(item.get('to')))
        if ties is None:
            return None
        fm_text = ties[0]

    # Every field that holds a person's other names (the shared
    # `_lib.PERSON_OTHER_NAME_FIELDS`): a restricted birth or married name
    # is as private as a restricted variant (SPEC §9).
    removed = 0
    removed_items: list = []
    for field in PERSON_OTHER_NAME_FIELDS:
        result = _strip_frontmatter_list_entries(fm_text, field, _strip_variant)
        if result is None:
            return None
        fm_text, n, items = result
        removed += n
        removed_items += items
        scalar = _strip_frontmatter_scalar_key(fm_text, field, _strip_variant)
        if scalar is None:
            return None
        fm_text, items = scalar
        removed += len(items)
        removed_items += items
    if not removed:
        return text[:fm_start] + fm_text + text[fm_end:], 0, guess_count

    # A name he marked private in one field stays home when it also sits,
    # unmarked, in another name field or in `aliases:` - the family site and
    # the alias mirror leave that plain copy out too. A copy typed with two
    # spaces or with its accent as a separate mark names the same private
    # name (`same_name_key`). Only the names this packet withholds count:
    # with --include-restricted the marked name ships, and so do its copies.
    hidden_values = {
        same_name_key(item.get('value') or '')
        for item in removed_items if isinstance(item, dict)
    }
    hidden_values.discard('')
    if hidden_values:
        def _strip_copy(item) -> bool:
            if isinstance(item, dict):
                return False
            if isinstance(item, list):
                parts = _flatten_alias_strings(item)
                target = strip_link_wrapper(f'[[{" ".join(parts)}]]') if parts else ''
            elif item is None:
                return False
            else:
                target = strip_link_wrapper(str(item))
            return same_name_key(target) in hidden_values

        for field in PERSON_OTHER_NAME_FIELDS + ('aliases',):
            result = _strip_frontmatter_list_entries(fm_text, field, _strip_copy)
            if result is None:
                return None
            fm_text, n, _ = result
            removed += n
            if field == 'aliases':
                continue
            scalar = _strip_frontmatter_scalar_key(fm_text, field, _strip_copy)
            if scalar is None:
                return None
            fm_text, items = scalar
            removed += len(items)

    return text[:fm_start] + fm_text + text[fm_end:], removed, guess_count


# The example fence older profile scaffolds wrote into Research Notes is
# scaffolding, not a note the genealogist wrote: when he fills the section in
# around it, the example is still dropped, but the README must not tell him
# "1 note you marked private was left out" for it.
_TEMPLATE_FENCE_EXAMPLE = LEGACY_RESEARCH_NOTES_FENCE_EXAMPLE


def _drop_private_fences(text: str) -> tuple[str, int]:
    """Withhold prose the genealogist fenced off with `<!-- private -->` ...
    `<!-- /private -->` from a record copy about to leave the archive.

    The profile template tells him a fenced note stays "out of a shared
    copy", and a packet is exactly that: a copy handed to a relative. So a
    hunch about a living cousin he fenced off stays home - from the profile,
    from a research file copied with --include-research, and from a source
    record's notes alike. No flag opens it: the include flags govern the
    `restricted` marker, and a fence is the author's own, narrower "not this
    paragraph", lifted by deleting the markers.

    The cut is `_lib.apply_private_fence(drop=True)` - the same rule
    `fha site`'s shared build uses, including its fail-closed half: an
    opener with no closer withholds everything after it. Bounded to the
    body for the same reason `_strip_profile_drafts` is (an unclosed opener
    must never cut through the frontmatter). A body with no fence marker at
    all is returned untouched - not even blank-line tidying - so an
    ordinary record still ships as a byte-identical copy.

    For the research file and source records, which keep their drafts by
    design. The profile, whose drafts are withheld, goes through
    `_strip_profile_drafts` instead: fences and drafts in one cut.

    Returns (new_text, fenced_blocks_withheld) for the README's plain count,
    not counting the template's own example fence.
    """
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    body = text[body_start:]
    if not _PRIVATE_MARK_RE.search(body):
        return text, 0
    count = count_private_fences(body, ignore=_TEMPLATE_FENCE_EXAMPLE)
    return text[:body_start] + apply_private_fence(body, drop=True), count


def _strip_emptied_sections(text: str) -> str:
    """Drop a profile copy's §16 sections left with nothing in them once the
    private-fence and draft passes have run - a `## Research Notes` that held
    only fenced prose must ship like a section never written, not as a bare
    heading promising the relative something. Body-bounded, and ONLY the
    unfilled-section rule: the purpose block is already gone by then."""
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    return text[:body_start] + strip_unfilled_person_sections(text[body_start:])


def _strip_profile_drafts(text: str) -> tuple[str, int, int, str | None]:
    """Withhold unaccepted AI-draft prose from the profile copy (round-2 S1).

    The AI-pass contract (AGENTS.md) is unqualified: prose an AI drafted stays
    inside `<!-- AI-DRAFT ... -->` markers until `fha confirm draft` accepts
    it - no export ships it, and no packet flag opens it (the include flags
    govern the `restricted` marker, a different promise with a different
    gate). The packet is a private family export, so the posture mirrors
    `fha site`: WITHHOLD the draft blocks and keep building rather than
    refuse the packet - a draft is a normal in-progress state, not a defect -
    and say plainly in the README how much was held back. Accepted blocks
    ship with their AI-ACCEPTED provenance markers removed, like every other
    publication path.

    Only the body is stripped: the shared stripper cuts each draft back to
    the previous heading/marker boundary, so run over the whole file a draft
    at the top of the body would cut from offset 0 - straight through the
    frontmatter. Splitting first mirrors wikitree, which strips rec['body'].

    Fenced `<!-- private -->` prose is withheld in the SAME cut
    (`withhold_private_and_drafts`, #305): both sets of ranges come from the
    text as written, so neither pass can erase what the other needs.

    Returns (new_text, draft_blocks_withheld, private_notes_withheld,
    problem); a draft wholly inside a fence counts as a private note, not as
    a draft. A non-None problem means a damaged marker (an unterminated
    `<!-- AI-DRAFT`, a stray marker word the grammar cannot account for),
    judged on the text as written, so one inside a fence counts too: draft
    can no longer be told from accepted prose, no usable text is returned,
    and the caller must treat the profile as un-shippable - the same
    structural posture as a private name that could not be separated out.
    The block count comes from _lib's own marker regex, not a local copy, so
    the README's "N draft paragraphs were left out" can never drift from what
    the stripper actually cut."""
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    body = text[body_start:]
    if not _PRIVATE_MARK_RE.search(body):
        stripped, problem = strip_unaccepted_drafts(body)
        fences: list[tuple[int, int]] = []
        private_count = 0
    else:
        stripped, problem = withhold_private_and_drafts(body, drop_private=True)
        fences = private_fence_spans(body)
        private_count = count_private_fences(body, ignore=_TEMPLATE_FENCE_EXAMPLE)
    if problem is not None:
        return '', 0, 0, problem
    drafts = sum(1 for m in _AI_DRAFT_MARK_RE.finditer(body)
                 if not any(fs <= m.start() and m.end() <= fe for fs, fe in fences))
    return text[:body_start] + stripped, drafts, private_count, None


# The ## Sources GENERATED-BEGIN/END region (#76), matched by its OWN heading
# to the next `## ` heading or EOF - the same span `_lib.section_bounds`
# would return, reimplemented as one regex here rather than importing that
# helper for a single narrow use.
_SOURCES_REGION_RE = re.compile(r'^## Sources\r?\n.*?(?=^## |\Z)', re.M | re.S)


class _WithheldLinkNames:
    """`get(p-id)`: the names of a person this packet withholds, else None.

    The Obsidian link mode writes a bare person link with the name filled in
    (`[[stem|Ada Jane Hartley]]`); reading it back for the copy drops that
    name for these people, so the packet says no more about them than an
    `id`-mode archive's packet would. A rename keeps the filled-in name in
    the link, so every name the person has carried counts: `name:`, each
    `name_variants:` entry (a restricted one too) and each name in
    `aliases:`, where a rename keeps the old one. "Withheld" is the packet's own rule for
    people, asked person by person as links turn up: counted as living
    (`person_is_living`, which follows a merge both ways), or restricted in
    their own record in a way this build's flags do not open
    (`_record_restriction` / `_restricted_included`, the subject's test). A
    record whose marker cannot be read counts as restricted."""

    def __init__(self, conn=None, archive_root: Path | None = None, *,
                 include_restricted: bool = False, include_dna: bool = False):
        self.conn = conn
        self.archive_root = archive_root
        self.include_restricted = include_restricted
        self.include_dna = include_dna
        self._cache: dict[str, frozenset[str] | None] = {}
        self._carried: dict[str, str] | None = None     # read on first use, for this one packet

    def get(self, pid: str) -> frozenset[str] | None:
        if self.conn is None:
            return None
        pid = normalize_id(pid)
        if pid not in self._cache:
            self._cache[pid] = self._withheld_name(pid)
        return self._cache[pid]

    def _withheld_name(self, pid: str) -> frozenset[str] | None:
        row = self.conn.execute(
            'SELECT name, path FROM persons WHERE id = ?', (pid,)).fetchone()
        if row is None or not row[0]:
            return None
        names = self._names(str(row[0]), row[1])
        if self._carried is None:
            self._carried = living_carried_to_survivors(self.conn)
        if person_is_living(self.conn, pid, carried=self._carried):
            return names
        if not row[1] or self.archive_root is None:
            return names                # no record to read the marker from
        marker, trouble = _record_restriction(self.archive_root / row[1])
        if trouble is not None or not _restricted_included(
                marker, include_restricted=self.include_restricted,
                include_dna=self.include_dna):
            return names
        return None

    def _names(self, name: str, rel: str | None) -> frozenset[str]:
        """The indexed name plus the record's variants and alias names."""
        names = {' '.join(name.split())}
        if rel and self.archive_root is not None:
            try:
                meta = read_record(self.archive_root / rel)['meta']
            except Exception:  # noqa: BLE001 (no record to read: the indexed name stands)
                meta = {}
            # Every name the record carries, birth and married names too.
            values = [v for _f, v, _m in person_other_name_entries(meta)]
            values += [raw for raw in name_items(meta.get('aliases')) if not isinstance(raw, dict)]
            for value in values:
                text = ' '.join(str(value or '').split())
                if text and not id_type_of(text):
                    names.add(text)
        return frozenset(names)


# The withheld-name rule for the packet being built (set when a build starts).
_LIVING_LINK_NAMES = _WithheldLinkNames()


def _strip_scaffolding_blocks(text: str, *, is_person_profile: bool) -> str:
    """Remove #75's visible purpose block - and, for a person profile, #76's
    `## Sources` region plus any §16 section still holding only the record
    template's own authoring instructions - from a copy about to leave the
    archive.

    Scaffolding for the WORKING archive, not content for the family (the
    same principle `_strip_profile_drafts`/`strip_unaccepted_drafts` already
    apply to unaccepted AI-DRAFT prose): a packet recipient does not need to
    be told which parts of the file are machine-owned, because the file
    itself is now a static copy nobody is meant to edit.

    The `## Sources` region is dropped ENTIRELY, not just its markers: it
    lists every source touching the person by ARCHIVE-RELATIVE path
    (meaningless once copied out of the archive), and is not privacy-filtered
    the way the packet's own file-gathering already is - a source excluded
    from this packet for a restricted/DNA/living reason would otherwise still
    be NAMED in a raw copy of that list. No substitute is generated either -
    the packet does not rebuild a privacy-safe sources listing, the same
    choice `_build_timeline_text` already makes for the timeline (a fresh,
    filtered build, never a copy of the archive's own view file); the shipped
    source RECORDS and FILES (already privacy-filtered elsewhere in the
    build) are what a recipient reads instead.

    An UNFILLED §16 section (#125) is the same kind of thing one level down:
    `## Biography` holding nothing but "Write their story in plain
    sentences..." is the template talking to the archive OWNER, and a
    relative opening this packet reads it as what the family had to say
    about the person. `fha site` already omits those sections from a page;
    `_lib.strip_unfilled_person_sections` is the shared check, so the packet
    and the site can never disagree about which sections were actually
    written. An empty section goes too - a `## Stories` heading over nothing
    promises content the record does not have.

    Only person profiles carry `## Sources` and the §16 sections
    (`is_person_profile=True`); source records and research companions carry
    neither, so packet's other two callers pass False and get the purpose
    block stripped and nothing else.

    Bounded to the BODY (never the frontmatter) the same way `_strip_profile_
    drafts` bounds itself. The purpose block goes by its own words
    (`_lib.strip_purpose_block`), so a quotation he typed under it, or where
    it used to be, ships like the rest of his writing.
    """
    # A file-name link (SPEC §18 `links: obsidian`) carries the record's name
    # in the target; the copy reads every link in the ID form, as an `id`-mode
    # archive writes it, so the mode never changes what a packet holds back.
    text = links_to_id_form(text, drop_names=_LIVING_LINK_NAMES)
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    body = text[body_start:]
    if is_person_profile:
        body = _SOURCES_REGION_RE.sub('', body)
        # The summary region under the title is generated too (SPEC §16): it
        # names every parent, spouse and child from the index with no packet
        # privacy filtering, so it stays home like `## Sources`.
        body = strip_generated_region(body, SUMMARY_REGION)
        body = strip_unfilled_person_sections(body)
    return text[:body_start] + strip_purpose_block(body)


_REQUIRED_TABLES = (
    'persons', 'claims', 'sources', 'claim_persons', 'source_files',
    'source_people', 'person_files', 'citations',
)

_IMAGE_SUFFIXES = PICTURE_SUFFIXES   # the shared list, every kind of which the photo catalog holds


def _today() -> str:
    return datetime.date.today().isoformat()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _curated_person(conn: sqlite3.Connection, pid: str) -> sqlite3.Row | None:
    """Return the persons row for pid, or None if absent. Caller checks tier."""
    return conn.execute(
        'SELECT id, name, surname, living, tier, status, merged_into, path FROM persons WHERE id = ?',
        (pid,),
    ).fetchone()


def _resolve_merged_person(
    conn: sqlite3.Connection, person: sqlite3.Row
) -> tuple[sqlite3.Row, list[str]]:
    """
    Follow `merged_into` to the survivor (SPEC §9: "tools resolve
    references through merged_into"). A merged tombstone's own `tier`/
    `living` are irrelevant once redirected - the survivor's gate checks
    apply instead. Guards against a corrupt merge cycle by capping the
    chain length rather than looping forever.
    """
    notes: list[str] = []
    seen = {person['id']}
    while person['status'] == 'merged' and person['merged_into']:
        target_id = person['merged_into']
        if target_id in seen:
            notes.append(f'{fmt_id_display(target_id)}: merge chain cycle detected; stopping redirect.')
            return person, notes
        target = _curated_person(conn, target_id)
        if target is None:
            notes.append(
                f'{fmt_id_display(person["id"])} is merged into {fmt_id_display(target_id)}, '
                'which is not in the index.'
            )
            return person, notes
        notes.append(
            f'{fmt_id_display(person["id"])} is merged into {fmt_id_display(target_id)}; '
            'building the packet for the survivor.'
        )
        seen.add(target_id)
        person = target
    return person, notes


def _merged_alias_ids(conn: sqlite3.Connection, survivor_id: str) -> list[str]:
    """
    Every person id whose merged_into chain resolves to survivor_id (SPEC
    §9), across any number of hops. Once `_resolve_merged_person` redirects pid
    to the survivor, sources/claims still citing one of these old ids must
    still be gathered, not dropped.

    The map is `_lib.index_merge_survivors` - the one `fha index` used to
    hand those records' claims to the survivor - so the packet gathers (and
    privacy-checks) exactly the records whose claims now count for him.
    """
    return merged_into_survivor(index_merge_survivors(conn), survivor_id)


def _source_ids_for_person(conn: sqlite3.Connection, pids: list[str]) -> list[str]:
    """
    Distinct source IDs citing any of pids - the same two-table UNION
    views.py uses for sources-index (claim_persons→claims, plus the direct
    source_people table for sources that name someone without yet having
    extracted claims). Duplicated here rather than imported: tools never
    import tools (TOOLING §15).

    pids carries the survivor plus any merged-away aliases (SPEC §9) so a
    source that still cites an old id isn't dropped from the packet.
    """
    placeholders = ','.join('?' * len(pids))
    rows = conn.execute(
        f"""
        SELECT DISTINCT c.source_id
        FROM claim_persons cp
        JOIN claims c ON cp.claim_id = c.id
        WHERE cp.person_id IN ({placeholders})
        UNION
        SELECT DISTINCT source_id
        FROM source_people
        WHERE person_id IN ({placeholders})
        """,
        list(pids) + list(pids),
    ).fetchall()
    return [r[0] for r in rows]


def _source_restricted_value(archive_root: Path, row: sqlite3.Row) -> tuple[object, str | None]:
    """The source's `restricted:` value, for the export decision. Returns
    (value, trouble) - `trouble` non-None means the record's own marker could
    not be read and the caller must exclude the source outright.

    The index stores `restricted` only as 0/1, so a free-text type
    (`restricted: by-request` on a source) is lost there - the type is read from
    the `.md` frontmatter. The two are combined rather than one overriding the
    other: if the file states a value it wins (it carries the type), otherwise
    the index's 1 still counts as a plain restriction, and a DNA source_type is
    always treated as restricted (lint E017) even if the flag was hand-dropped.

    IT USED TO FALL BACK TO THE INDEX ON AN UNREADABLE RECORD, and its docstring
    called that "fail closed". It was the opposite. The index's 0 (the common
    case - the column is only 1 when some earlier index run read a marker) made
    an unreadable source read as unrestricted and ship, files and title and all.
    Worse, its 1 cannot carry a type: an unreadable `restricted: by-request`
    source degraded to a plain restriction, which `--include-restricted` opens -
    turning the one no-override type in AGENTS.md's contract item 6 into an
    overridable one. Combining a value with a value is right; combining a value
    with a GUESS is not, and the index bit is a guess about a file nobody could
    read. `by-request` is precisely what cannot be ruled out, so an unreadable
    record now opens under no flag at all. The cost is bounded and recoverable:
    the source is still named in the README (ID + reason, no title), and the
    warning names the record and the command that repairs it."""
    value, trouble = _record_restriction(archive_root / row['path'])
    if trouble is not None:
        return None, trouble
    if value in (None, False, '', 'false'):
        if (row['source_type'] or '') == 'dna':
            return 'dna', None
        if (row['restricted'] or 0) or _not_for_publication(row):
            return 'true', None
        return None, None
    return value, None


def _not_for_publication(row: sqlite3.Row) -> bool:
    """`rights.publication_ok: false` (SPEC A.6): the archive was told this
    source may not be shared, so the packet treats it as a plain restriction -
    left out unless --include-restricted, named in the README by ID only. The
    index stores the flag three-state; only an explicit false (0) withholds,
    the same `COALESCE(publication_ok, 1) = 0` rule the site, gedcom and
    wikitree use."""
    try:
        pub = row['publication_ok']
    except (IndexError, KeyError):
        return False
    return pub is not None and int(pub) == 0


def _classify_sources(
    conn: sqlite3.Connection,
    archive_root: Path,
    source_ids: list[str],
    *,
    include_restricted: bool,
    include_dna: bool,
    messages: list[str],
) -> tuple[list[sqlite3.Row], list[sqlite3.Row], set[str]]:
    """
    Split source_ids into (included, excluded, unreadable) per TOOLING §8's
    privacy rules; `unreadable` is the subset of `excluded` whose own record
    could not be read, which the README reports as its own reason rather than
    miscalling it "restricted".

    The `restricted` marker is read from each source record (so a free-text type
    like `restricted: by-request` is honored, not just the index's 0/1), and the
    shared decision applies the no-override rule: `dna` needs --include-dna on
    top of --include-restricted,
    `by-request` is never opened, everything else (incl. the plain boolean) needs
    --include-restricted. A record whose marker could not be read is excluded
    under every flag - see `_source_restricted_value`.

    Excluding at THIS step rather than later is deliberate: `included_ids` is
    the single filter the timeline, the copy loop and the asset gather all read,
    so a source dropped here is dropped from every surface at once. A withhold
    bolted on further down would have to be repeated at each of them, and the
    one that got missed would be the leak.
    """
    if not source_ids:
        return [], [], set()
    placeholders = ','.join('?' * len(source_ids))
    rows = conn.execute(
        f"""
        SELECT id, COALESCE(NULLIF(display_title, ''), title) AS title, source_type,
               restricted, publication_ok, path
        FROM sources WHERE id IN ({placeholders})
        ORDER BY title
        """,
        source_ids,
    ).fetchall()

    included, excluded = [], []
    unreadable: set[str] = set()
    for row in rows:
        value, trouble = _source_restricted_value(archive_root, row)
        if trouble is not None:
            excluded.append(row)
            unreadable.add(row['id'])
            messages.append(
                f'WARNING: {fmt_id_display(row["id"])} ({row["path"]}) could not be '
                f'read ({trouble}), so there is no way to tell whether that source - '
                'or any fact in it - was marked private. It was left out of the '
                'packet, along with its files. Repair that record (run `fha lint` '
                'to see what is wrong), run `fha index`, then build the packet again.'
            )
            continue
        if _restricted_included(value, include_restricted=include_restricted, include_dna=include_dna):
            included.append(row)
        else:
            excluded.append(row)
    return included, excluded, unreadable


def _other_named_persons(
    conn: sqlite3.Connection, included_source_ids: list[str], pid: str,
    excluded_claim_ids: set[str] | None = None,
    claimless_source_ids: set[str] | None = None,
) -> list[sqlite3.Row]:
    """
    Return living/unknown persons (other than pid) named by an included
    source's claims or its source_people list - the README caution set
    (TOOLING §8: "any *other* person ... with living: true is named in a
    README caution"). living: unknown counts as living throughout, and a
    merged duplicate of a living person counts as that person (#237).

    A claim the packet withholds (`excluded_claim_ids`) names nobody: the
    caution exists to warn about what the relative will READ, and naming a
    living person whose only tie is a withheld restricted claim would put
    that tie in the README instead. A source whose claims cannot be read
    safely (`claimless_source_ids` - its record stays home but its files
    still ship) contributes its `people:` list and no claims: her photo goes
    in the packet, so the relative must still be told she is living.
    """
    if not included_source_ids:
        return []
    excluded = excluded_claim_ids or set()
    claim_sources = [s for s in included_source_ids if s not in (claimless_source_ids or set())]
    placeholders = ','.join('?' * len(included_source_ids))
    cplaceholders = ','.join('?' * len(claim_sources))
    claim_rows = conn.execute(
        f"""
        SELECT cp.claim_id AS claim_id, cp.person_id AS id, p.name
        FROM claim_persons cp
        JOIN claims c ON cp.claim_id = c.id
        LEFT JOIN persons p ON p.id = cp.person_id
        WHERE cp.person_id != ? AND c.source_id IN ({cplaceholders})
        """,
        [pid] + claim_sources,
    ).fetchall() if claim_sources else []
    people_rows = conn.execute(
        f"""
        SELECT DISTINCT sp.person_id AS id, p.name
        FROM source_people sp LEFT JOIN persons p ON p.id = sp.person_id
        WHERE sp.person_id != ? AND sp.source_id IN ({placeholders})
        """,
        [pid] + included_source_ids,
    ).fetchall()
    by_id: dict[str, sqlite3.Row] = {}
    for r in claim_rows:
        if normalize_id(str(r['claim_id'])) not in excluded:
            by_id.setdefault(r['id'], r)
    for r in people_rows:
        by_id.setdefault(r['id'], r)
    rows = sorted(by_id.values(), key=lambda r: (r['name'] or ''))
    return _living_caution_people(conn, rows, pid)


def _living_caution_people(conn: sqlite3.Connection, rows, pid: str) -> list[dict]:
    """The living people a README caution names, from index rows (id, name).

    Merges are followed (#237): an old merged id counts as living when anyone
    on its chain does, and the caution names the survivor at the end of the
    chain - by the survivor's name and id, since the tombstone's own `name:`
    may be a former name the survivor marked restricted (SPEC §18). A
    duplicate that was merged into the packet's own subject is the subject,
    not another person, so it is not listed. A broken chain has no survivor;
    the old record is named as it stands. A number with no record counts as
    living (SPEC §21) and is listed by its number."""
    out: list[dict] = []
    carried = living_carried_to_survivors(conn)
    for r in rows:
        chain = person_merge_chain(conn, r['id'])
        if not chain:
            out.append({'id': r['id'], 'name': 'Someone with no record in the archive'})
            continue
        if not person_is_living(conn, r['id'], carried=carried):
            continue
        shown = merge_survivor(chain) or (chain[0] if chain else r)
        if shown['id'] == pid:
            continue
        out.append({'id': shown['id'], 'name': shown['name'] or r['name']})
    return out


def _resolve_map(conn: sqlite3.Connection) -> dict[str, str]:
    """alias -> canonical id from the index's aliases table, clash-aware
    exactly like `fha index`'s own citation scan (`_resolve_map_from_aliases`
    with no type filter): an alias naming two or more records is left out,
    so an ambiguous bare name is never guessed at."""
    idx: dict[str, set[str]] = {}
    try:
        for alias, cid in conn.execute('SELECT alias, canonical_id FROM aliases'):
            idx.setdefault(alias, set()).add(cid)
    except sqlite3.Error:
        return {}
    return {a: next(iter(ids)) for a, ids in idx.items() if len(ids) == 1}


def _linked_ids(text: str, alias_map: dict[str, str]) -> set[str]:
    """Every record a text links to, by the index's citation rule: ID tokens
    (`[[P-…]]`, `[P-…]`) plus name/stem wikilinks (`[[Cousin Ruth]]`) that the
    alias map resolves. Mirrors `index._index_citations_for_file`, so the
    caution reads a copy the way the index reads the original."""
    out = {tid for tid, _disp, _frag, _span in extract_tokens(text)}
    for target, _disp, _frag, _span in extract_wikilinks(text):
        if id_type_of(target):
            continue
        resolved = resolve_ref(target, alias_map)
        if resolved:
            out.add(resolved)
    return out


def _citation_named_persons(
    conn: sqlite3.Connection, copied_files: list[Path], pid: str
) -> list[sqlite3.Row]:
    """
    Return living/unknown persons (other than pid) linked by a `[[P-id]]` /
    `[P-id]` token or a resolvable name link (`[[Cousin Ruth]]`) in the
    packet's copied .md records (profile, research
    note, included source records) - catches a living person mentioned only
    in prose, with no `claim_persons`/`source_people` row, that
    `_other_named_persons` would otherwise miss. Merges are followed the
    same way (#237).

    Read from the COPIES as written into the packet, never from the index's
    citations of the originals: a relative the genealogist mentioned only
    inside a `<!-- private -->` fence is not in the copy, and naming them -
    with their ID - in the README caution would publish the very tie he
    fenced off (round-1 review of #305). A copy that cannot be read is
    skipped; it was written by this build a moment ago.
    """
    alias_map = _resolve_map(conn)
    ids: set[str] = set()
    for f in copied_files:
        try:
            text = f.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            continue
        ids.update(t for t in _linked_ids(text, alias_map) if t.startswith('p-'))
    ids.discard(pid)
    if not ids:
        return []
    return _living_caution_people(conn, _people_by_id(conn, ids), pid)


def _people_by_id(conn: sqlite3.Connection, ids: set[str]) -> list[dict]:
    """{'id', 'name'} for each of `ids`, the name None when no record has it."""
    marks = ','.join('?' * len(ids))
    names = dict(conn.execute(f'SELECT id, name FROM persons WHERE id IN ({marks})',
                              sorted(ids)).fetchall())
    return [{'id': pid, 'name': names.get(pid)} for pid in sorted(ids)]


def _is_under_root(path: Path, root: Path) -> bool:
    """True if `path` is inside `root` (both resolved); False on unrelated trees.

    A deliberate local twin of process.py's `_is_under` (tools never import
    tools - TOOLING §15).
    """
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


# Unicode characters that visually resemble a real path separator, mapped to
# the ASCII separator they impersonate - used only to detect and split a
# foreign-looking path in `_redact_asset_path`/`_is_bare_directory_reference`
# below, never to alter what gets shown for an ordinary alias (adversarial
# review, round 8 audit; see `_redact_asset_path`'s docstring for the leak
# this closes).
_PATH_SEPARATOR_LOOKALIKES = {
    '⁄': '/',    # FRACTION SLASH
    '∕': '/',    # DIVISION SLASH
    '／': '/',    # FULLWIDTH SOLIDUS
    '⧸': '/',    # BIG SOLIDUS
    '＼': '\\',   # FULLWIDTH REVERSE SOLIDUS
    '⧵': '\\',   # REVERSE SOLIDUS OPERATOR
}


def _normalize_path_separator_lookalikes(raw: str) -> str:
    """Replace any `_PATH_SEPARATOR_LOOKALIKES` character with the real
    separator it impersonates. `Path.is_absolute()`, `PureWindowsPath`'s
    parsing, and the leading-character checks in `_redact_asset_path` all
    recognize ONLY ASCII `/`/`\\` - a path using a homoglyph instead splits
    into far fewer components than it actually has, which is exactly the
    "not really absolute"/"not really multi-part" confusion this whole
    function exists to close for the real separators (see
    `_redact_asset_path`'s own docstring on `Path.is_absolute()` and
    `PureWindowsPath`). Applied only where a path is being SPLIT or
    CLASSIFIED, never to what is actually shown for an ordinary, already-
    portable alias."""
    for lookalike, real in _PATH_SEPARATOR_LOOKALIKES.items():
        raw = raw.replace(lookalike, real)
    return raw


def _strip_invisible_format_chars(raw: str) -> str:
    """Strip any LEADING or TRAILING Unicode FORMAT character (general
    category `Cf`: a zero-width space, a byte-order mark, a right-to-left
    override, a word joiner, and similar characters no text editor renders
    visibly) from `raw`.

    `_redact_asset_path`'s leading-character checks read `normalized[0]`/
    `normalized[1]` positionally, and `str.strip()` only removes
    WHITESPACE (`str.isspace()`) - every `Cf` character fails that test, so
    one sitting at position 0 sails through `.strip()` untouched and
    defeats those checks exactly like a visible leading space does
    (`_redact_asset_path`'s own round-9 finding), just invisibly (this
    function's own adversarial self-review, round-10 audit, after fixing
    four Codex-found bypasses on the same surface). Category, not a fixed
    character list, so this covers the zero-width space AND join AND
    directional-override family uniformly rather than naming each one by
    hand. Applied only where a path is being CLASSIFIED, same scope as
    `_normalize_path_separator_lookalikes` above - never to what is
    actually shown for an ordinary, already-portable alias."""
    start = 0
    while start < len(raw) and unicodedata.category(raw[start]) == 'Cf':
        start += 1
    end = len(raw)
    while end > start and unicodedata.category(raw[end - 1]) == 'Cf':
        end -= 1
    return raw[start:end]


def _redact_asset_path(raw: str) -> str:
    """Render a `files:` entry for a packet's README: unchanged if it is a
    normal relative alias ('documents/...', 'photos/...'), basename-only if
    it looks like an absolute filesystem path or a home-directory shorthand.

    A stored `files:` entry is meant to be a portable alias (TOOLING: "all
    stored paths are alias-form"), but nothing stops a hand-edit from
    replacing one with a real absolute path off the archive owner's own
    machine - and a packet is exported to a family member outside that
    machine (issue #170 finding 1, round-3 audit). `_resolve_source_files`
    already keeps such an entry's ASSET out of the packet (the containment
    check below), but before this it still copied the raw string straight
    into `missing_assets`, and from there into README.txt - disclosing the
    owner's username, drive layout, or private directory names even though
    the file itself was correctly omitted. An ordinary alias is left exactly
    as-is: that is useful diagnostic information a human can act on, not a
    leak.

    Checked by leading CHARACTER, not `Path(raw).is_absolute()` alone
    (adversarial review, round-4 audit): a portable alias never starts with
    a path separator, `~`, or a drive letter, so any of those on the raw
    string is already disqualifying regardless of what the current OS's
    `pathlib` considers absolute. `Path.is_absolute()` is platform-relative
    and was the actual bug - `WindowsPath('/Users/name/secret.pdf').is_absolute()`
    is `False` (Windows "absolute" requires a drive or UNC root), so a
    POSIX-style absolute path leaked through whole on an archive owner's
    Windows machine; `~jane_doe/Documents/secret.pdf` (shell home-
    directory shorthand, which nothing here ever expands) leaked a literal
    username through the exact same gap, on any OS, since `pathlib` never
    treats `~` as meaningful on its own. `Path(raw).is_absolute()` is kept
    as a catch-all fourth check for any OS-specific absolute form the three
    character checks don't anticipate, not as the primary test anymore.

    The BASENAME is extracted with `PureWindowsPath`, unconditionally, not
    `Path` (Codex review, round-5 audit - the mirror-image of the bug just
    above): this archive's packet can be built on any OS, and a `files:`
    entry can name a foreign path from a DIFFERENT OS than the one doing
    the building. `Path(raw)` resolves to whichever OS-specific class the
    CURRENT host uses - on POSIX, `PosixPath('C:\\Users\\andrew\\secret.pdf').name`
    never recognizes `\\` as a separator at all and returns the entire raw
    string unchanged, shipping the username straight into README.txt on a
    Linux/Mac-built packet (this is exactly what CI's Linux runners caught
    - the prior fix's own new Windows-path tests only ever ran, and passed,
    on the Windows machine that authored them). `PureWindowsPath` never
    touches the filesystem and understands BOTH separator styles (`/` and
    `\\`) plus drive letters and UNC roots on every host OS alike, so a
    Windows-shaped foreign path redacts correctly when the packet is built
    on POSIX, and a POSIX-shaped foreign path (forward-slash-separated)
    still redacts correctly too - `PureWindowsPath` is a strict superset of
    `PurePosixPath`'s separator handling for this purpose (real per-OS
    filesystem calls are never made here, only string splitting to find the
    trailing component).

    A hand-edited entry can also be a genuine absolute path - no `~`
    involved at all - that happens to END at a directory named after the
    owner's username: `/Users/jane_doe/` or `C:\\Users\\jane_doe\\`
    (Codex review, round-7 audit). Neither starts with `~`, so the round-6
    bare-shorthand check above never sees them, and `PureWindowsPath(...).name`
    still returns `'jane_doe'` - the last PATH COMPONENT, which here is
    a directory (in fact the username itself), not a file. The general
    invariant is checked directly, before basename extraction, by
    `_is_bare_directory_reference`: see its docstring for the two
    unambiguous shapes it recognizes.

    A hand-edit made through a YAML editor can also leave surrounding
    whitespace on the value - a quoted scalar like `" /Users/andrew/Secret/
    scan.pdf"` parses to a string whose first character is a space, not `/`
    (post-merge Codex review of #176, round-9 audit). Every check above
    reads `normalized[0]`/`normalized[1]` positionally, so that leading
    space defeats all of them at once and the untouched raw value - leaking
    username and directory layout exactly like the bugs above - passed
    through as if it were an ordinary alias. Classification and basename
    extraction below both run against a STRIPPED copy for this reason; the
    untouched `raw` (whitespace included) is still what a genuinely
    portable, non-foreign alias gets back, so an ordinary entry's spelling
    is never silently rewritten.

    A `file://` URI (`file:///Users/alice/Secret/private.pdf`) is also
    recognized as foreign (issue #170 finding 1, round-10 audit - the
    fourth bypass a single post-merge review pass found after six already-
    patched rounds on this exact function): see the `file_uri_match` check
    inline below for why the leading-character checks above all miss it.

    A ZERO-WIDTH or otherwise invisible Unicode FORMAT character (a
    zero-width space, a byte-order mark, a right-to-left override - Unicode
    general category `Cf`) sitting at position 0 is the fifth bypass, not a
    sixth Codex round this time but this function's own adversarial
    self-review after the fourth: `str.strip()` above only removes
    WHITESPACE (`str.isspace()`), and every `Cf` character is `False` for
    that test - not the visible round-9 space, but the exact same defeat of
    every leading-CHARACTER check by the exact same mechanism (whatever
    sits at `normalized[0]` is not `/`/`~`/a real drive letter), just
    invisible in almost any editor instead of merely easy to miss. This is
    not a contrived shape either: a UTF-8-with-BOM save or a copy-paste out
    of a browser address bar leaves exactly this behind. `_strip_invisible_
    format_chars` runs immediately after `.strip()`, on the same
    classification-only copy.
    """
    if not raw:
        return raw
    stripped = _strip_invisible_format_chars(raw.strip())
    if not stripped:
        return raw
    # A Unicode character that visually resembles `/` or `\` but is neither
    # (adversarial review, round 8 audit) defeats every check below at once:
    # `Path.is_absolute()`, the leading-character checks just below, and
    # `PureWindowsPath`'s own separator handling all recognize ONLY the two
    # real ASCII separators, so a homoglyph-separated path collapses to far
    # fewer "parts" than it actually has - `/Users⁄jane_doe⁄
    # secret.pdf` looks foreign correctly (it still starts with a real `/`),
    # but its basename then extracts as the entire remainder,
    # `Users⁄jane_doe⁄secret.pdf` - the owner's username and
    # full directory structure, not a redacted basename. Normalizing first
    # closes this uniformly for `_is_bare_directory_reference` and the
    # basename extraction below alike; the ORIGINAL `raw` is still what gets
    # returned on the ordinary, non-foreign path, so a legitimate alias that
    # happens to contain one of these characters as ordinary text (not as a
    # separator) is never rewritten.
    normalized = _normalize_path_separator_lookalikes(stripped)
    # A `file://` URI (`file:///Users/alice/Secret/private.pdf`, or the
    # `file://host/share/...` form some tools emit for a network path) is
    # how a value copied out of a browser address bar or a "Copy as URI"
    # menu item spells an absolute local path - and it defeats every check
    # above at once (issue #170 finding 1, round-10 audit): the string
    # starts with `f`, not a separator/`~`/drive-letter, and
    # `Path(raw).is_absolute()` does not consider a URI STRING absolute
    # either - it is not a real filesystem path spelling, it is a scheme
    # plus one. `file_uri_match` is checked case-insensitively (URI schemes
    # are not case-sensitive) and accepts either the two-slash
    # (`file://host/path`) or three-slash (`file:///path`, empty
    # authority) form. When it matches, everything from the scheme on is
    # foreign by definition, and the classification/basename-extraction
    # steps below run against the URI's PATH PART (the scheme stripped
    # off) rather than the full string - otherwise `file:` itself would be
    # misread as a bogus leading path segment and could leak into the
    # "basename".
    #
    # The scheme marker consumed here is EXACTLY two slashes - `file://` -
    # never `file://+` (round-11 audit, post-merge Codex review of #197,
    # finding 3): the three-slash form's third slash is not part of the
    # scheme separator at all, it is the LEADING slash of the absolute
    # path that follows an empty authority (`file://` + `` + `/Users/alice`
    # per the URI grammar). A greedy `+` swallowed that slash along with
    # the scheme marker, so `file:///Users/alice` handed
    # `_is_bare_directory_reference`/the basename extraction below the
    # PATH PART `Users/alice` - two components, indistinguishable from an
    # ordinary relative alias - instead of the rooted `/Users/alice` the
    # URI actually names. `_is_bare_directory_reference`'s directory-root
    # check (`PureWindowsPath(raw).parts` having exactly three components:
    # the anchor, `Users`, and the name) depends entirely on that leading
    # slash surviving; without it, `file:///Users/alice` (no trailing
    # slash - a directory reference, nothing safe to show at all) fell
    # through to an ordinary basename extraction and returned the bare
    # username `alice` instead of `(unnamed path)`. Consuming only the
    # fixed two-slash marker leaves any further leading slash exactly
    # where the URI grammar puts it, for both forms alike - a real
    # `file://host/path` two-slash value is unaffected either way, since
    # it never has a third consecutive slash for `+` to have over-consumed
    # in the first place.
    file_uri_match = re.match(r'(?i)^file://', normalized)
    looks_foreign = (
        normalized[0] in ('/', '\\')
        or normalized[0] == '~'
        or (len(normalized) > 1 and normalized[1] == ':')
        or bool(file_uri_match)
        or Path(normalized).is_absolute()
    )
    if not looks_foreign:
        return raw
    path_part = normalized[file_uri_match.end():] if file_uri_match else normalized
    if _is_bare_directory_reference(path_part):
        return '(unnamed path)'
    name = PureWindowsPath(path_part).name or '(unnamed path)'
    # A bare `~`/`~user` shorthand with NO separator anywhere in it (no
    # trailing slash either - that shape is caught by
    # `_is_bare_directory_reference` above) has nothing real for
    # PureWindowsPath to extract, so `.name` returns the shorthand ITSELF
    # unchanged (Codex review, round-6 audit): `~jane_doe` -> the same
    # string back. That still ships the username straight into README.txt.
    # Checking the EXTRACTED name for a leading `~` (rather than the raw
    # string, which an earlier version of this fix did and which missed the
    # trailing-slash shape - now handled separately above) catches this
    # remaining variant: whatever PureWindowsPath handed back is still just
    # the shorthand, not a real trailing component, whenever it still starts
    # with `~`.
    if name.startswith('~'):
        return '(unnamed path)'
    return name


def _is_bare_directory_reference(raw: str) -> bool:
    """True when `raw` names a directory, not a real file - so there is
    nothing safe to show as a basename at all (Codex review, round-7 audit,
    issue #170 finding 1).

    Two shapes are unambiguous without ever touching the filesystem
    (`_redact_asset_path` only ever does string splitting, ``real per-OS
    filesystem calls are never made here`` per its own docstring):

    - A trailing separator. Whatever follows the LAST separator in a path
      that ENDS with one is empty by definition - there is no trailing file
      component at all, only a directory. `/Users/jane_doe/` and
      `C:\\Users\\jane_doe\\` are exactly this shape. This also
      subsumes the bare-tilde-with-trailing-slash case the round-6 fix
      handled as a special case of its own (`~jane_doe/`), so that
      variant no longer needs separate handling.
    - An absolute path that ends EXACTLY at a directory OS convention
      guarantees is never a file - `/Users/<name>`, `/home/<name>`,
      `C:\\Users\\<name>` (a user's home directory), or `/Volumes/<name>`
      (a macOS mount point - every mounted volume, local or network,
      appears here, and a mount point cannot itself be a file) - with
      nothing after it and no trailing separator either. Dropping the
      trailing slash from the shapes above reaches the identical leak
      (`PureWindowsPath('/Users/jane_doe').name` is still
      `'jane_doe'`) without tripping the check above, so it is
      recognized on its own terms: `PureWindowsPath(raw).parts` has exactly
      three components (the anchor, the convention name, and whatever comes
      after it) only when the path stops immediately there. A real file
      living somewhere under one of these (`/Users/jane_doe/secret.pdf`,
      or anything deeper) has a fourth part and is unaffected - only the
      bare root itself redacts.

    A bare `~user` with no separator anywhere (`~jane_doe`, one part,
    neither shape above) is NOT covered here - `_redact_asset_path` still
    catches it separately, since the leading `~` is itself the tell.

    Deliberately NOT attempted (adversarial review, round 8 audit): a
    personal-storage path with no OS-guaranteed directory marker at all -
    `/srv/backups/jane_doe`, `D:\\Backups\\jane_doe`,
    `/mnt/nas/family-shares/jane_doe` - still shows its trailing
    segment as a "basename" even when that segment happens to look like a
    username. `Backups`/`srv`/an arbitrary NAS share name carries no OS
    guarantee the way `Users`/`Volumes` does - the identical shape
    (`D:\\Documents\\report.pdf`) is an ordinary, everyday FILE reference,
    so treating every 3-part absolute path as a directory would silently
    swallow real, useful diagnostic filenames right alongside the rare
    genuine leak, with no way to tell the two apart without touching the
    filesystem (something this function's own docstring rules out). A
    fixed word-list of "backup-sounding" folder names would only ever cover
    the specific examples it was written against, at the cost of exactly
    that false-positive risk for everyone else - worse than the narrow gap
    it would close. This one stays a known, accepted limitation rather than
    a guess.
    """
    if raw.rstrip().endswith(('/', '\\')):
        return True
    parts = PureWindowsPath(raw).parts
    return len(parts) == 3 and parts[1].lower() in ('users', 'home', 'volumes')


def _resolve_source_files(
    conn: sqlite3.Connection,
    archive_root: Path,
    fha_config: dict,
    source_ids: list[str],
) -> tuple[dict[str, list[Path]], list[str]]:
    """Map source_id -> existing asset Paths, plus missing/unresolvable notes.

    Packet output should be useful even when a fixture or archive points at a
    missing file, but omission must not be silent: the caller writes these
    notes into README.txt and returns a warning exit.

    `source_files.path` is a straight copy of the source record's own
    hand-editable `files:` entry (index.py's INSERT), the same trust boundary
    `fha source clear-keyword` and `fha process refile` guard against a
    naive-string escape - a '..'-carrying entry like
    'documents/../../outside.tif' resolves outside the configured root, and
    without a containment check `_copy_into` would `shutil.copy2` whatever
    that resolves to straight into an exported packet a human hands to a
    family member. Every resolved path is required to land inside the
    configured documents or photos root before it is offered for copying;
    anything else is reported the same way a missing file already is, not
    silently included.

    Every note below names the offending entry via `_redact_asset_path`, not
    the raw stored string - an entry that is itself an absolute local path
    (rather than a portable alias) is shown as a basename only, so the
    README.txt these notes flow into never discloses the owner's username or
    drive layout to whoever the packet is handed to (issue #170 finding 1).
    """
    if not source_ids:
        return {}, []
    placeholders = ','.join('?' * len(source_ids))
    rows = conn.execute(
        f'SELECT source_id, path FROM source_files WHERE source_id IN ({placeholders}) '
        # The order `fha index` wrote them: without it, an index lookup hands
        # the rows back grouped by source id, and the README's missing-file
        # notes would reshuffle.
        'ORDER BY rowid',
        source_ids,
    ).fetchall()
    documents_root = resolve_path('documents', fha_config, archive_root)
    photos_root = resolve_path('photos', fha_config, archive_root)
    out: dict[str, list[Path]] = {}
    missing: list[str] = []
    for row in rows:
        # Never echo the raw stored `files:` string into README.txt below -
        # if it is a hand-edited absolute path rather than a portable alias,
        # the raw string can carry the owner's username, drive layout, or
        # private directory names (issue #170 finding 1, round-3 audit). An
        # ordinary relative alias passes through unchanged; see
        # `_redact_asset_path`.
        shown_path = _redact_asset_path(str(row['path']))
        try:
            resolved = resolve_path(row['path'], fha_config, archive_root)
        except Exception as e:
            missing.append(
                f'{fmt_id_display(row["source_id"])} asset {shown_path!r} could not be resolved: {e}'
            )
            continue
        try:
            contained = (_is_under_root(resolved, documents_root)
                         or _is_under_root(resolved, photos_root))
        except RuntimeError:
            # `_is_under_root` calls `.resolve()` on both `resolved` and the
            # configured root; if either traverses a symlink loop, `.resolve()`
            # raises RuntimeError rather than returning - and unlike
            # ValueError/OSError, `_is_under_root` does not catch it (audit
            # finding, round 2). This function runs BEFORE the packet build's
            # own guarded write block and the CLI has no exception translation
            # here, so an uncaught RuntimeError would turn one malformed
            # filesystem entry into a bare traceback and NO packet at all,
            # instead of the graceful "omitted with a warning" every other
            # resolution failure above already gets. Catch it here and give the
            # same treatment: excluded, with a message naming what it almost
            # certainly is (a corrupted or maliciously crafted symlink loop,
            # not an ordinary missing/escaping path). The raw RuntimeError
            # text is deliberately NOT included (issue #170 finding 1, round-3
            # audit): `Path.resolve()` embeds the absolute, OS-resolved
            # filename that looped in its message, which can carry the same
            # username/drive-layout information `shown_path` above is already
            # redacting - a fixed, generic phrase says exactly as much as a
            # human handed this packet needs to know.
            missing.append(
                f'{fmt_id_display(row["source_id"])} asset {shown_path!r} could not be '
                'checked against the configured roots - this looks like a symlink '
                'loop, most likely from a corrupted or maliciously crafted filesystem '
                'entry, and was left out of the packet. Find and fix or remove the '
                'offending symlink, then build the packet again.'
            )
            continue
        if not contained:
            missing.append(
                f'{fmt_id_display(row["source_id"])} asset {shown_path!r} resolves outside '
                'the configured documents/photos roots - this looks like a hand-edited '
                'files: entry gone wrong (a \'..\' segment, or a doubled slash), and was '
                'left out of the packet. Run `fha lint` and fix the entry by hand.'
            )
            continue
        if resolved.exists():
            out.setdefault(row['source_id'], []).append(resolved)
        else:
            missing.append(
                f'{fmt_id_display(row["source_id"])} asset missing on disk: {shown_path}'
            )
    return out, missing


def _kept_recordings(
    conn: sqlite3.Connection,
    archive_root: Path,
    files_by_source: dict[str, list[Path]],
) -> list[Path]:
    """The recordings among the included sources' files that stay home.

    A packet carries a recording only when it would play in public output
    (SPEC §19, TOOLING §12 Recordings): an interview in which a living aunt
    talks about Walter is her own voice, and a phone writes where it was
    made into the file, so it must not go out in a cousin's packet. The
    rule is `_lib.recording_verdict`, the one the shared site plays by,
    asked here with the public-output answers whatever the packet's
    --include-restricted / --include-dna flags say: those open restricted
    records for the family, not a voice SPEC §19 keeps home.

    A file that is not a known picture or document (`_lib.may_be_recording`)
    is held to the same rule, so a dictaphone's .dss or a DVD recorder's
    .VRO that no list of audio types has caught does not slip out. A source
    record that cannot be read keeps its recordings home, as on the site.
    Returned in `files_by_source` order."""
    rec_sids = [sid for sid, paths in files_by_source.items()
                if any(may_be_recording(p) for p in paths)]
    if not rec_sids:
        return []
    privacy = export_privacy(conn, archive_root)
    persons = {row['id']: row for row in conn.execute(
        'SELECT id, living, merged_into FROM persons')}
    carried = living_carried_to_survivors(conn)
    alias_map = _resolve_map(conn)

    def resolve_refs(value) -> tuple[list[str], list[str]]:
        found: list[str] = []
        missing: list[str] = []
        for ref in link_field_refs(value):
            pid = resolve_typed_ref(ref, alias_map, want='P')
            pid = normalize_id(pid) if pid else None
            if pid and pid in persons:
                if pid not in found:
                    found.append(pid)
            elif ref not in missing:
                missing.append(ref)
        return found, missing

    def withheld(pid: str) -> bool:
        row = persons.get(pid)
        return row is None or person_withheld(conn, row, privacy, persons.get, carried=carried)

    kept: list[Path] = []
    for sid in rec_sids:
        public = False
        srow = conn.execute(
            f'SELECT s.path, {public_source_sql()} FROM sources s WHERE s.id = ?', (sid,)
        ).fetchone()
        if srow is not None and srow[0]:
            try:
                rec = read_record(archive_root / srow[0], on_decode_error=lambda _p: None)
            except Exception:   # noqa: BLE001 - unreadable means nothing is shared
                rec = None
            if rec is not None and not rec.get('undecodable') and not rec['parse_errors']:
                public = recording_verdict(
                    conn, sid, rec['meta'], rec['claims'],
                    source_shareable=bool(srow[1]) and sid not in privacy.restricted_sources,
                    resolve_refs=resolve_refs, person_withheld=withheld,
                    restricted_claims=privacy.restricted_claims,
                ).public
        if not public:
            kept.extend(p for p in files_by_source[sid] if may_be_recording(p))
    return kept


def _recording_kept_note(path: Path, why: str) -> str:
    """The README line for a recording (or a file that may be one) that is
    kept in the archive and not copied into files/, with the reason."""
    what = ('is a recording' if is_recording_path(path) else
            'may be a recording (its type is not a known picture or document)')
    return f'{path.name} {what}, kept in the archive and not copied into files/. {why}'


def _is_image_path(p: Path) -> bool:
    return p.suffix.lower() in _IMAGE_SUFFIXES


# ── Photo gathering ───────────────────────────────────────────────────────────

# `fha photoindex reconcile` keeps a vanished photo's row in the catalog under
# the synthetic key 'MISSING:' + its last known path, so the caption, keywords
# and date history it carried survive the file itself. The two helpers below
# are photoindex.py's own vocabulary, restated here because tools never import
# tools (TOOLING §15): _live_alias answers "where was this photo" and
# _is_missing_key answers "can this file be opened". A packet is a physical
# bundle of files, so every copy path must ask the second question first.
_MISSING_PREFIX = 'MISSING:'


def _live_alias(path: str) -> str:
    """The alias a cached photo key refers to, with any 'MISSING:' prefix off.

    The prefix decorates the path a photo had; it is not a different path. Use
    this whenever the answer is a place ("where did this photo live"), never to
    build something to open.
    """
    return path[len(_MISSING_PREFIX):] if path.startswith(_MISSING_PREFIX) else path


def _is_missing_key(path: str) -> bool:
    """True when a cached photo path is reconcile's synthetic missing-file key.

    A packet copies real bytes, so a true here means "do not copy, and say why"
    rather than "resolve it and let the copy fail with a path the human has
    never seen".
    """
    return path.startswith(_MISSING_PREFIX)


def _photo_people_paths(photos_conn: sqlite3.Connection, pid: str) -> set[str]:
    """
    Raw photo_people paths for pid - already the union of pid-keyword,
    face-tag, and name-match resolution (photoindex.py's _resolve_photo_people
    computes this once per scan; we just read it).
    """
    return {
        row['path']
        for row in photos_conn.execute(
            'SELECT DISTINCT path FROM photo_people WHERE person_ref = ?', (pid,)
        ).fetchall()
    }


def _expand_photo_groups(photos_conn: sqlite3.Connection, paths: set[str]) -> set[str]:
    """
    Expand a set of matched photo paths to every path sharing their
    group_id - so a person tagged on the front of a scan also gets its back
    and crop variants (TOOLING §9: a logical photo is the whole group, not
    one file). Paths with no group_id (shouldn't happen post-scan, but a
    stale/partial cache is possible) pass through unchanged.

    A 'MISSING:' member is expanded like any other, and a 'MISSING:' input
    still finds its group: a vanished front scan must still pull its back
    scan into the packet. Deciding which of the expanded paths can actually
    be copied happens at the copy site, not here.
    """
    if not paths:
        return set()
    placeholders = ','.join('?' * len(paths))
    group_ids = {
        row['group_id']
        for row in photos_conn.execute(
            f'SELECT DISTINCT group_id FROM photos WHERE path IN ({placeholders}) '
            f'AND group_id IS NOT NULL',
            list(paths),
        ).fetchall()
    }
    expanded = set(paths)
    if group_ids:
        gplaceholders = ','.join('?' * len(group_ids))
        for row in photos_conn.execute(
            f'SELECT path FROM photos WHERE group_id IN ({gplaceholders})', list(group_ids)
        ).fetchall():
            expanded.add(row['path'])
    return expanded


def _left_out_photo_groups(photos_conn: sqlite3.Connection, paths: set[str],
                           left_out: Callable[[str], bool], on_list: Callable[[str], bool],
                           shown_aside: dict[str, list[str]]) -> set[str]:
    """Every path in a photo group (front, back, crops) on which someone the
    packet leaves out is tagged, or that carries their P-id in any other way
    (`RELATED:`, or a code the catalog ties to nobody since they were set
    aside), or the code of a set-aside record that names them (`shown_aside`,
    from `_lib.set_aside_photo_people`), or that is `on_list` for someone set
    aside (`_set_aside_photos`), among the groups of `paths`.

    A relative who asked to be left out (`by-request`, or another restriction
    the flags keep closed) vanishes from packet content (SPEC §21). A photo
    carries his face, and its embedded keywords and face tags his P-id and
    name, so the copy cannot be cleaned: the whole logical photo stays home.
    Packet photos are chosen automatically, not picked by the owner, so
    nothing is lost that he asked for, and the README says nothing about it,
    which would hint that he exists. It counts the photos on a list."""
    groups = _expand_photo_groups(photos_conn, paths)
    if not groups:
        return set()
    placeholders = ','.join('?' * len(groups))
    theirs = {path for path in groups if on_list(_live_alias(path))
              or any(map(left_out, shown_aside.get(_live_alias(path), ())))}
    for tied in ('person_ref FROM photo_people', 'keyword FROM photo_keywords'):
        theirs.update(path for path, ref in photos_conn.execute(
            f'SELECT path, {tied} WHERE path IN ({placeholders})', list(groups))
            if left_out(str(ref or '')))
    return _expand_photo_groups(photos_conn, theirs) if theirs else set()


def _set_aside_photos(archive_root: Path, fha_config: dict, left_out: Callable[[str], bool],
                      messages: list[str]) -> tuple[Callable[[str], bool], dict[str, list[tuple[str, str]]]]:
    """(a test for the photos on the list (`photos_held:` in MANIFEST.md) of
    each folder in `set-aside/` with somebody the packet leaves out, those
    gone from their place: {file name: [(the manifest, the photo)]}).

    Her photos may not carry her P-id, and nothing else says that she is in
    them once she is set aside. With nobody restricted a list counts for
    nothing here: a packet shows the living. A scan under `documents/` goes
    with its record, as it did before. A photo gone from its place on the
    list is known by its file name, as on the shared site. `messages` takes
    a warning for such a folder that has no list."""
    keys, gone = set(), {}
    for manifest, held in read_held_photos(archive_root).items():
        if any(map(left_out, held.people)):
            if not held.listed:
                messages.append(no_held_photos_warning(manifest, 'packet'))
            for photo in held.photos:
                if re.match(r'photos[\\/]', photo, re.I):
                    keys.add(file_path_key(photo))
                    place = resolve_path(photo, fha_config, archive_root)
                    if not place.is_file():
                        gone.setdefault(place.name.casefold(), []).append((manifest, photo))
    return lambda path: file_path_key(path) in keys or Path(path).name.casefold() in gone, gone


def _renamed_photo_warnings(gone: dict[str, list[tuple[str, str]]], known: list[str],
                            fha_config: dict, archive_root: Path) -> list[str]:
    """A warning for each list with photos that are `gone` (from
    `_set_aside_photos`) when none on disk among the `known` ones has their
    file name: one that he renamed is a photo like any other, and may be in
    the packet. With the photos drive off nobody can tell, and none goes in."""
    if not gone or not resolve_path('photos', fha_config, archive_root).is_dir():
        return []
    there = {name for path in known if (name := Path(path).name.casefold()) in gone
             and resolve_path(path, fha_config, archive_root).is_file()}
    lost: dict[str, list[str]] = {}
    for name, photos in gone.items():
        for manifest, photo in photos if name not in there else ():
            lost.setdefault(manifest, []).append(photo)
    return [lost_held_photos_warning(manifest, photos, 'packet') for manifest, photos in lost.items()]


def _name_only_group_aliases(photos_conn: sqlite3.Connection, pid: str) -> set[str]:
    """
    Every cached photo path whose *logical photo* is tied to pid by name alone.

    "Matched by name only" is a fact about a physical photo, not about one scan
    of it: group expansion ships the back and the crop alongside a matched
    front, so the caution has to follow the group. It therefore survives when
    the name-matched variant is the one that has gone off disk and a sibling is
    what actually travels, and it lifts only when some stronger link - a P-id
    keyword or an exact face tag - verifies the same group.

    Returns alias keys with the 'MISSING:' ones left in, because a missing key
    is still evidence about its group; the caller counts only the files it
    managed to copy, which is what the recipient can actually look at.
    """
    name_matched: set[str] = set()
    verified: set[str] = set()
    for row in photos_conn.execute(
        'SELECT path, via FROM photo_people WHERE person_ref = ?', (pid,)
    ).fetchall():
        target = name_matched if row['via'] == 'name-match' else verified
        target.add(row['path'])
    return (
        _expand_photo_groups(photos_conn, name_matched)
        - _expand_photo_groups(photos_conn, verified)
    )


# ── Claim-level restriction ────────────────────────────────────────────────────

def _source_copy_plan(
    conn: sqlite3.Connection,
    archive_root: Path,
    included_source_ids: list[str],
    *,
    include_restricted: bool,
    include_dna: bool,
    left: _LeftOut | None = None,
    reworded: dict[str, str] | None = None,
) -> tuple[dict[str, str], set[str]]:
    """Decide how each included source's record file may be copied, and which
    claim ids the flags withhold from the generated timeline.

    With `left`, a claim naming a person the packet leaves out is judged by
    `_left_out_claim`: withheld whole (timeline excluded, record redacted),
    or kept with them taken out, its new wording put in `reworded` by claim
    id so the timeline shows the same words the copied record does.

    A single sensitive `restricted:` claim can sit inside an unrestricted
    source (SPEC §8.4) - "cause of death: suicide", say - and the index
    carries no claim-level `restricted` column, so the marker is read from
    each included source's record file. Returns (copy_plan, timeline_excluded):
    copy_plan maps source_id to 'redact' (at least one claim is withheld under
    the active flags - copy through the line-span redactor) or 'unsafe' (the
    claims cannot be trusted at all - do not copy the record); a source absent
    from the plan is safe to byte-copy. `by-request` claims are withheld even
    with --include-restricted, like everywhere else.

    Withheld-ness never requires a claim id (round-2 finding 1: `id:` is
    optional on hand-written claims, and keying the withheld set by C-id let
    an id-less restricted claim ship verbatim). Ids matter only for the
    timeline exclusion set, and an id-less claim needs no entry there BY
    CONSTRUCTION: the timeline reads the index, and `fha index` drops any
    claim without a valid C-id, so the copied record file is the only surface
    an id-less claim can leak through - the copy is the leak surface, the
    timeline never sees them.

    Every parse doubt fails CLOSED as 'unsafe': read_record reporting
    parse_errors (its claims then read as [] - any number of restricted
    claims could be hiding in the text that would not parse), or a claims
    entry that is not a mapping (its `restricted:` flag cannot even be
    checked). The caller also keeps an 'unsafe' source's indexed claims out
    of the timeline: a fresh real index drops a malformed record's claims on
    its own, but the packet must not depend on that staying true of every
    index it is ever handed.

    This guard and the source-level one divide the record cleanly, and keeping
    them apart is what makes each proportionate. `_record_restriction` reads
    the FRONTMATTER for the source's own marker, and a failure there excludes
    the source outright - record, claims, assets, title. This one reads the
    CLAIMS block, and a failure here withholds the record and its claims while
    the asset files still ship: they carry no claim YAML, and the source-level
    marker was read and passed. A frontmatter failure therefore never reaches
    this function; a claims failure never reaches that one."""
    plan: dict[str, str] = {}
    timeline_excluded: set[str] = set()
    if not included_source_ids:
        return plan, timeline_excluded
    placeholders = ','.join('?' * len(included_source_ids))
    rows = conn.execute(
        f'SELECT id, path FROM sources WHERE id IN ({placeholders})', list(included_source_ids)
    ).fetchall()
    for row in rows:
        try:
            rec = read_record(archive_root / row['path'])
        except Exception:
            plan[row['id']] = 'unsafe'
            continue
        # A loose entry among the claims (`claims` in `field_errors`) may be
        # a private one whose marker cannot be read.
        if rec['parse_errors'] or 'claims' in dict(rec['field_errors']):
            plan[row['id']] = 'unsafe'
            continue
        for claim in rec['claims']:
            if not _restricted_included(
                claim.get('restricted'),
                include_restricted=include_restricted, include_dna=include_dna,
            ):
                plan[row['id']] = 'redact'
                cid = normalize_id(str(claim.get('id', '')))
                if cid:
                    timeline_excluded.add(cid)
                continue
            if left is None:
                continue
            how, new = _left_out_claim(claim, left)
            if how == 'keep':
                continue
            plan[row['id']] = 'redact'
            cid = normalize_id(str(claim.get('id', '')))
            if not cid:
                continue
            if how == 'withhold':
                timeline_excluded.add(cid)
            elif reworded is not None:
                reworded[cid] = new['value']
    return plan, timeline_excluded


# ── Timeline ──────────────────────────────────────────────────────────────────

def _build_timeline_text(
    conn: sqlite3.Connection, pids: list[str], person_name: str,
    included_source_ids: set[str], excluded_claim_ids: set[str] | None = None,
    reworded: dict[str, str] | None = None,
) -> str:
    """
    Build a fresh timeline.md body for the packet.

    Filtered to `included_source_ids` so a claim sourced from a restricted/DNA
    record that was excluded from the packet doesn't leak its facts into the
    timeline anyway, and to `excluded_claim_ids` so a single restricted claim
    inside an otherwise-included source is withheld too. Intentionally simpler
    than `fha views timeline`'s decade grouping (no GENERATED header, no decade
    headers) - this is a one-shot export artifact, not a tracked archive view.

    A packet is family research material, not publication (the README says
    so), so parked claims (still `suggested`, with a reviewed: date - looked
    at, not settled, SPEC §8.1) stay IN - but tagged the same plain words the
    timeline views use: '[unconfirmed - parked {date}]' on a parked claim, '[low confidence]' on an accepted claim whose
    evidence is thin (owner decision 2026-07-22; the public site, by
    contrast, is accepted-only).

    pids carries the survivor plus any merged-away aliases (SPEC §9) so
    claims still attached to an old id still surface here.
    """
    excluded_claim_ids = excluded_claim_ids or set()
    if not included_source_ids:
        rows = []
    else:
        pid_placeholders = ','.join('?' * len(pids))
        src_placeholders = ','.join('?' * len(included_source_ids))
        rows = conn.execute(
            f"""
            SELECT DISTINCT c.id, c.date_edtf, c.date_min, c.type, c.value,
                   c.place_text, c.source_id, c.status, c.confidence, c.reviewed
            FROM claim_persons cp
            JOIN claims c ON cp.claim_id = c.id
            WHERE cp.person_id IN ({pid_placeholders})
              AND (c.status = 'accepted' OR {PARKED_CLAIM_SQL})
              AND c.source_id IN ({src_placeholders})
            ORDER BY
                -- Same-date claims keep one record-derived order (the
                -- helper's last keys: source, then the file's claim order),
                -- so a person with a merged-away id does not see same-day
                -- claims grouped by which id names them.
                {claim_date_order_sql('c')}
            """,
            list(pids) + list(included_source_ids),
        ).fetchall()
        rows = [r for r in rows if normalize_id(str(r['id'])) not in excluded_claim_ids]

    lines = [f'# Timeline: {person_name}\n']
    if not rows:
        lines.append('\n*(No claims from included sources.)*\n')
        return ''.join(lines)

    for row in rows:
        date_str = row['date_edtf'] or '(undated)'
        # A claim kept without a left-out relative shows its new wording.
        value = (reworded or {}).get(normalize_id(str(row['id'])), row['value'])
        line = f'- {date_str} - {row["type"]}: {value}'
        # A reworded claim's place is written in words that may name him.
        if row['place_text'] and normalize_id(str(row['id'])) not in (reworded or {}):
            line += f' @ {row["place_text"]}'
        line += f' [{fmt_id_display(row["source_id"])}]'
        if row['status'] == 'suggested':
            line += f' [unconfirmed - parked {row["reviewed"]}]'
        elif row['status'] == 'accepted' and row['confidence'] == 'low':
            line += ' [low confidence]'
        lines.append(line + '\n')
    return ''.join(lines)


# ── Events (SPEC §21a) ────────────────────────────────────────────────────────
# Grandpa's packet carries the wedding and the funeral he is on, each with its
# story told once, and never a relative who asked to be left out. What a
# packet may show of an event is decided by the one reader the family site
# also uses (`_lib.public_event_view`, packet audience); this tool only hands
# it the packet's own rules, built in `_packet_event_rules`, and lays the
# views out in events.md. The event file itself is never copied: its Notes,
# its hand-written people list and its private fences stay home.

def _packet_event_rules(
    conn: sqlite3.Connection,
    archive_root: Path,
    *,
    shipped_sources: set[str],
    withheld_claims: set[str],
) -> EventPrivacyRules:
    """The packet's rules for the shared event reader, from the decisions
    this build already made, so an event can never carry what the packet
    itself would not (SPEC §21a invariant 1).

      - A source is shown only when this packet ships its record
        (`shipped_sources`: included by `_classify_sources` under this
        build's flags, minus any whose claims could not be read).
      - A claim is shown only when its source ships and the flags do not
        withhold it (`withheld_claims`, from `_source_copy_plan`).
      - A person's `restricted:` marker is read from their own record, and
        from every record merged into them (SPEC §9), because the index
        carries none for a person and so `_lib.event_privacy_rules` cannot
        floor it. A marker that cannot be read answers `by-request`, which
        no flag opens: the same "unreadable = restricted, under every flag"
        rule as the subject (`_record_restriction`).
      - Living people are counted as living (`person_is_living`), which only
        decides whether a group event names someone who has died: a packet
        names living relatives, with the README caution (SPEC §21)."""
    shipped = {normalize_id(str(s)) for s in shipped_sources}
    withheld = {normalize_id(str(c)) for c in withheld_claims}
    paths = {normalize_id(str(pid)): rel for pid, rel in
             conn.execute('SELECT id, path FROM persons')}
    claim_src = {normalize_id(str(cid)): normalize_id(str(sid)) if sid else None
                 for cid, sid in conn.execute('SELECT id, source_id FROM claims')}
    survivors = index_merge_survivors(conn)
    carried = living_carried_to_survivors(conn)
    markers: dict[str, str | None] = {}

    def restriction(pid: str) -> str | None:
        pid = normalize_id(str(pid))
        if pid not in markers:
            found: list[str] = []
            for rid in [pid] + merged_into_survivor(survivors, pid):
                rel = paths.get(rid)
                if not rel:
                    continue
                value, trouble = _record_restriction(archive_root / rel)
                rtype = 'by-request' if trouble is not None else _restricted_type(value)
                if rtype:
                    found.append(rtype)
            markers[pid] = ('by-request' if 'by-request' in found else
                            'dna' if 'dna' in found else found[0] if found else None)
        return markers[pid]

    def claim_ok(cid: str) -> bool:
        cid = normalize_id(str(cid))
        return cid not in withheld and claim_src.get(cid) in shipped

    return event_privacy_rules(
        conn,
        person_living=lambda pid: person_is_living(conn, pid, carried=carried),
        person_restriction=restriction,
        claim_public=claim_ok,
        source_public=lambda sid: normalize_id(str(sid)) in shipped,
    )


def _packet_events(
    archive_root: Path,
    rules: EventPrivacyRules,
    pid: str,
    *,
    include_restricted: bool,
    include_dna: bool,
    messages: list[str],
) -> list[PublicEvent]:
    """The events this packet carries: every event the reader shows in packet
    mode that has the packet's person among its subjects or the people it
    may name (SPEC §21a "the events that list its subject"), oldest first.

    Relevance is read off the reader's own view, so a person tied to an event
    only through a claim the packet withholds does not pull it in. A folder
    under events/ that will not open is warned about, not taken for empty."""
    unreadable: list[Path] = []
    events = read_events(archive_root, on_error=unreadable_dir_recorder(unreadable))
    for folder in unreadable:
        messages.append(
            f'WARNING: the folder {_display_path(folder, archive_root)} could not be '
            'opened, so any event in it was left out of the packet. Check that the '
            'folder can be opened, then build the packet again.')
    # A damaged event file is named, not silently missing: it may be the
    # funeral he expects to see (lint W175 says the same).
    for event in events:
        if not event.readable:
            messages.append(
                f'WARNING: the event file {_display_path(event.path, archive_root)} could not '
                f'be read ({_first_line(event.reason)}), so it was left out of the packet. '
                'Fix the file (`fha lint` shows the details), then build the packet again.')
    views = public_events(events, rules, audience=EVENT_AUDIENCE_PACKET,
                          include_restricted=include_restricted, include_dna=include_dna)
    mine = [v for v in views.values() if pid in v.subjects or pid in v.people]
    return sorted(mine, key=lambda v: (*_event_date_order(v.date), v.title.casefold(), v.id))


def _first_line(text: str) -> str:
    """The first line of a reader's reason: a YAML error carries the
    parser's caret dump and a sample record, which belong in lint, not in a
    one-line warning."""
    line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), str(text))
    # "... for example:" introduces the sample that was cut; drop that sentence.
    if line.endswith(':') and '. ' in line:
        line = line[:line.rindex('. ') + 1]
    return line


def _event_date_order(date: str | None) -> tuple[int, str]:
    """Where an event's date sorts, as timeline.md sorts a claim
    (`claim_date_order_sql`): by its known bound, so "circa 1850" comes
    before 1871 and "before 1860" sorts by 1860; undated (or unreadable as a
    date) last."""
    text = str(date or '').strip()
    if not text:
        return (1, '')
    try:
        lo, hi = edtf_bounds_strict(text)
    except ValueError:
        return (1, text)
    if lo == '0001-01-01':
        return (1, text) if hi == '9999-12-31' else (0, hi)
    return (0, lo)


def _event_place_text(view: PublicEvent, place_names: dict[str, str]) -> str:
    """The event's place in words: the registered place's name, else what
    the owner wrote, with a link reduced to its display text."""
    if view.place and place_names.get(view.place):
        return place_names[view.place]
    written = str(view.place_written or '').strip()
    links = extract_wikilinks(written)
    if links:
        target, display, _frag, _span = links[0]
        return (display or target).strip()
    return written


def _build_events_text(
    conn: sqlite3.Connection, person_name: str, views: list[PublicEvent],
    messages: list[str], title_words: Callable[[str], str],
) -> str:
    """events.md for the packet, laid out like timeline.md: one section per
    event with its kind, date, place, the people it may name and its
    sources (by ID, as the README lists them), then its story.

    Every word comes from the reader's view; nothing is read from the event
    file here. A story a damaged draft marker withholds is left out, and the
    run says which event so the owner can repair it."""
    names = {normalize_id(str(i)): n for i, n in conn.execute('SELECT id, name FROM persons')}
    titles = {normalize_id(str(i)): t for i, t in conn.execute(
        "SELECT id, COALESCE(NULLIF(display_title, ''), title) FROM sources")}
    place_names = {normalize_id(str(i)): n for i, n in conn.execute('SELECT id, name FROM places')}
    lines = [f'# Events: {person_name}\n']
    for v in views:
        # Links read back to the ID form, as in the story below: an
        # Obsidian-mode link names a record's file, not the record.
        title = links_to_id_form(v.title, drop_names=_LIVING_LINK_NAMES).strip()
        lines.append(f'\n## {title} [{fmt_id_display(v.id)}]\n\n')
        lines.append(f'- Kind: {v.kind}\n')
        lines.append(f'- Date: {v.date or "(undated)"}\n')
        place = _event_place_text(v, place_names)
        if place:
            lines.append(f'- Place: {place}\n')
        if v.people:
            lines.append('- People: ' + ', '.join(
                f'{names.get(p) or fmt_id_display(p)} [{fmt_id_display(p)}]'
                for p in v.people) + '\n')
        if v.sources:
            # A semicolon, since a source title often holds a comma.
            lines.append('- Sources: ' + '; '.join(
                f'[{fmt_id_display(s)}] {title_words(titles.get(s) or "")}'.rstrip()
                for s in v.sources) + '\n')
        if v.story is None:
            messages.append(
                f'WARNING: the story of {fmt_id_display(v.id)} ({v.title}) was left out of '
                'the packet: a draft marker in it is damaged, so unreviewed draft text '
                'cannot be told apart from accepted text. Repair the marker (usually: add the '
                'missing "-->"), then build the packet again.')
        else:
            # Read file-name links back to the ID form, as every copied
            # record is (`_strip_scaffolding_blocks`).
            story = links_to_id_form(v.story, drop_names=_LIVING_LINK_NAMES).strip()
            if story:
                lines.append(f'\n{story}\n')
    return ''.join(lines)


# ── Packaging ─────────────────────────────────────────────────────────────────

def _unique_dest_path(dest_dir: Path, filename: str) -> Path:
    """Return a collision-free path for filename inside dest_dir.

    Two different sources rarely share a filename, but a stem-clash from
    same-named scans on different machines is possible - append ` (2)`, ` (3)`
    etc. rather than silently overwriting one file with another.
    """
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem, suffix = Path(filename).stem, Path(filename).suffix
    n = 2
    while True:
        candidate = dest_dir / f'{stem} ({n}){suffix}'
        if not candidate.exists():
            return candidate
        n += 1


def _copy_into(src: Path, dest_dir: Path, *, messages: list[str] | None = None) -> Path | None:
    """
    Copy src into dest_dir, keeping its on-disk filename. None if src is gone
    or the copy itself failed.

    The copy is wrapped in try/except rather than left to propagate: a locked
    file, a permission error, or a full disk on ONE asset must not abort the
    whole packet build and must not exit 0 either - when `messages` is given,
    the failure is appended there so the caller's exit code reflects it
    (AGENTS_TOOLING.md: filesystem errors must affect exit status, never be
    silently swallowed).
    """
    if not src.exists():
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest_path(dest_dir, src.name)
    try:
        shutil.copy2(src, dest)
    except OSError as e:
        if messages is not None:
            messages.append(f'WARNING: could not copy {src}: {e}')
        return None
    return dest


def _copy_text_file_for_sharing(src: Path, dest_dir: Path, *, messages: list[str],
                                redaction_notes: list[str]) -> Path | None:
    """Copy a source's typed text file (a transcript, a translation, a typed
    record: `.md` or `.txt`) into the packet, leaving home what the family site
    leaves home (SPEC 16c): the transcriber's working notes, everything from a
    `## Transcriber's notes` heading down (`_lib.split_transcript_notes`), and
    `<!-- private -->` fences. A relative opening the file reads the record's
    words, not the claim ids and research remarks kept beside them.

    A file with neither ships as a byte-identical copy, as every other file
    does. One that is not UTF-8 cannot be read for either, so it stays home
    (failing closed: its notes or fences would ship unread), with a warning
    saying how to convert it. An unreadable file is left to `_copy_into`,
    which reports it."""
    try:
        text = read_text_exact(src)
    except UnicodeError:
        messages.append(
            f'WARNING: {src.name} is not saved as UTF-8 text, so the packet could not check it '
            "for working notes or private notes, and left it out. Open it in a text editor, "
            'save it again as UTF-8 (in Notepad: File, Save as, Encoding: UTF-8), then build the '
            'packet again.')
        redaction_notes.append(f'{src.name} was left out: it is not saved as UTF-8 text, so '
                               'it could not be checked for notes that stay home. It stays in '
                               'your archive.')
        return None
    except OSError:
        return _copy_into(src, dest_dir, messages=messages)
    words, notes = split_transcript_notes(text)
    fenced = bool(_PRIVATE_MARK_RE.search(words))
    if not notes and not fenced:
        return _copy_into(src, dest_dir, messages=messages)
    shared = apply_private_fence(words, drop=True) if fenced else words
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest_path(dest_dir, src.name)
    try:
        write_text_exact_atomic(dest, shared)
    except OSError as e:
        messages.append(f'WARNING: could not copy {src}: {e}')
        return None
    if notes:
        redaction_notes.append(f'The working notes at the end of {dest.name} were left out; '
                               'they stay in your archive.')
    if fenced:
        redaction_notes.append(_private_fence_note(count_private_fences(words), dest.name))
    return dest


def _plural_note(count: int, noun: str, filename: str) -> str:
    """One plain README line for withheld material, in the owner's language.

    "2 private facts were left out of x.md; they stay in your archive." - the
    non-technical reader must learn three things from one line: something was
    held back, how much, and that nothing was deleted from the archive itself."""
    if count == 1:
        return f'1 private {noun} was left out of {filename}; it stays in your archive.'
    return f'{count} private {noun}s were left out of {filename}; they stay in your archive.'


def _draft_note(count: int, filename: str) -> str:
    """One plain README line for withheld draft prose (round-2 S1).

    Same three lessons as _plural_note - something was held back, how much,
    nothing was deleted - plus the why in the owner's own terms: the
    paragraphs are waiting on his review (`fha confirm draft`), they are not
    private facts."""
    if count == 1:
        return (f'1 draft paragraph awaiting your review was left out of '
                f'{filename}; it stays in your archive.')
    return (f'{count} draft paragraphs awaiting your review were left out of '
            f'{filename}; they stay in your archive.')


def _guess_note(count: int, filename: str) -> str:
    """One plain README line for guessed relationships left out of the
    profile copy (`status: hypothesis`, SPEC §9): his own unproved guesses,
    not private facts."""
    if count == 1:
        return (f'1 family tie you marked as a guess was left out of {filename}; '
                'it stays in your archive.')
    return (f'{count} family ties you marked as guesses were left out of {filename}; '
            'they stay in your archive.')


def _private_fence_note(count: int, filename: str) -> str:
    """One plain README line for withheld `<!-- private -->` fenced prose.

    Same three lessons as _plural_note - something was held back, how much,
    nothing was deleted - in his own terms: these are notes HE marked
    private, not facts the restricted marker withheld."""
    if count == 1:
        return (f'1 note you marked private was left out of {filename}; '
                'it stays in your archive.')
    return (f'{count} notes you marked private were left out of {filename}; '
            'they stay in your archive.')


_HOUSEHOLD_BLOCK_RE = re.compile(
    r'^##[ \t]+Household[ \t]*\r?\n(?:(?!^##[ \t]).)*?^```ya?ml[ \t]*\r?\n(.*?)^```',
    re.S | re.M | re.I)
_HOUSEHOLD_ROWS_RE = re.compile(r'^rows:[ \t]*(?:#.*)?\r?\n', re.M)
# A frontmatter field that is words for a reader, with the lines it runs on to.
# `aliases:` keeps a source's title.
_FRONT_WORDS_RE = re.compile(
    r'^(?:title|display_title|display_note|citation|repository|aliases):.*(?:\n(?:[ \t]|-[ \t]).*)*', re.M)
_TOP_LEVEL_KEY_RE = re.compile(r'^(?![-#\s])\S', re.M)


def _anonymize_source_links(text: str,
                            anonymize: Callable[[str], str]) -> tuple[str, int]:
    """A source record copy with its links to people this packet leaves out
    anonymized, and the count of links rewritten (SPEC §21, §21a).

    A relative who asked to be left out (`restricted: by-request`, or any
    restriction the flags keep closed) vanishes from packet content, but a
    source record is copied as written, and the owner may have linked that
    relative in its notes or listed them in its census `## Household` block.
    In the prose, each such link reads `[Restricted Person]`, as in an
    event's story (`anonymize` is `_lib.prose_person_anonymizer`, packet
    audience). A household row that links such a person is left out whole,
    with no placeholder, as public output leaves it (SPEC §14), and a
    household block whose rows cannot be told apart is withheld whole
    (`_drop_household_rows`). In the frontmatter, the lines a person wrote as
    words (`_FRONT_WORDS_RE`: the title, its note, the citation, the holder)
    are read like the prose. The rest of it and the `## Claims` block are left
    alone: the claims are the redactor's (`_redact_source_record_text`), and a
    label inside YAML would change what it says. Names typed as plain words stay as written (§18).
    The count covers prose links only, so the README can say how many links
    were changed without hinting at a removed row."""
    anonymize = _keeping_spacing(anonymize)
    fm = FRONT_RE.match(text)
    body_start = fm.end() if fm else 0
    # Spans left out of the prose pass: (start, end, kind).
    blocks: list[tuple[int, int, str]] = []
    cm = CLAIMS_RE.search(text, body_start)
    if cm:
        blocks.append((cm.start(1), cm.end(1), 'claims'))
    hm = _HOUSEHOLD_BLOCK_RE.search(text, body_start)
    if hm and not (cm and cm.start(1) <= hm.start(1) < cm.end(1)):
        blocks.append((hm.start(1), hm.end(1), 'household'))
    blocks.sort()

    out: list[str] = []
    links = 0
    pos = body_start

    def prose(segment: str) -> str:
        nonlocal links
        new = anonymize(segment)
        if new != segment:
            links += new.count(RESTRICTED_PERSON_LABEL) - segment.count(RESTRICTED_PERSON_LABEL)
        return new

    out.append(_FRONT_WORDS_RE.sub(lambda m: prose(m.group(0)), text[:body_start]))
    for start, end, kind in blocks:
        out.append(prose(text[pos:start]))
        block = text[start:end]
        if kind == 'household':
            block = _drop_household_rows(block, anonymize)
        out.append(block)
        pos = end
    out.append(prose(text[pos:]))
    return ''.join(out), links


def _strip_left_out_people(text: str, anonymize: Callable[[str], str]) -> str | None:
    """A record copy minus the entries of its frontmatter `people:` list that
    name a person the packet leaves out, with no placeholder (SPEC §21: such
    a person vanishes from packet content).

    The list is read first, and a record that names nobody left out comes
    back exactly as it was, whatever way its list is written. When an entry
    must go, the entry's own lines are cut (`_strip_frontmatter_list_entries`);
    a list written another way (a flow list over several lines) has its
    `people:` key rewritten as a plain list of the entries kept, checked by
    reading the frontmatter back. None when even that cannot be done safely,
    so the caller leaves the record out rather than ship it with the name."""
    fm = FRONT_RE.match(text)
    if not fm:
        return text

    def left(item) -> bool:
        # A plain name is read as a link to that person (`_LeftOut.names_person`).
        return any(RESTRICTED_PERSON_LABEL in anonymize(said)
                   for said in (str(item), *(f'[[{ref}]]' for ref in link_field_refs(item))))

    meta = parse_frontmatter_strict(text)
    people = meta.get('people') if isinstance(meta, dict) else None
    if people is None:
        return _strip_left_out_named_as(text, left)
    entries = people if isinstance(people, list) else [people]
    if not any(left(e) for e in entries):
        return _strip_left_out_named_as(text, left)
    stripped = _strip_frontmatter_list_entries(fm.group(1), 'people', left)
    if stripped is not None and stripped[1]:
        new_text = text[:fm.start(1)] + stripped[0] + text[fm.end(1):]
    else:
        new_text = _rewrite_people_key(text, fm, [e for e in entries if not left(e)])
        if new_text is None:
            return None
    after = parse_frontmatter_strict(new_text)
    kept = after.get('people') if isinstance(after, dict) else None
    kept = kept if isinstance(kept, list) else ([] if kept is None else [kept])
    if any(left(e) for e in kept):
        return None
    return _strip_left_out_named_as(new_text, left)


def _named_as_entry_left(entry, left: Callable[[object], bool]) -> bool:
    """A `named_as:` entry (SPEC §14) goes with its person: its printed name
    and what tied it to him say who he is as surely as his link. An entry
    whose person cannot be read (no `person:`, not a mapping) goes too, since
    nothing says it is about someone the packet keeps."""
    if not isinstance(entry, dict):
        return True
    refs = link_field_refs(entry.get('person'))
    raw = entry.get('person')
    return (not refs or left(raw)
            or any(left(r) or left(f'[[{r}]]') for r in refs))


def _strip_left_out_named_as(text: str, left: Callable[[object], bool]) -> str | None:
    """A record copy minus its `named_as:` entries (SPEC §14) about a person
    the packet leaves out, with no placeholder, the way `people:` loses them.
    The key is rewritten as a plain list of the entries kept (an empty list
    when none is), checked by reading the frontmatter back; None when that
    cannot be done safely, so the caller leaves the record out."""
    fm = FRONT_RE.match(text)
    meta = parse_frontmatter_strict(text) if fm else None
    raw = meta.get('named_as') if isinstance(meta, dict) else None
    if raw is None:
        return text
    entries = raw if isinstance(raw, list) else [raw]
    kept = [e for e in entries if not _named_as_entry_left(e, left)]
    if len(kept) == len(entries):
        return text
    new_text = _rewrite_people_key(text, fm, kept, key='named_as')
    if new_text is None:
        return None
    after = parse_frontmatter_strict(new_text)
    again = after.get('named_as') if isinstance(after, dict) else None
    if any(_named_as_entry_left(e, left) for e in (again or [])):
        return None
    return new_text


def _rewrite_people_key(text: str, fm, kept: list, key: str = 'people') -> str | None:
    """`text` with its frontmatter `people:` key (or `key:`), however it was
    written, replaced by a plain list of `kept`. The key's lines are its own line and
    every indented or `- ` line under it, up to the next top-level key.
    None when the result does not read back as the same fields with `kept`
    as the list, so nothing else in the frontmatter can have moved."""
    fm_text = fm.group(1)
    nl = '\r\n' if '\r\n' in fm_text else '\n'
    lines = fm_text.split('\n')
    start = next((k for k, line in enumerate(lines)
                  if re.match(fm_key_pattern(key), line)), None)
    if start is None:
        return None
    end = start + 1
    while end < len(lines) and (lines[end][:1] in (' ', '\t', '-', '\r')
                                or not lines[end].strip()):
        end += 1
    block = yaml.safe_dump({key: kept}, allow_unicode=True, sort_keys=False,
                           default_flow_style=False, width=4096).rstrip('\n')
    block = block.replace('\n', nl)
    if nl == '\r\n':
        block += '\r'
    new_fm = '\n'.join(lines[:start] + [block] + lines[end:])
    new_text = text[:fm.start(1)] + new_fm + text[fm.end(1):]
    before = parse_frontmatter_strict(text) or {}
    after = parse_frontmatter_strict(new_text)
    if not isinstance(after, dict):
        return None
    expected = dict(before)
    expected[key] = kept
    return new_text if after == expected else None


def _people_list_warning(name: str) -> str:
    return (f'WARNING: {name} lists a relative who is kept out of this packet in its '
            'people: or named_as: list, written in a way that could not be safely taken out, so the '
            'record was left out of sources/. It stays in your archive; run `fha lint` '
            'on it, then rebuild the packet.')


def _people_list_note(name: str) -> str:
    return (f'{name} was left out of sources/: its people list could not be '
            'separated safely. The record stays in your archive.')


def _keeping_spacing(anonymize: Callable[[str], str]) -> Callable[[str], str]:
    """`anonymize` for a piece of a record: the shared anonymizer trims the
    text it returns (it was made for a story shown on its own), so the
    piece's own leading and trailing blank space is put back, and a piece
    with nothing to change comes back exactly as it was."""
    def wrapped(segment: str) -> str:
        core = segment.strip()
        if not core:
            return segment
        new = anonymize(segment)
        if new == core:
            return segment
        lead = segment[:len(segment) - len(segment.lstrip())]
        trail = segment[len(segment.rstrip()):]
        return lead + new + trail
    return wrapped


def _drop_household_rows(block: str, anonymize: Callable[[str], str]) -> str:
    """A `## Household` YAML block minus every row that links someone the
    packet leaves out. A row is one `- person:` entry under `rows:` with its
    answers. When the rows cannot be told apart (no `rows:` list, or text
    before its first entry), or a link to such a person sits outside any
    row, the whole block is withheld (an empty block is returned): a row's
    answers are as identifying as its name, and they cannot be cut without
    knowing where the row ends. A block naming nobody left out is returned
    as it was."""
    rows = _HOUSEHOLD_ROWS_RE.search(block)
    spans = None
    if rows is not None:
        base = rows.end()
        # The list ends at the next top-level key (a `columns:` written after it).
        after = _TOP_LEVEL_KEY_RE.search(block, base)
        limit = after.start() if after else len(block)
        spans = _yaml_list_item_spans(block[base:limit])
    if spans is None:
        return '' if anonymize(block) != block else block
    kept = [block[:base]]
    pos = base
    for start, end in spans:
        kept.append(block[pos:base + start])
        row = block[base + start:base + end]
        if anonymize(row) == row:
            kept.append(row)
        pos = base + end
    kept.append(block[pos:])
    out = ''.join(kept)
    return '' if anonymize(out) != out else out


def _anonymized_links_note(count: int, filename: str) -> str:
    """One plain README line for links to left-out relatives rewritten in a
    copied source record. It says how many, and never who."""
    if count == 1:
        return (f'1 link in {filename} to a relative who is kept out of this packet '
                'now reads [Restricted Person]; your archive\'s own record is unchanged.')
    return (f'{count} links in {filename} to relatives who are kept out of this packet '
            'now read [Restricted Person]; your archive\'s own record is unchanged.')


def _asset_path_note(count: int, filename: str) -> str:
    """One plain README line for a `files:` entry redacted INSIDE a copied
    source record - not the missing-asset sentence `_redact_asset_path`
    already covers, the record's own frontmatter copy (issue #170 finding
    1, P1 follow-up; post-merge Codex review of #176, round-9 audit). Same
    three lessons as `_plural_note` - something was held back, how much,
    nothing was deleted - in the specific terms of a leaked local path
    rather than a private fact: the archive's own record is untouched,
    only the exported copy had the path swapped for a bare filename."""
    if count == 1:
        return (f'1 files: entry in {filename} named a path from your own computer, '
                f'not a portable archive alias, and was shown as a filename only in '
                f'the exported copy; your archive\'s own record is unaffected.')
    return (f'{count} files: entries in {filename} named paths from your own computer, '
            f'not portable archive aliases, and were shown as filenames only in the '
            f'exported copy; your archive\'s own record is unaffected.')


def _copy_redacted_source(
    src: Path,
    dest_dir: Path,
    *,
    include_restricted: bool,
    include_dna: bool,
    messages: list[str],
    redaction_notes: list[str],
    anonymize: Callable[[str], str] | None = None,
    left: _LeftOut | None = None,
) -> Path | None:
    """Copy a source record into the packet minus the claims the flags withhold.

    The unredacted record must never reach the packet, so unlike _copy_into
    every failure here fails CLOSED: an unreadable file, a Claims block whose
    entries cannot be matched to their lines (say, a hand-removed ```yaml
    fence - the forgiving reader still parses those claims, but line surgery
    on them is not safe), or a non-portable `files:` entry that cannot be
    safely rewritten (`_redact_source_record_files_field`, issue #170 finding
    1's P1 follow-up) SKIPS the copy with a warning naming the record and the
    fix. A missing record in a packet is recoverable; a leaked private fact
    or a leaked local path is not. The withhold decision itself lives in
    _redact_source_record_text, on the same parse that cuts, never keyed by
    claim id (round-2 finding 1). Successful redaction is quiet on stderr -
    it is the normal working of the privacy rules, not a problem - and speaks
    in the README."""
    try:
        text = read_text_exact(src)
    except (OSError, UnicodeError) as e:
        messages.append(
            f'WARNING: could not read {src}: {e} - the record was left out of sources/.'
        )
        return None
    files_redacted = _redact_source_record_files_field(text)
    if files_redacted is None:
        messages.append(
            f'WARNING: {src.name} names a files: entry outside the archive that could '
            'not be safely rewritten, so the record was left out of sources/ to be '
            'safe. It stays in your archive; run `fha lint` on it, then rebuild the '
            'packet.'
        )
        redaction_notes.append(
            f'{src.name} was left out of sources/: a files: entry named a path from '
            'your own computer that could not be safely rewritten. The record stays '
            'in your archive.'
        )
        return None
    text, asset_paths_redacted = files_redacted
    redacted = _redact_source_record_text(
        text, include_restricted=include_restricted, include_dna=include_dna,
        left=left,
    )
    if redacted is None:
        messages.append(
            f'WARNING: {src.name} holds private claims that could not be cleanly '
            'separated out, so the record was left out of sources/ to be safe. '
            'It stays in your archive; run `fha lint` on it, then rebuild the packet.'
        )
        redaction_notes.append(
            f'{src.name} was left out of sources/: it holds private facts that '
            'could not be separated out safely. The record stays in your archive.'
        )
        return None
    new_text, removed = redacted
    # #75: strip the visible purpose block before this copy leaves the
    # archive - scaffolding for the working archive, not content for the
    # family. Source records never carry #76's `## Sources` region or the
    # §16 person sections (only person profiles do), so
    # is_person_profile=False here.
    new_text = _strip_scaffolding_blocks(new_text, is_person_profile=False)
    # Where to order the original, and what he pays, stays home.
    new_text = _strip_needs_info(_strip_source_original(new_text))
    # Notes the genealogist fenced `<!-- private -->` stay home too.
    new_text, private_count = _drop_private_fences(new_text)
    # And so does a relative he linked who is kept out of the packet.
    link_count = 0
    if anonymize is not None:
        new_text, link_count = _anonymize_source_links(new_text, anonymize)
        new_text = _strip_left_out_people(new_text, anonymize)
        if new_text is None:
            messages.append(_people_list_warning(src.name))
            redaction_notes.append(_people_list_note(src.name))
            return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest_path(dest_dir, src.name)
    try:
        # Atomic here specifically, though the packet is regenerable output.
        # Every other write in the build raises into run_packet's cleanup
        # handler, which rmtree's the whole half-built directory - a
        # transaction stronger than any single-file guarantee, so those writes
        # need nothing. This one is the exception: its OSError is caught right
        # here and downgraded to a per-file WARNING, so the directory cleanup
        # never runs and the packet still ships as 'ok'. A truncating write
        # would leave a half-written source record sitting in sources/ that
        # the README lists as absent, and a relative opening the packet would
        # read it as the whole record. Fail closed means the file is either
        # complete or not there.
        write_text_exact_atomic(dest, new_text)
    except OSError as e:
        messages.append(f'WARNING: could not copy {src}: {e}')
        return None
    if removed:
        redaction_notes.append(_plural_note(removed, 'fact', dest.name))
    if private_count:
        redaction_notes.append(_private_fence_note(private_count, dest.name))
    if link_count:
        redaction_notes.append(_anonymized_links_note(link_count, dest.name))
    if asset_paths_redacted:
        redaction_notes.append(_asset_path_note(asset_paths_redacted, dest.name))
    return dest


def _copy_source_with_scaffolding_stripped(
    src: Path, dest_dir: Path, *,
    messages: list[str] | None = None,
    redaction_notes: list[str] | None = None,
    anonymize: Callable[[str], str] | None = None,
) -> Path | None:
    """Copy a source record that needs no claim redaction, minus #75's
    purpose block - the byte-copy sibling of `_copy_redacted_source`.

    `_source_copy_plan` only routes a source through `_copy_redacted_source`
    when at least one of its claims is actually withheld under the active
    flags; every other included source (no claims, or claims but nothing
    restricted - the ordinary case) used to go straight to `_copy_into`
    untouched. That byte copy is still exactly right for the claims - there
    is nothing to cut - but it must not also ship the purpose block, so this
    is the same "read, strip, write only if it changed" shape
    `_strip_scaffolding_blocks`'s other two callers already use, not a
    reason to route this source through the claims redactor: `_redact_
    source_record_text` fails CLOSED (leaves the record out entirely) on a
    Claims block that is missing its ```yaml fence or absent altogether -
    a normal, lint-clean state for a source with nothing to claim yet - so
    sending every ordinary source through it would wrongly drop them from
    the packet instead of shipping them (minus one blockquote).

    Also runs `_redact_source_record_files_field` before the scaffolding
    strip (issue #170 finding 1, P1 follow-up, post-merge Codex review of
    #176 round-9 audit): this is the ONLY other place a source record's own
    text is copied into the packet, so a `files:` entry naming a real local
    path off the archive owner's machine must be rewritten here too, not
    just on the `_copy_redacted_source` branch - a source with no withheld
    claim is not exempt from that leak. This same call is also made on the
    research-file copy path (a research file's frontmatter never has a
    `files:` key, so it is a guaranteed no-op there, not dead weight).
    Fails CLOSED like `_copy_redacted_source` does, for the same reason: a
    files: entry that cannot be safely rewritten skips the copy entirely
    rather than ship it unredacted.

    Falls back to a plain `_copy_into` ONLY when the text WAS read and
    nothing needed stripping/redacting at all, which is the common case
    for a record untouched since before #75: no backfill/migration
    tooling means this is the ordinary shape for any pre-existing archive,
    not an edge case.

    Fails CLOSED - same as the files: redaction two paragraphs up, same
    warning shape as `_copy_redacted_source`'s own read failure - when the
    text canNOT be read at all (round-10 audit, issue #170 finding 1): a
    race, a permission problem, or a record that is not valid UTF-8
    (`read_text_exact` raises `UnicodeError`) all used to fall back to a
    plain `_copy_into` BYTE COPY of the untouched original - which means
    the files: redaction two paragraphs up never even ran, so a foreign
    `files:` entry in a record this function could not decode shipped
    completely unredacted. Skipping the copy instead is no worse for a
    genuinely clean record (it stays in the archive, the packet build
    exits with a warning instead of silently succeeding) and is the only
    safe choice for one that is not: the output can't be proven clean
    from a record that couldn't even be read to check."""
    try:
        text = read_text_exact(src)
    except (OSError, UnicodeError) as e:
        if messages is not None:
            messages.append(
                f'WARNING: could not read {src}: {e} - the record was left out of sources/.'
            )
        return None
    files_redacted = _redact_source_record_files_field(text)
    if files_redacted is None:
        if messages is not None:
            messages.append(
                f'WARNING: {src.name} names a files: entry outside the archive that '
                'could not be safely rewritten, so the record was left out of '
                'sources/ to be safe. It stays in your archive; run `fha lint` on '
                'it, then rebuild the packet.'
            )
        if redaction_notes is not None:
            redaction_notes.append(
                f'{src.name} was left out of sources/: a files: entry named a path '
                'from your own computer that could not be safely rewritten. The '
                'record stays in your archive.'
            )
        return None
    text, asset_paths_redacted = files_redacted
    new_text = _strip_scaffolding_blocks(text, is_person_profile=False)
    # Where to order the original, and what he pays, stays home.
    new_text = _strip_needs_info(_strip_source_original(new_text))
    # A source record's notes and a research file are both prose the
    # genealogist writes, so a `<!-- private -->` fence in either stays home.
    new_text, private_count = _drop_private_fences(new_text)
    # A link to a relative kept out of the packet reads [Restricted Person].
    link_count = 0
    if anonymize is not None:
        new_text, link_count = _anonymize_source_links(new_text, anonymize)
        new_text = _strip_left_out_people(new_text, anonymize)
        if new_text is None:
            if messages is not None:
                messages.append(_people_list_warning(src.name))
            if redaction_notes is not None:
                redaction_notes.append(_people_list_note(src.name))
            return None
    if new_text == text and not asset_paths_redacted:
        return _copy_into(src, dest_dir, messages=messages)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest_path(dest_dir, src.name)
    try:
        write_text_exact_atomic(dest, new_text)
    except OSError as e:
        if messages is not None:
            messages.append(f'WARNING: could not copy {src}: {e}')
        return None
    if private_count and redaction_notes is not None:
        redaction_notes.append(_private_fence_note(private_count, dest.name))
    if link_count and redaction_notes is not None:
        redaction_notes.append(_anonymized_links_note(link_count, dest.name))
    if asset_paths_redacted and redaction_notes is not None:
        redaction_notes.append(_asset_path_note(asset_paths_redacted, dest.name))
    return dest


def _write_readme(
    readme_path: Path,
    *,
    person_name: str,
    pid: str,
    included_sources: list[sqlite3.Row],
    excluded_sources: list[sqlite3.Row],
    unreadable_source_ids: set[str],
    other_named: list[sqlite3.Row],
    photo_count: int,
    unverified_photo_count: int,
    research_included: bool,
    research_draft_caution: bool,
    has_asset_files: bool,
    missing_assets: list[str],
    redaction_notes: list[str],
    source_draft_files: list[str] | None = None,
    has_events: bool = False,
    title_words: Callable[[str], str],
) -> None:
    lines = [
        f'fha packet - {person_name} ({fmt_id_display(pid)})\n',
        f'Generated {_today()}\n',
        '\n'
        'This is a derived export for family/private use - NOT a publication\n'
        'format, and not itself research data. Facts live in the family\n'
        'archive; this packet is a point-in-time copy of what the archive\n'
        'said about this person on the date above. Edits made here are not\n'
        'reflected back into the archive.\n',
    ]

    lines.append('\nContents:\n')
    lines.append('  profile/      person profile' + (' + research notes\n' if research_included else '\n'))
    lines.append('  timeline.md   chronological claims, generated fresh for this export\n')
    if has_events:
        lines.append(f'  events.md     events {person_name} is part of, with their stories\n')
    if included_sources:
        lines.append('  sources/      every included source record\n')
    if has_asset_files:
        lines.append('  files/        those sources\' asset files\n')
    lines.append(f'  photos/       {photo_count} photo file(s) of {person_name}\n')

    if unverified_photo_count:
        lines.append(
            f'\nNOTE: {unverified_photo_count} photo(s) in photos/ are matched by name only\n'
            'and have not been visually confirmed - treat as unverified.\n'
        )

    if research_included:
        # Research files ship as byte copies (round-2 scope decision: working
        # notes, not publication prose), so - unlike the profile and source
        # records - they are NOT run through the restricted-claim splice,
        # deadname strip, or draft withhold. Always say so, so a recipient
        # knows the research copy is raw notes that may name living or
        # restricted people; the second line pins the specific draft case when
        # a marker is actually present.
        lines.append(
            '\nNOTE: profile/ includes the raw research notes as working material\n'
            '(not publication-cleaned) - they may reference living or restricted\n'
            'people and are not redacted the way the profile and sources are.\n'
        )
        if research_draft_caution:
            lines.append(
                'They may also contain unreviewed draft text (AI-DRAFT sections\n'
                'awaiting review) - treat those as suggestions, not accepted facts.\n'
            )

    if included_sources:
        lines.append(f'\nIncluded sources ({len(included_sources)}):\n')
        for row in included_sources:
            lines.append(f'  [{fmt_id_display(row["id"])}] {title_words(row["title"] or "")}\n')
        if source_draft_files:
            # Source records ship whole (only the profile's drafts are
            # withheld), so a written argument the AI drafted and he has not
            # yet accepted travels with them: say which files hold it.
            lines.append(
                '\nNOTE: these files in sources/ contain unreviewed draft text\n'
                '(AI-DRAFT sections awaiting review) - treat those as suggestions,\n'
                'not accepted facts:\n'
            )
            for name in sorted(source_draft_files):
                lines.append(f'  {name}\n')

    if excluded_sources:
        # Reason, not just a count: "restricted" over a record the tool could
        # not open would blame the wrong cause, and a README that misreports
        # why something is absent sends the owner looking in the wrong place.
        lines.append(
            f'\nExcluded sources ({len(excluded_sources)}) - restricted, DNA, not '
            'cleared for sharing, or unreadable material withheld by default, '
            'listed by ID only:\n'
        )
        for row in excluded_sources:
            if row['id'] in unreadable_source_ids:
                reason = 'could not be read'
            elif row['source_type'] == 'dna':
                reason = 'DNA'
            elif _not_for_publication(row) and not (row['restricted'] or 0):
                reason = 'not cleared for sharing'
            else:
                reason = 'restricted'
            lines.append(f'  [{fmt_id_display(row["id"])}] ({reason})\n')

    if redaction_notes:
        lines.append('\nLeft out for privacy:\n')
        for note in redaction_notes:
            lines.append(f'  - {note}\n')

    if missing_assets:
        lines.append('\nMissing files (not copied):\n')
        for item in missing_assets:
            lines.append(f'  - {item}\n')

    if other_named:
        lines.append(
            f'\nCAUTION: this packet\'s materials name {len(other_named)} other living '
            'person(s). Handle accordingly before sharing further:\n'
        )
        for row in other_named:
            lines.append(f'  - {row["name"]} [{fmt_id_display(row["id"])}]\n')

    readme_path.write_text(''.join(lines), encoding='utf-8')


def _zip_directory(src_dir: Path, zip_path: Path) -> None:
    """Zip src_dir's contents into zip_path with paths relative to src_dir's parent
    (so the zip extracts back into a single top-level packet folder).

    Walked with `walk_files` and an error seam rather than `rglob`: this
    command just wrote every one of these files, so a subfolder that will not
    list means the zip would go out short of the sources a claim rests on
    while the run reported a packet built. A packet is handed to a relative
    who cannot check it against the archive - it has to be all there or not go
    at all - so the OSError raised here lands on `_packet_payload`'s
    write-failed arm, which removes the half-built folder and the partial zip
    and names the cause.
    """
    unreadable: list[Path] = []
    files = sorted(
        p for p in walk_files(src_dir, on_error=unreadable_dir_recorder(unreadable))
        if p.is_file()
    )
    if unreadable:
        shown = ', '.join(
            sorted(p.name for p in unreadable)[:5]) or str(src_dir)
        raise OSError(
            f'a folder inside the packet could not be read ({shown}), so the '
            f'zip would have been missing files without saying so - nothing '
            f'was kept. Check that folder (a drive or share that went away '
            f'mid-run is the usual cause), then run `fha packet` again'
        )
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.relative_to(src_dir.parent))


def _display_path(path: Path, archive_root: Path) -> str:
    """Return an archive-relative display path when possible, else absolute."""
    try:
        return str(path.relative_to(archive_root))
    except ValueError:
        return str(path)


# ── Core ──────────────────────────────────────────────────────────────────────

def _packet_payload(
    archive_root: Path,
    pid: str,
    out_dir: Path,
    *,
    include_research: bool = False,
    include_restricted: bool = False,
    include_dna: bool = False,
    no_photos: bool = False,
    dry_run: bool = False,
    overwrite: bool = False,
) -> dict:
    """
    Build a packet for pid under out_dir. Returns a result dict:

      {'status': 'ok'|'dry-run'|'not-found'|'not-curated'|'living-subject'|
       'restricted-subject'|'no-index'|'no-photoindex'|'output-exists'|
       'write-failed'|'bad-config'|'bad-output-path'|'held-list-unreadable',
       'packet_dir': Path|None, 'zip_path': Path|None,
       'messages': [str, ...]}

    Strict index freshness is required because packet is a derived export
    whose privacy filters come from SQLite. Photoindex absence, unreadability,
    and staleness all block photo-bearing packets per TOOLING §8; --no-photos
    is the explicit escape hatch. Whatever catalog there is still says who is
    tagged on the photos that go in files/ with their records.

    fha.yaml is also loaded strictly: a malformed config must not be silently
    treated as {}, which would fall back external photos/documents roots to
    directories under the archive root and copy from (or report missing) the
    wrong files.

    out_dir is refused if it falls inside the archive root anywhere other
    than the top-level `out/` directory: a packet's copied .md records
    there would be picked up by a later `fha index` as if they were
    archive truth (TOOLING §15 "tools never import tools" applies just as
    much to one tool's output becoming another's input by accident).
    `out/` itself is exempt because `_index_citations` already skips it by
    the same rule - the two must agree on what's safe.
    """
    messages: list[str] = []
    if include_dna and not include_restricted:
        # Before SPEC §21 was followed here, --include-dna alone opened DNA.
        # An owner who types it now must hear why his DNA results are not in.
        messages.append(
            'WARNING: --include-dna opens DNA material only together with '
            '--include-restricted, so no DNA was included. To include it, run the same '
            f'command with both flags (fha packet {fmt_id_display(pid)} --include-restricted '
            '--include-dna); --include-restricted also opens the other material you marked '
            'restricted.')
    try:
        resolved_out = out_dir.resolve()
        out_relative = resolved_out.relative_to(archive_root.resolve())
    except ValueError:
        out_relative = None
    if out_relative is not None and out_relative.parts and out_relative.parts[0] != 'out':
        return {
            'status': 'bad-output-path', 'packet_dir': None, 'zip_path': None,
            'messages': [
                f'ERROR: --out {out_dir} is inside {out_relative.parts[0]}/ - '
                'packet output must not be written into a record tree that '
                '`fha index` scans.'
            ],
        }
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        return {
            'status': 'bad-config', 'packet_dir': None, 'zip_path': None,
            'messages': [f'ERROR: {e}'],
        }

    trouble = held_photos_trouble(archive_root)
    if trouble:
        return {
            'status': 'held-list-unreadable', 'packet_dir': None, 'zip_path': None,
            'messages': [f'ERROR: The packet was not made. {trouble} Then run `fha packet` again.'],
        }

    conn = open_index_db(archive_root, _REQUIRED_TABLES, strict=True)
    if conn is None:
        return {'status': 'no-index', 'packet_dir': None, 'zip_path': None, 'messages': messages}

    global _LIVING_LINK_NAMES
    _LIVING_LINK_NAMES = _WithheldLinkNames(
        conn, archive_root, include_restricted=include_restricted, include_dna=include_dna)

    try:
        person = _curated_person(conn, pid)
        if person is None:
            return {'status': 'not-found', 'packet_dir': None, 'zip_path': None, 'messages': messages}
        person, merge_notes = _resolve_merged_person(conn, person)
        if merge_notes:
            messages.extend(merge_notes)
        pid = person['id']
        if person['tier'] != 'curated':
            return {'status': 'not-curated', 'packet_dir': None, 'zip_path': None, 'messages': messages}
        if person['living'] in ('true', 'unknown') or person_is_living(conn, pid):
            # person_is_living follows the merge both ways (#304 review): a
            # record merged into the subject that says `living: true` counts too.
            return {
                'status': 'living-subject', 'packet_dir': None, 'zip_path': None,
                'messages': messages + [
                    f'{fmt_id_display(pid)} has living={person["living"]}; '
                    'packet exports refuse living/unknown subjects by default.'
                    if person['living'] in ('true', 'unknown') else
                    carried_living_message(conn, pid, 'packet exports refuse living subjects by default')
                ],
            }

        person_name = person['name']
        profile_path = archive_root / person['path']

        # A restricted subject is refused before any output: the packet would BE
        # this person's material. `by-request` is absolute; a plain/other type is
        # refused unless --include-restricted (dna needs --include-dna too), the
        # same no-override rule every export path shares.
        #
        # A subject whose marker could not be READ is refused the same way, and
        # under every flag. The marker lives in the person's record file and
        # nowhere else - `persons` has no `restricted` column - so this decision
        # is made by reading a file, and a read that fails hands back exactly
        # what an unrestricted person hands back. It used to be taken as the
        # latter: the guard here was a bare `except Exception` around
        # `read_record(...)['meta'].get('restricted')`, and `read_record` does
        # not raise for the ordinary failures, so that arm caught almost
        # nothing - while a profile whose frontmatter block was gone entirely
        # raised nothing and reported nothing at all. That shipped a complete
        # zipped packet - profile, timeline, sources - for a person whose file
        # had said `restricted: by-request`.
        subject_restricted, subject_trouble = _record_restriction(profile_path)
        if subject_trouble is not None:
            return {
                'status': 'restricted-subject', 'packet_dir': None, 'zip_path': None,
                'messages': [
                    f'{fmt_id_display(pid)}: {person["path"]} could not be read '
                    f'({subject_trouble}), so there is no way to tell whether this '
                    'person asked to be left out of exports. Nothing was exported. '
                    'Repair that file (run `fha lint` to see what is wrong), run '
                    '`fha index`, then run `fha packet` again.'
                ],
            }
        if not _restricted_included(
            subject_restricted, include_restricted=include_restricted, include_dna=include_dna
        ):
            rtype = _restricted_type(subject_restricted)
            hint = (
                'this person asked to be left out (restricted: by-request) and is never exported.'
                if rtype == 'by-request' else
                f'this person is restricted ({rtype}); pass {_open_flags(rtype)} to build their packet.'
            )
            return {
                'status': 'restricted-subject', 'packet_dir': None, 'zip_path': None,
                'messages': [f'{fmt_id_display(pid)}: {hint}'],
            }

        # A record merged into this person speaks through them now (its
        # claims and sources are gathered below, SPEC §9), so its own
        # restriction governs the packet exactly as the subject's does - or a
        # request made under the old record would ship under the new one
        # (#304 review).
        for tid in _merged_alias_ids(conn, pid):
            trow = conn.execute('SELECT path FROM persons WHERE id = ?', (tid,)).fetchone()
            if trow is None or not trow['path']:
                continue
            t_value, t_trouble = _record_restriction(archive_root / trow['path'])
            if t_trouble is not None:
                return {
                    'status': 'restricted-subject', 'packet_dir': None, 'zip_path': None,
                    'messages': [
                        f'{fmt_id_display(tid)}, which was merged into {fmt_id_display(pid)}, '
                        f'could not be read ({trow["path"]}: {t_trouble}), so there is no way '
                        'to tell whether it asked to be left out of exports. Nothing was '
                        'exported. Repair that file (run `fha lint`), run `fha index`, then '
                        'run `fha packet` again.'
                    ],
                }
            if not _restricted_included(
                t_value, include_restricted=include_restricted, include_dna=include_dna
            ):
                rtype = _restricted_type(t_value)
                hint = (
                    'it asked to be left out (restricted: by-request), so this packet is never '
                    'built while its records count for this person.'
                    if rtype == 'by-request' else
                    f'it is restricted ({rtype}); pass {_open_flags(rtype)} to build the packet.'
                )
                return {
                    'status': 'restricted-subject', 'packet_dir': None, 'zip_path': None,
                    'messages': [f'{fmt_id_display(tid)} was merged into '
                                 f'{fmt_id_display(pid)} and {hint}'],
                }

        photo_status = 'absent'
        if not no_photos:
            photo_status, _lag = photoindex_status(archive_root, fha_config)
            if photo_status in ('absent', 'unreadable', 'old-schema', 'stale'):
                return {
                    'status': 'no-photoindex', 'packet_dir': None, 'zip_path': None,
                    'messages': [
                        f'Photo index is {photo_status} - run `fha photoindex` first, '
                        'or pass --no-photos to export without photos.'
                    ],
                }

        alias_pids = [pid] + _merged_alias_ids(conn, pid)
        source_ids = _source_ids_for_person(conn, alias_pids)
        included_rows, excluded_rows, unreadable_source_ids = _classify_sources(
            conn, archive_root, source_ids,
            include_restricted=include_restricted, include_dna=include_dna,
            messages=messages,
        )
        included_ids = {r['id'] for r in included_rows}

        research_row = None
        if include_research:
            research_row = conn.execute(
                "SELECT path FROM person_files WHERE person_id = ? AND kind = 'research'",
                (pid,),
            ).fetchone()

        files_by_source, missing_assets = _resolve_source_files(
            conn, archive_root, fha_config, list(included_ids)
        )
        for item in missing_assets:
            messages.append(f'WARNING: {item}')
        # A voice cannot be redacted: a recording SPEC §19 keeps home is not
        # copied, and the README names it as kept in the archive.
        kept_recordings = set(_kept_recordings(conn, archive_root, files_by_source))
        # A recording that may go still carries where the phone made it,
        # often the family home, so it goes as the copy the shared site
        # plays, made without its tags (`_lib.copy_recording_without_tags`).
        # That takes ffmpeg; without it the recording stays home, as it does
        # on the site, and is never sent as the original file.
        to_strip = [p for paths in files_by_source.values() for p in paths
                    if may_be_recording(p) and p not in kept_recordings]
        ffmpeg = shutil.which('ffmpeg') if to_strip else None
        need_ffmpeg = set() if ffmpeg else set(to_strip)
        if need_ffmpeg:
            messages.append(
                f'NOTE: {len(need_ffmpeg)} recording(s) were kept out of the packet because '
                'ffmpeg is not installed, and it is what takes out the place and phone a '
                'recording was made with. Install ffmpeg, then build the packet again.')
        # Everything held back from files/; a copy that fails joins it below.
        kept_out = kept_recordings | need_ffmpeg

        # A single restricted claim inside an otherwise-included source is
        # withheld from BOTH the generated timeline and the copied source
        # record itself (SPEC §8.4, TOOLING §8): the record is still shipped
        # (its other claims are fine), minus the withheld entries' YAML. A
        # record whose claims cannot be read safely is not shipped at all,
        # and none of its indexed claims reach the timeline - fail closed.
        #
        # A relative this packet leaves out (by-request always, another
        # restriction unless the flags open it) vanishes from every copy:
        # the profile, the source records and their claims, the timeline
        # and the README. The anonymizer only needs the people and the
        # links, so its rules are built here with no sources or claims.
        left_rules = _packet_event_rules(conn, archive_root,
                                         shipped_sources=set(), withheld_claims=set())
        source_anonymizer = prose_person_anonymizer(
            left_rules, audience=EVENT_AUDIENCE_PACKET,
            include_restricted=include_restricted, include_dna=include_dna)
        # A SurvivorAliasMap, as the index reads claims: a merged-away id in
        # `persons:` and its survivor in `roles:` are one person.
        left = _LeftOut(
            anonymize=source_anonymizer,
            alias_map=SurvivorAliasMap(left_rules.alias_map or {},
                                       index_merge_survivors(conn)),
            names={normalize_id(str(r[0])): r[1] or ''
                   for r in conn.execute('SELECT id, name FROM persons')})

        def title_words(title: str) -> str:
            """A record's title as the README and events.md list it: a link
            to a relative this packet leaves out reads [Restricted Person]."""
            return links_to_id_form(source_anonymizer(title), drop_names=_LIVING_LINK_NAMES)

        reworded: dict[str, str] = {}
        copy_plan, excluded_claim_ids = _source_copy_plan(
            conn, archive_root, list(included_ids),
            include_restricted=include_restricted, include_dna=include_dna,
            left=left, reworded=reworded,
        )
        unsafe_source_ids = {sid for sid, mode in copy_plan.items() if mode == 'unsafe'}

        # Who the packet leaves out of its photos: a `restricted:` marker the
        # flags keep closed (by-request never opens), read from the person's
        # record and every record merged into them, the tag's merged
        # survivor included, or from the folder they were set aside in.
        photo_survivors = index_merge_survivors(conn)
        aside = read_set_aside(archive_root)
        people_aside = set_aside_people(archive_root, aside)

        def photo_left_out(ref: str) -> bool:
            who = related_keyword_target(ref) or normalize_id(ref)
            if id_type_of(who) != 'P':
                return False
            markers = people_aside[who].markers if who in people_aside else map(
                left_rules.person_restriction, {who, photo_survivors.get(who, who)})
            return not all(_restricted_included(
                marker, include_restricted=include_restricted, include_dna=include_dna) for marker in markers)

        # Source-linked images aren't under photos/ control by tag, but a
        # scan/copy of one may still share a photo_groups entry with a
        # tagged photo (front/back/crop of the same physical item) - convert
        # each to alias form and union with the tagged paths *before*
        # expanding through photo_groups, so those siblings are captured too
        # (TOOLING §9: a logical photo is the whole group, not one file).
        # path_to_alias falls back to the absolute path's forward-slash form
        # when the file isn't under the photos root at all; track those
        # originals so they can still be copied directly.
        asset_aliases = {path_to_alias(p, 'photos', fha_config, archive_root): p
                         for paths in files_by_source.values() for p in paths}
        source_alias_map = {alias: p for alias, p in asset_aliases.items() if _is_image_path(p)}
        # A photo with a relative the packet leaves out on it stays home, its
        # whole group with it, and nothing says so. So does one kept home for
        # somebody set aside, and those are counted, in the preview too.
        # Neither goes in files/ with a record that lists it, so every file is
        # asked about here, a camera's raw file too. With --no-photos those are
        # all there are, and the catalog need not be up to date to know them.
        on_list, gone = _set_aside_photos(archive_root, fha_config, photo_left_out, messages)
        photos_home = {alias for alias in asset_aliases if on_list(alias)}
        known = [row[0] for row in conn.execute('SELECT path FROM source_files WHERE path IS NOT NULL')] if gone else []
        pconn = open_photo_catalog(archive_root)
        if pconn is not None:
            try:
                with contextlib.closing(pconn):
                    pconn.row_factory = sqlite3.Row
                    photos_home = _left_out_photo_groups(
                        pconn, set(asset_aliases) | (set() if no_photos else _photo_people_paths(pconn, pid)),
                        photo_left_out, on_list, set_aside_photo_people(pconn, archive_root, aside))
                    if gone:
                        known += [row[0] for row in pconn.execute('SELECT path FROM photos')
                                  if not _is_missing_key(row[0])]
                if no_photos:
                    photos_home &= set(asset_aliases)
            except sqlite3.DatabaseError as e:
                return {'status': 'write-failed', 'packet_dir': None, 'zip_path': None,
                        'messages': messages + [f'ERROR: packet build failed: {e}']}
        messages += _renamed_photo_warnings(gone, known, fha_config, archive_root)
        kept_out |= {asset_aliases[alias] for alias in photos_home if alias in asset_aliases}
        kept_photos = len({same_photo_key(alias) for alias in photos_home
                           if on_list(alias) and not _is_missing_key(alias)})

        # Caution list combines structured-data matches now - only from the
        # sources and claims that actually ship - and gets extended with
        # prose-citation (read from the written copies) and photo-only
        # matches further below; the dict stays open until just before the
        # README is written so every source can contribute.
        other_named_by_id = {r['id']: r for r in _other_named_persons(
            conn, sorted(included_ids), pid, excluded_claim_ids,
            claimless_source_ids=unsafe_source_ids)}

        # A generational suffix (Jr, Sr, II, III, IV, V) is never the
        # surname (issue #78, the same #53 rule every other consumer
        # shares via `_lib.strip_generational_suffix`) - without an
        # indexed surname, the naive last-token fallback named the
        # deliverable `packet_jr_....zip`.
        #
        # A name with no tokens at all (a record whose `name:` is blank or
        # whitespace, filed under a stem with no `{surname}__` slot to read)
        # leaves nothing to fall back ON. The `or 'person'` below is the
        # answer to that, so this fallback has to be able to reach it
        # instead of raising IndexError on the way past.
        #
        # A packet filename is a naming surface - the human hands this zip
        # to a relative - so a placeholder is never allowed to name it
        # (`_lib.is_placeholder_name`, the same guard the couple-folder
        # names and the GEDCOM `1 NAME` line use). The indexed surname of
        # a person still filed as `unknown__unknown_P-….md` is the
        # title-cased slug "Unknown", which outlives the placeholder: a
        # human types a real name into that record and, until
        # `fha lint --fix-ids` renames the file, Roy Dodson's packet came
        # out as `packet_unknown_….zip`. Falling through to the name
        # gives him `packet_dodson_….zip`; a person with neither still
        # lands on the `or 'person'` default.
        _core, _ = strip_generational_suffix((person_name or '').split())
        indexed = person['surname'] or ''
        fallback = _core[-1] if _core else ''
        if is_placeholder_name(indexed):
            indexed = ''
        if is_placeholder_name(fallback):
            fallback = ''
        surname = indexed or fallback
        slug_surname = ''.join(c for c in surname.lower() if c.isalnum()) or 'person'
        packet_name = f'packet_{slug_surname}_{fmt_id_display(pid)}_{_today()}'
        packet_dir = out_dir / packet_name
        zip_path = out_dir / f'{packet_name}.zip'

        if packet_dir.exists() and not overwrite:
            return {
                'status': 'output-exists', 'packet_dir': packet_dir, 'zip_path': zip_path,
                'messages': [
                    f'Output already exists: {packet_dir}. '
                    'Pass --overwrite to replace this disposable packet output.'
                ],
            }
        if zip_path.exists() and not overwrite:
            return {
                'status': 'output-exists', 'packet_dir': packet_dir, 'zip_path': zip_path,
                'messages': [
                    f'Zip already exists: {zip_path}. '
                    'Pass --overwrite to replace this disposable packet output.'
                ],
            }

        # Said at the terminal too, on the preview and the real run alike:
        # he previews first, and an interview left out should not be news
        # only when he opens the README.
        kept_recording_names = sorted(p.name for p in kept_recordings)
        if dry_run:
            return {
                'status': 'dry-run', 'packet_dir': packet_dir, 'zip_path': zip_path,
                'messages': messages, 'kept_recordings': kept_recording_names,
                'kept_photos': kept_photos,
            }

        redaction_notes: list[str] = []
        try:
            if packet_dir.exists():
                shutil.rmtree(packet_dir)
            if zip_path.exists():
                zip_path.unlink()
            packet_dir.mkdir(parents=True)

            # profile/ - the person's curated .md is the packet's central
            # record; a missing/failed copy is a structural failure (not the
            # per-file warning path used for optional assets), so it raises
            # into the cleanup handler below rather than shipping a packet
            # without it. The copy is checked for withheld name_variants
            # entries (private prior names) first, then for unaccepted
            # AI-draft prose; a profile that cannot be redacted - or whose
            # draft markers are too damaged to tell draft from accepted
            # prose - fails the build the same structural way, because the
            # packet can neither ship without a profile nor ship it verbatim.
            profile_dir = packet_dir / 'profile'
            profile_dir.mkdir()
            if not profile_path.exists():
                raise OSError(f'required profile file not found on disk: {profile_path}')
            try:
                profile_text = read_text_exact(profile_path)
            except (OSError, UnicodeError) as e:
                raise OSError(f'could not read required profile file: {e}')
            profile_redaction = _redact_profile_text(
                profile_text,
                include_restricted=include_restricted, include_dna=include_dna,
                left_out=left.names_one,
            )
            if profile_redaction is None:
                raise OSError(
                    f'private names or guessed relationships in {profile_path.name} could not be separated '
                    'out of the copy - fix that file\'s frontmatter (`fha lint` '
                    'will point at the problem), then rebuild the packet.'
                )
            redacted_profile_text, hidden_name_count, guess_count = profile_redaction
            redacted_profile_text = _strip_external_notes(redacted_profile_text)
            # #75/#76/#125: the purpose block, the `## Sources` region and
            # never-written sections are scaffolding for the working
            # archive, not content for the family. Cut FIRST, from the
            # untouched text: the older Research Notes placeholder embeds a
            # `<!-- private -->` EXAMPLE, so after the fence pass below it
            # would no longer match and the rest of the template's
            # instructions would ship.
            profile_out_text = _strip_scaffolding_blocks(
                redacted_profile_text, is_person_profile=True
            )
            # Notes he fenced `<!-- private -->` and unreviewed drafts stay
            # home, in one cut computed on the text as written (#305).
            profile_out_text, draft_count, private_count, draft_problem = (
                _strip_profile_drafts(profile_out_text))
            if draft_problem is not None:
                raise OSError(
                    f'a draft marker in {profile_path.name} is damaged ({draft_problem}) - '
                    'unreviewed draft text cannot be told apart from accepted prose. '
                    'Repair the marker (usually: add the missing "-->"), or remove '
                    'the draft text, then rebuild the packet.'
                )
            # A link to a relative kept out of the packet reads
            # [Restricted Person], as in a copied source's prose.
            profile_out_text, profile_link_count = _anonymize_source_links(
                profile_out_text, source_anonymizer)
            # A section the two passes just emptied ships like one never
            # written: no bare heading over nothing.
            profile_out_text = _strip_emptied_sections(profile_out_text)
            if profile_out_text != profile_text:
                # An OSError here raises into the cleanup handler at the bottom
                # of the build, which rmtree's the whole packet - so atomicity
                # is not what makes this write safe. It is atomic anyway
                # because there is no case where the truncating writer is
                # BETTER, only cases where it is merely sufficient, and one
                # writer for records is easier to keep right than two.
                write_text_exact_atomic(
                    _unique_dest_path(profile_dir, profile_path.name), profile_out_text,
                )
                if hidden_name_count:
                    redaction_notes.append(
                        _plural_note(hidden_name_count, 'name', profile_path.name)
                    )
                if guess_count:
                    redaction_notes.append(_guess_note(guess_count, profile_path.name))
                if private_count:
                    redaction_notes.append(
                        _private_fence_note(private_count, profile_path.name))
                if draft_count:
                    redaction_notes.append(_draft_note(draft_count, profile_path.name))
                if profile_link_count:
                    redaction_notes.append(
                        _anonymized_links_note(profile_link_count, profile_path.name))
            elif _copy_into(profile_path, profile_dir, messages=messages) is None:
                raise OSError(f'could not copy required profile file: {profile_path}')
            research_included = False
            research_draft_caution = False
            if include_research:
                research_path = archive_root / research_row['path'] if research_row else None
                if research_path is not None and research_path.exists():
                    # #75: a research file carries its own purpose block
                    # (`_lib.RESEARCH_PURPOSE_BLOCK`) exactly like a profile
                    # or a source record - scaffolding for the working
                    # archive, not content for the family - so it must be
                    # stripped here too. `_copy_source_with_scaffolding_
                    # stripped` already does exactly that (strip the purpose
                    # block only, plain byte-copy otherwise) with no claims
                    # redaction and no `## Sources` region to drop, which is
                    # exactly what a research file needs (still an
                    # UNREDACTED copy otherwise - see the caution below).
                    research_copy = _copy_source_with_scaffolding_stripped(
                        research_path, profile_dir,
                        messages=messages, redaction_notes=redaction_notes,
                        anonymize=source_anonymizer,
                    )
                    research_included = research_copy is not None
                    if research_included:
                        # Research stays a byte copy (round-2 scope decision:
                        # working notes, not publication prose), so a draft
                        # marker inside travels with it - detect it for the
                        # README caution - judged with the same ranges the
                        # fence/draft pass uses (`has_unfenced_draft_text`):
                        # a draft wholly inside a dropped `<!-- private -->`
                        # fence did not travel and is not warned of, while a
                        # draft whose last paragraph was fenced still ships
                        # its earlier ones and is. An unreadable original
                        # just forgoes the caution it could not verify.
                        try:
                            research_draft_caution = has_unfenced_draft_text(
                                read_text_exact(research_path))
                        except (OSError, UnicodeError):
                            research_draft_caution = False
                elif research_path is not None:
                    messages.append(f'WARNING: research file not found on disk: {research_path}')
                else:
                    messages.append(
                        f'WARNING: --include-research requested but no research file is recorded for {fmt_id_display(pid)}.'
                    )

            # timeline.md - 'unsafe' sources are subtracted here as well as
            # skipped in the copy loop below: their privacy markers could not
            # be read, so none of their claims ship on ANY surface.
            (packet_dir / 'timeline.md').write_text(
                _build_timeline_text(
                    conn, alias_pids, person_name,
                    included_ids - unsafe_source_ids, excluded_claim_ids,
                    reworded,
                ),
                encoding='utf-8',
            )

            # events.md - the events this person is on, each as the shared
            # reader shows it in packet mode (SPEC §21a), built from the same
            # sources and claims the rest of the packet ships.
            event_rules = _packet_event_rules(
                conn, archive_root,
                shipped_sources=included_ids - unsafe_source_ids,
                withheld_claims=excluded_claim_ids,
            )
            packed_events = _packet_events(
                archive_root, event_rules, pid,
                include_restricted=include_restricted, include_dna=include_dna,
                messages=messages,
            )
            if packed_events:
                (packet_dir / 'events.md').write_text(
                    _build_events_text(conn, person_name, packed_events, messages, title_words),
                    encoding='utf-8',
                )

            # sources/ + files/ - a source whose Claims block holds withheld
            # claims gets a redacted copy; one whose claims could not be read
            # safely is left out entirely (fail closed); everything else is a
            # copy with #75's purpose block stripped (a byte copy if there
            # was none to strip). An 'unsafe' source's asset files still
            # ship: they carry no claim YAML, and the source itself passed
            # the source-level privacy gate.
            sources_dir = packet_dir / 'sources'
            source_draft_files: list[str] = []
            for kept in sorted(kept_recordings, key=lambda p: p.name):
                redaction_notes.append(_recording_kept_note(
                    kept, 'A recording goes in a packet only when everyone heard '
                    'on it or named by its source has died, and the archive marks it '
                    'as cleared to share (recording_ok).'))
            for kept in sorted(need_ffmpeg, key=lambda p: p.name):
                redaction_notes.append(_recording_kept_note(
                    kept, 'The place and phone it was recorded with could not be taken '
                    'out of the copy, because ffmpeg is not installed.'))
            files_dir = packet_dir / 'files'
            for row in included_rows:
                src_record = archive_root / row['path']
                if src_record.exists():
                    sources_dir.mkdir(exist_ok=True)
                    mode = copy_plan.get(row['id'])
                    source_copy = None
                    if mode == 'unsafe':
                        messages.append(
                            f'WARNING: the claims in {src_record.name} could not be read, '
                            'so the record was left out of sources/ to be safe - a '
                            'private fact could be hiding in the part that would not '
                            'read. It stays in your archive; run `fha lint` on it, '
                            'then rebuild the packet.'
                        )
                        redaction_notes.append(
                            f'{src_record.name} was left out of sources/: its claims '
                            'could not be read, so private facts could not be ruled '
                            'out. The record stays in your archive.'
                        )
                    elif mode == 'redact':
                        source_copy = _copy_redacted_source(
                            src_record, sources_dir,
                            include_restricted=include_restricted,
                            include_dna=include_dna,
                            messages=messages, redaction_notes=redaction_notes,
                            anonymize=source_anonymizer, left=left,
                        )
                    else:
                        # No claim here needs withholding, but #75's purpose
                        # block still does not belong in a shipped copy, and
                        # nor does a non-portable files: entry (issue #170
                        # finding 1, P1 follow-up).
                        source_copy = _copy_source_with_scaffolding_stripped(
                            src_record, sources_dir,
                            messages=messages, redaction_notes=redaction_notes,
                            anonymize=source_anonymizer,
                        )
                    # A relative reading a proof argument the AI drafted
                    # (weigh-evidence) before he accepted it must be told it
                    # is a draft. Source records ship whole, like research,
                    # so a copied record still carrying draft text gets the
                    # same README caution - judged the way the research copy
                    # is, on the original with fenced drafts set aside.
                    if mode != 'unsafe' and source_copy is not None:
                        try:
                            if has_unfenced_draft_text(read_text_exact(src_record)):
                                source_draft_files.append(source_copy.name)
                        except (OSError, UnicodeError):
                            pass
                else:
                    messages.append(f'WARNING: source record not found on disk: {src_record}')
                for asset_path in files_by_source.get(row['id'], []):
                    if asset_path in kept_out:
                        continue
                    if not may_be_recording(asset_path):
                        if asset_path.suffix.lower() in TRANSCRIPT_TEXT_SUFFIXES:
                            _copy_text_file_for_sharing(asset_path, files_dir, messages=messages,
                                                        redaction_notes=redaction_notes)
                        else:
                            _copy_into(asset_path, files_dir, messages=messages)
                        continue
                    dest = _unique_dest_path(files_dir, asset_path.name)
                    if not copy_recording_without_tags(asset_path, dest, ffmpeg):
                        # He is told how to send it after all, not only
                        # that it stayed home (AGENTS.md: name the next step).
                        kept_out.add(asset_path)
                        what = ('the recording' if is_recording_path(asset_path)
                                else 'the file (it may be a recording)')
                        next_step = ('If it plays on this computer, save a copy of it as '
                                     '.m4a (sound) or .mp4 (video), add that copy to the same '
                                     'source, and build the packet again.')
                        messages.append(
                            f'WARNING: ffmpeg could not make a copy of {what} {asset_path.name} '
                            'without the place and phone it was made with, so it was kept '
                            f'out of the packet. {next_step}')
                        redaction_notes.append(_recording_kept_note(
                            asset_path, 'A copy without the place and phone it was '
                            'recorded with could not be made.'))
            # A packet whose only file was a recording kept home has no files/.
            # rmdir removes only an empty folder; it never lists files/, so a
            # folder it cannot read still reaches the zip's own check, which
            # refuses to hand over a packet missing part of itself.
            if files_dir.is_dir():
                try:
                    files_dir.rmdir()
                except OSError:
                    pass

            # photos/
            photo_count = 0
            unverified_count = 0
            if not no_photos:
                photos_db = archive_root / '.cache' / 'photos.sqlite'
                pconn = sqlite3.connect(str(photos_db))
                pconn.row_factory = sqlite3.Row
                try:
                    people_paths = _photo_people_paths(pconn, pid)
                    # The README counts these as photos the recipient can look
                    # at ("N photo(s) in photos/ are matched by name only"), so
                    # the tally is taken at the copy site below, over files that
                    # actually landed in photos/. The name match itself belongs
                    # to the whole logical photo, so the caution has to travel
                    # with whichever variant ships: a group whose only link to
                    # this person is an unverified name match stays unverified
                    # even when the matched scan has gone off disk and only its
                    # back is left to copy.
                    name_only_aliases = _name_only_group_aliases(pconn, pid)

                    combined_paths = set(people_paths) | set(source_alias_map)
                    expanded_aliases = _expand_photo_groups(pconn, combined_paths) - photos_home

                    def _is_photo_alias(a: str) -> bool:
                        return a == 'photos' or a.startswith('photos/')

                    # A group can contain a photo reconcile has flagged as gone
                    # from disk. Its row is real and worth keeping (the caption
                    # and the tags on it are), but there are no bytes to put in
                    # the bundle, so it is separated out here and reported by
                    # name instead of being resolved into a path that could
                    # never open.
                    missing_aliases = {a for a in expanded_aliases if _is_missing_key(a)}
                    live_aliases = expanded_aliases - missing_aliases

                    # photo_people/photos store alias-form paths ('photos/…') that need
                    # resolve_path; a source image outside the photos root falls back to
                    # its own absolute path above and is used as-is. Keep the alias form
                    # alongside the resolved path so a "missing on disk" note can report
                    # it instead of a machine-specific absolute path when the photos
                    # root is mapped outside the archive.
                    photo_targets: dict[Path, str | None] = {}
                    for alias_path in live_aliases:
                        if _is_photo_alias(alias_path):
                            try:
                                resolved = resolve_path(alias_path, fha_config, archive_root)
                            except Exception:
                                continue
                            photo_targets[resolved] = alias_path
                        else:
                            photo_targets[source_alias_map.get(alias_path, Path(alias_path))] = None

                    # Photos that are in the catalog but not on disk: named in
                    # the README so the recipient knows the packet is short a
                    # picture on purpose, and flagged to whoever ran the export
                    # with the command that puts it back. Sorted so a packet
                    # built twice reads the same way both times.
                    for missing_key in sorted(missing_aliases):
                        note = (
                            'photo not on disk, so not copied: '
                            f'{_live_alias(missing_key)}'
                        )
                        messages.append(
                            f'WARNING: {note} - the photo catalog still remembers this '
                            'photo, but the file has moved or been deleted. Put it back, '
                            'then run fha photoindex reconcile --with-exif to re-link it.'
                        )
                        missing_assets.append(note)

                    copied_aliases: set[str] = set()
                    if photo_targets:
                        photos_dir = packet_dir / 'photos'
                        photos_dir.mkdir(exist_ok=True)
                        for abs_path in sorted(photo_targets, key=str):
                            alias_path = photo_targets[abs_path]
                            if not abs_path.exists():
                                display = alias_path or _display_path(abs_path, archive_root)
                                note = f'photo missing on disk: {display}'
                                messages.append(f'WARNING: {note}')
                                missing_assets.append(note)
                                continue
                            if _copy_into(abs_path, photos_dir, messages=messages):
                                photo_count += 1
                                if alias_path is not None:
                                    copied_aliases.add(alias_path)
                                if alias_path in name_only_aliases:
                                    unverified_count += 1

                    # A photo-group sibling may be tagged with a different,
                    # still-living/unknown person who never appears in any claim or
                    # source - catch that here so the caution list covers photo-only
                    # matches too. The list is built from what was actually copied,
                    # then re-expanded to those photos' groups: a person tagged only
                    # on a vanished front scan still belongs in the caution when the
                    # back scan of the same physical photo ships, while a photo that
                    # never made it into the bundle at all must not put a living
                    # person's name in the README for nothing.
                    tagged_aliases = {
                        a for a in _expand_photo_groups(pconn, copied_aliases)
                        if _is_photo_alias(_live_alias(a))
                    }
                    if tagged_aliases:
                        placeholders = ','.join('?' * len(tagged_aliases))
                        photo_person_ids = {
                            row['person_ref'] for row in pconn.execute(
                                f"SELECT DISTINCT person_ref FROM photo_people "
                                f"WHERE path IN ({placeholders}) AND person_ref != ?",
                                list(tagged_aliases) + [pid],
                            ).fetchall()
                        }
                        if photo_person_ids:
                            # Merges followed (#237): a photo tagged with a
                            # merged duplicate's old id shows the survivor.
                            for row in _living_caution_people(
                                    conn, _people_by_id(conn, photo_person_ids), pid):
                                other_named_by_id.setdefault(row['id'], row)
                finally:
                    pconn.close()

            # Prose mentions, from the records as they were written into the
            # packet - after every redaction pass, so a fenced-off mention
            # names no one.
            copied_records = sorted(
                f for sub in ('profile', 'sources') if (packet_dir / sub).is_dir()
                for f in (packet_dir / sub).rglob('*.md') if f.is_file())
            # A living relative named on an event is in the caution too.
            if (packet_dir / 'events.md').is_file():
                copied_records.append(packet_dir / 'events.md')
            for r in _citation_named_persons(conn, copied_records, pid):
                other_named_by_id.setdefault(r['id'], r)

            if kept_photos:
                redaction_notes.append(_plural_note(kept_photos, 'photo', 'the packet'))

            # README.txt
            # A living relative the packet leaves out is not named even in
            # the caution: they vanish from packet content (SPEC §21).
            other_named = sorted((r for r in other_named_by_id.values()
                                  if not left.names_one(r['id'])),
                                 key=lambda r: r['name'])
            _write_readme(
                packet_dir / 'README.txt',
                person_name=person_name, pid=pid,
                included_sources=included_rows, excluded_sources=excluded_rows,
                unreadable_source_ids=unreadable_source_ids,
                other_named=other_named, photo_count=photo_count,
                unverified_photo_count=unverified_count, research_included=research_included,
                research_draft_caution=research_draft_caution,
                source_draft_files=source_draft_files,
                has_asset_files=any(p not in kept_out for paths in files_by_source.values() for p in paths), missing_assets=missing_assets,
                redaction_notes=redaction_notes,
                has_events=bool(packed_events),
                title_words=title_words,
            )

            _zip_directory(packet_dir, zip_path)
        except (OSError, sqlite3.DatabaseError) as e:
            # A structural failure (can't create the packet dir, can't write
            # the zip, disk full mid-build, an incompatible photos.sqlite
            # schema) is different from one missing/locked file: it leaves
            # the build incomplete in a way per-file warnings can't express.
            # Clean up the half-built directory and any partial zip on a
            # best-effort basis (their own failure is swallowed - we're
            # already reporting the primary error) rather than leave debris
            # that would then block a retry with a misleading
            # "output already exists".
            try:
                if packet_dir.exists():
                    shutil.rmtree(packet_dir)
                if zip_path.exists():
                    zip_path.unlink()
            except OSError:
                pass
            messages.append(f'ERROR: packet build failed: {e}')
            return {
                'status': 'write-failed', 'packet_dir': None, 'zip_path': None,
                'messages': messages,
            }

        return {'status': 'ok', 'packet_dir': packet_dir, 'zip_path': zip_path, 'messages': messages,
                'kept_recordings': kept_recording_names, 'kept_photos': kept_photos}
    finally:
        conn.close()


def run_packet(
    archive_root: Path,
    pid: str,
    out_dir: Path,
    *,
    include_research: bool = False,
    include_restricted: bool = False,
    include_dna: bool = False,
    no_photos: bool = False,
    dry_run: bool = False,
    overwrite: bool = False,
) -> Result:
    """Build a person packet and return a Result.

    `data` is the `_packet_payload` dict ({'status', 'packet_dir', 'zip_path',
    'messages'}); Result exposes dict-style access (_lib.py), so callers keep
    reading `result['status']` / `result['packet_dir']` unchanged.  On a real
    build the written packet directory and zip are listed in `changed`; a
    --dry-run (status 'dry-run') writes nothing and leaves `changed` empty.
    """
    if is_working_copy(archive_root):
        _wc_msg = (
            'fha packet is not available in working-copy mode - '
            'the photo and document files are on the main machine. '
            'Run this command there.'
        )
        # Warning-level refusal, not a failure: ok stays True, exit stays clean,
        # data.status='working-copy' is the machine discriminator (TOOLING §13d).
        return Result(
            ok=True,
            exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'packet_dir': None, 'zip_path': None,
                  'messages': [_wc_msg]},
        ).add('warning', _wc_msg)

    payload = _packet_payload(
        archive_root, pid, out_dir,
        include_research=include_research, include_restricted=include_restricted,
        include_dna=include_dna, no_photos=no_photos, dry_run=dry_run,
        overwrite=overwrite,
    )
    changed: list[str] = []
    if payload['status'] == 'ok':
        for key in ('packet_dir', 'zip_path'):
            value = payload.get(key)
            if value:
                changed.append(str(value))
    status = payload['status']
    # Map the payload status to the process exit code headless callers should
    # return.  `_cmd_packet` keeps its own per-status printing, but both paths
    # agree on the code: a clean/dry-run build that still emitted notes warns,
    # the soft "nothing built" statuses warn, and structural failures fail.
    if status in ('ok', 'dry-run'):
        exit_code = EXIT_WARNINGS if payload.get('messages') else EXIT_CLEAN
    elif status in ('not-found', 'not-curated'):
        exit_code = EXIT_WARNINGS
    else:  # no-index, bad-output-path, bad-config, held-list-unreadable, living-subject,
           # restricted-subject, no-photoindex, output-exists, write-failed
        exit_code = EXIT_FAILURE
    return Result(
        ok=(status in ('ok', 'dry-run')),
        exit_code=exit_code,
        data=payload,
        changed=changed,
    )


# ── CLI ────────────────────────────────────────────────────────────────────────

def _cmd_packet(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    if is_working_copy(archive_root):
        print(
            'fha packet is not available in working-copy mode - '
            'the photo and document files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    pid = normalize_id(getattr(args, 'person_id', ''))
    if not pid:
        print('ERROR: a P-id argument is required.', file=sys.stderr)
        return EXIT_FAILURE

    out_dir = Path(getattr(args, 'out', None) or 'out')
    if not out_dir.is_absolute():
        out_dir = archive_root / out_dir

    result = run_packet(
        archive_root, pid, out_dir,
        include_research=getattr(args, 'include_research', False),
        include_restricted=getattr(args, 'include_restricted', False),
        include_dna=getattr(args, 'include_dna', False),
        no_photos=getattr(args, 'no_photos', False),
        dry_run=getattr(args, 'dry_run', False),
        overwrite=getattr(args, 'overwrite', False),
    )

    for m in result['messages']:
        print(m, file=sys.stderr)

    status = result['status']
    if status == 'no-index':
        return EXIT_FAILURE
    if status == 'bad-output-path':
        return EXIT_FAILURE
    if status == 'bad-config':
        return EXIT_FAILURE
    if status == 'held-list-unreadable':
        return EXIT_FAILURE
    if status == 'not-found':
        print(f'{pid}: not found in index.', file=sys.stderr)
        return EXIT_WARNINGS
    if status == 'not-curated':
        print(f'{pid}: not a curated person - packets are only built for curated profiles.', file=sys.stderr)
        return EXIT_WARNINGS
    if status == 'living-subject':
        return EXIT_FAILURE
    if status == 'restricted-subject':
        return EXIT_FAILURE
    if status == 'no-photoindex':
        return EXIT_FAILURE
    if status == 'output-exists':
        return EXIT_FAILURE
    if status == 'write-failed':
        return EXIT_FAILURE
    kept = result.get('kept_recordings') or []
    if kept and status in ('ok', 'dry-run'):
        print(f'{len(kept)} recording(s) kept in the archive, not put in the packet '
              '(a recording goes only when everyone heard on it or named by its '
              'source has died, and you marked it recording_ok):')
        for name in kept:
            print(f'  {name}')
    if result.get('kept_photos'):
        print(f'{result["kept_photos"]} photo(s) kept in the archive, not put in the packet '
              '(they stay home for somebody you set aside, whose record is marked restricted '
              'or cannot be read; MANIFEST.md in that folder in set-aside/ lists them)')
    if status == 'dry-run':
        print('(dry run - no changes written)')
        print(f'Would write: {_display_path(result["packet_dir"], archive_root)}')
        print(f'Would zip:   {_display_path(result["zip_path"], archive_root)}')
        return EXIT_WARNINGS if result['messages'] else EXIT_CLEAN

    print(f'Packet written: {_display_path(result["packet_dir"], archive_root)}')
    print(f'Zip:            {_display_path(result["zip_path"], archive_root)}')
    return EXIT_WARNINGS if result['messages'] else EXIT_CLEAN


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Bundle everything about one person into a zip to share with family.

  fha packet <p-id>              Build the packet (profile, timeline, events, sources, photos)
  fha packet <p-id> --dry-run    Preview what's included and what's withheld

A private family export, not a public website. Living people and restricted
material are withheld by default; opt in per export with the --include flags."""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    p = subs.add_parser(
        'packet',
        help='Build a person export packet (profile, timeline, sources, files, photos) and zip it.',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('person_id', metavar='p-id', help='Curated person to export.')
    p.add_argument('-o', '--out', metavar='PATH', dest='out',
                    help="Output directory (default: 'out/' under the archive root).")
    p.add_argument('--include-research', action='store_true',
                    help="Include the person's research.md alongside the profile.")
    p.add_argument('--include-restricted', action='store_true',
                    help='Include restricted (non-DNA) sources. Excluded by default.')
    p.add_argument('--include-dna', action='store_true',
                    help='Include DNA sources and events, together with '
                         '--include-restricted (neither flag opens DNA alone).')
    p.add_argument('--no-photos', action='store_true',
                    help='Skip photo gathering entirely (no photoindex required).')
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                    help='Preview the packet path and checks without writing files.')
    p.add_argument('--overwrite', action='store_true',
                    help='Replace an existing same-name packet directory/zip.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.set_defaults(func=_cmd_packet)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha packet', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('person_id', metavar='p-id', help='Curated person to export.')
    parser.add_argument('-o', '--out', metavar='PATH', dest='out',
                        help="Output directory (default: 'out/' under the archive root).")
    parser.add_argument('--include-research', action='store_true')
    parser.add_argument('--include-restricted', action='store_true')
    parser.add_argument('--include-dna', action='store_true')
    parser.add_argument('--no-photos', action='store_true')
    parser.add_argument('--dry-run', action='store_true', dest='dry_run')
    parser.add_argument('--overwrite', action='store_true')
    parser.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    parser.set_defaults(func=_cmd_packet)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
