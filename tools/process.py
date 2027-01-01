#!/usr/bin/env python3
"""
process.py - fha process: Stage A of the intake pipeline.

  fha process <file> [--type TYPE] [--title "…"] [--date DATE] [--slug SLUG]
                                                                 Process one asset
  fha process <photo> --more <file> ROLE[:copy]                  Attach a file to its source
  fha process refile <s-id> --to photos|documents [--type TYPE] [--dest SUB]
                                                                 Move a filed file across roots
  fha process <photo> --variants one|separate                    Answer the front/back question up front
  fha process <file> <file> … [--yes]                            Many at once: one preview, one yes
  fha process <file> --dry-run                                   Preview, write nothing

This is the *deterministic* stage of processing an original into a Source
(SPEC §12.1, TOOLING §6): it mints an S-id, marks the file's identity, and
scaffolds the §14 source record with an empty `## Claims` block. The AI draft
pass (read the file, resolve names/places, draft `suggested` claims) and the
human review pass are Stages B and C - the `process-source` and `review-claims`
skills - not this tool.

Two roots, two identity rules (the spine of SPEC §12.1):

  * Documents root - the file is RENAMED in place to `{slug}_{S-id}.{ext}`;
    its prior name is preserved as `original_filename` provenance. Filename
    only; never content, never location.
  * Photos root - files are NEVER renamed (a rename breaks the Lightroom
    catalog). Identity travels in the embedded `SOURCE: S-xxxx` keyword
    (written via exiftool) plus the record's `files:` inventory.

Which root a new file belongs in is decided by `classify_asset`, in three
steps: where the file already lives (a file under either root stays under it -
`fha process` never moves a filed original across the roots), then the stated
`--type` (any type but `photo` names a record, and records live in the
documents root - a scanned census is a census whether it arrives as a `.pdf`
or a `.jpg`), then the extension. Before issue #59 only the last of those was
consulted for a new file, so `--type census` on a `.jpg` was accepted and
silently discarded and the sheet went into the family photo library.

**Refile** (`fha process refile <S-id> --to photos|documents`) is the
owner-approved carve-out to SPEC 12.1's one-sanctioned-move rule: the
CROSS-ROOT correction for a filing decision that turned out wrong. It moves
one of a source's files to the other root, re-establishes the destination
root's identity carriers (the last-chance rename + SOURCE: keyword going into
photos; the 13-grammar rename going into documents), and updates the record -
value-exact inventory rewrite plus a dated Notes provenance line - in one
transaction. `--type` carries the source's TYPE across in that same
transaction: `source_type:` is rewritten and the record file itself moves to
`sources/{type}/`, because a scan leaving the photo library is not a family
photo any more and leaving it typed `photo` in `sources/photos/` is a
hand-edit `fha lint` never flags. Within-root moves are NOT refile's business
(free + healed by `fha reconcile`). See `process_refile` for the full
contract.

Every mutating path is transactional: each filesystem effect registers an undo,
and any failure unwinds them in reverse so an interrupted run leaves no partial
state (AGENTS.md contract).  The keyword write goes one step further: before
exiftool touches a photo for the first time, `_lib.OriginalBackup` puts one
pristine copy of it under the `originals_backup:` folder (TOOLING §13f), and a
copy that fails refuses the write rather than proceeding without one.

`--dry-run` performs no effect at all - which means
an inbox relocation is then only *virtual* (the previewed destination does not
exist yet), so every preview read (embedded keywords, the sidecar and its
hints, variation grouping) is threaded back to the file's real pre-move
location via the `real_path`/`real_paths` parameters. Without that, the
preview would describe a different plan than the live run executes.

A file that already carries the id of a source that is not there (its filing was
cut short, or its record is lost) is filed under that same id again, when it is
named by itself: `make_again` below, `_id_to_file_again`.

Passing a *directory* selects one of two folder modes:

  * Bundle folder - a folder containing a bare `notes.md`. It is a
    source-stub *bundle* (SPEC §12.1): one S-id covers every asset inside, each
    filed to its proper root (documents renamed, photos moved but never
    renamed), one record scaffolded from the notes, and the now-empty folder
    deleted. The whole bundle becomes one source.
  * Triage folder - any other folder (typically a `photos/` subfolder).
    Its unprocessed photos are grouped into variation sets, ranked by the same
    evidence signals `fha photoindex triage` uses, and offered for selection;
    the chosen sets are processed one by one.

**Tier-1 variation detection** also runs when a single photo is processed: its
directory is scanned for siblings sharing a filename base_id (front/back, copy
letters, crops, negatives, booklet pages - the TOOLING §6 grammar), and if any
are found the user is asked whether they are *one* source (shared S-id) or
*separate* ones. The grouping grammar is shared with `fha photoindex` through
`_lib` so both tools agree on what counts as a variation set.
"""

# ── CODE MAP ──────────────────────────────────────────────────────────────────
#
#  Slug / type derivation
#    _slugify                  - text → lowercase-hyphenated slug (_lib.slugify)
#    _derive_slug              - pick the slug from --slug / --title / filename stem
#    _title_from_name          - the title of a file that came with none
#    _bundle_file_slug         - a bundle file's slug: the title's for a capture's generic name
#
#  Asset classification
#    _is_under                 - is a path inside a (resolved) root directory?
#    classify_asset            - 'photo' | 'document' for a file + fha.yaml + --type
#    _filename_has_source_id   - does a filename already carry _{S-id}? (refuse)
#    _id_to_file_again / _say_which_id - an id no source has is filed under again (W218)
#
#  A source's own documents folder (SPEC §12.1; the name from _lib.source_documents_folder)
#    (some live in _lib, shared with `fha source merge`; aliased here)
#    _same_dir                 : do two paths name one folder?
#    _make_folder_for          : mkdir with an undo that removes what it made
#    _who_lists / _records_that_follow / _write_records_that_follow : the other records that
#                                 list a file that moves, and their new files: lines
#    _documents_home_for_existing_source : where --more / attach_to files go, and the
#                                 flat first file that moves into a new folder
#    _main_file_of_source      : --more given an s-id finds that source's main file
#    _retype_document_moves    : the documents that follow a retyped record
#    _moved_into_source_folder : --more's primary found again after it moved
#
#  Several at once (TOOLING §6)
#    process_batch             - many files: one preview, one yes, filed in turn
#    _BatchRun / _RUN          - what a batch reads once and each item uses
#    _batch_items              - names and patterns -> items (backs, notes, folders folded in)
#    _sides_filed_apart        - two files named front and back that would be two records
#    _preview_and_ask / _read_ahead - the preview, and what it reads first
#    _look_for_copies / _why_a_double - what he has already, and what to do about it
#    _file_the_copies          - how to file copies of a front and back that their names do not pair
#    _say_he_has_it            - the same said of one file that is named by itself
#    _notes_it_would_lose / _notes_come_first - a set that cannot be one source yet
#    _command_to_file / _what_he_saw / _typed_again - the command a preview ends with, which
#                                files what it showed and nothing else (`--yes --expect LIST`)
#    _fha / _fha_to_paste      - a command for him to run, with the `--root` he typed
#    _command_for / _that_hold - the command for one item: every option he typed that holds for it
#    _command_for_all_in / _into_another_folder - the same for a folder's files, and with a free --dest
#    _run_batch_item           - one item through `_run_process`, its printing held back
#    _file_batch / _left_half_done / _finish_the_item_first - filing, failure, Ctrl+C
#    _say_what_was_cut_short / _filed_apart / _filed_with - a filing that was cut short (`fha undo`
#                                has it), and what waits until it is put back
#
#  exiftool seams (monkeypatched in tests - process never imports photoindex)
#    (all four delegate to _lib's shared keyword reader/writer - #252: every
#     keyword goes into IPTC Keywords + XMP dc:subject + lr:hierarchicalSubject)
#    _run_exiftool_read_keywords - every keyword embedded in one file (fields unioned)
#    _run_exiftool_embed_source  - write `SOURCE: {S-id}` into one file
#    _run_exiftool_remove_source - remove a just-written `SOURCE: {S-id}`
#    _tag_photo / _untag_photo   - only what the photo lacks, and only that out again
#    _embed_document_keyword     - the same keyword into a documents-root file (#252)
#    _document_source_keyword    - the S-id a document already carries inside it
#    _take_undo_copy / _restore_undo_copy / _discard_undo_copies - byte-exact
#                                  rollback of a document keyword (a PDF append; in _lib,
#                                  shared with `fha source merge`)
#    _document_keyword_undo      - the undo step that restores those bytes
#    _refuse_half_written       - a photo an earlier change left half written stays put
#    _refuse_if_document_belongs_elsewhere - the embedded-ID preflight for companions
#    _listing_where_they_lie / _records_of - who lists a file that lies in the archive already
#    _refuse_its_own_file      - --more with a file that the record lists already
#    _source_that_lists        - the source of a file with no id, for --more
#    _why_on_record            - one that a record lists is not filed again
#    _refuse_listed_back       - a back that another record lists stays where it is
#    _open_backup                - the run's safety-copy policy, announced (TOOLING §13f)
#    _flush_backup_messages      - print its notices (warnings to stderr)
#    _read_source_keyword        - the FIRST S-id embedded in a photo, or None
#    _read_all_source_keywords   - every distinct S-id embedded in a photo (refile identity check)
#    ExiftoolUnavailableError    - (from _lib) exiftool missing, vs a per-file read failure
#
#  Record scaffolding
#    _scaffold_text            - the §14 source-record template as text
#    _render_scaffold_file_entry - one files: list item (file/role/copy/…) as lines
#    _write_new_record         - the record of a new source, whole or not at all
#    _find_record_for_sid      - locate sources/**/*_{S-id}.md
#    _append_file_entry        - surgically add a files: list item to a record
#
#  Source-stub sidecar (*.notes.md) + bundle notes.md
#    _find_sidecar             - the {stem}.notes.md beside an asset, if any
#    _notes_say_something      - whether notes hold more than `fha capture` writes by itself
#    _find_back_sibling        - an unambiguous {base_id}-back sibling beside a plain
#                                 scan, pulled in automatically rather than left behind
#                                 (#113); raises on more than one candidate (#145 finding 4)
#    _companion_for_sidecar    - resolve direct sidecar input to its asset
#    _InboxRelocation          - a relocation's undo + its "original is kept at" line, said on success (#277)
#    _report_relocations       - print those lines once the command has succeeded
#    _relocate_from_inbox      - copy an inbox file into its root, park the original
#    _remove_empty_dirs        - drop folders a refused relocation created (_lib)
#    _inbox_shown / _dest_example / _free_dest - an inbox path as typed, a --dest example (#275),
#                                 and one where the names are free
#    _read_sidecar             - its hint frontmatter + prose body
#    _lines_with_no_field      - what he wrote in it that a record has no field for, for its Notes
#    _read_notes               - the same for an item being filed: what an option replaces is said and kept
#    _fields_from_notes        - what it gives the new record, the same for every kind of item
#    _bundle_file_hints        - bundle notes per-file role/copy/primary hints
#
#  Variation detection (shared grammar via _lib)
#    _photo_variation_siblings - photos in a dir sharing one base_id
#    _variation_role_copy      - (role, copy) annotation for a grouped member
#    _batch_type               - A–D label for a multi-image set (informational)
#    _photo_meta_from_row      - one exiftool row -> triage signals (date resolved via _lib)
#    _run_exiftool_read_meta   - caption/date/keyword signals for triage scoring
#    _read_folder_metas        - the same signals for a whole folder in one exiftool run
#    _score_photo_group        - TOOLING §15b evidence score (mirrors photoindex)
#
#  Top-level operations
#    process_document          - rename + keyword (where the format allows) + scaffold
#    process_photo             - keyword + scaffold (transactional)
#    _read_photo_ids           : the s-id and p-ids one photo carries, from one read
#    _photo_root_type_note     - the refile next step for a typed photos-root file
#    process_photo_group       - one S-id over a variation set (transactional)
#    process_folder            - triage a folder, process selected groups
#    process_bundle            : file a notes.md bundle as one source (documents into its own folder)
#    _pages_held / _pages_waiting / _same_page_target - the source that has this entry's page already
#                                 (`same_image_as`), which an entry on a census page joins
#    _refuse_entry_twice       - an entry that source has already, captured a second time
#    _held_from_other_site     - the source he has of the same record, saved from another website
#    _given_to_source          - what the notes of a bundle give the source it joins (attach_to:)
#    attach_more               - relocate --more's file out of inbox/ if needed (#111),
#                                 then hand off to the engine below
#    _more_file_kind           - which root a --more file joins (a record's page: documents, #274)
#    _attachment_base          - the source slug a --more attachment is named with
#                                 (_lib.attachment_base, shared with `fha source merge`)
#    _outside_roots_message    - "move it into the inbox" refusal for a file outside every root
#    _attach_more_engine       - the attach logic proper: identity-mark + files: entry
#
#  Refile (the sanctioned cross-root correction move)
#    _stdin_is_interactive     - tty seam for the photo-catalog confirm (tests patch it)
#    _move_file                - rename with a copy+delete fallback across drives
#    _rewrite_file_line        - value-exact files: line rewrite (_lib, mirrors reconcile.py)
#    _rewrite_source_type_line - value-exact source_type: rewrite (the --type carry)
#    _file_line_count          - refuse-rather-than-corrupt shape guard
#    _validate_dest_subpath    - --dest containment (no absolutes, no '..', inside the root)
#    _photo_filing_folder      - where a photo goes when no folder is named (photos_filing_folder:)
#    _filing_folder_shown      - that folder as the owner reads it in output
#    _refile_pick_entry        - choose which files: entry moves (never guesses)
#    _photo_library_name       - the last-chance rename: restore the pre-processing name
#    process_refile            - the engine: move + rename + keyword + record update
#
#  CLI
#    _prompt                   - interactive input seam (monkeypatched in tests)
#    _resolve_input_file       - forgiving FILE/--more lookup: as typed, then under the archive root
#    _triage_folder_refusal / _refuse_dest_for - where --dest (and an inbox folder) cannot apply
#    build_process_refile_parser / _cmd_refile - the refile subcommand (fha.py intercepts)
#    register / _run_process / _standalone_main
#
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import dataclasses
import datetime
import difflib
import errno
import functools
import glob
import hashlib
import io
import itertools
import json
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    EXIT_CLEAN,
    ID_RE,
    check_transcript_markers,
    source_text_files,
    FILENAME_SOURCE_ID_RE,
    print_index_after_write,
    attachment_base,
    discard_undo_copies,
    restore_undo_copy,
    retired_source_ids,
    run_undo_steps,
    slugify,
    strip_sid_suffix,
    take_undo_copy,
    without_retired_sid,
    SOURCE_CLASS_VALUES,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    Result,
    BARE_FILE_BODY,
    NEEDS_INFO_BARE,
    NEEDS_INFO_NO_TITLE,
    JPEG_ALIAS_SUFFIXES,
    PHOTO_EXTENSIONS,
    PHOTO_FILING_FOLDER_DEFAULT,
    photo_filing_folder_setting,
    free_filing_name,
    jpeg_filing_name,
    jpeg_filing_note,
    SOURCE_PURPOSE_BLOCK,
    SOURCE_TYPES,
    link_list_lines,
    link_writer,
    LinkWriter,
    record_display_names,
    BackupRefused,
    EMBEDDED_KEYWORD_DOCUMENT_SUFFIXES,
    ExiftoolUnavailableError,
    could_not_undo,
    exiftool_apart,
    exiftool_tmp_of,
    find_archive_root,
    between_two_parts,
    let_others_in,
    have_turn_back,
    turns_had,
    half_written,
    held_photos_moved,
    leftover_words,
    lost_source_words,
    one_part,
    photo_of_exiftool_tmp,
    source_id_held,
    FhaConfigError,
    HeldFiles,
    is_template_file,
    picture_fingerprint,
    same_file_bytes,
    OriginalBackup,
    ParsedName,
    append_paragraph_to_section,
    source_notes_is_unfilled,
    SOURCE_NOTES_PLACEHOLDER,
    bundle_role,
    claims_edit_problem,
    comments_dropped,
    configure_utf8_stdout,
    edtf_confidence,
    find_source_record_path,
    format_edtf_error,
    format_exiftool_error,
    held_from_other_site,
    one_record_two_sites,
    book_page_of_role,
    book_title_key,
    book_volume_ids,
    same_book_volume,
    _open_index_for_lookup,
    RECORD_SITE_NAMES,
    site_data_reader,
    source_site_record,
    format_source_type_error,
    fha_launcher,
    fmt_id_display,
    frontmatter_comments,
    frontmatter_fence_span,
    grouping_stem,
    id_type_of,
    INBOX_PROCESSED_DIRNAME,
    inbox_park_relpath,
    inbox_triage_dirs,
    intake_default_for,
    intake_default_rules,
    SESSION_MEDIA_SUFFIXES,
    is_back_scan_candidate,
    photos_ignore_matcher,
    photos_ignore_patterns,
    is_valid_id,
    link_field_refs,
    keyword_values_from_row,
    load_fha_yaml,
    ids_in_use,
    IdsInUse,
    mint_ids,
    normalize_date,
    normalize_id,
    parse_frontmatter_strict,
    parse_media_filename,
    ASSET_ROOT_ALIASES,
    path_to_alias,
    photo_reconcile_route,
    picture_data_hash,
    read_embedded_keywords,
    read_many_keywords,
    read_record,
    read_text_exact,
    reapply_newline,
    resolve_path,
    resolve_photo_edtf,
    resolve_root_arg,
    scan_person_record_ids,
    source_type_list,
    SOURCE_FOLDER_MIN_FILES,
    source_documents_folder,
    source_documents_type_folder,
    extends_name,
    is_second_version,
    parts_of_one_item,
    TEXT_COMPANION_ROLES,
    TRANSCRIPT_TEXT_SUFFIXES,
    select_variation_primary,
    shell_quote,
    size_and_time,
    files_entry_is_main,
    files_entry_role,
    is_working_copy,
    type_of_filed_document,
    variant_role,
    write_embedded_keywords,
    write_text_exact_atomic,
    yaml_inline,
    safe_load_yaml,
    same_dir,
    make_folder_for,
    remove_empty_dirs,
    records_listing,
    same_spelling,
    _refuse_unwritable_target,
    documents_home_for_existing_source,
    split_file_line_value,
    rewrite_file_line,
    walk_files,
)

configure_utf8_stdout()

# Default source_type for a document when --type is not given. 'other' is in the
# controlled vocabulary (SPEC §14), so the scaffold lints clean; the human (or
# the AI draft pass) refines it during review.
_DEFAULT_DOCUMENT_TYPE = 'other'

# The photo root's alias and the source_type that names a family photo. The
# directory is plural by SPEC convention, the type singular (see _record_subdir).
_PHOTO_DIR = 'photos'
_PHOTO_SOURCE_TYPE = 'photo'

# The photo-library folder a photo is filed into when no folder is named
# (`--dest`), unless fha.yaml's `photos_filing_folder:` names another. One
# folder keeps the library's top clean; the owner sorts from there in his
# photo tool, and `fha reconcile` re-ties what he moves (SPEC §12.1).
_PHOTO_FILING_FOLDER_DEFAULT = PHOTO_FILING_FOLDER_DEFAULT

# #109: where `_relocate_from_inbox` parks the ORIGINAL inbox file after
# filing a copy into its documents/photos root - never deleted, so a human
# processing a large batch can still spot-check the originals afterward.
# Mirrors `fha capture --ingest`'s own park-don't-delete precedent
# (`_INGESTED_DIRNAME` in capture.py), just without the dot-prefix: this one
# sits inside `inbox/` itself (SPEC-visible, not a tool-internal holding pen)
# and the issue's own acceptance test names it literally, `inbox/processed/`.
_INBOX_PROCESSED_DIRNAME = INBOX_PROCESSED_DIRNAME

# A filename already carrying an S-id (e.g. a re-run of a processed document).
_FILENAME_SOURCE_ID_RE = FILENAME_SOURCE_ID_RE

# An embedded `SOURCE: S-xxxx` keyword (the photo identity carrier).
_SOURCE_KEYWORD_RE = re.compile(r'^SOURCE:\s*(S-[0-9a-hjkmnp-tv-z]{10})$', re.I)


def _record_subdir(source_type: str) -> str:
    """Map a source_type to its on-disk subdirectory name.

    Two cases differ from the literal type (SPEC §14): the singular `photo`
    type files under the plural `photos/` directory, and `proof-argument`
    authored conclusions file under `proofs/`. Shared by every scaffold path so
    a photo record always lands in `sources/photos/`, never `sources/photo/`.
    """
    if source_type == _PHOTO_SOURCE_TYPE:
        return _PHOTO_DIR
    if source_type == 'proof-argument':
        return 'proofs'
    return source_type


# ── A source's own documents folder (SPEC §12.1) ─────────────────────────────
#
# A source with more than one documents-root file keeps them together in
# `documents/{type}/{slug}_{s-id}/`, so the pages of one booklet are not
# interleaved with two hundred other people's draft cards. The folder name
# comes from `_lib.source_documents_folder`; these helpers decide when a file
# moves into it.

# The rule itself lives in _lib, shared with `fha source merge`, so a file
# attached here and a file that comes over in a merge land in the same place.
_same_dir = same_dir
_make_folder_for = make_folder_for
_documents_home_for_existing_source = documents_home_for_existing_source


# The `--root` he typed, as a whole path, or None. The command line sets it; the workbench,
# which always passes one, does not.
_TYPED_ROOT: str | None = None


def _fha(words: str) -> str:
    """`fha <words>`, a command for him to run, with the `--root` he typed: from
    another folder the same command would miss this archive."""
    return f'fha {words}' if _TYPED_ROOT is None else _fha_to_paste(words)


def _fha_to_paste(words: str) -> str:
    """The same for a command with a path in it, which he pastes: it starts the
    way his shell needs it (`_lib.fha_launcher`)."""
    root = '' if _TYPED_ROOT is None else f' --root {shell_quote(_TYPED_ROOT)}'
    return f'{fha_launcher()} {words}{root}'


def _lint_names_it() -> str:
    return f'`{_fha("lint")}` names a file that is left without its record (W218), and how to file it again.'


def _who_lists(archive_root: Path, aliases: Iterable[str],
               but_not: Path | None = None) -> dict[str, list[tuple[Path, list[str] | None]]]:
    """{each of these files: the records but `but_not` that list it, and how
    each spells it} (`_lib.records_listing`). It may open every record, so a
    command asks once, for all its files, and a batch once for all its items."""
    if _RUN is not None:
        return _RUN.who_lists(aliases)
    found: dict[str, list] = {alias: [] for alias in aliases}
    for record, alias, spelled in records_listing(archive_root, found, but_not, tell=_say_it_takes_long):
        found[alias].append((record, spelled))
    return found


def _say_it_takes_long(count: int) -> None:
    print(f'Looking through {count} source records for others that list this file. On a slow disk that can take '
          f'minutes. `{_fha("index")}` makes it quick from then on.', flush=True)


@dataclasses.dataclass
class _AlsoLists:
    """Another record that lists a file about to move, and its text before and after."""
    path: Path
    shown: str
    old: str
    new: str


def _records_that_follow(archive_root: Path, fha_config: dict, listing: dict,
                         moves: list[tuple[str, Path, str]]) -> list[_AlsoLists]:
    """The other records whose `files:` lines have to follow these moves, each
    (path as listed, the file, its new path as listed), with the text each gets.

    A record left with the old path would show no scan, and if it is
    restricted nothing would hold the moved scan back from the shared site. So
    one that cannot be read, or not be edited with certainty, is named and
    refused here, before anything moves. `listing` is from `_who_lists`."""
    follow: dict[Path, _AlsoLists] = {}
    for alias, src, new_alias in moves:
        for path, spelled in listing.get(alias, ()):
            shown = _rel(path, archive_root)
            again = (f'Open {shown} and put that right by hand (`{_fha("lint")}` names what is wrong in it), '
                     'then run this again. Nothing was moved.')
            if spelled is None:
                raise ProcessError(f'{shown} may list {alias} too, but it cannot be read, so it could be left '
                                   f'pointing at a file that is gone. {again}')
            # On a drive that tells capitals apart it may name another file.
            spelled = [s for s in spelled if not _is_another_file(resolve_path(s, fha_config, archive_root), src)]
            if not spelled:
                continue
            if len(spelled) > 1:
                raise ProcessError(f'{shown} lists {alias} too, on more than one files: line, so it is not '
                                   f'clear which one should follow the move. {again}')
            try:
                _refuse_unwritable_target(path)
                old = follow[path].old if path in follow else read_text_exact(path)
            except (OSError, UnicodeDecodeError) as e:
                raise ProcessError(f'{shown} lists {alias} too, and its new place could not be written there '
                                   f'({e}). If that record is read-only or open in another program, change that, '
                                   'then run this again. Nothing was moved.') from e
            one = follow.get(path) or _AlsoLists(path, shown, old, old)
            text, matched = _rewrite_file_line(one.new, spelled[0], new_alias)
            if matched != 1:
                raise ProcessError(f'{shown} lists {alias} too, but not as one `file:` line of its own, so the line '
                                   f'cannot be changed safely. Write it there on one line, as `- file: "{alias}"`, '
                                   'then run this again. Nothing was moved.')
            meta = parse_frontmatter_strict(text)
            files = [str(e.get('file', '')) for e in (meta or {}).get('files') or [] if isinstance(e, dict)]
            if (files.count(new_alias) != 1 or spelled[0] in files
                    or _file_line_count(text) != _file_line_count(one.old)
                    or (claims_edit_problem(one.old) is None and claims_edit_problem(text) is not None)):
                raise ProcessError(f'{shown} lists {alias} too, and that line cannot be changed safely to '
                                   f'{new_alias}. {again}')
            one.new = text
            follow[path] = one
    return list(follow.values())


def _is_another_file(place: Path, src: Path) -> bool:
    """Whether there is a file at `place`, and it is not `src`."""
    try:
        return not os.path.samefile(place, src)
    except OSError:
        return False


def _write_records_that_follow(follow: list[_AlsoLists], undo: list) -> None:
    """Give each its new text, with an undo step that puts the earlier one back."""
    for one in follow:
        write_text_exact_atomic(one.path, reapply_newline(one.new, one.old))
        undo.append((f'put back the files: line of {one.shown}',
                     lambda one=one: write_text_exact_atomic(one.path, one.old)))


def _say_who_follows(follow: list[_AlsoLists], *, dry_run: bool) -> None:
    for one in follow:
        print(f'[dry-run] Would change the files: line in {one.shown} too, which lists the same file' if dry_run
              else f'Changed the files: line in {one.shown} too, which lists the same file')


def _moved_into_source_folder(raw: str, archive_root: Path, fha_config: dict) -> Path | None:
    """The file `raw` named, found again after it moved into its source's folder.

    The first `--more` onto a one-file source moves that file into the
    source's new folder, so typing the same command again for page 3 names a
    path that is no longer there. The name still carries the s-id, so the
    record says where the file is now; that file is used, and the output
    says so. None when the name carries no s-id or the record lists no file
    of that name on disk.
    """
    name = Path(raw).name
    sid = _filename_has_source_id(Path(name))
    if sid is None:
        return None
    record_path = _find_record_for_sid(archive_root, sid)
    if record_path is None:
        return None
    try:
        meta = parse_frontmatter_strict(read_text_exact(record_path)) or {}
    except (OSError, UnicodeDecodeError):
        return None
    for entry in meta.get('files') or []:
        if not isinstance(entry, dict) or not entry.get('file'):
            continue
        alias = str(entry['file'])
        if PurePosixPath(alias.replace('\\', '/')).name != name:
            continue
        path = resolve_path(alias, fha_config, archive_root)
        if path.is_file():
            print(f'{name} is now in its source\'s folder: using {alias}')
            return path.resolve()
    return None


def _main_file_of_source(raw: str, archive_root: Path, fha_config: dict) -> Path | None:
    """The main file of the source whose id was typed where `--more` wants a file.

    He has the s-id from a page or a search, not the path of the scan, so
    `fha process s-4f5f215e60 --more back.jpg back` finds the file itself and
    says which source it is. None when `raw` is not a source id, so the
    ordinary "file not found" answer stands. A source that cannot be found or
    read, lists no file, or whose main file is not there now is refused with
    the reason: attaching beside a file that is gone would hide that.
    """
    if id_type_of(raw.strip()) != 'S':
        return None
    sid = fmt_id_display(raw.strip())
    record_path = _find_record_for_sid(archive_root, sid)
    if record_path is None:
        raise ProcessError(
            f'there is no source {sid} in sources/. Run `{_fha(f"find {sid}")}` to see where it went '
            '(a source merged into another is found under the one it joined). Nothing was changed.')
    label = _rel(record_path, archive_root)
    try:
        meta = parse_frontmatter_strict(read_text_exact(record_path))
    except (OSError, UnicodeDecodeError):
        meta = None
    if not isinstance(meta, dict):
        raise ProcessError(f'the details at the top of {label} cannot be read, so its main file '
                           f'is not known. Run `{_fha("lint")}` to see what is wrong. Nothing was changed.')
    files = meta.get('files') if isinstance(meta.get('files'), list) else []
    entries = [e for e in files if isinstance(e, dict) and e.get('file')]
    if not entries:
        raise ProcessError(f'{sid} lists no file of its own ({label}), so there is nothing to '
                           'attach this one to. Nothing was changed.')
    alias = str(next((e for e in entries if files_entry_is_main(e)), entries[0])['file'])
    path = resolve_path(alias, fha_config, archive_root)
    if not path.is_file():
        raise ProcessError(f'the main file of {sid}, {alias}, is not there now. If it was moved, '
                           f'run `{_fha("reconcile")}` first, then run this again. Nothing was changed.')
    print(f'{sid} is "{meta.get("title") or record_path.stem}": attaching to {alias}')
    return path.resolve()


def _retype_document_moves(
    archive_root: Path,
    fha_config: dict,
    record_path: Path,
    entries: list[dict],
    skip: dict | None,
    sid: str,
    old_type: str,
    new_type: str,
    listing: dict,
) -> list[dict]:
    """The documents-root files that follow a source to its new type's folder.

    When a record retyped from `other` to `census` moves to
    `sources/census/`, its scans move to `documents/census/` with it, so
    they are not left behind in a folder that no longer matches (SPEC
    §12.1). A file flat in the old type folder moves flat; one in the
    source's own folder there moves with that folder's name. A file in a
    folder the human made, a file whose name does not carry this source's
    s-id, and a file another record also lists all stay where they are.
    A file whose new place is already taken refuses the whole retype, so
    nothing is ever overwritten. `skip` is the entry the caller moves
    itself, and `listing` says who else lists a file (`_who_lists`).
    Returns `{'src', 'dest', 'old_alias', 'new_alias'}` per move.
    """
    documents_root = resolve_path('documents', fha_config, archive_root)
    old_dir = documents_root / source_documents_type_folder(old_type)
    new_dir = documents_root / source_documents_type_folder(new_type)
    if source_documents_type_folder(old_type) == source_documents_type_folder(new_type):
        return []
    old_folder = old_dir / record_path.stem
    new_folder = new_dir / record_path.stem
    moves: list[dict] = []
    for entry in entries:
        if entry is skip:
            continue
        alias = str(entry.get('file') or '')
        if alias.replace('\\', '/').split('/', 1)[0] != 'documents':
            continue
        path = resolve_path(alias, fha_config, archive_root)
        if not path.is_file():
            continue
        if _same_dir(path.parent, old_dir):
            dest = new_dir / path.name
        elif _same_dir(path.parent, old_folder):
            dest = new_folder / path.name
        else:
            continue
        if _filename_has_source_id(path) != sid.lower() or listing.get(alias):
            continue
        if dest.exists() or any(m['dest'] == dest for m in moves):
            raise ProcessError(
                f'{path.name} would move to {_rel(dest.parent, archive_root)} with the '
                f'source\'s new type, but a file of that name is already there. Move or '
                'rename that file first, then re-run. Nothing was moved.')
        moves.append({'src': path, 'dest': dest, 'old_alias': alias,
                      'new_alias': path_to_alias(dest, 'documents', fha_config, archive_root)})
    return moves


def _today() -> str:
    return datetime.date.today().isoformat()


# ── Slug / type derivation ────────────────────────────────────────────────────

_slugify = slugify


# The names a capture (the browser add-on, `fha capture`) gives the files it
# stages: they say what a file IS, never which record it belongs to.
_GENERIC_CAPTURE_STEMS = frozenset({
    'record', 'page', 'clipping', 'annotated', 'webpage', 'page-snapshot',
    'record-data', 'photo-data', 'clipping-data', 'site-data', 'photo', 'scan',
    'screenshot', 'asset', 'document', 'image', 'transcript', 'recording',
})


def _bundle_file_slug(stem: str, role: str, source_slug: str) -> str:
    """The `{slug}` a bundle's documents-root file is renamed with (SPEC §13).

    A file the capture named generically (`clipping.jpg`, `page.jpg`,
    `record-data.json`, or any name that is just its role) takes the source's
    own slug from its title, so the folder reads `obituary-of-mary-hartley-
    clipping_s-….jpg` rather than `clipping-clipping_s-….jpg`. A name the
    owner chose is kept. Either way the slug never ends with the role word
    about to be appended, so a title "Hartley Wedding Clipping" files as
    `hartley-wedding-clipping_s-….jpg`, not `…-clipping-clipping_…`."""
    own = _slugify(stem)
    role_slug = _slugify(role) if role and role != 'primary' else ''
    # A book capture's `page-1.jpg` files under its printed page, `page-236`.
    generic = (own in _GENERIC_CAPTURE_STEMS
               or (role_slug.startswith('page-') and re.fullmatch(r'page-\d+', own) is not None)
               or (role_slug and (own == role_slug or own.startswith(f'{role_slug}-'))))
    # A title that slugs to nothing (`_slugify`'s 'source' fallback, as for a
    # Cyrillic title) or to the role word itself names no better than the
    # file's own stem does.
    title_usable = source_slug not in ('', 'source', role_slug)
    base = source_slug if generic and title_usable else own
    if role_slug and base.endswith(f'-{role_slug}'):
        base = base[:-len(role_slug) - 1]
    return base


def _derive_slug(slug: str | None, title: str | None, file_path: Path) -> str:
    """Choose the record slug: explicit --slug, else --title, else the filename stem.

    The filename stem is the common case for hand-filed assets ('1880-census.pdf'
    → '1880-census'); --title gives a readable slug when the filename is opaque
    ('scan0007.jpg' with --title "Wedding portrait" → 'wedding-portrait').
    """
    if slug:
        return _slugify(slug)
    if title:
        return _slugify(title)
    return _slugify(file_path.stem)


def _title_from_name(name: str) -> str:
    """The title of a file that came with none: the words of its name, in lower
    case, every letter as he wrote it."""
    words = re.sub(r"[^\w'’]+|_+", ' ', unicodedata.normalize('NFC', name).lower())
    return words.strip(" '’") or 'source'


# ── Asset classification ──────────────────────────────────────────────────────

def _is_under(path: Path, root: Path) -> bool:
    """True if `path` is inside `root` (both resolved); False on unrelated trees.

    Also False - rather than a raised `RuntimeError` - when either side's
    `.resolve()` hits a symlink loop (issue #170 finding 2, round-3 audit):
    `Path.resolve()` raises `RuntimeError` for that case, distinct from the
    `ValueError`/`OSError` an ordinary unresolvable path raises, and every one
    of this function's ~11 call sites already treats a plain False as "not
    verifiably contained" and produces its own clean refusal (or a silent
    skip) - none needs to tell a symlink loop apart from an everyday
    containment failure. Folding RuntimeError in here, once, turns what used
    to be a raw traceback out of `process_refile`'s containment guard (added
    in PR #163's own P1 fix, which only caught ValueError/OSError) into that
    same clean refusal at every call site, live and `--dry-run` alike -
    instead of hand-wrapping each call individually.
    """
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


# Windows has no POSIX `ELOOP`: `errno.ELOOP` there is a repurposed Winsock
# code (WSAELOOP) that a real filesystem loop never raises. What Windows
# actually raises once path resolution exceeds its internal reparse-point
# traversal cap - true whether the reparse chain is a genuine cycle or just
# deep - is a bare `OSError` carrying this `winerror`: `ERROR_CANT_RESOLVE_
# FILENAME`, "The name of the file cannot be resolved by the system".
# Verified empirically against a real, unprivileged, on-disk NTFS junction
# loop (see `tests/test_process.py`'s `_build_real_symlink_loop`) - a real
# symlink loop hits the identical failure, since the OS's traversal cap is
# not specific to symlinks vs. junctions (issue #170 finding 2, round-9
# audit, post-merge Codex review of #176).
_WINDOWS_SYMLINK_LOOP_WINERROR = 1921


def _resolve_hits_symlink_loop(path: Path) -> bool:
    """True if resolving `path` alone hits a symlink loop specifically.

    `_is_under`'s widened except tuple folds a symlink loop into the same
    `False` as an everyday containment miss for all ~11 of its callers
    uniformly - right for most of them, since a plain refusal is enough
    (Codex review, round-5 audit). `process_refile`'s own containment
    refusal was the first exception: its message already NAMES a symlink
    loop as a possible cause alongside a `..` segment or doubled slash, but
    then gives one universal remedy - "fix the files: entry by hand" - that
    is actively wrong when the entry is correct and an on-disk symlink is
    what actually needs repairing. This is the targeted re-check that call
    site uses to tell the two apart and give the right remedy for each, the
    same way `packet.py`'s `_resolve_source_files` already does for its own
    identical containment check.

    `_is_under_strict`/`_require_contained` below reuse this same primitive
    to extend that same distinction to every OTHER user-facing containment
    check in this file (issue #170 finding 2, extended - Codex review
    round-8 audit): `classify_asset`, `process_document`, `process_photo`,
    `process_photo_group`, and `attach_more` all had the identical gap -
    a symlink loop on a configured root silently became a generic "not
    under the root; file it there" refusal, which cannot be acted on when
    the file may already be exactly where it belongs and the real problem
    is a corrupted symlink.

    Detection needs `strict=True` and cannot use the module's usual
    non-strict `.resolve()` (post-merge Codex review, round-9 audit, issue
    #170 finding 2 follow-up): on Python < 3.13, pathlib's own pure-Python
    resolver detects a repeated component itself and raises `RuntimeError`
    for a loop in strict AND non-strict mode alike, which is what this
    function originally (and still) catches - but 3.13 rewrote `resolve()`
    to delegate straight to `os.path.realpath()`, and that implementation's
    NON-strict mode silently swallows any `OSError` a loop raises and
    returns a best-effort (frequently still-unresolved) path instead of
    raising anything at all. On 3.13+ a real loop therefore no longer
    raises `RuntimeError` - non-strict `.resolve()` returns cleanly, and
    this function would wrongly report "not a loop" for a genuine one
    (verified empirically on 3.14: a real on-disk loop's non-strict
    `.resolve()` returns the chain unresolved rather than raising). Only
    `strict=True` still forces the underlying loop failure to surface as an
    exception on every supported version.
    """
    try:
        path.resolve(strict=True)
        return False
    except RuntimeError:
        return True
    except FileNotFoundError:
        # `resolve(strict=True)` raises this for an ordinary missing target
        # too (nothing to do with a loop) - `os.path.realpath` maps a
        # resolvable-but-absent path to the same exception a loop's own
        # "file not found at the resolved name" case can produce, so this
        # must be checked before the broader `OSError` branch below, not
        # folded into it.
        return False
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return True
        if os.name == 'nt' and getattr(exc, 'winerror', None) == _WINDOWS_SYMLINK_LOOP_WINERROR:
            return True
        return False
    except ValueError:
        return False


def _containment_loop_error(offending: Path, root_label: str) -> ProcessError:
    """The message for a containment check that could not be verified
    because resolving the candidate path or the root itself hit a symlink
    loop - naming the loop as the thing to fix, not a genuine "elsewhere"
    answer (issue #170 finding 2, extended - Codex review round-8 audit).
    Shared by `_is_under_strict` (and, through it, `_require_contained`) so
    every call site below phrases this the same way `process_refile`'s own
    hand-written version of the same distinction already does."""
    return ProcessError(
        f'{offending.name} could not be checked against the configured '
        f'{root_label} - this looks like a symlink loop, not a misfiled '
        'asset. Find and fix (or remove) the broken symlink, then retry.'
    )


def _is_under_strict(path: Path, root: Path, *, root_label: str) -> bool:
    """Like `_is_under`, but raises `ProcessError` instead of returning
    `False` when a symlink loop - not genuine non-containment - is what
    stopped resolution (issue #170 finding 2, extended - Codex review
    round-8 audit).

    `classify_asset` calls this directly: a plain `_is_under` False there
    is not just "not verifiably contained", it feeds a fallback decision
    (stated `source_type`, then file extension) that can misfile a document
    into the photo library, or vice versa, permanently - silently treating
    "could not verify because of a broken symlink" the same as "genuinely
    elsewhere" is not safe there the way it is for `_is_under`'s other,
    purely refuse-or-continue callers.
    """
    if _is_under(path, root):
        return True
    if _resolve_hits_symlink_loop(path) or _resolve_hits_symlink_loop(root):
        raise _containment_loop_error(path, root_label)
    return False


def _require_contained(path: Path, root: Path, *, root_label: str, message: str) -> None:
    """Raise `ProcessError` unless `path` is verifiably under `root`.

    `message` is the caller's own genuine "not under root" wording - each
    call site phrases the remedy a little differently ('before processing',
    'before attaching it', 'file the whole set there', ...) - this only
    decides WHICH message is right: a symlink loop on either side raises
    `_containment_loop_error` instead (via `_is_under_strict`), since that
    is a different, unrelated failure with a different fix (issue #170
    finding 2, extended - Codex review round-8 audit).
    """
    if _is_under_strict(path, root, root_label=root_label):
        return
    raise ProcessError(message)


def classify_asset(file_path: Path, fha_config: dict, archive_root: Path,
                   *, source_type: str | None = None) -> str:
    """Return 'photo' or 'document' for an asset file (TOOLING §6).

    Read as three questions in order: where does the file already live, what
    did the human say it is, and failing both, what does it look like.

    **Where it lives wins**, because that is the one answer this tool may not
    argue with. A file under the documents root is a document even with a
    photo extension (a scanned record saved as `.jpg`) - the documents-root
    identity rule, rename plus provenance, applies to whatever was
    deliberately filed there. A file under the photos root is a photo, because
    `fha process` may never carry a file out of the photo library at all
    (SPEC §12.1); only `fha process refile` may, and only with the human's yes.

    **Then a stated `source_type`** - the human's `--type`, or a source stub's
    `source_type:` hint - for a file that is not yet in either root (the inbox
    case, which is how new material actually arrives). A stated type other
    than `photo` names a RECORD: SPEC §14's vocabulary is a vocabulary of
    records (census, vital-record, land-record, probate), and records are what
    SPEC §12 puts in the documents root, "scans, clippings, recordings,
    transcripts". A scanned census sheet is a census whether it arrives as a
    `.pdf` or a `.jpg`, so the stated type beats the extension. Before this,
    the extension decided alone and `--type census` on a `.jpg` was accepted
    and silently discarded - the sheet was filed into the family photo library
    and typed `photo` (issue #59). A flag accepted and then ignored is the
    confident-wrong-answer class this project treats as the cardinal sin, so
    the flag wins.

    A stated `photo` does NOT push a file the other way. The photos root is an
    external library another program owns (Lightroom and its like), and
    nothing but a real photograph belongs in it; a `.pdf` labelled
    `--type photo` therefore falls through to the extension test below and is
    filed as a document, with its record still typed as the human asked.

    An `intake_defaults:` rule (#294) reaches this function only as a
    stated type: each caller resolves it once, says so out loud
    (`_intake_default_type`), and passes it in as `source_type`. Looking the
    rules up here as well would apply them to files no caller announced - a
    bundle's assets, say - silently.

    "Where it lives" means filed there, not merely sitting under the root's
    folder: SPEC §12.4's own example nests the inbox inside the photos root
    (`C:/Photos/_inbox`), and a file in that inbox is new material, not part
    of the library (`_filed_under`).

    **Then the file itself:** a known photo extension is a photo, and so is
    a `.jfif` or `.jpe` that is a JPEG inside (`_lib.jpeg_filing_name`);
    everything else is a document.

    A symlink loop on either configured root is not treated as "genuinely
    not under this root" - `_is_under_strict` raises instead of falling
    through, because a silent guess here (stated `source_type`, then
    extension) could misfile a document into the photo library, or a photo
    into documents, with no way back short of `fha process refile` (issue
    #170 finding 2, extended - Codex review round-8 audit).
    """
    documents_root = resolve_path('documents', fha_config, archive_root)
    if _filed_under(file_path, documents_root, fha_config, archive_root,
                    root_label='documents root'):
        return 'document'
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    if _filed_under(file_path, photos_root, fha_config, archive_root,
                    root_label='photos root'):
        return 'photo'
    stated = str(source_type).strip().lower() if source_type else ''
    if stated and stated != _PHOTO_SOURCE_TYPE:
        return 'document'
    kind = Path(jpeg_filing_name(file_path)).suffix.lower()
    if kind in PHOTO_EXTENSIONS and kind not in JPEG_ALIAS_SUFFIXES:
        return 'photo'
    return 'document'


def _filed_under(path: Path, root: Path, fha_config: dict, archive_root: Path,
                 *, root_label: str) -> bool:
    """True when `path` is filed in the asset root `root`: under it, and not
    in an inbox that happens to sit inside it (SPEC §12.4's example puts the
    inbox at `C:/Photos/_inbox`). Raises on a symlink loop, as
    `_is_under_strict` does, rather than guessing."""
    if not _is_under_strict(path, root, root_label=root_label):
        return False
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    # An asset root inside the inbox (an odd layout) is still that root.
    if _is_under(root, inbox_root):
        return True
    return not _is_under(path, inbox_root)


def _intake_default(file_path: Path, fha_config: dict, archive_root: Path) -> tuple[str, str] | None:
    """`(source_type, pattern)` of the `intake_defaults:` rule for an inbox
    file, or None (#294).

    Matched against the file's path inside the inbox with a leading
    `inbox_triage_dirs:` folder left out first, the same rule the park path
    follows (#290): sorting `Postcards/card.tif` into `review/` while it
    waits on an answer does not change what kind of item it is, so
    `review/Postcards/card.tif` still matches `Postcards/**`. A file outside
    the inbox has no rule - its root already says what it is.
    """
    rules, _ = intake_default_rules(fha_config)
    if not rules:
        return None
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    try:
        rel = Path(file_path).resolve().relative_to(inbox_root.resolve())
    except (ValueError, OSError, RuntimeError):
        return None
    rel = inbox_park_relpath(rel, inbox_triage_dirs(fha_config)[0])
    return intake_default_for(rel.as_posix(), rules)


def _intake_default_type(file_path: Path, fha_config: dict, archive_root: Path,
                         *, dry_run: bool, shown: Path | None = None) -> str | None:
    """The `intake_defaults:` type for an inbox file, said out loud, or None.

    The caller uses it exactly as if it were `--type`, and only when no
    `--type` and no stub hint was given - both of those still win. A
    default never acts silently: the line names the rule that supplied it,
    on the dry run and the live run alike.
    """
    hit = _intake_default(file_path, fha_config, archive_root)
    if hit is None:
        return None
    stype, pattern = hit
    print(f'{"[dry-run] " if dry_run else ""}{(shown or file_path).name}: type {stype} from '
          f"intake_defaults '{pattern}' (pass --type to choose otherwise)")
    return stype


_retired_source_ids = retired_source_ids
_without_retired_sid = without_retired_sid


def _filename_has_source_id(file_path: Path) -> str | None:
    """Return the S-id already embedded in the filename, or None.

    A processed documents-root file carries `_{S-id}` in its name; re-processing
    it would mint a second ID for the same source, so the caller refuses.
    """
    m = _FILENAME_SOURCE_ID_RE.search(file_path.stem)
    return m.group(1).lower() if m else None


def _id_to_file_again(archive_root: Path, fha_config: dict, path: Path, sid: str | None,
                      make_again: bool, *, folder: Path | None = None) -> str | None:
    """`sid`, which `path` carries, when no source has it: the file's record is
    then made under that id. None when a source has it, so the file is filed.

    Only when he names the file himself (`make_again`). A batch refuses it,
    because there may be a backup of the record it had, and `_say_why_not` says
    what he can do.
    """
    if sid is None or source_id_held(archive_root, sid):
        return None
    if not make_again:
        raise _NoSourceHasItsId(sid, path, folder)
    return sid


def _say_which_id(sid: str, again: str | None, *, dry_run: bool, what: str = '') -> None:
    """The line that names the id a source gets: a new one, or one its files carry."""
    if again is None:
        print(f'[dry-run] Would mint {sid}{what}' if dry_run else f'Minted {sid}{what}')
    elif dry_run:
        print(f'[dry-run] This carries {sid} already, and no source has that id, so its record would be made '
              'under it. If it had a record before, get that back from a backup instead.')
    else:
        print(f'This carries {sid} already, and no source had that id, so its record was made under it. If it '
              'had a record before, get that back from a backup and delete the new one.')


# ── exiftool seams ────────────────────────────────────────────────────────────
#
# process.py keeps its own thin exiftool wrappers rather than importing
# photoindex's (tools never import tools - TOOLING §15). Tests monkeypatch these
# two functions to exercise the photo paths without exiftool on PATH.

# `ExiftoolUnavailableError` now lives in `_lib` with the shared keyword
# layer (#252) and is imported above under the same name, so `except
# process.ExiftoolUnavailableError` and every caller here keep working.


def _run_exiftool_read_keywords(file_path: Path) -> list[str]:
    """Return every keyword embedded in one file (all keyword fields unioned).

    Used to detect an already-embedded `SOURCE:` keyword and the P-ids a photo
    already carries. A thin seam over `_lib.read_embedded_keywords` (the ONE
    keyword reader - IPTC `Keywords`, XMP `dc:subject` and Lightroom's
    `lr:hierarchicalSubject`, #252) that tests monkeypatch. Raises
    `ExiftoolUnavailableError` (a RuntimeError) when exiftool is missing and
    plain RuntimeError for any other read failure.
    """
    if _RUN is not None:
        if _RUN.no_exiftool:
            raise ExiftoolUnavailableError(_RUN.no_exiftool)
        if (known := _RUN.recall(file_path)) is not None:
            return known
    return read_embedded_keywords(file_path, command='fha process')


def _run_exiftool_embed_source(
    file_path: Path, s_id: str | None, extra_keywords: list[str] | None = None,
    *, backup: OriginalBackup, remove_keywords: list[str] | None = None,
) -> str | None:
    """Write `SOURCE: {s_id}` (and any extra keywords) into one file.

    Goes through `_lib.write_embedded_keywords`, so the keyword lands in IPTC
    `Keywords`, XMP `dc:subject` and `lr:hierarchicalSubject` alike, in one
    exiftool call (#252) - the fields Lightroom reads, so the ID shows in the
    catalog and survives its next metadata save. Existing keywords (DATE:,
    P-ids, the human's own) are never touched. `extra_keywords` carries bare
    P-id strings written in the same call, so SOURCE: and people are atomic:
    one exiftool invocation per file, one rollback path.

    `backup` is the run's safety-copy policy (`_lib.OriginalBackup`, TOOLING
    §13f). For a photo this is the FIRST time fha touches the file, so the
    copy it takes is the photo as the camera or scanner left it; a copy that
    fails refuses the write, returned through the same per-file error string
    an exiftool failure uses, so the caller's rollback runs unchanged. The
    read-only bit is cleared first (#110).

    Returns None on success, the failure text on a per-file failure (including
    exiftool exiting 0 while reporting that it wrote nothing); raises
    `ExiftoolUnavailableError` (a RuntimeError) only when exiftool is absent.
    `s_id` None writes the extra keywords alone.
    """
    keywords = ([f'SOURCE: {s_id}'] if s_id else []) + (extra_keywords or [])
    # `remove_keywords`: another spelling of this same source's keyword the
    # file already carries (`SOURCE: S-J3Z…` in capitals), replaced in the
    # same call so the file does not end up holding the ID twice.
    return write_embedded_keywords(file_path, add=keywords, remove=remove_keywords or (),
                                   backup=backup, command='fha process')


def _carries_own_source_keyword(file_path: Path, s_id: str) -> bool:
    """True when the file already holds `SOURCE: {s_id}` in any letter case.

    IDs are matched without regard to case (SPEC §10), and a file an older
    tool keyworded says `SOURCE: S-…`. A read that fails answers False, so the
    caller writes the keyword as it always did."""
    try:
        existing = _run_exiftool_read_keywords(file_path)
    except RuntimeError:
        return False
    want = s_id.strip().lower()
    return any((m := _SOURCE_KEYWORD_RE.match(str(kw).strip()))
               and m.group(1).lower() == want for kw in existing or [])


def _run_exiftool_remove_source(
    file_path: Path, s_id: str | None, extra_keywords: list[str] | None = None,
    *, backup: OriginalBackup,
) -> str | None:
    """Remove a just-added SOURCE keyword (and any extra keywords) during rollback.

    The keyword is written before the record, because a failed exiftool write
    must abort without a dangling source record. If the later record write
    fails, this inverse restores the file's pre-run identity so the command
    stays transactional. `extra_keywords` must match what was passed to
    `_run_exiftool_embed_source`, and callers pass only values that were NOT
    there before this run: the removal takes a value out of every keyword
    field, so rolling back a P-id that predated the run would delete it.

    Same writer, same `backup` guard as the forward write - the rule is on the
    act of writing into an original, not on the caller's intention. In
    practice the copy already exists, so this costs one `exists()` check.
    """
    keywords = ([f'SOURCE: {s_id}'] if s_id else []) + (extra_keywords or [])
    return write_embedded_keywords(file_path, remove=keywords, backup=backup,
                                   command='fha process')


def _tag_photo(path: Path, sid: str | None, people: list[str], *, backup: OriginalBackup) -> str | None:
    """Write into a photo what it lacks: its source (`sid` None: it has that
    already) and these people. A photo that lacks nothing is left alone."""
    if sid is None and not people:
        return None
    return _run_exiftool_embed_source(
        path, sid, backup=backup, **({'extra_keywords': people} if people else {}))


def _untag_photo(path: Path, sid: str | None, people: list[str], *, backup: OriginalBackup) -> str | None:
    """Take out again what `_tag_photo` wrote, and nothing the photo had before."""
    if sid is None and not people:
        return None
    return _run_exiftool_remove_source(
        path, sid, backup=backup, **({'extra_keywords': people} if people else {}))


def _document_takes_keyword(path: Path) -> bool:
    """Can this documents-root file hold an embedded `SOURCE:` keyword (#252)?

    TIFF, JPEG, PNG and PDF can. A recording, a text transcript or a Word file
    cannot, and is skipped without a word - its filename and record carry the
    identity, as they always did.
    """
    return path.suffix.lower() in EMBEDDED_KEYWORD_DOCUMENT_SUFFIXES


def _embed_document_keyword(
    path: Path, sid: str, *, backup: OriginalBackup,
    retired: frozenset[str] = frozenset(),
) -> tuple[str | None, Path | None]:
    """Write `SOURCE: {sid}` into a documents-root file.

    Returns `(warning, undo_copy)`: `(None, copy)` when the keyword went in,
    `(text, None)` when it did not.

    The third identity carrier for a document (SPEC §14: filename, inventory,
    embedded keyword where supported). It is a backup for the other two, not
    the only one - the file was just renamed to end in `_{sid}` and the record
    lists it - so unlike a photo, a document whose keyword cannot be written
    (exiftool not installed, a password-protected PDF exiftool cannot update,
    a safety copy that was refused) is still processed. The caller prints the
    returned warning, which says what happened and that nothing is lost.

    `undo_copy` is the file's bytes exactly as they were before the write,
    taken first (#253 review): removing a keyword again does not give a PDF
    its old bytes back - exiftool edits a PDF by appending an update - so a
    rollback puts this copy back instead (`_document_keyword_undo`) and the
    original is byte-for-byte what it was. A copy that cannot be made skips
    the keyword rather than write without a way back. The caller deletes the
    copy once the run has succeeded (`_discard_undo_copies`).
    """
    try:
        undo_copy = _take_undo_copy(path)
    except OSError as e:
        return (f'WARNING: {path.name} was filed without its SOURCE: {sid} keyword inside '
                f'it (no undo copy could be made first: {e}). Nothing is lost - its '
                'filename and its source record still tie it to the source.'), None
    missing_exiftool = False
    try:
        existing = _run_exiftool_read_keywords(path)
    except RuntimeError:
        existing = []
    canonical = f'SOURCE: {sid}'
    # Spelling variants of this source's keyword, and the keyword of an S-id
    # this source retired in a merge (#300), give way to the canonical one.
    own = {sid.lower(), *retired}
    variants = [kw for kw in existing if kw != canonical
                and (m := _SOURCE_KEYWORD_RE.match(kw.strip()))
                and m.group(1).lower() in own]
    try:
        err = _run_exiftool_embed_source(
            path, sid, backup=backup, **({'remove_keywords': variants} if variants else {}))
    except ExiftoolUnavailableError:
        err, missing_exiftool = 'exiftool is not installed on this computer', True
    except OSError as e:
        err = f'exiftool could not be started: {e}'
    if err is None:
        return None, undo_copy
    _restore_undo_copy(undo_copy, path)
    return (f'WARNING: {path.name} was filed without its SOURCE: {sid} keyword inside '
            f'it ({err}). Nothing is lost - its filename and its source record still '
            'tie it to the source; the keyword is only a spare copy of that link.'
            + (f' Install exiftool (`{_fha("doctor")}` checks for it) and the scans you file '
               'after that will carry it.' if missing_exiftool else '')), None


def _source_lists_a_photo(archive_root: Path, sid: str) -> bool:
    """Does the source record for `sid` list a photos-root file?"""
    record = find_source_record_path(archive_root, sid)
    if record is None:
        return False
    try:
        files = (read_record(record).get('meta') or {}).get('files') or []
    except Exception:
        return False
    return any(str(e.get('file', '') if isinstance(e, dict) else e)
               .replace('\\', '/').split('/', 1)[0] == _PHOTO_DIR for e in files)


_take_undo_copy = take_undo_copy
_restore_undo_copy = restore_undo_copy
_discard_undo_copies = discard_undo_copies


def _document_source_keyword(path: Path) -> str | None:
    """The S-id a documents-root file already carries INSIDE it, or None.

    The embedded keyword exists for exactly the day a sync tool or an export
    renames a processed scan: its filename no longer ends in `_{S-id}`, and
    without this check `fha process` would take it for a new file and mint
    it a second ID. Best-effort by design - a document's keyword is a spare
    copy of its identity, so a machine without exiftool, or a file exiftool
    cannot read, simply skips the check rather than blocking the filing.
    """
    if not _document_takes_keyword(path):
        return None
    try:
        return _read_source_keyword(path)
    except RuntimeError:
        return None


def _refuse_half_written(*paths: Path) -> None:
    """Refuse, before anything moves, a photo or document an earlier change left
    half written (`_lib.half_written`). The file beside it may be the only whole
    one, and a move would part the two. That file itself is no page of anything."""
    for path in paths:
        photo = photo_of_exiftool_tmp(path)
        if why := leftover_words(photo) if photo else half_written(path):
            raise ProcessError(why)


def _refuse_if_document_belongs_elsewhere(path: Path, sid: str | None, *, role: str) -> None:
    """Refuse before any rename or write if a document file that is about
    to receive a `SOURCE:` keyword already carries a DIFFERENT source's.

    The one embedded-identity preflight every documents-root write path runs
    (#253 review sweep): the primary's own check is in `process_document`;
    this covers the companions processed with it - the `-back` scan pulled in
    automatically, `--more`, a bundle's documents and a refile out of the
    documents root - so no file is ever given a second source. `sid` None
    means "no source minted yet": any embedded ID refuses. So does a file an
    earlier change left half written.
    """
    _refuse_half_written(path)
    embedded = _document_source_keyword(path)
    if embedded is None or (sid is not None and embedded == sid.lower()):
        return
    shown = fmt_id_display(embedded)
    raise ProcessError(
        f'{path.name} ({role}) already carries SOURCE: {shown} inside the file, so it '
        'belongs to that source - another program has probably changed its name. '
        'Filing it here would give one file two sources. Run '
        f'`{_fha(f"find {shown}")}` to see the record it belongs to. Nothing was changed.')


def _listing_where_they_lie(archive_root: Path, fha_config: dict, paths: Iterable[Path]) -> dict:
    """`_who_lists`, by path as listed, for those of `paths` that lie in the
    documents folder or the photo library. What waits in the inbox is on no record."""
    aliases = [alias for path in paths if (alias := _listed_as(archive_root, fha_config, path)) is not None]
    return _who_lists(archive_root, aliases) if aliases else {}


def _listed_as(archive_root: Path, fha_config: dict, path: Path) -> str | None:
    """How a record lists a file that lies in the archive, or None for one that waits in the inbox."""
    if _is_under(path, resolve_path('inbox', fha_config, archive_root)):
        return None
    return next((path_to_alias(path, root, fha_config, archive_root) for root in ('documents', _PHOTO_DIR)
                 if _is_under(path, resolve_path(root, fha_config, archive_root))), None)


def _records_of(archive_root: Path, fha_config: dict, path: Path, listing: dict) -> list[str]:
    """The records that list this very file."""
    return [_rel(record, archive_root)
            for record, spelled in listing.get(_listed_as(archive_root, fha_config, path), ())
            if any(not _is_another_file(resolve_path(s, fha_config, archive_root), path) for s in spelled or ())]


def _why_on_record(archive_root: Path, fha_config: dict, paths: list[Path], listing: dict) -> str | None:
    """Why these are not filed: a record lists one of them already, by hand it
    may be, so that nothing in the file or its name says so. A name that
    carries an id is judged by that id (`_id_to_file_again`)."""
    records = {path: _records_of(archive_root, fha_config, path, listing) for path in paths
               if _filename_has_source_id(path) is None}
    listed = next((path for path in records if records[path]), None)
    if listed is None:
        return None
    rest = [path.name for path in paths if not records.get(path)]
    return (f'{_typed_path(listed, fha_config, archive_root)} has a source already: '
            f'it is listed in {" and ".join(records[listed])}. Filing it would make a second source of it. '
            'Nothing was changed.'
            + (f' To add {" and ".join(rest)} to that source, attach {"it" if len(rest) == 1 else "them"} '
               'with --more.' if rest else ''))


def _refuse_listed_back(archive_root: Path, fha_config: dict, front: Path, back: Path, listing: dict) -> None:
    """Refuse to take a back out of the documents folder when a record lists it.

    The other record would point at nothing once the back is renamed. A record
    typed by hand can list a file that carries no id, in its name or inside it,
    so the records are asked as well (`listing`, from `_listing_where_they_lie`)."""
    alias = path_to_alias(back, 'documents', fha_config, archive_root)
    if listing.get(alias):
        raise ProcessError(
            f'{alias} looks like the back of {front.name}, but a record lists it already and would lose it. '
            f'To file {front.name} without it, give {front.name} another name first, then file it under '
            'that name. Nothing was changed.')


def _document_keyword_undo(path: Path, undo_copy: Path):
    """An undo step that puts a document back to its exact pre-keyword bytes.

    Byte-for-byte, not "remove the keyword again": exiftool appends an update
    to a PDF rather than rewriting it, so a removal leaves the PDF changed, and
    a document that already carried this same source's keyword keeps it.
    Raises on failure (naming where the original bytes are) so `_run_undo`
    reports it instead of claiming a clean rollback.
    """
    def _undo() -> None:
        try:
            _restore_undo_copy(undo_copy, path)
        except OSError as e:
            raise RuntimeError(f'{e}; its original bytes are kept at {undo_copy}') from e
    return _undo


def _open_backup(
    archive_root: Path, fha_config: dict, backup: OriginalBackup | None,
    files: list[Path] | None = None,
) -> OriginalBackup:
    """The run's safety-copy policy, announced once and reported (TOOLING §13f).

    `fha process` is print-based rather than Result-based, so the notices go
    straight to the terminal here: the warning to stderr with the other
    warnings, the "N originals copied" line to stdout with the rest of the
    run's report. An operation called as part of a larger run (a triage folder
    processing group after group) is handed the outer run's object so the
    "no safety copies" warning is said once, not once per group. `files` are
    the files about to be written to, so a warning names documents when the
    run writes to documents (PR #287); without them it speaks of photos. With
    an empty list nothing is written to, and nothing is said.
    """
    if backup is None:
        backup = _RUN.backup if _RUN is not None else OriginalBackup(archive_root, fha_config)
    if files is None or files:
        backup.announce(files)
        _flush_backup_messages(backup)
    return backup


def _flush_backup_messages(backup: OriginalBackup, *, wait: bool = True) -> None:
    """Print any safety-copy notices not yet reported. An item of a batch
    leaves them (`wait`): the batch says them once, for all its items."""
    if wait and _RUN is not None:
        return
    for level, text in backup.drain_messages():
        print(text, file=(sys.stderr if level == 'warning' else sys.stdout))


def _read_source_keyword(file_path: Path) -> str | None:
    """Return the FIRST S-id embedded in a photo's `SOURCE:` keyword(s), or None.

    A photo should carry exactly one, but a hand-edited or corrupted
    Keywords/Subject field can carry more than one (e.g. a different value in
    each field) - a caller that must notice every embedded value, not just
    the first, uses `_read_all_source_keywords` instead (the refile identity
    check: a second, conflicting value must refuse the move even when the
    FIRST value matches the expected source - #163 audit finding).
    """
    matches = _read_all_source_keywords(file_path)
    return matches[0] if matches else None


def _read_all_source_keywords(file_path: Path) -> list[str]:
    """Return every distinct S-id embedded in a photo's `SOURCE:` keyword(s).

    Order-preserving, deduplicated, lowercased. See `_read_source_keyword`
    for why this exists as a sibling rather than a changed return shape:
    every other caller wants "the" S-id an asset carries and is unaffected by
    a conflicting second value, so their contract (str | None) is untouched.
    """
    out: list[str] = []
    for kw in _run_exiftool_read_keywords(file_path):
        m = _SOURCE_KEYWORD_RE.match(kw.strip())
        if m:
            sid = m.group(1).lower()
            if sid not in out:
                out.append(sid)
    return out


# ── Record scaffolding ────────────────────────────────────────────────────────

# Thin alias: the quoting rule itself lives in `_lib.yaml_inline` (shared by
# every surgical claim/frontmatter writer - see its docstring for the why).
# Kept as a module-level name here so existing call sites in this file (and
# any test importing `process._yaml_inline`) do not need to change.
_yaml_inline = yaml_inline


def _render_scaffold_file_entry(entry: dict) -> list[str]:
    """Render one `files:` inventory item as block-style YAML lines.

    `entry` keys: `file` (alias path, required), and the optional `role`,
    `copy`, `is_primary` (bool), and `original_filename`. The field order -
    file, role, copy, is_primary, original_filename - is fixed (SPEC §14) so a
    single-photo record (file/is_primary), a renamed document
    (file/is_primary/original_filename), and a grouped variation member (which
    may carry all of them) all read consistently. `role:` says what the file
    IS and is left out when there is nothing to say; `is_primary: true` alone
    marks the main file, so the old `role: primary` is never written.
    """
    lines = [f'  - file: {_yaml_inline(entry["file"])}']
    role = entry.get('role')
    if role and str(role).strip().lower() != 'primary':
        lines.append(f'    role: {_yaml_inline(role)}')
    if entry.get('copy'):
        lines.append(f'    copy: {_yaml_inline(entry["copy"])}')
    if entry.get('is_primary'):
        lines.append('    is_primary: true')
    if entry.get('original_filename'):
        lines.append(f'    original_filename: {_yaml_inline(entry["original_filename"])}')
    return lines


def _scaffold_text(
    s_id: str,
    title: str,
    source_type: str,
    file_entries: list[dict],
    *,
    notes_body: str | None,
    restricted: bool | str | None = None,
    citation: str | None = None,
    repository: str | None = None,
    newspaper: str | None = None,
    source_date: str | None = None,
    provenance: str | None = None,
    external_links: list[dict] | None = None,
    people: list[str] | None = None,
    stem: str | None = None,
    source_class: str | None = None,
    people_names: dict[str, str] | None = None,
    physical_location: str | dict | None = None,
    links: LinkWriter | None = None,
    needs_info: str | None = None,
) -> str:
    """Render a §14 source record as text, ready to write.

    Built by hand (not yaml.safe_dump) so the field order matches the SPEC §14
    template a human reads, and so the `## Claims` fenced block is emitted
    verbatim - `read_record` requires the literal ```yaml fence under the
    heading, and an empty body parses to an empty claims list. The inventory
    lists every file the source covers: a single document or photo is one
    entry; a variation group or dissolved bundle is many, with the primary
    carrying `is_primary: true` and each renamed document carrying its
    `original_filename` provenance. `file_entries` is empty for a TOOLING §13b
    "pointer-only" source (no asset, `external_links` only), in which case the
    `files:` block is omitted rather than written empty.

    `restricted`/`citation`/`repository`/`newspaper`/`source_date`/`provenance`/
    `external_links`/`source_class` are §14 fields a source-stub sidecar may
    hint (or, for `restricted`, that a `dna` source_type always forces) -
    without passing them through, capture-written metadata in the stub would
    be silently dropped when the stub is consumed. `source_class` is honoured
    only as one of original | derivative | authored (anything else falls back
    to the default below), and a proof-argument is always authored.

    `physical_location` is who keeps the paper original of a scan (SPEC
    A.6), written as `{holder, as_of}`: a name gets this month as `as_of`,
    and what he wrote in full is kept.

    `needs_info` is why the item still needs its details (`_sidecar_needs_info`):
    the record is marked with it, so `fha lint` and `fha report` keep listing
    the source until he has described it.

    `people` is a validated list of P-ids from `--people`; they land in the
    record's `people:` field (each a file-name link when fha.yaml says
    `links: obsidian`, through `links`) so `fha index` indexes the photo-to-person link
    and `fha find --related P-xxx` surfaces the photo source without requiring
    any face-region placement (the "photos, no photo manager" path, TOOLING §FAQ).

    `aliases:` ships from birth carrying the canonical S-id, first in the list
    as SPEC §14 shows it, so lint W111 has nothing to report. A `stem` (a human tag
    the source was known by before it had an ID - the inbox basename or a notes
    hint) is preserved as a second alias so old `[[stem]]` references keep
    resolving after processing.

    The body opens with `_lib.SOURCE_PURPOSE_BLOCK` (SPEC §16a, #75) - the
    same visible "who writes this" blockquote every scaffolded record gets,
    right after the frontmatter and before `## Claims`.
    """
    aliases = [s_id]
    if stem:
        stem_alias = _slugify(stem)
        if stem_alias and stem_alias != s_id.lower():
            aliases.append(stem_alias)
    lines = [
        '---',
        f'id: {s_id}',
        f'aliases: [{", ".join(aliases)}]',
        f'title: {_yaml_inline(title)}',
        f'source_type: {source_type}',
    ]
    if source_date:
        lines.append(f'source_date: {_yaml_inline(source_date)}')
    # Proof-argument sources are authored conclusions, not captured originals
    # (SPEC §14: source_class: authored, filed under sources/proofs/). Anything
    # else takes the stub's hint when it is a real class (a capture that knew
    # its record is an index entry says derivative), else original.
    hinted_class = str(source_class or '').strip().lower()
    if source_type == 'proof-argument':
        record_class = 'authored'
    elif hinted_class in SOURCE_CLASS_VALUES:
        record_class = hinted_class
    else:
        record_class = 'original'
    lines.append(f'source_class: {record_class}')
    lines.append(f'repository: {_yaml_inline(repository) if repository else "unknown"}')
    if newspaper:
        lines.append(f'newspaper: {_yaml_inline(newspaper)}')
    lines.append('citation: >')
    citation_text = citation if citation else title
    lines += [f'  {line}' for line in (citation_text.splitlines() or [''])]
    if people:
        # Names beside the IDs (SPEC §14): `"[[p-…|Name]]"`, so the record
        # says who is in it without the tools; a person with no name on
        # record is written as the bare ID rather than a guess.
        lines += link_list_lines('people', people, people_names, links=links)
    else:
        lines.append('people: []')
    mark = _restricted_type_of(restricted) or ('plain' if source_type == 'dna' else None)    # DNA always is (E017)
    if mark:
        lines.append(f'restricted: {"true" if mark == "plain" else _yaml_inline(str(restricted).strip())}')
    if provenance:
        lines.append(f'provenance: {_yaml_inline(provenance)}')
    if external_links:
        lines.append('external_links:')
        for link in external_links:
            url = link.get('url') if isinstance(link, dict) else str(link)
            if not url:
                continue
            lines.append(f'  - url: {_yaml_inline(str(url))}')
            accessed = link.get('accessed') if isinstance(link, dict) else None
            if accessed:
                lines.append(f'    accessed: {_yaml_inline(str(accessed))}')
    if physical_location:
        kept = physical_location if isinstance(physical_location, dict) else {'holder': physical_location}
        lines.append('physical_location:')
        lines += [f'  {key}: {_yaml_inline(value)}'
                  for key, value in {**kept, 'as_of': kept.get('as_of') or _today()[:7]}.items()]
    if file_entries:
        lines.append('files:')
        for entry in file_entries:
            lines += _render_scaffold_file_entry(entry)
    if needs_info:
        lines += ['needs_info: true', f'needs_info_reason: {_yaml_inline(needs_info)}']
    lines += [
        f'created: {_today()}',
        '---',
        '',
        SOURCE_PURPOSE_BLOCK,
        '',
        '## Claims',
        '```yaml',
        '```',
        '',
        '## Notes',
    ]
    if notes_body:
        lines.append(notes_body.rstrip())
    else:
        lines.append(SOURCE_NOTES_PLACEHOLDER)
    lines.append('')
    return '\n'.join(lines)


def _write_new_record(record_path: Path, text: str) -> None:
    """Whole, or not at all: a record cut off half way would pass for the
    record of its files, and nothing would name them any more."""
    record_path.parent.mkdir(parents=True, exist_ok=True)
    write_text_exact_atomic(record_path, text.replace('\n', os.linesep))


def _find_record_for_sid(archive_root: Path, s_id: str) -> Path | None:
    """Locate the scaffolded source record carrying `s_id`, or None.

    Globs sources/ for `*_{S-id}.md`. The filename is the durable carrier for
    source *records* (unlike photo asset files), so a filename glob is reliable
    here even though it never is for photos.
    """
    sources_dir = archive_root / 'sources'
    if not sources_dir.is_dir():
        return None
    # Match the S-id case-insensitively: today's filenames carry the lowercase
    # form ('…_s-xxxx.md'), an older tool's the capital prefix ('…_S-xxxx.md'),
    # a caller may pass either casing, and only the 10-char body is identity.
    sid_norm = s_id.lower()
    for p in sources_dir.rglob('*.md'):
        m = _FILENAME_SOURCE_ID_RE.search(p.stem)
        if m and m.group(1).lower() == sid_norm:
            return p
    return None


def _render_file_entry(item: dict) -> list[str]:
    """Delegates to the shared `_lib.render_file_entry` (moved there so
    `fha source extract` appends its derived-artifact entry through the same
    single renderer; kept as a thin alias for existing call sites/tests)."""
    from _lib import render_file_entry
    return render_file_entry(item)


def _append_file_entry(record_text: str, entry_lines: list[str], key: str = 'files') -> str:
    """Delegates to the shared `_lib.append_file_entry_to_record` (moved
    there for `fha source extract`; thin alias for existing call sites)."""
    from _lib import append_file_entry_to_record
    return append_file_entry_to_record(record_text, entry_lines, key)


# ── Source-stub sidecar (*.notes.md) ──────────────────────────────────────────

def _find_sidecar(file_path: Path) -> Path | None:
    """Return the `{stem}.notes.md` sidecar beside an asset, if it exists.

    A lone sidecar (SPEC §12.1) is a hand- or capture-written stub paired with a
    single asset by basename: `photo.jpg` ↔ `photo.notes.md`. Bundle folders
    (multiple files + one notes.md) are process_bundle's, not handled here.
    """
    sidecar = file_path.with_name(file_path.stem + '.notes.md')
    return sidecar if sidecar.is_file() else None


def _notes_say_something(notes: Path, file_path: Path, source_type: str | None = None) -> bool:
    """Whether a file's notes hold more than `fha capture` writes beside a scan
    dropped in with nothing else: its file name as the title, `photo` or `other`
    as its type, and the mark, with its reason, that its details are still to
    come. The type of the record the file joins (`source_type`) adds nothing
    either. Notes that cannot be read do say something."""
    def as_file_name(words: str) -> str:
        # As `capture._slugify` names the copy: `Grandma's letter back` is
        # grandma-s-letter-back.jpg, and an accented letter is a hyphen too.
        return re.sub(r'[^a-z0-9]+', '-', words.lower()).strip('-')

    try:
        meta, body = _read_sidecar(notes)
    except ProcessError:
        return True
    title = str(meta.get('title') or file_path.stem)
    return (body not in ('', BARE_FILE_BODY)
            or bool(meta.keys() - {'title', 'source_type', 'original_filename', 'needs_info', 'needs_info_reason'})
            or (meta.get('needs_info_reason') or NEEDS_INFO_BARE) not in (NEEDS_INFO_BARE, NEEDS_INFO_NO_TITLE)
            or (meta.get('source_type') or 'photo') not in ('photo', 'other', source_type)
            or (_title_from_name(title) != _title_from_name(file_path.stem)
                and as_file_name(title) != as_file_name(file_path.stem)))


_SAYS_NOTHING = 'nothing in it but the file name'         # of notes that go with their file, unread


def _is_sidecar_path(file_path: Path) -> bool:
    """True when `file_path` is a source-stub sidecar (`{stem}.notes.md`)."""
    return file_path.name.lower().endswith('.notes.md')


def _may_have_a_back(file_path: Path) -> bool:
    """Whether a file's name says it is a plain scan or a front, whose back may
    lie beside it: no print B, no crop, no restored copy."""
    parsed = parse_media_filename(file_path.stem)
    return (parsed.variant_id is None and parsed.part_kind in ('none', 'front')
            and not parsed.is_crop and not parsed.is_restored)


def _find_back_sibling(file_path: Path, source_type: str | None = None) -> Path | None:
    """Return the unambiguous `{base_id}-back`/`_back` sibling beside a plain
    scan or a `{base_id}-front`, if one exists on disk - or None (#113).

    A trailing copy letter ('portrait_1880b') names a SEPARATE print of the
    same picture (TOOLING §6) - never a back, and never auto-attached here;
    which member of a set is "the" primary is exactly the judgment call the
    photo variation-set prompt exists for (`_process_variation_set`). An
    explicit `-back`/`_back` suffix is different in kind: it names no other
    physical item, so there is no ambiguity to ask a human about, and no
    prompt-driven grouping flow watches for it when `file_path` is a
    DOCUMENT (`process_document` has no sibling awareness at all otherwise).
    Left unattached, a document's back scan - often the only surviving
    caption or provenance note - simply sits on disk, unrecorded and
    unmentioned, until someone happens to notice a name that no longer has a
    record (#113's actual reported case).

    Restricted to `file_path` itself being a PLAIN scan (no variant letter,
    no recognised part-kind, no crop) - the same "plain" test
    `select_variation_primary` uses for its default pick - so processing a
    copy-letter print or a crop on its own never reaches for a shared back
    scan that conceptually belongs with the group's primary, not with it.
    A front is the one other: the back of `letter-front.jpg` is
    `letter-back.jpg`, unless a plain `letter.jpg` beside them is the primary.

    Finds the sibling by SCANNING the directory and parsing every candidate's
    stem with `parse_media_filename` - the same parser this codebase's own
    filename grammar and photo-variation grouping already use - rather than
    constructing one or two hardcoded lowercase `{stem}-back`/`{stem}_back`
    candidate paths and probing each with `.is_file()`. Two gaps that shape
    missed on a real filesystem: an explicitly-named sibling in a DIFFERENT
    case (`record-BACK.PDF`, on a case-sensitive filesystem where a lowercase
    guess simply does not match), and a back scan saved with a DIFFERENT
    extension than the primary (`record.jpg` primary, `record-back.jpeg`
    scan). Both parse to `part_kind == 'back'` with the same `base_id` as the
    primary, so the scan finds them; the two-candidate-path guess could not.
    Requires EXACTLY ONE match (case-insensitive `base_id` compare). A
    genuine zero-match is unambiguous - returns None, nothing to attach - but
    TWO OR MORE candidates is a real ambiguity this function does not resolve
    on its own, and it RAISES rather than silently picking one (#145 finding
    4). Before this, "nothing found" and "found several, pick one for me"
    both returned the very same None, so the caller silently processed the
    primary alone and left EVERY candidate back scan unattached with no
    warning at all: document intake renames the primary at the same moment
    (removing the obvious naming link back to any candidate), and `fha
    doctor`'s orphaned-back-photo check explicitly excludes document-root
    entries (TOOLING §3a), so nothing downstream ever catches it either. Both
    call sites - `process_document`'s own same-folder fallback, and
    `_run_process`'s inbox-aware discovery, which runs before the primary is
    even relocated - already execute inside a ProcessError-handling context,
    so raising here reaches the human refusal the same way every other
    "found more than one, won't guess" case in this module does
    (`_companion_for_sidecar`'s multiple-companion-asset refusal is the twin
    case for a source-stub sidecar).

    A back whose own notes say something is refused too, since the one record
    would lose them. `source_type` is the type the record gets, when an option
    or a rule says it; else the front's notes do.
    """
    if not _may_have_a_back(file_path):
        return None
    parsed = parse_media_filename(file_path.stem)
    base_id = parsed.base_id.lower()
    try:
        siblings = list(file_path.parent.iterdir())
    except OSError:
        return None
    matches = []
    for candidate in siblings:
        # Only an image or a PDF can be a scanned back: a note another
        # program wrote beside the scan (`x-back.md`, `x-back.xmp`) is not
        # one, and must neither make the real back look ambiguous nor be
        # filed as the back itself (#276; doctor's `_find_back_on_disk`
        # asks the same shared question).
        if not candidate.is_file() or not is_back_scan_candidate(candidate):
            continue
        candidate_parsed = parse_media_filename(candidate.stem)
        if candidate_parsed.part_kind not in ('back', 'none'):
            continue
        # The back of print B ('x-01400b-back') is not the back of this
        # print, and a crop of the back is a detail of it, not a second back.
        # Neither may make the real back look ambiguous (#200, #209 audit;
        # doctor's `_find_back_on_disk` applies the same rule).
        # A restored copy of the back is a version of it, never the back.
        if (candidate_parsed.variant_id is not None or candidate_parsed.is_crop
                or candidate_parsed.is_restored):
            continue
        if candidate_parsed.base_id.lower() != base_id:
            continue
        if candidate_parsed.part_kind == 'back':
            matches.append(candidate)
        elif parsed.part_kind == 'front':
            return None
    if len(matches) > 1:
        names = ', '.join(sorted(m.name for m in matches))
        raise _BackNotJoined(
            f'{file_path.name} has more than one possible back scan beside it: '
            f'{names} - which one is "the" back cannot be guessed. Rename or move '
            'aside all but the intended one, then re-run.', matches)
    if matches and (notes := _find_sidecar(matches[0])) is not None and _notes_say_something(
            notes, matches[0], source_type or _sidecar_hinted_source_type(_find_sidecar(file_path))):
        raise _BackNotJoined(
            f'{matches[0].name} has notes of its own, which the record of {file_path.name} would '
            f'lose. Copy what they say into {file_path.stem}.notes.md, delete {notes.name}, and run this '
            f'again. Or file {matches[0].name} by itself first, as a source of its own.', matches)
    return matches[0] if matches else None


def _new_names_with_its_back(front: Path) -> str:
    """What a refusal that asks for another name adds when a back waits beside
    this front: renamed by itself, the front would leave its back behind."""
    try:
        back = _find_back_sibling(front)
    except ProcessError:
        return ''
    if back is None:
        return ''
    parsed = parse_media_filename(front.stem)
    name = f'{parsed.base_id}-2'
    side = '-front' if parsed.part_kind == 'front' else ''
    return (f' {back.name} is its back, so give both the same new beginning, such as '
            f'{name}{side}{front.suffix} and {name}-back{back.suffix}.')


def _companion_for_sidecar(sidecar: Path) -> Path | None:
    """Return the single same-stem asset paired with a source-stub sidecar.

    TOOLING §6 documents the convenient entrypoint `fha process sample.notes.md`.
    The sidecar is not the original; it is the notes wrapper around exactly one
    companion asset named `sample.*`. Refusing none-or-many matches prevents the
    tool from minting a source for the wrong file.

    Returns None, rather than raising, when the stub explicitly flags
    `asset_elsewhere: true` - TOOLING §13b case (c), the "pointer-only" source
    (no asset, citation + `external_links` only, flagged for later retrieval).
    Any other no-companion case still refuses: an unflagged missing asset is
    far more likely a mistake than a deliberate pointer-only capture.
    """
    stem = sidecar.name[:-len('.notes.md')]
    candidates = [
        p for p in sidecar.parent.iterdir()
        if p.is_file() and p.name != sidecar.name and p.stem == stem
    ]
    if not candidates:
        meta, _ = _read_sidecar(sidecar)
        if _sidecar_flag(meta, 'asset_elsewhere'):
            return None
        raise ProcessError(f'no companion asset found for source stub {sidecar.name}')
    if len(candidates) > 1:
        names = ', '.join(sorted(p.name for p in candidates))
        raise ProcessError(
            f'source stub {sidecar.name} has multiple companion assets: {names}. '
            'Process the intended asset directly.'
        )
    return candidates[0]


def _sidecar_hinted_source_type(sidecar: Path | None) -> str | None:
    """The `source_type:` hint a stub sidecar carries, or None.

    A best-effort peek: a sidecar that fails to parse returns None here
    rather than raising, because every call site either has its own explicit
    `--type` to fall back on or re-reads the sidecar itself downstream (where
    the real ProcessError surfaces with the full context). Factored out so
    the CLI's inbox-relocation classification (`_run_process`, #113's
    back-sibling fix) and `_relocate_from_inbox`'s own internal classification
    read the SAME hint the SAME way - two independent re-implementations of
    "peek at source_type:" is exactly how they used to drift (one honoring
    the hint, the other silently falling back to the raw --type/extension).
    """
    if sidecar is None:
        return None
    try:
        sidecar_meta, _ = _read_sidecar(sidecar)
    except ProcessError:
        return None  # downstream re-parse will raise the real error
    hinted = sidecar_meta.get('source_type')
    return str(hinted) if hinted else None


def _stated_type(path: Path, source_type: str | None, fha_config: dict, archive_root: Path) -> str | None:
    """The type this file, or folder with a notes.md, is filed under as far as
    anyone said: he typed it, its notes give it, or a rule for its inbox folder."""
    notes = path / 'notes.md' if path.is_dir() else _find_sidecar(path)
    rule = _intake_default(notes if path.is_dir() else path, fha_config, archive_root)
    return source_type or _sidecar_hinted_source_type(notes) or (rule[0] if rule else None)


class _InboxRelocation:
    """A finished inbox relocation: its undo, and the line that reports it.

    Calling the object undoes the relocation (the no-arg `undo()` every
    caller already invokes on a refusal). `report()` prints the "The original X is kept at
    ...; the copy filed above is ..." line, and the caller calls it only once the
    whole command has succeeded (#277). The relocation runs first, before
    the checks that can still refuse, so a line printed at that moment was
    a promise the run could not keep: a refused run put everything back,
    but the last word on screen said the item was filed.
    """

    def __init__(self, undo, filed_line: str) -> None:
        self._undo = undo
        self.filed_line = filed_line

    def __call__(self) -> None:
        self._undo()

    def report(self) -> None:
        print(self.filed_line)


def _report_relocations(*relocations) -> None:
    """Print the "original is kept at" line of each relocation that happened (#277)."""
    for relocation in relocations:
        if relocation is not None:
            relocation.report()


def _relocate_from_inbox(
    archive_root: Path,
    fha_config: dict,
    file_path: Path,
    sidecar: Path | None,
    *,
    source_type: str | None = None,
    dry_run: bool,
    name_if_taken: str | None = None,
    kind: str | None = None,
    photo_dest_dir: Path | None = None,
    with_dest: Callable[[], str] | None = None,
    taken_hint: str | None = None,
) -> tuple[Path, Path | None, _InboxRelocation | None]:
    """File a COPY of an inbox-staged asset (+ sidecar) into its documents/
    photos root, and park the original(s) in `inbox/processed/` rather than
    deleting them.

    `kind` ('photo' or 'document') is the caller's own answer to which root
    the file belongs in, when the caller knows more than the file does:
    `--more` joining a source whose primary is in the documents root files
    its page there too, whatever its extension (#274). Without it the file
    is classified here (`classify_asset`).

    `photo_dest_dir` is the folder of the photo library a photo is filed
    into, from `--dest` on a first filing (#275), already checked by
    `_validate_dest_subpath`. Without it a photo is filed into the library's
    filing folder (`_photo_filing_folder`: `_from-archive` unless fha.yaml
    names another), and the output names that folder on the live run as
    well as the dry run.
    `with_dest` gives the whole command that files the item into another
    folder. Only the path that takes `--dest` passes it, so the output and the
    name-taken refusal point at `--dest` there and nowhere it would be
    refused. `taken_hint` is the fix `--more` offers instead when a photo's
    name is already taken where it is going (a copy letter).

    `name_if_taken` is the name a photo is filed under when its own name is
    already taken in the photo library - `--more` attaching another print of
    a filed photo that arrives under the same name, as a second download of
    a shared Ancestry photo does (PR #258 round 5). It is the name the copy
    enters the photo library with; nothing already there is renamed, and the
    original in the inbox keeps its name.

    A JPEG saved as `.jfif` or `.jpe` is filed under the same name ending in
    `.jpg` (`_lib.jpeg_filing_name`), so photo programs and the photo catalog
    see it. Only the copy is named so; the parked original keeps its name,
    and the caller records it (`_name_before_filing`).

    `fha capture --asset` (and a hand-dropped file) stage in `inbox/`, but
    `process_document`/`process_photo` require the asset already under the
    configured root - that's the whole point of an inbox: every fha process
    entrypoint should know how to file something out of it rather than making
    the user move it by hand first. A no-op (returns the inputs unchanged, undo
    `None`) when `file_path` isn't under the resolved inbox root.

    Before #109 this was a flat `Path.rename` (same filename, no rename) into
    documents/ or photos/, which left nothing behind in `inbox/` to audit
    afterward - processing "several hundred files" (the filed issue's own
    case) gave the archive's owner no before-and-after view without digging
    through git history. Now the destination gets a byte-for-byte COPY
    (`shutil.copy2`, so timestamps/metadata survive too) under the SAME
    filename `process_document`/`process_photo` expect (`process_document`
    mints its own `{slug}_{S-id}` rename afterward; photos are never renamed
    at all) - and the ORIGINAL is then MOVED, never copied again, to
    `inbox/processed/<the relative path it had inside inbox/>`, preserving
    whatever subfolder structure it was staged under - less a leading
    `inbox_triage_dirs:` folder, a holding stage rather than a place (#290). This mirrors `fha
    capture --ingest`'s own park-don't-delete precedent for `.ingested/`:
    deletion is the human's call, made after a look, not a side effect of
    processing. The copy step reads `file_path`/`sidecar` exactly once; the
    move step never re-reads their bytes at all.

    On `dry_run` nothing is touched and not-yet-existing destination paths are
    returned (including the `inbox/processed/` one, named but not created) so
    the caller's own preview can still report the full plan. Those returned
    paths name where things WOULD land, not where the bytes are: any
    dry-run read (embedded keywords, sidecar discovery, variation grouping)
    must keep using the pre-move path, which the caller threads through as
    `real_path`/`real_paths`.

    A collision at EITHER destination - the documents/photos root, or the
    `inbox/processed/` park spot (e.g. a same-named file was already
    processed once before) - refuses cleanly before anything is written,
    exactly like the existing documents/photos collision check below.

    Returns `(file_path, sidecar, undo)`. This relocation runs *before*
    `process_document`/`process_photo`'s own validation (e.g. the `dna`
    source_type's documents/dna/ requirement) and their own transactions, so a
    refusal downstream would otherwise leave the asset filed out of the inbox
    even though the command failed overall. The caller must call `undo()` (a
    no-arg callable, or `None` for the no-op case) whenever it reports the
    relocated file's command as anything other than success - `undo()`
    reverses BOTH steps: it deletes the destination copy and moves the
    parked original back to its exact starting location in `inbox/`. The
    undo is an `_InboxRelocation`, whose `report()` the caller calls on
    success: this function prints nothing on a live run, because the
    command it serves can still refuse after it returns (#277).
    """
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    if not _is_under(file_path, inbox_root):
        return file_path, sidecar, None
    if _is_under(file_path, inbox_root / _INBOX_PROCESSED_DIRNAME):
        # inbox/processed/ holds the originals of items already filed (#109);
        # filing one again would make a second source for the same item.
        raise ProcessError(
            f'{file_path.name} is in {_rel(inbox_root / _INBOX_PROCESSED_DIRNAME, archive_root)}/ - '
            'this is the kept original of something already filed, not a new item. Run '
            f'`{_fha_to_paste(f"find {shell_quote(file_path.stem)}")}` to see its source. To file it as a new item, copy '
            'it into the inbox under a new name first. Nothing was changed.')

    # A stated source_type overrides the extension heuristic: a record image
    # like `census.jpg` has a photo *extension* but is a document-typed source,
    # and filing it under photos/ would put a census sheet in the family photo
    # library. `--type` (source_type) is the human saying so directly; a stub's
    # `source_type:` hint is the recipe or the capture saying so on his behalf,
    # and the explicit flag outranks the hint. classify_asset owns the rule -
    # including that a stated `photo` never pushes a non-photo file into the
    # photo library.
    if kind is None:
        kind = classify_asset(file_path, fha_config, archive_root,
                              source_type=source_type or _sidecar_hinted_source_type(sidecar))
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    # No folder named: the photo goes into the library's filing folder,
    # checked here before anything moves (a bad setting refuses).
    into_filing_folder = kind == 'photo' and photo_dest_dir is None
    if into_filing_folder:
        photo_dest_dir = _photo_filing_folder(archive_root, fha_config, offer_dest=with_dest is not None)
    if kind == 'photo':
        dest_root = photo_dest_dir
    else:
        dest_root = resolve_path('documents', fha_config, archive_root)
    filing_name = jpeg_filing_name(file_path)
    new_path = dest_root / filing_name
    print_name_used = (new_path.exists() and kind == 'photo' and bool(name_if_taken)
                       and sidecar is None)
    if print_name_used:
        new_path = dest_root / name_if_taken
    _refuse_half_written(file_path, new_path)
    rename_note = (jpeg_filing_note(file_path.name, new_path.name)
                   if filing_name != file_path.name else '')
    new_sidecar = dest_root / sidecar.name if sidecar is not None else None

    # file_path is already confirmed under inbox_root above, so this relative
    # path always resolves - it is what lets inbox/processed/ mirror whatever
    # subfolder structure the human (or a recipe) staged the file under.
    # A leading `inbox_triage_dirs:` folder (`review/`) is a holding stage,
    # not part of the item's place, so it is left out of the park path (#290);
    # the sidecar follows the same rule, so it still parks beside its asset.
    # Every later use - the collision checks, the dry-run line, the move and
    # the undo - reads these two paths, so the rule reaches all of them.
    processed_root = inbox_root / _INBOX_PROCESSED_DIRNAME
    triage_dirs, _ = inbox_triage_dirs(fha_config)
    inbox_rel = file_path.resolve().relative_to(inbox_root.resolve())
    parked_path = processed_root / inbox_park_relpath(inbox_rel, triage_dirs)
    parked_sidecar = (
        processed_root / inbox_park_relpath(
            sidecar.resolve().relative_to(inbox_root.resolve()), triage_dirs)
        if sidecar is not None else None
    )
    if parked_path.exists() and print_name_used:
        # A print filed under its print name (`name_if_taken`): an earlier
        # print of the same photo, captured into the same inbox folder name,
        # was parked under the shared name already - park this one under its
        # print name too.
        parked_path = parked_path.with_name(new_path.name)
    # Looked at before the place in the library: another folder there would not help.
    for parked in (parked_path, parked_sidecar):
        if parked is not None and parked.exists():
            raise ProcessError(
                f'destination already exists: {_rel(parked, archive_root)} - an earlier item '
                f'with the same name is already kept there, from an earlier filing. Compare '
                f'the two; then rename this one in the inbox, or remove the earlier kept copy '
                f'if it is not needed, and run this again. Nothing was moved.'
                + _new_names_with_its_back(file_path))

    for target in (new_path, new_sidecar):
        if target is not None and target.exists():
            message = f'destination already exists: {_rel(target, archive_root)}'
            if rename_note and target == new_path:
                message = f'{file_path.name} is a JPEG, so it is filed as {new_path.name}, and {message}'
            if kind == 'photo' and with_dest is not None:
                # Two cameras both write IMG_0001.jpg: the second visit's
                # photo is refused only because both aim at one folder.
                message += (
                    ' - your photo library already holds a file of that name there. '
                    f'File this one into a folder of the library with --dest, e.g. `{with_dest()}`, or rename '
                    'it in the inbox first. Nothing was moved.' + _new_names_with_its_back(file_path))
            elif kind == 'photo' and taken_hint:
                message += f' - {taken_hint} Nothing was moved.'
            raise ProcessError(message)

    if _RUN is not None:
        _RUN.kept += [parked for parked in (parked_path, parked_sidecar) if parked is not None]

    # Where a photo lands is said in full on the dry run AND the live run:
    # the photo library is the owner's to arrange, and a photo filed into
    # the filing folder is one he may want to sort later.
    top_note = ''
    if into_filing_folder:
        shown = _filing_folder_shown(dest_root, fha_config, archive_root)
        top_note = f' (filed in {shown} in your photo library'
        if with_dest is not None:
            top_note += ('; add --dest FOLDER to file it elsewhere, e.g. '
                         f'--dest {shell_quote(_dest_example(file_path, inbox_root, fha_config))}')
        top_note += ')'

    if dry_run:
        where = (_rel(new_path, archive_root) if kind == 'photo'
                 else f'{_rel(dest_root, archive_root)}/')
        print(f'[dry-run] Would copy {file_path.name} out of inbox/ into '
              f'{where}{top_note}, parking the original at '
              f'{_rel(parked_path, archive_root)}')
        if rename_note:
            print(f'[dry-run] {rename_note}')
        return new_path, new_sidecar, None

    # parked_sidecar always shares parked_path's parent (a sidecar is always a
    # same-directory sibling of its asset - _find_sidecar/_companion_for_sidecar
    # both construct it that way), so only one lineage of processed/ subfolders
    # is ever created here. Track which ones this call creates (deepest-named
    # first) so a full undo below can remove them again - the same created-dirs
    # bookkeeping process_refile's own rollback uses - rather than leaving empty
    # `inbox/processed/...` folders behind once every file that was ever parked
    # in them has been moved back out.
    created_park_dirs: list[Path] = []
    probe = parked_path.parent
    while not probe.exists() and probe != probe.parent:
        created_park_dirs.append(probe)
        probe = probe.parent

    # Nothing has been written yet, so any failure here (e.g. `processed/`
    # already exists as a plain file, not a folder - NotADirectoryError) can
    # refuse cleanly with inbox/ still guaranteed untouched.
    # The same bookkeeping for a `--dest` or filing folder this run creates
    # in the photo library: a refused run must not leave an empty folder
    # behind in a library that is the owner's to arrange (#275).
    created_dest_dirs: list[Path] = []
    probe = dest_root
    while (photo_dest_dir is not None and not probe.exists()
           and probe != probe.parent and probe != photos_root):
        created_dest_dirs.append(probe)
        probe = probe.parent
    try:
        dest_root.mkdir(parents=True, exist_ok=True)
        parked_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        # The --dest folder may have been made before the park folder
        # failed (`inbox/processed` a plain file, say).
        _remove_empty_dirs(created_park_dirs)
        _remove_empty_dirs(created_dest_dirs)
        raise ProcessError(
            f'could not create a destination folder for {file_path.name}: {e}. '
            'Nothing was moved out of inbox/.'
        ) from e

    # Step 1: copy the bytes to the destination - read once, never again.
    # A copy that raises, or lands short (e.g. a full disk truncating it),
    # must leave inbox/ completely untouched: clean up any partial copy and
    # refuse before the original is touched at all.
    try:
        shutil.copy2(file_path, new_path)
        if sidecar is not None:
            shutil.copy2(sidecar, new_sidecar)
        if new_path.stat().st_size != file_path.stat().st_size:
            raise OSError(f'{new_path.name} landed at a different size than the original')
        if sidecar is not None and new_sidecar.stat().st_size != sidecar.stat().st_size:
            raise OSError(f'{new_sidecar.name} landed at a different size than the original')
    except OSError as e:
        new_path.unlink(missing_ok=True)
        if new_sidecar is not None:
            new_sidecar.unlink(missing_ok=True)
        _remove_empty_dirs(created_dest_dirs)
        raise ProcessError(
            f'could not copy {file_path.name} into {_rel(dest_root, archive_root)}/: '
            f'{e}. Nothing was moved out of inbox/.'
        ) from e

    # Step 2: move (never copy again) the verified-good original into
    # inbox/processed/. _move_file is the same rename-with-copy+delete-
    # fallback helper process_refile uses for its own moves - inbox/processed/
    # always sits inside the same inbox root, so the fallback should never
    # actually trigger, but nothing here depends on it not triggering.
    primary_parked = False
    try:
        _move_file(file_path, parked_path)
        primary_parked = True
        if sidecar is not None:
            _move_file(sidecar, parked_sidecar)
    except OSError as e:
        # The destination copy already landed (step 1). A failed park must not
        # leave it stranded as an orphan with no corresponding original
        # anywhere findable - undo the copy, and if the primary itself had
        # already been parked before the SIDECAR's move failed, move it back
        # to inbox/ too (_move_file's own contract guarantees a failed move
        # never leaves an unparked file's bytes anywhere but its start point,
        # so only the primary-already-parked case needs an explicit undo here).
        recovery_note = ''
        if primary_parked and parked_path.exists():
            try:
                _move_file(parked_path, file_path)
            except OSError as recovery_exc:
                recovery_note = (
                    f' The original also could not be moved back to inbox/ '
                    f'({recovery_exc}) - it is sitting at '
                    f'{_rel(parked_path, archive_root)} instead.'
                )
        new_path.unlink(missing_ok=True)
        if new_sidecar is not None:
            new_sidecar.unlink(missing_ok=True)
        # Not empty (something else parked or filed there already) - left alone.
        _remove_empty_dirs(created_park_dirs)
        _remove_empty_dirs(created_dest_dirs)
        raise ProcessError(
            f'could not park {file_path.name} in '
            f'{_rel(processed_root, archive_root)}/: {e}.{recovery_note}'
        ) from e

    _same_file_now_at(file_path, new_path)
    # Printed last, after the lines that file and rename the copy, so it is
    # worded as a look back at them rather than as the first step (#277).
    kept = f'The original {file_path.name} is kept at {_rel(parked_path, archive_root)}'
    if kind == 'photo':
        filed_line = (f'{kept}; the copy filed above is at '
                      f'{_rel(new_path, archive_root)}{top_note}.')
    else:
        filed_line = f'{kept}; the copy filed above is the one the archive keeps.'
    if rename_note:
        filed_line += f'\n{rename_note}'

    def undo() -> None:
        if new_path.exists():
            new_path.unlink()
        if new_sidecar is not None and new_sidecar.exists():
            new_sidecar.unlink()
        if parked_path.exists():
            _move_file(parked_path, file_path)
        if sidecar is not None and parked_sidecar is not None and parked_sidecar.exists():
            _move_file(parked_sidecar, sidecar)
        # Best-effort: drop any processed/ subfolders THIS call created, now
        # that the file(s) they held are back in inbox/ - leaves nothing
        # behind when this is the run that undoes it. A folder still holding
        # something else this call didn't park (e.g. a sibling relocation's
        # own file, undone separately) simply fails rmdir and is left alone.
        _remove_empty_dirs(created_park_dirs)
        _remove_empty_dirs(created_dest_dirs)

    return new_path, new_sidecar, _InboxRelocation(undo, filed_line)


_remove_empty_dirs = remove_empty_dirs


def _name_before_filing(before: Path, filed: Path) -> str | None:
    """The `.jfif` or `.jpe` name a file had before `_relocate_from_inbox` filed
    its copy as `.jpg`, for the record's `original_filename:`; else None."""
    if before.suffix.lower() in JPEG_ALIAS_SUFFIXES and filed.suffix.lower() not in JPEG_ALIAS_SUFFIXES:
        return before.name
    return None


def _hinted_original_name(meta: dict) -> str | None:
    """The name a stub says its photo was saved under before `fha capture` named
    the copy `.jpg` (`original_filename:`), as a bare file name."""
    return PureWindowsPath(str(meta.get('original_filename') or '').strip()).name or None


def _attached_original_name(before: Path, filed: Path) -> str | None:
    """The name a file filed beside another was saved under: the `.jfif` name
    it had until now, or the one in its own notes file when `fha capture`
    already named it `.jpg`. None when it was never renamed, or when the notes
    file cannot be read (the notes stay in the inbox to be looked at)."""
    renamed = _name_before_filing(before, filed)
    notes = _find_sidecar(before)
    if renamed or notes is None:
        return renamed
    try:
        return _hinted_original_name(_read_sidecar(notes)[0])
    except ProcessError:
        return None


def _inbox_shown(file_path: Path, fha_config: dict, archive_root: Path) -> str:
    """An inbox file spelled the way `fha process` reads it back (`inbox/...`)."""
    return path_to_alias(file_path, 'inbox', fha_config, archive_root)


def _typed_path(file_path: Path, fha_config: dict, archive_root: Path) -> str:
    """A file spelled so a suggested command can be run as shown: alias form
    (`inbox/x/b.jpg`, `documents/...`) under a root, else its full path."""
    for alias in ASSET_ROOT_ALIASES:
        if _is_under(file_path, resolve_path(alias, fha_config, archive_root)):
            return path_to_alias(file_path, alias, fha_config, archive_root)
    return Path(file_path).as_posix()


def _dest_example(file_path: Path, inbox_root: Path, fha_config: dict | None = None) -> str:
    """A `--dest` value to show as an example: the inbox folder the file came
    from when it has one (often where the human meant it to go), else a plain
    placeholder folder name. A leading `inbox_triage_dirs:` folder is left out (`inbox/review/C/p.jpg` suggests
    `--dest C`), the same rule the park path follows (#290)."""
    try:
        rel = file_path.resolve().relative_to(inbox_root.resolve())
    except (ValueError, OSError, RuntimeError):
        rel = None
    if rel is not None:
        rel = inbox_park_relpath(rel, inbox_triage_dirs(fha_config or {})[0])
    if rel is not None and rel.parts and rel.parts[0] == _INBOX_PROCESSED_DIRNAME:
        rel = None  # the kept originals' folder is never a suggestion
    if rel is not None and len(rel.parts) > 1:
        return rel.parent.as_posix()
    return '1880s'


def _free_dest(item: Path, files: list[Path], archive_root: Path, fha_config: dict) -> str:
    """The `--dest` of a command that files these photos of one item where their
    names are free, and no variation of them lies there to be filed with them:
    `_dest_example`, or that with a number."""
    photos = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    example = _dest_example(item, resolve_path('inbox', fha_config, archive_root), fha_config)
    names = [name for path in files for name in (jpeg_filing_name(path), f'{path.stem}.notes.md')]
    for dest in itertools.chain([example], (f'{example}-{n}' for n in itertools.count(2))):
        if not any((at := photos / dest / name).exists() or _taken_in_batch(at)
                   or len(_photo_variation_siblings(at)) > 1 for name in names):
            return dest


# What fha reads at the top of any notes file (TOOLING_INGESTION §1.2), with what it writes there itself: `noted`
# is the day the workbench took an upload in.
_NOTES_KEYS = frozenset({
    'title', 'source_type', 'source_date', 'source_class', 'citation', 'repository', 'newspaper', 'provenance',
    'external_links', 'physical_location', 'people', 'external_ids', 'restricted', 'needs_info',
    'needs_info_reason', 'asset_elsewhere', 'asset_path_absolute', 'attach_to', 'noted'})
# Those a folder does not give the source it joins (`attach_to:`), which keeps its own.
_NOTES_ITS_OWN = ('source_type', 'source_date', 'source_class', 'repository', 'newspaper', 'provenance',
                  'physical_location', 'restricted', 'needs_info', 'needs_info_reason')
_CAPTURE_SAID = '# add these files to that source'         # what `fha capture` writes beside `attach_to:`
# Those an option of the command says too.
_NOTES_OPTIONS = {'source_date': '--date', 'source_type': '--type', 'physical_location': '--physical-location',
                  'title': '--title'}
# What it can use there, where that is not everything.
_NOTES_TAKE = {
    'source_class': '|'.join(SOURCE_CLASS_VALUES), 'external_ids': r'\{.*\}', 'needs_info': 'true|false',
    'asset_elsewhere': 'true|false', 'noted': r'\d{4}-\d\d-\d\d', 'original_filename': r'[^/\\]*'}


def _lines_with_no_field(front: str, meta: dict, *, bundle: bool, alone: bool, unused=()) -> list[str]:
    """What he wrote at the top of a notes file that the record has no field for, for its Notes: the notes
    file is deleted once it is read, so a line left out here is gone.

    That is each name fha does not read with its lines, each it does read with something there it cannot
    use, each in `unused` (the record says that otherwise), the first of two with one name, and each line
    with a `# comment`, which YAML leaves out (`title: Lot #4` reads as "Lot"). It goes in as he wrote it,
    but for the `#` of a comment on a line of its own, which would make a heading there."""
    front = re.sub('[\x85\u2028\u2029]', '\n', front)        # YAML ends a line there too
    of_this_kind = ('files', 'roles') if bundle else ('asset_path',) if alone else ('original_filename',)
    known = {name for name in (*_NOTES_KEYS, *of_this_kind) if re.fullmatch(
        f'({_NOTES_TAKE.get(name, ".*")})?', str(meta.get(name) or '').strip(), re.I | re.S)}
    files = meta.get('files')
    for name, inside, read in (
            ('external_links', _one_or_more(meta.get('external_links')), {'url', 'accessed'}),
            ('files', files.values() if isinstance(files, dict) else _one_or_more(files),
             {'file', 'name', 'path', 'role', 'copy', 'is_primary', 'original_filename'})):
        if any(isinstance(entry, dict) and entry.keys() - read for entry in inside):
            known.discard(name)
    known -= set(unused)
    top = yaml.compose(front, Loader=yaml.SafeLoader)
    names = {name.start_mark.line: name.value for name, _value in top.value} if top else {}
    last = {name: line for line, name in names.items()}     # of two with one name, that one is read
    names = {line: name if last[name] == line else (name,) for line, name in names.items()}
    comments = {line: column for line, column, _words in frontmatter_comments(f'---\n{front}\n---\n')}
    kept, name = [], None
    for number, line in enumerate(front.split('\n')):
        name, at = names.get(number, name), comments.get(number)
        if at is not None and not line[:at].strip():
            line = line[:at] + line[at:].lstrip('#').strip()
        if name not in known or (at is not None and _CAPTURE_SAID not in line):
            kept.append(((name, at == 0), line.rstrip()))
    paragraphs = [textwrap.dedent('\n'.join(line for _key, line in lines)).strip('\n')
                  for _key, lines in itertools.groupby(kept, key=lambda k: k[0])]
    return [p for p in paragraphs if p]


def _own_source_asked(meta: dict) -> bool:
    """`attach_to: none`: he wants this filed as a source of its own, though
    the archive has its page already (`_same_page_target`)."""
    return str(meta.get('attach_to') or '').strip().lower() == 'none'


def _read_sidecar(sidecar: Path, *, bundle: bool = False, alone: bool = False, unused=()) -> tuple[dict, str]:
    """Parse a stub sidecar into (hint frontmatter, prose body).

    `attach_to:` (add these files to an existing source) is read only from a
    bundle folder's `notes.md` (`bundle=True`, `process_bundle`). In a lone
    sidecar it is refused rather than ignored: he would expect the file in
    that source and find a new one instead. `alone` is for notes with no file.

    The stub's optional frontmatter seeds record fields (title/source_type/
    repository hints); its prose body flows into the record's `## Notes`, since
    those notes are the starting point a reviewer reads (never accepted facts).
    A `people:` hint (names the captured page showed, not yet resolved to
    P-ids) has nowhere else to land in a §14 record, so it is folded into that
    same prose rather than silently dropped when the sidecar is consumed, and
    so is every line a record has no field for, or says otherwise (`unused`;
    `_lines_with_no_field`).

    Raises ProcessError on malformed frontmatter rather than silently dropping
    it: the sidecar is consumed (deleted) on a successful run, so any citation/
    title/source-type hints in unparseable frontmatter would otherwise be lost
    instead of surfaced for the user to fix.

    A sidecar saved in another encoding (cp1252, a Windows editor's default)
    gets the same clean refusal rather than the `UnicodeDecodeError` traceback
    `read_record` raises by default (#68): every call site here runs well
    before the mkdir/rename/write/unlink sequence that consumes the sidecar,
    so an uncaught crash left the sidecar untouched anyway - but a bare
    traceback is still not the refusal this function's docstring promises,
    and "not valid UTF-8" is a different fix (re-save the file) than
    "malformed frontmatter" (fix the YAML), so it gets its own message.
    """
    rec = read_record(sidecar, on_decode_error=lambda p: None)
    if rec['undecodable']:
        raise ProcessError(
            f'{sidecar.name} is not saved as UTF-8 text, so its hints could not '
            'be read. Nothing was changed or deleted - open it and save it '
            'again choosing UTF-8 (in Notepad: Save As, then pick UTF-8 from '
            'the Encoding menu), then re-run.'
        )
    if rec.get('parse_errors'):
        errors = '; '.join(msg for _, msg in rec['parse_errors'])
        raise ProcessError(f'{sidecar.name} has malformed frontmatter: {errors}')
    meta = rec.get('meta') or {}
    if not rec['frontmatter'] and re.search(
            r'^[ \t]*attach_to[ \t]*:', re.split(r'^---[ \t]*\r?$', rec.get('body') or '', maxsplit=1, flags=re.M)[0], re.M):
        # Above the first `---` it is prose, and so is every line after it: the title and type would go too.
        raise ProcessError(
            f'the attach_to line of {sidecar.name} is not between two `---` lines at the top of that file, '
            'so fha cannot read it. Move it to just below the first `---` line (with no such lines, put one `---` '
            'above it and one below it), then process it again. Nothing was changed.')
    if not bundle and str(meta.get('attach_to') or '').strip() and not _own_source_asked(meta):
        target = str(meta['attach_to']).strip()
        raise ProcessError(
            f'{sidecar.name} says to add its file to {target} (attach_to), which works only in a '
            "bundle folder's notes.md. To add this one file to that source, run "
            f'`{_fha(f"process <a file of {target}> --more <this file> ROLE")}`; to file it as a new source, delete '
            'the attach_to line. Nothing was changed.')
    # Strip the frontmatter off the body; keep the prose the human wrote.
    body = '\n\n'.join(filter(None, [
        (rec.get('body') or '').strip(),
        *_lines_with_no_field(rec['frontmatter'], meta, bundle=bundle, alone=alone, unused=unused)]))
    names = [str(n) for n in _one_or_more(meta.get('people')) if str(n).strip()]
    if names:
        hint = 'Captured people mentioned on source page (unreconciled): ' + ', '.join(names)
        body = f'{body}\n\n{hint}' if body else hint
    # `fha capture` notes the site's own id when the page was one person's
    # page (a Find a Grave memorial, a tree profile). A source has no
    # `external_ids:` (SPEC A.7 puts it on the person), so the id rides in
    # the notes until that person is linked.
    ext = meta.get('external_ids')
    if isinstance(ext, dict) and ext:
        ids = ', '.join(f'{k}: {v}' for k, v in ext.items() if str(v).strip())
        if ids:
            who = f' ({names[0]})' if names else ''
            hint = (f'Site id of the person this page is about{who}: {ids} - '
                    "add it to that person's external_ids when you link them.")
            body = f'{body}\n\n{hint}' if body else hint
    return meta, body


def _read_notes(notes: Path, shown: str, report: dict | None, dry_run: bool, *, bundle: bool = False,
                alone: bool = False, **given) -> tuple[dict, str]:
    """`_read_sidecar` for an item as it is filed. Where an option of the command (`given`) says otherwise
    than his notes, he is told, and what he had written goes into the record's Notes."""
    meta, body = _read_sidecar(notes, bundle=bundle, alone=alone)
    said = {}
    for name, flag in _NOTES_OPTIONS.items():
        new, own = given.get(name), meta.get(name)
        own = _holder_in(own) if name == 'physical_location' else own
        same = normalize_date if name == 'source_date' else str
        if new and own and same(str(new)) != same(str(own)):
            said[name] = f'its notes say {own}, and {flag} makes that {new}'
            print(f'{"[dry-run] " if dry_run else ""}{shown}: {said[name]}')
    if said:
        body = _read_sidecar(notes, bundle=bundle, alone=alone, unused=said)[1]
    if report is not None:
        report['replaced'] = list(said.values())
    return meta, body


def _one_or_more(value) -> list:
    """The items of a list, or of a single thing typed where a list goes (`people: Thomas Hartley`)."""
    return value if isinstance(value, list) else [value] if value else []


def _type_in_notes(sidecar: Path, meta: dict) -> str | None:
    """The `source_type:` a notes file gives, refused when it is not one of SPEC §14's."""
    hinted = str(meta.get('source_type') or '')
    if hinted and hinted not in SOURCE_TYPES:
        raise ProcessError(
            f'{sidecar.name} hints {format_source_type_error(hinted)} '
            'Fix the sidecar, or pass --type with one of those values.'
        )
    return hinted or None


def _sidecar_str(sidecar_meta: dict, key: str) -> str | None:
    """A sidecar hint field as a string, or None - feeds an optional §14 field."""
    val = sidecar_meta.get(key)
    return str(val) if val not in (None, '') else None


def _sidecar_source_date(sidecar_meta: dict, sidecar_name: str) -> str | None:
    """Return a sidecar `source_date:` hint normalized to EDTF, or None.

    Mirrors `fha capture`'s `--date` handling: loose but clear human dates
    ("about 1880", "1870s") are translated before writing the §14 record, while
    genuinely unclear dates still stop before the stub is consumed.
    """
    source_date = _sidecar_str(sidecar_meta, 'source_date')
    if source_date is None:
        return None
    normalized = normalize_date(source_date)
    if normalized is None:
        raise ProcessError(
            f'{sidecar_name} hints {format_edtf_error(source_date, field="source_date")} '
            'Fix the sidecar before processing.'
        )
    return normalized


def _sidecar_flag(sidecar_meta: dict, key: str) -> bool:
    """A sidecar hint field as a bool - feeds an optional §14 flag field."""
    return sidecar_meta.get(key) in (True, 'true')


def _sidecar_needs_info(sidecar_meta: dict) -> str | None:
    """Why the inbox item still needs its details, when its notes say it does
    (`needs_info: true`, written by `fha capture --ingest`, or only the reason), else None."""
    reason = _sidecar_str(sidecar_meta, 'needs_info_reason')
    if str(sidecar_meta.get('needs_info', bool(reason))).lower() != 'true':
        return None
    return reason or 'came in without its details'


def _sidecar_external_links(sidecar_meta: dict) -> list[dict]:
    """A sidecar's `external_links:` hint as a list of `{url, accessed}` dicts.

    Mirrors `capture.py`'s `RecipeResult.external_links` shape so a captured
    stub's links survive unchanged into the §14 record.
    """
    links = []
    for item in _one_or_more(sidecar_meta.get('external_links')):
        if isinstance(item, dict) and item.get('url'):
            links.append({'url': str(item['url']), 'accessed': item.get('accessed')})
        elif isinstance(item, str) and item:
            links.append({'url': item})
    return links


def _fields_from_notes(meta: dict, shown: str, source_date: str | None) -> dict:
    """What a notes file gives the new record, as `_scaffold_text` takes it (TOOLING_INGESTION §1.2), the
    same for every kind of item. `source_date` is `--date`, which wins; `shown` is the file named when a
    date in the notes cannot be read."""
    return {
        'restricted': meta.get('restricted'),
        'citation': _sidecar_str(meta, 'citation'),
        'repository': _sidecar_str(meta, 'repository'),
        'newspaper': _sidecar_str(meta, 'newspaper'),
        'source_date': source_date or _sidecar_source_date(meta, shown),
        'provenance': _sidecar_str(meta, 'provenance'),
        # The page a capture came from, with the day it was read: the Seen It
        # add-on knows a filed page by the addresses in its record.
        'external_links': _sidecar_external_links(meta),
        'source_class': _sidecar_str(meta, 'source_class'),
        'physical_location': meta.get('physical_location'),
        'needs_info': _sidecar_needs_info(meta),
    }


def _hint_is_main(hint: dict) -> bool:
    """True when an inbox bundle's notes hint marks this file as the main one:
    `is_primary: true`, or the role word `primary` - a `roles:` mapping has no
    other way to say it, and older capture add-ons wrote it so. Inbox notes
    are consumed by `fha process`; the record it writes says `is_primary`."""
    return files_entry_is_main(hint) or str(hint.get('role') or '').strip().lower() == 'primary'


def _hint_role(hint: dict) -> str:
    """What an inbox hint (or a `--more FILE ROLE` argument) says the file IS,
    or '' - the word `primary` marks the main file, it is not a role."""
    role = files_entry_role(hint)
    return '' if role.lower() == 'primary' else role


def _role_hint(role) -> dict:
    """A role as notes spell it, `record` or `record:b`, as {role, copy}: the
    label after the colon says which copy the file is, as it does for `--more`,
    and is kept as `copy:` rather than running into the role."""
    word, _, label = str(role).partition(':')
    hint = {'role': word.strip()} if word.strip() else {}
    if label.strip():
        hint['copy'] = label.strip()
    return hint


def _bundle_file_hints(sidecar_meta: dict) -> dict[str, dict]:
    """Return per-file hints from a bundle `notes.md`, keyed by filename.

    SPEC 12.1 keeps source stubs deliberately light, but allows bundle notes
    to carry per-file role hints such as `recording` or `transcript`. Capture
    tools and humans tend to write those hints in two natural shapes, both
    accepted here:

      roles:
        interview.mp3: recording

      files:
        - file: interview.mp3
          role: recording

    The tool refuses malformed hint structures before moving anything. A typo
    in pre-source metadata should be fixed in the stub, not silently flattened
    into generic `attachment` roles and then deleted with the consumed stub.
    """
    hints: dict[str, dict] = {}

    roles = sidecar_meta.get('roles')
    if roles is not None:
        if not isinstance(roles, dict):
            raise ProcessError('bundle notes field `roles` must be a filename -> role mapping.')
        for filename, role in roles.items():
            if role in (None, ''):
                continue
            hints[Path(str(filename)).name] = _role_hint(role)

    files = sidecar_meta.get('files')
    if files is None:
        return hints

    if isinstance(files, dict):
        iterable = []
        for filename, data in files.items():
            if isinstance(data, dict):
                item = dict(data)
                item.setdefault('file', filename)
            else:
                item = {'file': filename, 'role': data}
            iterable.append(item)
    elif isinstance(files, list):
        iterable = files
    else:
        raise ProcessError('bundle notes field `files` must be a list or filename mapping.')

    for item in iterable:
        if not isinstance(item, dict):
            raise ProcessError('bundle notes `files` entries must be mappings.')
        filename = item.get('file') or item.get('name') or item.get('path')
        if not filename:
            raise ProcessError('bundle notes `files` entry is missing `file`.')
        key = Path(str(filename)).name
        hint = hints.setdefault(key, {})
        if item.get('role') not in (None, ''):
            hint.update(_role_hint(item['role']))
        if item.get('copy') not in (None, ''):
            hint['copy'] = str(item['copy'])
        if item.get('is_primary') in (True, 'true', 'yes', '1'):
            hint['is_primary'] = True
        if original := _hinted_original_name(item):
            hint['original_filename'] = original
    return hints


# ── Variation detection ────────────────────────────────────────────────
#
# Variation siblings (front/back, copy letters, crops, negatives, booklet
# pages) share a filename base_id. The grouping grammar (`grouping_stem`,
# `variant_role`, `select_variation_primary`) lives in _lib so this tool and
# `fha photoindex` agree on what counts as one physical photo - a folder must
# group identically no matter which tool looks at it. Tools never import tools.

def _is_photo_ext(file_path: Path) -> bool:
    """True if the filename has a known photo extension (TOOLING §6 grammar)."""
    return file_path.suffix.lower() in PHOTO_EXTENSIONS


# Formats that are certainly not pictures. A file of one of these sitting in
# the photo library is a note or a scan saved in the wrong place, and cannot
# take a photo keyword. An unlisted extension (a camera's own raw
# format) is NOT presumed to be a non-image: a photo the library holds in a
# format this list does not know is still processed as a photo.
_NOT_A_PICTURE_SUFFIXES: frozenset[str] = frozenset({
    '.md', '.txt', '.pdf', '.doc', '.docx', '.odt', '.rtf', '.html', '.htm',
    '.json', '.xml', '.csv', '.xmp', '.ini', '.db', '.aae', '.zip', '.svg',
})


def _is_known_non_image(file_path: Path) -> bool:
    """True for a file whose format is certainly not a picture (see above)."""
    return file_path.suffix.lower() in _NOT_A_PICTURE_SUFFIXES


def _photo_variation_siblings(file_path: Path) -> list[Path]:
    """Return the photo files in `file_path`'s directory that share its base_id.

    The result always includes `file_path` itself and is sorted, so a length of
    one means "no siblings - process normally" and a length >1 means a candidate
    variation set the caller should surface with the one/separate/skip prompt.

    The directory listing cannot always yield `file_path` itself, so it is
    added back explicitly. Two real cases: a dry-run inbox relocation hands us
    the *virtual* post-move destination (`_relocate_from_inbox` moved nothing,
    the destination directory may not even exist yet), and an odd-extension
    file under the photos root is a photo by location, not by extension, so
    the `_is_photo_ext` filter skips it. Either way an empty result would send
    `select_variation_primary` an empty set and crash; the file being
    processed is by definition a member of its own group.

    Matching is purely by filename grammar (`grouping_stem`) - cheap, no
    exiftool, no disk reads beyond a directory listing - so the common
    single-photo case never pays for variation detection. Files already carrying
    an `_{S-id}` in the name are excluded: a processed document-style name is not
    an unprocessed sibling. (A photo already carrying a SOURCE: keyword can only
    be detected with exiftool; that check happens later, in process_photo_group,
    where it can refuse the whole set cleanly.)
    """
    stem_key = grouping_stem(parse_media_filename(file_path.stem))
    siblings = []
    if file_path.parent.is_dir():
        for p in file_path.parent.iterdir():
            # The name first: asking the disk about every photo of a full
            # folder, for each photo filed into it, is slow.
            if not _is_photo_ext(p) or _is_sidecar_path(p) or _filename_has_source_id(p):
                continue
            if grouping_stem(parse_media_filename(p.stem)) == stem_key and p.is_file():
                siblings.append(p)
    if file_path not in siblings:
        siblings.append(file_path)
    return sorted(siblings)


def _document_opens_with(assets: list[Path], names: dict[Path, ParsedName]) -> Path:
    """The main file of a folder of documents (`assets`, in the order of
    their names). The first that stands for itself: no back and no envelope
    (`letter-back.jpg` sorts before `letter-front.jpg`), none whose name adds a
    word to a scan's or a recording's (`talk-list.pdf` beside `talk.m4a`), and
    no typed copy or crop of one (`letter.txt` beside `letter-1.jpg`, or any
    `transcript.txt`). Of the files with that one's base name, the scan comes
    before a crop or a second copy of it, and page 2 before page 10. A book
    opens with its cover."""
    def is_typed(asset: Path) -> bool:
        return asset.suffix.lower() in TRANSCRIPT_TEXT_SUFFIXES

    def is_side(name: ParsedName) -> bool:
        return (name.part_kind in ('back', 'negative')
                or (name.attached or 'cover').removesuffix('-front') != 'cover')

    # What the other files are compared with. `letter-1.jpg` adds nothing to
    # `letter-envelope.jpg` or `letter-crop.jpg`, though their base name is `letter`.
    could_open = [a for a in assets if not is_side(names[a]) and not is_second_version(names[a])]
    scans = [a for a in could_open if not is_typed(a)]

    def goes_with_another(asset: Path) -> bool:
        name = names[asset]
        if is_side(name) or any(extends_name(name.base_id, names[other].base_id)
                                for other in scans or could_open):
            return True
        if not is_typed(asset) and not is_second_version(name):
            return False
        base = name.base_id.casefold()
        items = {base}
        if is_typed(asset):
            if scans and base in TEXT_COMPANION_ROLES:
                return True
            # `letter-list.txt` is about `letter-one.jpg`: its last word says
            # what it is, and what stands before that word is the item.
            items.add(re.sub(r'[-_][^-_]+$', '', base))
        return any(names[scan].base_id.casefold() in items
                   or any(extends_name(names[scan].base_id, item) for item in items)
                   for scan in scans)

    first = names[min(assets, key=goes_with_another)].base_id.casefold()
    return min((a for a in assets if names[a].base_id.casefold() == first), key=lambda a: (
        goes_with_another(a), is_second_version(names[a]), names[a].page_num or 1))


def _variation_role_copy(
    file_path: Path, is_primary: bool, *, in_bundle: ParsedName | None = None,
) -> tuple[str, str | None]:
    """Return the (role, copy) `files:` annotation for one variation member.

    The primary carries `is_primary: true` (the caller writes it) and the role
    its filename spells, if any (`front` for 'portrait-front.jpg'; None for a
    plain scan) - never `role: primary` (SPEC §14). A non-primary member's role comes
    from `variant_role` (back, front, page-3, negative, bw, or crop) - or, for
    a file of a capture bundle (`in_bundle`, its name as read there), from
    `bundle_role`, which also reads the name's last word ('letter-envelope' -> 'envelope'; #200); when
    the filename encodes only a bare copy letter ('portrait_1880b')
    there is no part-kind, so the role falls back to 'variant' and the letter is
    recorded in `copy:`. A negative is source material for the root image rather
    than an A/B print, so its copy letter (if any) is dropped - mirroring how
    `fha photoindex` files negatives at the stem level.
    """
    parsed = in_bundle or parse_media_filename(file_path.stem)
    if is_primary:
        return (bundle_role(parsed) if in_bundle else variant_role(parsed)), None
    role = (bundle_role(parsed) if in_bundle else variant_role(parsed)) or 'variant'
    copy = None if parsed.part_kind == 'negative' else parsed.variant_id
    return role, copy


def _batch_type(members: list[Path]) -> tuple[str, str]:
    """Classify a multi-image set as TOOLING §6 batch type A–D (informational).

    The label is shown to the human as context for the one/separate decision; it
    drives no behavior. Precedence matches the table: multi-page booklets (C)
    and helper crops (D) are the most specific, then front/back pairs (B), with
    plain variant scans (A) as the default.
    """
    parsed = [parse_media_filename(p.stem) for p in members]
    if any(p.part_kind == 'page' for p in parsed):
        return 'C', 'multi-page document set'
    if any(p.is_crop for p in parsed) and any(not p.is_crop for p in parsed):
        return 'D', 'helper crops of a parent image'
    if any(p.part_kind == 'attached' for p in parsed):
        return 'B', 'one photo and what was kept with it (folder, envelope, note)'
    if any(p.part_kind in ('front', 'back') for p in parsed):
        return 'B', 'front/back of one physical item'
    return 'A', 'variant scans of one image'


# ── Triage scoring (folder mode) ─────────────────────────────────────────
#
# Folder mode ranks unprocessed photo groups by the same evidence signals
# `fha photoindex triage` uses (TOOLING §15b) so the two tools order the same
# folder the same way. photoindex scores from its cached SQLite rows; here we
# read the few needed fields straight off the files via exiftool, degrading to
# filename-only signals (back-variant) when exiftool is unavailable so a triage
# still ranks rather than crashing on a machine without the binary.
#
# "The same signals" has to mean the same code, or the two rankings drift apart
# silently. The date signal is the one that did: it read the DATE: keyword body
# as if it were an EDTF date, which no spec-conformant keyword ever is. So the
# date vocabulary now lives in _lib (resolve_photo_edtf, edtf_confidence) and
# both tools call it (tools never import tools).

# A user_comment that is purely machine-authored is weak evidence (TOOLING §15b);
# mirrors photoindex._AI_COMMENT_RE.
_AI_COMMENT_RE = re.compile(r'^\s*(AI|Model):', re.I)
# The keyword that carries a photo's date precision (SPEC §20); its body is a
# letter pattern, resolved against DateTimeOriginal - never read as a date itself.
_DATE_KEYWORD_RE = re.compile(r'^DATE:\s*(.+)$')


def _photo_meta_from_row(row: dict) -> dict:
    """Map one exiftool JSON row to the triage signals `_score_photo_group` reads.

    Returns {'caption', 'user_comment', 'edtf', 'has_pid_keyword'}, where `edtf`
    is the photo's RESOLVED date - never the raw keyword body. A DATE: keyword
    carries only precision letters ('Y!M!D!', 'Y~'); the date itself is the
    photo's EXIF DateTimeOriginal, and `_lib.resolve_photo_edtf` pairs the two
    (SPEC §20). Reading the keyword body as a date is the bug this replaced: a
    spec-conformant 'Y!M!D!' is not valid EDTF, so the confident-date signal
    could never fire and only the retired digit form ever scored.

    Split out from the exiftool call so a test can drive the real mapping from
    a fake metadata row - the parsing is where the tools have to agree, and the
    subprocess is what a test cannot run.
    """
    keywords = keyword_values_from_row(row)

    date_pattern = None
    for kw in keywords:
        m = _DATE_KEYWORD_RE.match(kw.strip())
        if m:
            date_pattern = m.group(1).strip()
            break
    has_pid = any(id_type_of(kw.strip()) == 'P' for kw in keywords)

    return {
        'caption': row.get('Caption-Abstract') or row.get('Description'),
        'user_comment': row.get('UserComment'),
        'edtf': resolve_photo_edtf(date_pattern, row.get('DateTimeOriginal')),
        'has_pid_keyword': has_pid,
    }


_TRIAGE_META_ARGS: tuple[str, ...] = (
    '-j', '-Caption-Abstract', '-XMP-dc:Description', '-UserComment',
    '-DateTimeOriginal', '-Keywords', '-Subject', '-HierarchicalSubject')
# How many photos one exiftool run reads for a folder triage: enough that its
# start-up no longer matters, few enough that a run's answer stays small.
_TRIAGE_META_BATCH = 500


def _read_folder_metas(paths: list[Path]) -> dict[Path, dict]:
    """The triage signals of a folder's photos, read by one exiftool run for
    up to `_TRIAGE_META_BATCH` of them.

    Listing a folder of 300 scans used to start exiftool 300 times, minutes of
    waiting on a busy disk before the first line appeared. The fields are the
    ones `_run_exiftool_read_meta` asks for, and the answer for each photo is
    the same. A photo this read could not settle (exiftool named an error in
    it, or gave no row) is left out, and `_score_photo_group` reads that one by
    itself as before; so are all of them when exiftool is missing or fails.
    The paths go in on stdin, so no command-line length limit applies
    (`photoindex._run_exiftool` has the reasons).
    """
    metas: dict[Path, dict] = {}
    for start in range(0, len(paths), _TRIAGE_META_BATCH):
        batch = paths[start:start + _TRIAGE_META_BATCH]
        cmd = ['exiftool', '-charset', 'filename=utf8', '-@', '-', '-Error', *_TRIAGE_META_ARGS]
        try:
            proc = subprocess.run(
                cmd, check=False, capture_output=True,
                input=b''.join(str(p).encode('utf-8', 'surrogateescape') + b'\n' for p in batch))
            rows = json.loads(proc.stdout.decode('utf-8', 'replace') or '[]')
        except (OSError, ValueError):
            return metas
        wanted = set(batch)
        for row in rows:
            path = Path(str(row.get('SourceFile') or ''))
            if path in wanted and not row.get('Error'):
                metas[path] = _photo_meta_from_row(row)
    return metas


def _run_exiftool_read_meta(file_path: Path) -> dict:
    """Read the caption/date/keyword signals one photo contributes to triage.

    Returns `_photo_meta_from_row`'s dict. A separate seam from
    `_run_exiftool_read_keywords` (which reads only Keywords/Subject to detect a
    SOURCE: marker) because triage also needs the caption, description and
    capture-date fields - DateTimeOriginal is requested here because a DATE:
    keyword alone cannot yield a date (SPEC §20 rule 2). Monkeypatched in tests;
    raises RuntimeError when exiftool is absent so the caller can degrade rather
    than fail.
    """
    cmd = ['exiftool', *_TRIAGE_META_ARGS, str(file_path)]
    try:
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding='utf-8',
                              errors='replace')
    except FileNotFoundError as e:
        raise RuntimeError(format_exiftool_error('fha process folder triage')) from e
    if proc.returncode != 0:
        raise RuntimeError(f'exiftool failed reading {file_path.name}: {proc.stderr.strip()}')
    try:
        rows = json.loads(proc.stdout or '[]')
    except json.JSONDecodeError as e:
        raise RuntimeError(f'exiftool returned invalid JSON: {e}') from e
    return _photo_meta_from_row(rows[0] if rows else {})


def _score_photo_group(members: list[Path],
                       known: dict[Path, dict] | None = None) -> tuple[int, list[str]]:
    """Score one candidate group by TOOLING §15b signals; return (score, signals).

    Point values mirror `photoindex._score_group` so the two tools agree on
    ranking: +3 a human caption, +2 a bare P-id keyword, +1 a confident date
    (year-precise with no ~/? marker), +1 a back variant in the set, -2 an
    AI-only user_comment with no caption. Signals are evaluated across every
    member (a caption on the back of a print counts for the whole physical
    photo). Per-file metadata is read best-effort; a member whose metadata can't
    be read (no exiftool, unreadable file) contributes only its filename-derived
    back-variant signal.

    The confident-date signal shares photoindex's actual code, not a
    restatement of it: `_lib.resolve_photo_edtf` resolves the date and
    `_lib.edtf_confidence` scores it, exactly as photoindex does from its
    cached rows. This used to be a local re-expression carrying a comment that
    claimed parity, and it was wrong for every spec-conformant keyword.

    `known` holds signals already read for the whole folder
    (`_read_folder_metas`); a member missing from it is read here.
    """
    metas = []
    for p in members:
        if known and p in known:
            metas.append(known[p])
            continue
        try:
            metas.append(_run_exiftool_read_meta(p))
        except RuntimeError:
            metas.append({'caption': None, 'user_comment': None,
                          'edtf': None, 'has_pid_keyword': False})

    score = 0
    signals: list[str] = []

    has_caption = any(m['caption'] for m in metas)
    if has_caption:
        score += 3
        signals.append('caption')
    if any(m['has_pid_keyword'] for m in metas):
        score += 2
        signals.append('pid-keyword')
    if any(m['edtf'] and edtf_confidence(m['edtf'])[1] == 0 for m in metas):
        score += 1
        signals.append('date:Y!+')
    if any(parse_media_filename(p.stem).part_kind == 'back' for p in members):
        score += 1
        signals.append('back-variant')
    if (not has_caption) and any(
            m['user_comment'] and _AI_COMMENT_RE.match(m['user_comment']) for m in metas):
        score -= 2
        signals.append('ai-only')

    return score, signals


# ── Top-level operations ──────────────────────────────────────────────────────

class ProcessError(Exception):
    """A user-facing processing failure (refusal or bad input)."""


class _NoSourceHasItsId(ProcessError):
    """One of many files carries the id of a source that is not there."""

    def __init__(self, sid: str, path: Path, folder: Path | None) -> None:
        super().__init__(f'{path.name} carries {sid}, but no source has that id.')
        self.sid, self.path, self.folder = sid, path, folder


class _BackNotJoined(ProcessError):
    """A front that cannot be filed because of the back beside it. `backs` are
    the files a batch leaves where they are with it: filed without their front,
    they would be a source of their own."""

    def __init__(self, message: str, backs: list[Path]) -> None:
        super().__init__(message)
        self.backs = backs


def _parse_people_ids(raw: str | None, archive_root: Path) -> list[str]:
    """Parse `--people` into known person IDs before any photo write.

    `--people` accepts a comma/space/semicolon-separated list of bare P-ids
    (e.g. 'P-de957bcda1, P-ab3c8f0e12'). Each token is checked against the
    Crockford ID format and the archive's person records. A typo that still
    looks like a P-id must fail before exiftool writes to original photo
    metadata; `fha photoindex tag-person` follows the same known-person rule.
    """
    if not raw:
        return []
    known_people = scan_person_record_ids(archive_root)
    tokens = re.split(r'[,;\s]+', raw.strip())
    ids: list[str] = []
    for tok in tokens:
        if not tok:
            continue
        if not is_valid_id(tok) or id_type_of(tok) != 'P':
            raise ProcessError(
                f'{tok!r} is not a valid p-id. p-ids look like p-de957bcda1: '
                'a p, a dash and 10 characters from the archive alphabet '
                '(0-9 and lowercase a-z, except i, l, o, u). '
                f'Run `{_fha("find <name>")}` to look up the right p-id.'
            )
        normalized = normalize_id(tok)
        if normalized not in known_people:
            raise ProcessError(
                f'{fmt_id_display(normalized)} is not a known person in this archive. '
                f'Run `{_fha("find <name>")}` to look up the right P-id, or create the person '
                'record before tagging the photo.'
            )
        if fmt_id_display(normalized) not in ids:
            ids.append(fmt_id_display(normalized))
    return ids


def process_document(
    archive_root: Path,
    fha_config: dict,
    file_path: Path,
    *,
    source_type: str,
    slug: str | None,
    title: str | None,
    source_date: str | None,
    dry_run: bool,
    real_path: Path | None = None,
    source_id: str | None = None,
    report: dict | None = None,
    back_sibling: Path | None = None,
    back_notes: Path | None = None,
    look_for_back: bool = True,
    backup: OriginalBackup | None = None,
    physical_location: str | None = None,
    ask_physical_location: bool = False,
    original_name: str | None = None,
    back_original_name: str | None = None,
    people: list[str] | None = None,
    make_again: bool = False,
    listing: dict | None = None,
) -> int:
    """Rename a documents-root original and scaffold its source record.

    Transactional: the rename and the record write each register an undo, and
    any exception unwinds them in reverse, so an interrupted run leaves neither
    a renamed-but-unrecorded file nor a record pointing at a vanished asset.

    `real_path` is set only on a dry-run inbox relocation, where `file_path`
    is the virtual post-move destination (nothing was moved). The sidecar and
    its hints still sit beside the real file, so discovery targets `real_path`;
    otherwise the preview would miss the stub, scaffold under the wrong
    source_type directory, and hide the stub deletion the live run performs.
    Everything destination-shaped (rename target, alias, record path) keeps
    using `file_path` - those name what live WOULD create.

    `source_id` is `_mint_one_source_id`'s override (see its docstring);
    `report`, when given, is filled with `{'source_id': sid}` for the caller
    (`fha serve`'s process.file verb) to read back - the id used is reported
    on BOTH a dry-run preview and a live apply, so the two can be compared or
    threaded together, the same round-trip person.new/claim.new already have.

    `back_sibling` (#113) is an already-resolved `-back`/`_back` companion the
    CALLER found and relocated (`_run_process` runs the same inbox-relocation
    dance on it that it runs on the primary, since the back scan may be
    sitting in the same inbox folder the primary came from). It passes
    `look_for_back=False` too: a front that has just come out of the inbox lies
    beside whatever is in the documents folder, and a `letter-back.jpg` there
    is the back of another letter. Without either (direct callers, tests), this
    function looks for a back beside the file itself. `back_notes` is
    the notes file that came with that back, if any. They say nothing
    (`_find_back_sibling`), so they are deleted. A notes file that only lies
    where the back lands is not among them: it stays.

    A renamed file whose format holds embedded metadata (TIFF, JPEG, PNG,
    PDF) also gets the `SOURCE: {S-id}` keyword, through the same writer and
    the same `originals_backup:` guard as a photo (#252 item 4), and the
    rollback takes it back out. See `_embed_document_keyword` for why a
    keyword that cannot be written warns instead of failing the run.

    `physical_location` (`--physical-location`) names who keeps the paper
    original; with none given and `ask_physical_location` set (a person at
    the keyboard), a scan is asked about once - see `_ask_physical_location`.

    `people` (`--people`) goes into the record's `people:` list. No person
    keyword goes into a document: those are what a photo program shows, and
    the record is where a document says who is in it.

    `original_name` and `back_original_name` are the names the two files had
    in the inbox when the copy filed from it is named otherwise (a `.jfif`
    filed as `.jpg`), for the record's `original_filename:`.

    With `make_again`, a file that carries the id of a source that is not there
    is filed under that id (`_id_to_file_again`). What it was called before it
    got that name is not known, so the record does not say.
    """
    on_disk = real_path if real_path is not None else file_path
    existing = _filename_has_source_id(file_path)
    again = _id_to_file_again(archive_root, fha_config, on_disk, existing, make_again)
    if existing and again is None:
        raise ProcessError(
            f'{file_path.name} already carries an S-id ({fmt_id_display(existing)}); '
            'it looks already processed. Refusing to mint a second ID.'
        )
    _refuse_half_written(on_disk)
    embedded = _document_source_keyword(on_disk)
    if existing is None:
        again = _id_to_file_again(archive_root, fha_config, on_disk, embedded, make_again)
    if embedded and embedded != again:
        shown = fmt_id_display(embedded)
        message = (
            f'{file_path.name} already carries SOURCE: {shown} inside the file, so it '
            'was processed before - another program has probably changed its name. '
            f'Refusing to mint a second ID. Run `{_fha(f"find {shown}")}` to see the name '
            'its record lists, and rename the file back to that.')
        if _source_lists_a_photo(archive_root, embedded):
            # #253 review: the other way this happens is a photo from the
            # library moved by hand to be filed as a record - for which
            # "rename it back" is the wrong advice.
            kind = source_type if source_type != _DEFAULT_DOCUMENT_TYPE else '<type>'
            message += (
                ' If it is a photo from your library that you want filed with your '
                'records instead, put it back where it was in the photo library and run '
                f'`{_fha(f"process refile {shown} --to documents --type {kind}")}` - '
                'that moves it out of the photo library and updates its record.')
        raise ProcessError(message)

    documents_root = resolve_path('documents', fha_config, archive_root)
    _require_contained(
        file_path, documents_root, root_label='documents root',
        message=_outside_roots_message(
            file_path, archive_root, fha_config, root=documents_root,
            root_label='documents root', doing='processing'),
    )

    named = _without_retired_sid(file_path, frozenset({again}) if again else frozenset())
    final_title = title or _title_from_name(named.stem)
    sidecar = _find_sidecar(on_disk)
    notes_body = None
    sidecar_meta: dict = {}
    if sidecar is not None:
        sidecar_meta, notes_body = _read_notes(
            sidecar, on_disk.name, report, dry_run, title=title, source_date=source_date,
            source_type=None if source_type == _DEFAULT_DOCUMENT_TYPE else source_type,
            physical_location=physical_location)
        # A stub may hint a better title / source_type than the bare filename.
        if title is None and sidecar_meta.get('title'):
            final_title = str(sidecar_meta['title'])
        if source_type == _DEFAULT_DOCUMENT_TYPE:
            source_type = _type_in_notes(sidecar, sidecar_meta) or source_type

    # An unambiguous `-back`/`_back` sibling beside a plain scan is pulled in
    # automatically rather than left on disk unrecorded (#113) - see
    # `_find_back_sibling`'s docstring for why this is safe without a human
    # prompt (unlike a copy-letter print, a back names no other physical item).
    # A caller that has looked already, where the file was before it moved,
    # says so with `look_for_back=False`.
    if back_sibling is None and look_for_back:
        back_sibling = _find_back_sibling(
            on_disk, None if source_type == _DEFAULT_DOCUMENT_TYPE else source_type)
        back_notes = _find_sidecar(back_sibling) if back_sibling is not None else None
    if listing is None:
        listing = _listing_where_they_lie(archive_root, fha_config, [p for p in (on_disk, back_sibling) if p])
    if back_sibling is not None:
        _refuse_listed_back(archive_root, fha_config, on_disk, back_sibling, listing)
    if back_sibling is not None and back_sibling.exists():
        _refuse_if_document_belongs_elsewhere(back_sibling, again, role='the back scan beside it')

    # DNA sources always carry restricted: true and must live under
    # documents/dna/ (SPEC §8.5.5, lint E017) - refuse before scaffolding a
    # source the linter would immediately flag.
    if source_type == 'dna':
        dna_root = documents_root / 'dna'
        _require_contained(
            file_path, dna_root, root_label='documents/dna root',
            message=(
                f'{file_path.name} is source_type dna but is not under '
                f'{_rel(dna_root, archive_root)}; file DNA originals there before processing.'
            ),
        )

    holder = str(physical_location or '').strip()
    if holder in ('', _holder_in(sidecar_meta.get('physical_location'))):       # the notes may say since when too
        holder = sidecar_meta.get('physical_location')
    if (not holder and ask_physical_location and not dry_run
            and _is_scan(file_path, sidecar_meta)):
        holder = _ask_physical_location(file_path)

    sid = fmt_id_display(again) if again else _mint_one_source_id(archive_root, source_id=source_id)
    if report is not None:
        report['source_id'] = sid
    final_slug = _derive_slug(slug, final_title if title is None else title, named)
    ext = file_path.suffix
    new_name = f'{final_slug}_{sid}{ext}'
    # Destination: a file the human pre-filed into their own subfolder keeps
    # its place - the rename is in place (SPEC §12.1: folders are the human's
    # projection, never the tool's to rearrange). A file sitting at the
    # documents root TOP level - the flat relocation _relocate_from_inbox
    # performs, or a hand-drop at the root - files into documents/{type}/
    # instead, matching the bundle path's _record_subdir destination (owner
    # decision 2026-07-22): routine inbox processing must not pile every
    # document into one flat folder. Both sides resolved: the two intake
    # routes disagree on file_path's form (the CLI path is pre-resolved, the
    # inbox relocation is not), and an external or '..'-relative documents
    # root would otherwise never compare equal. DNA never reaches this branch
    # (refused above unless already under documents/dna/).
    #
    # A scan with a back is two files, so both go into the source's own
    # folder, `documents/{type}/{slug}_{s-id}/`, where a person browsing the
    # drive sees the front and back together (SPEC §12.1). That holds for a
    # file at the root's top level and for one dropped flat in its type
    # folder; a file in a folder the human made stays there.
    type_dir = documents_root / source_documents_type_folder(source_type)
    if back_sibling is not None and (_same_dir(file_path.parent, documents_root)
                                     or _same_dir(file_path.parent, type_dir)):
        new_path = source_documents_folder(
            documents_root, source_type, f'{final_slug}_{sid}') / new_name
    elif file_path.parent.resolve() == documents_root.resolve():
        new_path = type_dir / new_name
    else:
        new_path = file_path.with_name(new_name)

    # The back sibling (if any) is filed beside its primary, sharing the same
    # slug/S-id with a `-back` role suffix - the same naming grammar `--more`
    # uses for an attached companion (SPEC §12.1: `{slug}[-{role}]_{S-id}.ext`).
    back_new_path = (
        new_path.with_name(f'{final_slug}-back_{sid}{back_sibling.suffix}')
        if back_sibling is not None else None
    )

    # SPEC §14: proof-argument sources live under sources/proofs/, not a
    # sources/proof-argument/ directory matching the source_type literally.
    record_path = archive_root / 'sources' / _record_subdir(source_type) / f'{final_slug}_{sid}.md'
    file_alias = path_to_alias(new_path, 'documents', fha_config, archive_root)

    in_place = os.path.normcase(new_path) == os.path.normcase(file_path)    # it has its name already
    if new_path.exists() and not in_place:
        raise ProcessError(f'destination file already exists: {new_path.name}')
    if back_new_path is not None and back_new_path.exists():
        raise ProcessError(f'destination file already exists: {back_new_path.name}')
    if record_path.exists():
        raise ProcessError(f'record already exists: {_rel(record_path, archive_root)}')

    file_entries = [{'file': file_alias, 'is_primary': True,
                     'original_filename': (_hinted_original_name(sidecar_meta) or original_name
                                           or (None if existing else file_path.name))}]
    if back_sibling is not None:
        back_alias = path_to_alias(back_new_path, 'documents', fha_config, archive_root)
        file_entries.append({'file': back_alias, 'role': 'back',
                             'original_filename': back_original_name or back_sibling.name})

    follow = [] if in_place else _records_that_follow(archive_root, fha_config, listing, [
        (path_to_alias(file_path, 'documents', fha_config, archive_root), on_disk, file_alias)])

    if report is not None:
        report.update(follow=[one.shown for one in follow],
                      title=final_title, type=source_type, record=record_path, files=[
            (old, new) for old, new in ((file_path, new_path), (back_sibling, back_new_path))
            if old is not None])

    # The original inbox basename is the human tag the source was known by; keep
    # it as an alias so any `[[old-name]]` reference still resolves once the file
    # is renamed to `{slug}_{S-id}`. _scaffold_text drops it when it matches the
    # slug the filename already carries (no redundant alias).
    text = _scaffold_text(
        sid, final_title, source_type, file_entries,
        notes_body=notes_body,
        people=people or None,
        people_names=_people_names(archive_root, people),
        links=_links_for(archive_root, fha_config),
        stem=named.stem if _slugify(named.stem) != final_slug else None,
        **{**_fields_from_notes(sidecar_meta, sidecar.name if sidecar else file_path.name, source_date),
           'physical_location': holder},
    )

    # When the destination changed folders (root-top -> documents/{type}/),
    # the preview names the full relative path, not just the new filename.
    dest_display = (new_name if new_path.parent == file_path.parent
                    else _rel(new_path, archive_root))
    keyword_targets = [p for p in (None if embedded else new_path, back_new_path)
                       if p is not None and _document_takes_keyword(p)]

    if dry_run:
        if keyword_targets:
            _open_backup(archive_root, fha_config, backup, keyword_targets)
        _say_which_id(sid, again, dry_run=True)
        if not in_place:
            print(f'[dry-run] Would rename {file_path.name} -> {dest_display}')
        if back_sibling is not None:
            back_display = (back_new_path.name if back_new_path.parent == back_sibling.parent
                            else _rel(back_new_path, archive_root))
            print(f'[dry-run] Would also rename {back_sibling.name} -> {back_display} '
                  f'(role: back - found beside {file_path.name})')
        for target in keyword_targets:
            print(f'[dry-run] Would embed SOURCE: {sid} in {target.name}')
        _say_who_follows(follow, dry_run=True)
        print(f'[dry-run] Would scaffold {_rel(record_path, archive_root)}')
        if people:
            print(f'[dry-run] people: {", ".join(people)}')
        if holder:
            print(f'[dry-run] Would record that {_holder_in(holder)} keeps the original')
        if sidecar is not None:
            print(f'[dry-run] Would delete stub {sidecar.name} (its notes -> ## Notes)')
        if back_notes is not None:
            print(f'[dry-run] Would delete stub {back_notes.name} ({_SAYS_NOTHING})')
        _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=True)
        return EXIT_CLEAN

    # Each undo carries a plain description so a rollback that cannot finish can
    # name exactly what it left behind - a swallowed undo failure that still
    # reported "rolled back" is the whole hazard here.
    undo: list[tuple[str, object]] = []
    keyword_warnings: list[str] = []
    embedded_in: list[Path] = []
    undo_copies: list[Path] = []
    if keyword_targets:
        backup = _open_backup(archive_root, fha_config, backup, keyword_targets)
    try:
        _make_folder_for(new_path.parent, undo)
        file_path.rename(new_path)
        _same_file_now_at(file_path, new_path)
        undo.append((f'move {new_path.name} back to {file_path.name}',
                     lambda: new_path.rename(file_path)))

        if back_sibling is not None:
            back_new_path.parent.mkdir(parents=True, exist_ok=True)
            back_sibling.rename(back_new_path)
            _same_file_now_at(back_sibling, back_new_path)
            undo.append((f'move {back_new_path.name} back to {back_sibling.name}',
                         lambda: back_new_path.rename(back_sibling)))

        # After the renames (the keyword goes into the file at its final name)
        # and before the record, so the undo list strips it before moving the
        # file back.
        for target in keyword_targets:
            warning, undo_copy = _embed_document_keyword(target, sid, backup=backup)
            if warning is not None:
                keyword_warnings.append(warning)
                continue
            embedded_in.append(target)
            undo_copies.append(undo_copy)
            undo.append((f'remove the SOURCE: {sid} keyword from {target.name}',
                         _document_keyword_undo(target, undo_copy)))

        _write_records_that_follow(follow, undo)
        _write_new_record(record_path, text)
        undo.append((f'delete the half-written record {record_path.name}',
                     lambda: record_path.unlink(missing_ok=True)))

        if back_notes is not None:
            back_said = back_notes.read_bytes()
            back_notes.unlink()
            undo.append((f'bring back {back_notes.name}', lambda: back_notes.write_bytes(back_said)))
        if sidecar is not None:
            sidecar.unlink()
    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C mid-run is not a rollback (that path stays as it was), but the
        # private pre-write copies must not be left behind in TEMP (#253 review).
        _discard_undo_copies(undo_copies)
        raise
    except Exception as e:
        failed = _run_undo(undo)
        if failed:
            if report is not None:
                report['rollback_incomplete'] = True
            print(f'ERROR: processing failed, and the rollback could not finish: {e}',
                  file=sys.stderr)
            print(could_not_undo(failed, _lint_names_it()), file=sys.stderr)
        else:
            print(f'ERROR: processing failed, rolled back: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _discard_undo_copies(undo_copies)
    if keyword_targets:
        _flush_backup_messages(backup)
    _say_which_id(sid, again, dry_run=False)
    if not in_place:
        print(f'Renamed {file_path.name} -> {dest_display}')
    if back_sibling is not None:
        back_display = (back_new_path.name if back_new_path.parent == back_sibling.parent
                        else _rel(back_new_path, archive_root))
        print(f'Also renamed {back_sibling.name} -> {back_display} (role: back - '
              f'found beside {file_path.name} and attached automatically)')
    for target in embedded_in:
        print(f'Embedded SOURCE: {sid} in {target.name}')
    for warning in keyword_warnings:
        print(warning, file=sys.stderr)
    _say_who_follows(follow, dry_run=False)
    print(f'Scaffolded {_rel(record_path, archive_root)}')
    if people:
        print(f'Listed people: {", ".join(people)}')
    if sidecar is not None:
        print(f'Consumed stub {sidecar.name} (notes -> ## Notes)')
    if back_notes is not None:
        print(f'Deleted stub {back_notes.name} ({_SAYS_NOTHING})')
    _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=False)
    return EXIT_CLEAN


def _pointer_provenance(sidecar_meta: dict) -> str | None:
    """Provenance text for a case-(c) pointer-only source, folding in the
    human's own `asset_path` shorthand when the sidecar carries one
    (`fha capture --path`, TOOLING_INGESTION §2.6) alongside any hand-written
    `provenance:` note - concatenated, not overwritten, so a human note
    survives being processed alongside a captured location hint.

    Uses `asset_path` (the location exactly as the human typed it - "their
    own shorthand may be meaningful to them", `capture.py`'s
    `run_capture_path` docstring) rather than `asset_path_absolute`: the
    absolute form is a machine-specific path, and a source record is a
    long-lived file that may travel in a packet or export, where a local
    absolute path has no business appearing (AGENTS_TOOLING's privacy rule
    against local absolute paths in exported/committed output).
    """
    existing = _sidecar_str(sidecar_meta, 'provenance')
    asset_path = _sidecar_str(sidecar_meta, 'asset_path')
    if not asset_path:
        return existing
    location_note = f'Original not copied into the archive - last known location: {asset_path}.'
    return f'{existing}\n{location_note}' if existing else location_note


def process_pointer_only(
    archive_root: Path,
    fha_config: dict,
    sidecar: Path,
    *,
    source_type: str | None = None,
    slug: str | None = None,
    title: str | None = None,
    source_date: str | None = None,
    dry_run: bool,
    source_id: str | None = None,
    report: dict | None = None,
    people: list[str] | None = None,
) -> int:
    """TOOLING §13b case (c): mint a source record with no asset.

    Only reached when `_companion_for_sidecar` found no same-stem file *and*
    the stub explicitly flags `asset_elsewhere: true`. Two pointer-only
    shapes are accepted: citation + `external_links` (the page merely says
    "record held at the county courthouse"), or `asset_path` (a
    `fha capture --path` stub - a specific asset known to exist but that
    must never be copied/moved; TOOLING_INGESTION §2.6). Either is enough to
    mint; a stub with neither refuses, naming the fix. Every other
    no-companion case still refuses in `_companion_for_sidecar`.

    `source_id`/`report` are `process_document`'s same mint-override/
    report-back pair - see its docstring.
    """
    sidecar_meta, notes_body = _read_notes(sidecar, sidecar.name, report, dry_run, alone=True, title=title,
                                           source_type=source_type, source_date=source_date)
    resolved_type = source_type or _DEFAULT_DOCUMENT_TYPE
    if source_type is None and sidecar_meta.get('source_type'):
        resolved_type = str(sidecar_meta['source_type'])
    if resolved_type not in SOURCE_TYPES:
        raise ProcessError(
            f'{format_source_type_error(resolved_type, where="--type" if source_type else "source_type")} '
            'Fix the sidecar, or pass --type with one of those values.'
        )
    source_type = resolved_type

    final_title = title or (
        str(sidecar_meta['title']) if sidecar_meta.get('title')
        else _title_from_name(sidecar.stem)
    )
    external_links = _sidecar_external_links(sidecar_meta)
    asset_path = _sidecar_str(sidecar_meta, 'asset_path')
    if not external_links and not asset_path:
        raise ProcessError(
            f'{sidecar.name} flags asset_elsewhere but has neither external_links '
            'nor asset_path; add at least one before processing.'
        )

    sid = _mint_one_source_id(archive_root, source_id=source_id)
    if report is not None:
        report['source_id'] = sid
    final_slug = _derive_slug(slug, final_title, sidecar)
    record_path = archive_root / 'sources' / _record_subdir(source_type) / f'{final_slug}_{sid}.md'
    if record_path.exists():
        raise ProcessError(f'record already exists: {_rel(record_path, archive_root)}')
    if report is not None:
        report.update(title=final_title, type=source_type, record=record_path, files=[])

    text = _scaffold_text(
        sid, final_title, source_type, [],
        notes_body=notes_body,
        people=people or None,
        people_names=_people_names(archive_root, people),
        links=_links_for(archive_root, fha_config),
        **{**_fields_from_notes(sidecar_meta, sidecar.name, source_date),
           'provenance': _pointer_provenance(sidecar_meta)},
    )

    if dry_run:
        print(f'[dry-run] Would mint {sid}')
        print(f'[dry-run] Would scaffold {_rel(record_path, archive_root)} (no asset - asset-elsewhere)')
        if people:
            print(f'[dry-run] people: {", ".join(people)}')
        print(f'[dry-run] Would delete stub {sidecar.name} (its notes -> ## Notes)')
        return EXIT_CLEAN

    try:
        _write_new_record(record_path, text)
        sidecar.unlink()
    except Exception as e:
        record_path.unlink(missing_ok=True)
        print(f'ERROR: processing failed, rolled back: {e}', file=sys.stderr)
        return EXIT_FAILURE

    print(f'Minted {sid}')
    print(f'Scaffolded {_rel(record_path, archive_root)} (asset-elsewhere; no companion file)')
    if people:
        print(f'Listed people: {", ".join(people)}')
    print(f'Consumed stub {sidecar.name} (notes -> ## Notes)')
    return EXIT_CLEAN


def process_photo(
    archive_root: Path,
    fha_config: dict,
    file_path: Path,
    *,
    slug: str | None,
    title: str | None,
    source_date: str | None,
    dry_run: bool,
    source_type: str | None = None,
    people: list[str] | None = None,
    real_path: Path | None = None,
    source_id: str | None = None,
    report: dict | None = None,
    backup: OriginalBackup | None = None,
    original_name: str | None = None,
    make_again: bool = False,
) -> int:
    """Embed a SOURCE keyword in a photo and scaffold its source record.

    Photos are never renamed. The keyword write is the risky step and happens
    first: if exiftool fails, nothing is scaffolded (TOOLING §6 "abort on
    failure, do not scaffold"). If the scaffold then fails, the just-written
    keyword is removed so the photo is not left half-processed.

    `source_type` is reached only by a file that ALREADY lives in the photos
    root and was given a non-photo `--type` (a census sheet the human filed
    into the photo library before deciding what it was). `fha process` may
    never carry a file out of that root - only `fha process refile` may, and
    only with the human's yes (SPEC §12.1) - so the flag is honoured as far as
    the spec allows: the record is typed and filed as he asked, the file stays
    exactly where it is, and the caller is told refile is how it moves.
    Defaults to `photo`, the ordinary case.

    `people` is a validated list of P-ids from `--people`; each is written as
    a bare keyword in the same exiftool call as SOURCE: (one atomic write, one
    rollback path), and also lands in the source record's `people:` field so
    `fha index` + `fha find --related P-xxx` work without any face-region
    placement (the no-photo-manager path, TOOLING §FAQ).

    `original_name` is the `.jfif` name a photo filed as `.jpg` came in under,
    recorded as `original_filename:`. A photo that kept its name has none.

    `real_path` is set only on a dry-run inbox relocation, where `file_path`
    is the virtual post-move destination (nothing was moved). The photo's
    bytes - its embedded keywords - and any sidecar still live at `real_path`,
    so those reads target it: the preview then refuses an already-processed
    photo and carries the stub's hints exactly as the live run would. All
    destination-shaped output (alias, record path, the embed line) keeps using
    `file_path` - the live run's post-move reality.

    `source_id`/`report` are `process_document`'s same mint-override/
    report-back pair - see its docstring. So is `make_again`: a photo that
    carries the id of a source that is not there keeps it, and nothing is
    written into it for that.
    """
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    _require_contained(
        file_path, photos_root, root_label='photos root',
        message=_outside_roots_message(
            file_path, archive_root, fha_config, root=photos_root,
            root_label='photos root', doing='processing'),
    )
    on_disk = real_path if real_path is not None else file_path
    _refuse_half_written(on_disk)

    # Read all keywords at once: one exiftool call detects a pre-existing SOURCE:
    # keyword (refuses re-processing) and identifies which P-ids from --people are
    # already present. Only the absent ones are embedded and rolled back; ExifTool's
    # -= operator removes every occurrence of a value, so rolling back a P-id that
    # predated this run would delete it permanently.
    if dry_run:
        try:
            raw_kws = _run_exiftool_read_keywords(on_disk)
        except RuntimeError as e:
            print(f'WARNING: could not read existing keywords from {on_disk.name}: {e}',
                  file=sys.stderr)
            raw_kws = []
    else:
        raw_kws = _run_exiftool_read_keywords(on_disk)
    existing = next(
        (mo.group(1).lower() for kw in raw_kws if (mo := _SOURCE_KEYWORD_RE.match(kw.strip()))),
        None,
    )
    again = _id_to_file_again(archive_root, fha_config, on_disk, existing, make_again)
    if existing and again is None:
        raise ProcessError(
            f'{file_path.name} already carries SOURCE: {fmt_id_display(existing)}; '
            'it looks already processed. Refusing to mint a second ID.'
        )
    # Case-blind: a photo an older tool tagged `P-…` already names the person,
    # and a lowercase `p-…` beside it would show two tags for one person.
    existing_pids = {normalize_id(kw) for kw in raw_kws if id_type_of(kw.strip()) == 'P'}
    new_people = [p for p in (people or []) if normalize_id(p) not in existing_pids]

    final_title = title or _title_from_name(file_path.stem)
    sidecar = _find_sidecar(on_disk)
    notes_body = None
    sidecar_meta: dict = {}
    if sidecar is not None:
        sidecar_meta, notes_body = _read_notes(sidecar, on_disk.name, report, dry_run, title=title,
                                               source_type=source_type, source_date=source_date)
        source_type = source_type or _type_in_notes(sidecar, sidecar_meta)
        if title is None and sidecar_meta.get('title'):
            final_title = str(sidecar_meta['title'])

    sid = fmt_id_display(again) if again else _mint_one_source_id(archive_root, source_id=source_id)
    to_write = None if again else sid       # the source keyword it still lacks
    if report is not None:
        report['source_id'] = sid
    final_slug = _derive_slug(slug, final_title if title is None else title, file_path)
    resolved_type = source_type or _PHOTO_SOURCE_TYPE
    record_path = archive_root / 'sources' / _record_subdir(resolved_type) / f'{final_slug}_{sid}.md'
    file_alias = path_to_alias(file_path, _PHOTO_DIR, fha_config, archive_root)

    if record_path.exists():
        raise ProcessError(f'record already exists: {_rel(record_path, archive_root)}')
    if report is not None:
        report.update(title=final_title, type=resolved_type, record=record_path,
                      files=[(on_disk, file_path)])

    text = _scaffold_text(
        sid, final_title, resolved_type,
        [{'file': file_alias, 'is_primary': True,
          'original_filename': _hinted_original_name(sidecar_meta) or original_name}],
        notes_body=notes_body,
        people=people or None,
        people_names=_people_names(archive_root, people),
        links=_links_for(archive_root, fha_config),
        **_fields_from_notes(sidecar_meta, sidecar.name if sidecar else file_path.name, source_date),
    )

    written = None if to_write or new_people else []        # for the word about safety copies
    if dry_run:
        # Announce-only: says where the safety copy would go (or that none is
        # configured) and writes nothing - a preview must show the guard the
        # live run would apply, or it is not a preview of that run.
        _open_backup(archive_root, fha_config, backup, written)
        _say_which_id(sid, again, dry_run=True)
        kw_desc = ' + '.join(([f'SOURCE: {sid}'] if to_write else [])
                             + ([f'{len(new_people)} P-id keyword(s)'] if new_people else []))
        if kw_desc:
            print(f'[dry-run] Would embed {kw_desc} in {file_path.name} (no rename)')
        print(f'[dry-run] Would scaffold {_rel(record_path, archive_root)}')
        if note := _photo_root_type_note(sid, resolved_type):
            print(f'[dry-run] {note}')
        if new_people:
            print(f'[dry-run] people: {", ".join(new_people)}')
        if sidecar is not None:
            print(f'[dry-run] Would delete stub {sidecar.name} (its notes -> ## Notes)')
        _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=True)
        return EXIT_CLEAN

    backup = _open_backup(archive_root, fha_config, backup, written)
    err = _tag_photo(file_path, to_write, new_people, backup=backup)
    if err is not None:
        print(f'ERROR: exiftool could not embed SOURCE keyword in {file_path.name}: {err}',
              file=sys.stderr)
        print('Nothing was scaffolded.', file=sys.stderr)
        return EXIT_FAILURE

    try:
        _write_new_record(record_path, text)
        if sidecar is not None:
            sidecar.unlink()
    except Exception as e:
        try:
            record_path.unlink(missing_ok=True)
        except Exception:
            pass
        try:
            rollback_err = _untag_photo(file_path, to_write, new_people, backup=backup)
        except RuntimeError as rollback_exc:
            rollback_err = str(rollback_exc)
        what = f'SOURCE: {sid}' if to_write else 'the people'
        print(f'ERROR: SOURCE keyword was embedded in {file_path.name} but the record '
              f'could not be written: {e}' if to_write else
              f'ERROR: the record of {file_path.name} could not be written: {e}', file=sys.stderr)
        if rollback_err is not None:
            if report is not None:
                report['rollback_incomplete'] = True
            print(f'WARNING: could not roll back {what} from {file_path.name}: '
                  f'{rollback_err}', file=sys.stderr)
        elif to_write or new_people:
            print(f'Rolled back {what} from {file_path.name}.', file=sys.stderr)
        return EXIT_FAILURE

    _flush_backup_messages(backup)
    _say_which_id(sid, again, dry_run=False)
    if to_write:
        print(f'Embedded SOURCE: {sid} in {file_path.name} (not renamed)')
    if new_people:
        print(f'Tagged people: {", ".join(new_people)}')
    print(f'Scaffolded {_rel(record_path, archive_root)}')
    if note := _photo_root_type_note(sid, resolved_type):
        print(note)
    if sidecar is not None:
        print(f'Consumed stub {sidecar.name} (notes -> ## Notes)')
    _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=False)
    return EXIT_CLEAN


def _photo_root_type_note(sid: str, resolved_type: str) -> str | None:
    """The next step for a non-photo record whose file sits in the photo library.

    `fha process` never carries a file out of the photos root (SPEC §12.1;
    only `fha process refile` may, and only with the human's yes), so a
    photos-root file given a non-photo `--type` gets the record it asked for
    and keeps its place. That is half an answer unless he is told the other
    half, so this names refile - the one verb allowed to move it - with the
    command already filled in. Returns None for an ordinary photo, which needs
    no explanation at all.
    """
    if resolved_type == _PHOTO_SOURCE_TYPE:
        return None
    return (f'This file lives in your photo library, so it stays there and the record '
            f'is typed {resolved_type}. If the scan itself belongs with your records '
            f'instead, run `{_fha(f"process refile {sid} --to documents --type {resolved_type}")}`.')


def _read_photo_ids(file_path: Path, dry_run: bool) -> tuple[str | None, set[str]]:
    """A photo's embedded s-id (or None) and the p-ids it is already tagged
    with, from one read.

    The p-ids matter for the rollback: removing a keyword takes out every copy
    of it, so only the tags this run adds may be taken back. On a live run a
    read failure propagates (RuntimeError); on dry-run it becomes a warning,
    so a machine without exiftool still gets a preview.
    """
    try:
        keywords = _run_exiftool_read_keywords(file_path)
    except RuntimeError as e:
        if not dry_run:
            raise
        print(f'WARNING: could not read existing keywords from {file_path.name}: {e}',
              file=sys.stderr)
        return None, set()
    sid = next((m.group(1).lower() for kw in keywords
                if (m := _SOURCE_KEYWORD_RE.match(kw.strip()))), None)
    return sid, {normalize_id(kw) for kw in keywords if id_type_of(kw.strip()) == 'P'}


def process_photo_group(
    archive_root: Path,
    fha_config: dict,
    members: list[Path],
    *,
    slug: str | None,
    title: str | None,
    source_date: str | None,
    dry_run: bool,
    source_type: str | None = None,
    people: list[str] | None = None,
    real_paths: dict[Path, Path] | None = None,
    backup: OriginalBackup | None = None,
    original_names: dict[Path, str] | None = None,
    source_id: str | None = None,
    report: dict | None = None,
    make_again: bool = False,
    empty_notes: list[Path] | None = None,
) -> int:
    """Process a variation set as ONE source sharing a single S-id.

    Every member is a photo under the photos root; none is renamed. The chosen
    primary (the plain scan - `select_variation_primary`) carries `is_primary:
    true`, the rest carry their role/copy annotation derived from the filename
    grammar. The keyword writes happen before the record (the process_photo
    discipline) and the whole set is transactional: if any embed fails, the
    keywords already written are removed; if the record write fails, both the
    keywords and the record are rolled back, so an interrupted run never leaves
    a half-tagged set. `people` (P-ids from `--people`) are written as bare
    keywords on every member of the group and land in the source record's
    `people:` list - same atomic-write discipline as for a single photo.

    `real_paths` maps a member that is a virtual dry-run inbox destination
    (nothing was moved) to the file's real on-disk location, so keyword reads
    and sidecar discovery run against reality - the process_photo `real_path`
    contract, extended to a set where at most one member (the relocated file)
    is virtual. Members not in the map are on disk where they claim to be.
    `original_names` maps a member filed as `.jpg` to its `.jfif` name
    (process_photo's `original_name`).

    `source_type` is process_photo's - a non-photo `--type` on a set that
    already lives in the photos root types the record and moves nothing. See
    that function's docstring for why the flag cannot move these files.
    `source_id`/`report` are `process_document`'s mint-override/report-back
    pair, for a batch, which files the set under the id its preview showed.
    With `make_again` a set may hold photos that carry one id no source has
    (`process_photo`); the others get that id too. `empty_notes` are the notes
    files of the other members, which say nothing: they are deleted unread.
    """
    members = sorted(members)
    real_paths = real_paths or {}
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    for m in members:
        _require_contained(
            m, photos_root, root_label='photos root',
            message=(
                f'{m.name} is not under the configured photos root '
                f'({_rel(photos_root, archive_root)}); file the whole set there before processing.'
            ),
        )

    # Refuse the set if any member is already processed, and collect per-member
    # existing P-id keywords so rollback only removes the ones this run added.
    # ExifTool's -= operator removes every occurrence of a value, so rolling back
    # a P-id keyword that predated this run would delete it permanently.
    per_member_new_people: dict[Path, list[str]] = {}
    again: str | None = None
    carries: set[Path] = set()
    _refuse_half_written(*(real_paths.get(m, m) for m in members))
    for m in members:
        m_on_disk = real_paths.get(m, m)
        if dry_run:
            try:
                raw_kws = _run_exiftool_read_keywords(m_on_disk)
            except RuntimeError as e:
                print(f'WARNING: could not read existing keywords from {m_on_disk.name}: {e}',
                      file=sys.stderr)
                raw_kws = []
        else:
            raw_kws = _run_exiftool_read_keywords(m_on_disk)
        existing_source = next(
            (mo.group(1).lower() for kw in raw_kws if (mo := _SOURCE_KEYWORD_RE.match(kw.strip()))),
            None,
        )
        if existing_source:
            lost = _id_to_file_again(archive_root, fha_config, m_on_disk, existing_source, make_again)
            if lost is None or again not in (None, lost):
                raise ProcessError(
                    f'{m.name} already carries SOURCE: {fmt_id_display(existing_source)}; the set looks '
                    'partly processed. Attach the rest with --more instead.'
                )
            again = lost
            carries.add(m)
        existing_pids = {normalize_id(kw) for kw in raw_kws if id_type_of(kw.strip()) == 'P'}
        per_member_new_people[m] = [p for p in (people or [])
                                    if normalize_id(p) not in existing_pids]

    primary = select_variation_primary(members, lambda p: parse_media_filename(p.stem))
    ordered = [primary] + [m for m in members if m != primary]

    final_title = title or _title_from_name(primary.stem)
    sidecar = _find_sidecar(real_paths.get(primary, primary))
    notes_body = None
    sidecar_meta: dict = {}
    if sidecar is not None:
        sidecar_meta, notes_body = _read_notes(sidecar, primary.name, report, dry_run, title=title,
                                               source_type=source_type, source_date=source_date)
        source_type = source_type or _type_in_notes(sidecar, sidecar_meta)
        if title is None and sidecar_meta.get('title'):
            final_title = str(sidecar_meta['title'])

    sid = fmt_id_display(again) if again else _mint_one_source_id(archive_root, source_id=source_id)
    to_write = {m: None if m in carries else sid for m in members}      # the source keyword each lacks
    final_slug = _derive_slug(slug, final_title if title is None else title, primary)
    resolved_type = source_type or _PHOTO_SOURCE_TYPE
    record_path = archive_root / 'sources' / _record_subdir(resolved_type) / f'{final_slug}_{sid}.md'
    if record_path.exists():
        raise ProcessError(f'record already exists: {_rel(record_path, archive_root)}')
    if report is not None:
        report.update(source_id=sid, title=final_title, type=resolved_type, record=record_path,
                      files=[(real_paths.get(m, m), m) for m in ordered])

    file_entries = []
    for m in ordered:
        is_primary = m == primary
        role, copy = _variation_role_copy(m, is_primary)
        entry = {
            'file': path_to_alias(m, _PHOTO_DIR, fha_config, archive_root),
            'role': role,
            'is_primary': is_primary,
        }
        if copy:
            entry['copy'] = copy
        entry['original_filename'] = (
            (_hinted_original_name(sidecar_meta) if is_primary else None)
            or (original_names or {}).get(m))
        file_entries.append(entry)

    text = _scaffold_text(
        sid, final_title, resolved_type, file_entries,
        notes_body=notes_body,
        people=people or None,
        people_names=_people_names(archive_root, people),
        links=_links_for(archive_root, fha_config),
        **_fields_from_notes(sidecar_meta, sidecar.name if sidecar else primary.name, source_date),
    )

    written = None if any([*to_write.values(), *per_member_new_people.values()]) else []
    if dry_run:
        _open_backup(archive_root, fha_config, backup, written)
        _say_which_id(sid, again, dry_run=True, what=f' for a {len(members)}-file variation set')
        for m in ordered:
            tag = 'primary' if m == primary else _variation_role_copy(m, False)[0]
            if to_write[m]:
                print(f'[dry-run] Would embed SOURCE: {sid} in {m.name} ({tag}, no rename)')
        if people:
            print(f'[dry-run] people: {", ".join(people)} (keyword on every member)')
        print(f'[dry-run] Would scaffold {_rel(record_path, archive_root)}')
        if note := _photo_root_type_note(sid, resolved_type):
            print(f'[dry-run] {note}')
        if sidecar is not None:
            print(f'[dry-run] Would delete stub {sidecar.name} (its notes -> ## Notes)')
        for notes in empty_notes or ():
            print(f'[dry-run] Would delete stub {notes.name} ({_SAYS_NOTHING})')
        _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=True)
        return EXIT_CLEAN

    backup = _open_backup(archive_root, fha_config, backup, written)
    embedded: list[Path] = []
    deleted: dict[Path, bytes] = {}
    try:
        for m in ordered:
            err = _tag_photo(m, to_write[m], per_member_new_people[m], backup=backup)
            if err is not None:
                raise RuntimeError(f'exiftool could not embed SOURCE keyword in {m.name}: {err}')
            embedded.append(m)
        _write_new_record(record_path, text)
        for notes in empty_notes or ():
            said = notes.read_bytes()
            notes.unlink()
            deleted[notes] = said
        if sidecar is not None:
            sidecar.unlink()
    except Exception as e:
        # Best-effort unwind that keeps its failures instead of swallowing them:
        # a SOURCE keyword left on a photo after the record is gone is a real
        # inconsistency, and the owner has to be told when one survives.
        failed: list[str] = []
        for notes, said in deleted.items():
            try:
                notes.write_bytes(said)
            except Exception as undo_exc:
                failed.append(f'bring back {notes.name} ({undo_exc})')
        try:
            record_path.unlink(missing_ok=True)
        except Exception as undo_exc:
            failed.append(f'delete the half-written record {record_path.name} ({undo_exc})')
        for m in reversed(embedded):
            try:
                kw_err = _untag_photo(m, to_write[m], per_member_new_people[m], backup=backup)
            except RuntimeError as kw_exc:
                kw_err = str(kw_exc)
            if kw_err is not None:
                failed.append(f'remove the SOURCE: {sid} keyword from {m.name} ({kw_err})')
        if failed:
            if report is not None:
                report['rollback_incomplete'] = True
            print(f'ERROR: processing the variation set failed, and the rollback '
                  f'could not finish: {e}', file=sys.stderr)
            print(could_not_undo(failed, _lint_names_it()), file=sys.stderr)
        else:
            print(f'ERROR: processing the variation set failed, rolled back: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _flush_backup_messages(backup)
    _say_which_id(sid, again, dry_run=False)
    for m in ordered:
        tag = 'primary' if m == primary else _variation_role_copy(m, False)[0]
        if to_write[m]:
            print(f'Embedded SOURCE: {sid} in {m.name} ({tag}, not renamed)')
    if people:
        print(f'Tagged people: {", ".join(people)} (on all {len(members)} files)')
    print(f'Scaffolded {_rel(record_path, archive_root)} with {len(members)} files')
    if note := _photo_root_type_note(sid, resolved_type):
        print(note)
    if sidecar is not None:
        print(f'Consumed stub {sidecar.name} (notes -> ## Notes)')
    for notes in empty_notes or ():
        print(f'Deleted stub {notes.name} ({_SAYS_NOTHING})')
    _say_held_volume(archive_root, fha_config, text, sid, report, dry_run=False)
    return EXIT_CLEAN


def _process_variation_set(
    archive_root: Path,
    fha_config: dict,
    members: list[Path],
    *,
    slug: str | None,
    title: str | None,
    source_date: str | None,
    dry_run: bool,
    source_type: str | None = None,
    people: list[str] | None = None,
    real_paths: dict[Path, Path] | None = None,
    source_id: str | None = None,
    report: dict | None = None,
    backup: OriginalBackup | None = None,
    variants: str | None = None,
    original_names: dict[Path, str] | None = None,
    make_again: bool = False,
    empty_notes: list[Path] | None = None,
) -> int:
    """Surface a variation set and process it per the human's one/separate/skip choice.

    A single-member set has no ambiguity and is processed straight through. For a
    real set the TOOLING §6 prompt is shown with the batch-type label, then:
    `one` mints a shared S-id over the whole set (process_photo_group); `separate`
    processes each member as its own source; `skip` (also blank or anything
    unrecognized - never mutate on an unclear answer) defers the set.

    `real_paths` (the process_photo_group contract) maps a virtual dry-run
    inbox destination to its real on-disk location; it is threaded into every
    processing branch so preview reads stay against reality. `source_type` is
    threaded the same way - a non-photo `--type` on files already in the photo
    library types the record wherever the human's one/separate choice lands.

    `source_id`/`report` (`process_document`'s mint-override/report-back
    pair) are only meaningful for the single-member fast path below - a real
    variation set always mints through the interactive one/separate/skip
    choice, which `fha serve` cannot drive (TOOLING §6's prompt needs a
    human), so no caller ever has a previewed id to pass for those branches.

    `variants` is `--variants one|separate` (#249): the answer to the prompt,
    given up front, so an agent or a script can process a front/back pair
    without a keyboard. Without it the prompt is asked as before; when there
    is no one to answer it (stdin closed or empty), the run stops with a
    sentence naming the flag rather than Python's bare "EOF when reading a
    line", and nothing has been written.
    """
    members = sorted(members)
    real_paths = real_paths or {}
    if len(members) == 1:
        return process_photo(archive_root, fha_config, members[0],
                             slug=slug, title=title, source_date=source_date,
                             dry_run=dry_run, source_type=source_type, people=people,
                             real_path=real_paths.get(members[0]),
                             source_id=source_id, report=report, backup=backup,
                             original_name=(original_names or {}).get(members[0]),
                             make_again=make_again)

    primary = select_variation_primary(members, lambda p: parse_media_filename(p.stem))
    letter, desc = _batch_type(members)
    print(f'Found {len(members)} files that appear to be variations of the same photo '
          f'(batch type {letter} - {desc}):')
    for m in members:
        if m == primary:
            label = '[primary]'
        else:
            role, copy = _variation_role_copy(m, False)
            label = f'[role: {role}{f", copy {copy}" if copy else ""}]'
        print(f'  {m.name}  {label}')

    if variants:
        answer = variants
        print(f'Processing them as {"ONE source" if variants == "one" else "separate sources"} '
              f'(--variants {variants}).')
    else:
        try:
            answer = _prompt('Process as ONE source (shared S-id) or separately? '
                             '[one / separate / skip]: ').strip().lower()
        except EOFError:
            raise ProcessError(
                f'{primary.name} has {len(members) - 1} variation(s) beside it, and '
                'there is no one here to answer whether they are one photo or '
                'separate ones. Re-run with --variants one (one source for the '
                'whole set - a front and its back, say) or --variants separate '
                '(a source for each file). Nothing was written.') from None
    if answer.startswith('one') or answer == 'o':
        return process_photo_group(archive_root, fha_config, members,
                                   slug=slug, title=title, source_date=source_date,
                                   dry_run=dry_run, source_type=source_type,
                                   people=people,
                                   real_paths=real_paths or None, backup=backup,
                                   original_names=original_names,
                                   source_id=source_id, report=report, make_again=make_again,
                                   empty_notes=empty_notes)
    if answer.startswith('sep'):
        rc = EXIT_CLEAN
        for m in members:
            rc = max(rc, process_photo(archive_root, fha_config, m,
                                       slug=None, title=None, source_date=source_date,
                                       dry_run=dry_run, source_type=source_type,
                                       people=people,
                                       real_path=real_paths.get(m), backup=backup,
                                       original_name=(original_names or {}).get(m),
                                       make_again=make_again))
        return rc
    print('Skipped - deferred to a later session.')
    if report is not None:
        # The caller may have filed the photo out of the inbox to get here;
        # a skip files nothing, so it puts the photo back (PR #287 review).
        report['skipped'] = True
    return EXIT_CLEAN


def _parse_selection(text: str, count: int) -> list[int]:
    """Parse a triage selection ("all", "1,3", "2 4") into 0-based indices.

    Out-of-range or non-numeric tokens are dropped with a warning rather than
    aborting the whole selection - a fat-fingered "1, 9" on a 3-group list still
    processes group 1. Returns indices in input order, de-duplicated.
    """
    text = text.strip().lower()
    if not text:
        return []
    if text == 'all':
        return list(range(count))
    out: list[int] = []
    for token in re.split(r'[,\s]+', text):
        if not token:
            continue
        if not token.isdigit():
            print(f'WARNING: ignoring non-numeric selection {token!r}', file=sys.stderr)
            continue
        idx = int(token) - 1
        if idx < 0 or idx >= count:
            print(f'WARNING: ignoring out-of-range selection {token!r}', file=sys.stderr)
            continue
        if idx not in out:
            out.append(idx)
    return out


def process_folder(
    archive_root: Path,
    fha_config: dict,
    folder: Path,
    *,
    source_date: str | None,
    dry_run: bool,
    source_type: str | None = None,
    people: list[str] | None = None,
    backup: OriginalBackup | None = None,
    variants: str | None = None,
) -> int:
    """Triage a folder's unprocessed photos, then process selected groups.

    The folder's top-level photo files (by extension, excluding sidecars and any
    file already carrying an `_{S-id}` name) are grouped into variation sets by
    the shared `grouping_stem`, ranked by the same evidence signals
    `fha photoindex triage` uses, and listed for selection. The human picks
    groups (numbers, a comma/space list, or `all`); each chosen group is then
    run through the one/separate/skip flow. Non-recursive: a folder *containing*
    a `notes.md` is a bundle (process_bundle), handled before we get here.

    `source_type` is `--type`, threaded down to every selected group so the
    flag is honoured here too rather than quietly dropped on the folder path.
    Nothing moves: a triage folder's files are already filed, so the type
    lands on the records only (see `process_photo`).
    """
    photo_files = sorted(
        p for p in folder.iterdir()
        if p.is_file() and _is_photo_ext(p)
        and not _is_sidecar_path(p) and not _filename_has_source_id(p)
    )
    if not photo_files:
        print(f'No unprocessed photo files found in {folder.name}.')
        return EXIT_CLEAN

    groups: dict[str, list[Path]] = {}
    for p in photo_files:
        groups.setdefault(grouping_stem(parse_media_filename(p.stem)), []).append(p)

    metas = _read_folder_metas(photo_files)
    scored = []
    for members in groups.values():
        primary = select_variation_primary(members, lambda p: parse_media_filename(p.stem))
        score, signals = _score_photo_group(members, metas)
        scored.append({'members': sorted(members), 'primary': primary,
                       'score': score, 'signals': signals})
    scored.sort(key=lambda c: (-c['score'], c['primary'].name))

    print(f'{len(scored)} unprocessed photo group(s) in {folder.name}, by triage score:')
    for i, c in enumerate(scored, 1):
        signals = ', '.join(c['signals']) if c['signals'] else 'no signals'
        extra = f' (+{len(c["members"]) - 1} variant)' if len(c['members']) > 1 else ''
        print(f'  {i:>2}. {c["primary"].name}{extra}  score={c["score"]:+d}  [{signals}]')

    try:
        answer = _prompt('Select groups to process (numbers, comma-list, or "all"; blank to skip): ')
    except EOFError:
        raise ProcessError(
            f'Folder triage asks which of the {len(scored)} group(s) in {folder.name} to '
            'process, and there is no one here to answer. Process one photo at a '
            f'time instead, e.g. `{_fha("process <photo> --variants one")}`. Nothing was '
            'written.') from None
    chosen = _parse_selection(answer, len(scored))
    if not chosen:
        print('Nothing selected.')
        return EXIT_CLEAN

    listing = _listing_where_they_lie(archive_root, fha_config, [p for i in chosen for p in scored[i]['members']])
    left = {i: why for i in chosen if (why := _why_on_record(archive_root, fha_config, scored[i]['members'], listing))}
    for why in left.values():
        print(f'Left where it is: {why}', file=sys.stderr)
    chosen = [i for i in chosen if i not in left]
    if not chosen:
        return EXIT_ERRORS

    # One policy for the whole triage run, built here rather than per group:
    # a folder of twelve sets must not say "no safety copies are being kept"
    # twelve times, and its copy report is the run's total.
    if backup is None:
        backup = OriginalBackup(archive_root, fha_config)
    rc = EXIT_WARNINGS if left else EXIT_CLEAN
    for idx in chosen:
        members = scored[idx]['members']
        with one_part(_typed_path(scored[idx]['primary'], fha_config, archive_root), len(chosen), members):
            rc = max(rc, _process_variation_set(
                archive_root, fha_config, members, slug=None, title=None,
                source_date=source_date, dry_run=dry_run, source_type=source_type,
                people=people, backup=backup, variants=variants))
    return rc


_ANCESTRY_PHOTO_NAME_RE = re.compile(
    r'^ancestry-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-photo\.[a-z0-9]+$', re.I)


def _photo_already_filed_message(archive_root: Path, fha_config: dict, dest: Path, src: Path,
                                 folder: Path, *, named_in_notes: bool = False) -> str:
    """What to say when a bundle's photo would land on a name the photo library
    already holds. The filed photo is never renamed, and nothing is changed.

      * The same picture (`picture_data_hash`, which a keyword write does not
        change): a second copy, which she may delete if it adds nothing.
      * Both named for one shared Ancestry photo (`ancestry-{id}-photo`): a
        second version of that photo - a larger download, say - which
        `--more` keeps with the source that holds it.
      * Two pictures that differ: a different photo that only shares the
        name. Never called a copy, never offered for deletion.
      * Neither picture readable (a TIFF, a HEIC): the tools cannot tell, so
        both possibilities are named.

    A name alone never earns advice to delete (PR #258 rounds 4-5). In a
    capture bundle the file is named in its notes.md, so a rename must be
    made in both places, or processing the folder again refuses it. The
    source holding the filed photo is named when a record's `files:` names
    its path (a text search of sources/, run only on this refusal)."""
    alias = path_to_alias(dest, _PHOTO_DIR, fha_config, archive_root)
    holder = None
    sources_dir = archive_root / 'sources'
    if sources_dir.is_dir():
        for rec in sources_dir.rglob('*.md'):
            try:
                text = rec.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            if alias in text:
                m = re.search(r'^id:\s*["\']?(S-[0-9a-z]{10})', text, re.M | re.I)
                holder = m.group(1) if m else None
                break
    where = f'source {fmt_id_display(holder)}' if holder else 'a source in your archive'
    # Every path is written in the form `fha process` reads back as typed,
    # wherever the inbox and the photo library live (`_resolve_input_file`
    # maps `inbox/…` and `photos/…` to their configured folders).
    shown = path_to_alias(folder, 'inbox', fha_config, archive_root)
    src_shown = path_to_alias(src, 'inbox', fha_config, archive_root)
    rename = (f'rename {src.name} in {shown} - and the same name in that folder\'s notes.md, which lists it - '
              if named_in_notes else f'rename {src.name} in {shown} ')
    filed_hash = picture_data_hash(dest)
    this_hash = picture_data_hash(src)
    if filed_hash is not None and filed_hash == this_hash:
        return (f'this photo ({dest.name}) is already in your photo library, filed as {where}. '
                f'{shown} is a second copy of the same photo. Delete that folder if it adds '
                f'nothing; if it holds a file the source lacks, attach that file to the source with '
                f'`{_fha_to_paste(f"process {shell_quote(alias)} --more <file> ROLE")}`. Nothing was changed.')
    if _ANCESTRY_PHOTO_NAME_RE.match(dest.name) and dest.name.lower() == src.name.lower():
        # The next print letter the photo library does not hold yet: a
        # third version must not be offered the second one's name.
        letter = next((c for c in 'bcdefghijklmnopqrstuvwxyz'
                       if not (dest.parent / f'{dest.stem}-{c}{dest.suffix}').exists()), None)
        if letter is None:
            return (f'{src_shown} is another version of the same Ancestry photo ({dest.name}), which is '
                    f'already filed as {where}, with every print letter already used; nothing was changed. '
                    f'If it adds nothing, delete the folder {shown}.')
        keep = _fha_to_paste(f'process {shell_quote(alias)} --more {shell_quote(src_shown)} front:{letter}')
        return (f'{src_shown} is another version of the same Ancestry photo ({dest.name}), which is '
                f'already filed as {where}; nothing was changed. To keep this version with that source, '
                f'run `{keep}`, then delete the folder '
                f'{shown}: its photo is then with {where}. If it adds nothing, just delete the folder.')
    if filed_hash is not None and this_hash is not None:
        return (f'a different photo with the same name ({dest.name}) is already in your photo library, '
                f'filed as {where}; nothing was changed. To file this one, {rename}and process it again.')
    return (f'the tools could not tell whether {src_shown} is the same photo as {dest.name}, which is '
            f'already in your photo library, filed as {where}; nothing was changed. If it is the same '
            f'photo and adds nothing, you can delete the folder {shown}. If it is a different photo, '
            f'{rename}and process it again.')


_ATTACH_SPAN = 2  # how far apart two film images of one record may be (the panel's question)


def _site_data(path) -> dict | None:
    """What a capture's site-data file says, or None when it cannot be read."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _printed_page_roles(folder: Path, hints: dict[str, dict]) -> None:
    """A book capture's pictures take the page printed on them as their role.

    The add-on names them `page-1`, `page-2` in the order saved, and in a book
    `role: page-N` is the printed page (SPEC §13): page 236 must not be filed,
    and shown to relatives, as page 1. The site data says which is which
    (`pages: [{file, printed}]`). A picture whose printed page is not known is
    a plain `page`.
    """
    for name, hint in list(hints.items()):
        if str(hint.get('role') or '').strip().lower() != 'site-data':
            continue
        pages = (_site_data(folder / name) or {}).get('pages')
        for page in pages if isinstance(pages, list) else []:
            if not isinstance(page, dict) or 'printed' not in page:
                continue
            picture = hints.get(str(page.get('file') or ''))
            if picture is None or not re.fullmatch(r'page-\d+', str(picture.get('role') or '')):
                continue
            label = str(page.get('printed') or '').strip().lower()
            picture['role'] = f'page-{label}' if book_page_of_role(f'page-{label}') else 'page'


def _film_positions(data_files) -> list[tuple[str, int]]:
    """The (DGS, image number) pairs a set of site-data files say they show.

    For him: a FamilySearch film image capture saves where it sits on its
    film (`image: {dgs, imageNumber}` in its site data). Only numbers the
    capture found count; anything unreadable or missing gives nothing, never
    a guess. The DGS is compared unpadded, as Seen It keys it.
    """
    out = []
    for path in data_files:
        image = (_site_data(path) or {}).get('image')
        if not isinstance(image, dict):
            continue
        dgs = str(image.get('dgs') or '')
        number = image.get('imageNumber')
        if re.fullmatch(r'[0-9]+', dgs) and isinstance(number, int) \
                and not isinstance(number, bool) and number > 0:
            out.append((dgs.lstrip('0') or '0', number))
    return out


def _page_keys(data_files, *, has_picture: bool) -> tuple[set[str], set[str]]:
    """The page images a set of site-data files say are saved with them, and
    those they say are saved somewhere else (`same_image_as`).

    For him: everyone on a census sheet has an entry of their own on the site,
    and all of them name one image. The capture add-on downloads it once. A
    page counts as saved here by the rule Seen It marks it by: the data says
    `imageSaved: true`, or was written before that field existed. Either way
    `has_picture` has to say a picture is there. Only the numbers the capture
    wrote are read, never a title.
    """
    here: set[str] = set()
    elsewhere: set[str] = set()
    for path in data_files:
        data = _site_data(path) or {}
        film = data.get('image')
        if isinstance(film, dict) and film.get('imageId') and has_picture:
            here.add('fsimg:' + str(film['imageId']).upper())
        listed = data.get('records') if isinstance(data.get('records'), list) else []
        for rec, alone in [(data.get('record'), True), *((r, False) for r in listed)]:
            if not isinstance(rec, dict) or not rec.get('imageId'):
                continue
            image = str(rec['imageId'])
            if rec.get('fsId'):
                key = 'fsimg:' + image.upper()
            elif rec.get('dbId'):
                key = f'img:{rec["dbId"]}:{image}'
            else:
                continue
            if rec.get('imageSaved') is True or ('imageSaved' not in rec and alone and not rec.get('same_image_as')):
                if has_picture:
                    here.add(key)
            elif alone and rec.get('same_image_as'):
                elsewhere.add(key)
    return here, elsewhere


def _entry_keys(data_files) -> set[str]:
    """The website's own number for each entry that was captured by itself in these site-data files."""
    keys = set()
    for path in data_files:
        rec = (_site_data(path) or {}).get('record')
        if isinstance(rec, dict) and rec.get('fsId'):
            keys.add('fs:' + str(rec['fsId']).upper())
        elif isinstance(rec, dict) and rec.get('dbId') and rec.get('recordId'):
            keys.add(f'rec:{rec["dbId"]}:{rec["recordId"]}')
    return keys


def _refuse_entry_twice(archive_root: Path, folder: Path, assets, sid: str, held, *, dry_run: bool) -> None:
    """Stop when the source this entry's page is in has this very entry too:
    he captured it a second time, and its files would be there twice. `held`
    are that source's files; a batch's preview also counts the folders it
    showed before this one."""
    keys = _entry_keys(a for a in assets if a.suffix.lower() == '.json')
    if not keys:
        return
    where = f'which {sid} has already'
    twice = bool(keys & _entry_keys(p for p in held if p.suffix.lower() == '.json'))
    if not twice and dry_run and _RUN is not None:
        for report in _RUN.planned.values():
            theirs = [src for src, _dest in report['files'] if src.suffix.lower() == '.json']
            if report['source_id'] == sid and theirs and keys & _entry_keys(theirs):
                twice, where = True, f'which is in {_rel(theirs[0].parent, archive_root)} too'
                break
    if twice:
        raise ProcessError(
            f'{folder.name} is an entry {where}: the website gives both the same record number. If this one adds '
            f'nothing, delete the folder {_rel(folder, archive_root)}. To file it all the same, as a source of its '
            f'own, put the line `attach_to: none` just below the first `---` line of {_rel(folder / "notes.md", archive_root)}. '
            'Nothing was changed.')


def _is_picture(name: str) -> bool:
    return Path(name).suffix.lower() in (*PHOTO_EXTENSIONS, '.pdf')


def _pages_held(archive_root: Path, fha_config: dict) -> tuple[dict[str, list[Path]], list[tuple[Path, Path]]]:
    """Each saved page image the filed sources' own site data names, with the
    records that have it; and each site-data file that cannot be read, after
    the record that lists it beside a picture. Read from the records, so that a missing or old index
    never sends an entry to the wrong place. A batch reads it once and adds
    what it files (`process_bundle`)."""
    if _RUN is not None and _RUN.names_now().pages is not None:
        return _RUN.pages
    pages: dict[str, list[Path]] = {}
    unread: list[tuple[Path, Path]] = []
    for record in sorted(walk_files(archive_root / 'sources', suffix='.md')):
        try:
            text = read_text_exact(record)
        except (OSError, UnicodeDecodeError):
            continue
        if '.json' not in text or is_template_file(record):
            continue
        meta = parse_frontmatter_strict(text) or {}
        files = [str(entry['file']) for entry in _one_or_more(meta.get('files'))
                 if isinstance(entry, dict) and entry.get('file')]
        data = [resolve_path(f, fha_config, archive_root) for f in files if f.lower().endswith('.json')]
        if data and id_type_of(str(meta.get('id') or '')) == 'S':
            pictured = any(map(_is_picture, files))
            for key in _page_keys(data, has_picture=pictured)[0]:
                pages.setdefault(key, []).append(record)
            if pictured:
                unread += [(record, path) for path in data if _site_data(path) is None]
    if _RUN is not None:
        _RUN.pages = pages, unread
    return pages, unread


def _why_no_page(archive_root: Path, unread: list[tuple[Path, Path]], keys: set[str]) -> str:
    """Why no source could be found for a page: a source whose site data is
    damaged may hold it, and then he is told which file to put right."""
    def names_it(path: Path) -> bool:
        try:
            text = path.read_bytes().decode('utf-8', 'replace').upper()
        except OSError:
            return False
        return any(key.rpartition(':')[2].upper() in text for key in keys)

    if sure := [one for one in unread if names_it(one[1])]:
        record, path = sure[0]
        return (f'Its page image looks to be in {_rel(record, archive_root)}, but the site data of that source, '
                f'{_rel(path, archive_root)}, is damaged and cannot be read')
    why = 'Its page image was not downloaded because you had it already, but no source here says that it has it'
    if unread:
        listed = ', '.join(_rel(path, archive_root) for _record, path in unread[:3])
        why += (f'. The site data of {len(unread)} source{"" if len(unread) == 1 else "s"} could not be read, so one '
                f'of those may have it ({listed}{", …" if len(unread) > 3 else ""})')
    return why


def _pages_waiting(archive_root: Path, fha_config: dict, keys: set[str], folder: Path) -> list[Path]:
    """The capture folders in the inbox, other than `folder`, that hold one of these page images."""
    inbox = resolve_path('inbox', fha_config, archive_root)
    folders = {p.parent for p in walk_files(inbox, suffix='.json', skip_top=(_INBOX_PROCESSED_DIRNAME,))}
    return sorted(at for at in folders if not same_dir(at, folder) and (at / 'notes.md').is_file()
                  and keys & _page_keys(at.glob('*.json'), has_picture=any(_is_picture(p.name) for p in at.iterdir()))[0])


def _same_page_target(archive_root: Path, fha_config: dict, folder: Path, sidecar_meta: dict, assets: list[Path], *,
                      source_type: str | None, source_date: str | None, dry_run: bool,
                      ) -> tuple[dict | None, str, tuple[str, str] | None]:
    """The source this capture's entry joins because it is on a census page
    that source has, as `_bundle_attach_target` gives it, or None; and when it
    looked for one and files a new source after all, why, and the source he may
    still put it in himself: its id, or '' when it has none yet, and its folder.

    For him: he has a census sheet under the head of the household and captures
    the daughter's own entry on it. The sheet is one piece of evidence (SPEC
    §7), so her entry goes to the source he has, with its own data, address and
    citation, and he does not end up with a source for each person on a sheet.
    Only a census sheet is sure to be that. A register page holds the baptisms
    of strangers and a newspaper page two obituaries, each of them evidence by
    itself (SPEC §14), so any other entry gets a source of its own.

    Which source it is comes from the page image's own number, in this
    capture's site data and in the source's, never from a title or from what
    `same_image_as` says about where the page was. The source must also be at
    least as restricted as the entry (`_mark_covers`). While the page still
    waits in the inbox, a census entry waits for it, but in a batch that files
    both the page goes first and this joins it (`_RUN.planned`).
    """
    if str(sidecar_meta.get('attach_to') or '').strip():
        return None, '', None           # he has said where it goes, `none` too
    _here, keys = _page_keys((a for a in assets if a.suffix.lower() == '.json'), has_picture=False)
    if not keys:
        return None, '', None
    notes = folder / 'notes.md'
    kind = source_type or sidecar_meta.get('source_type') or (_intake_default(notes, fha_config, archive_root) or [''])[0]
    census = str(kind) == 'census'
    held, unread = _pages_held(archive_root, fha_config)
    records = sorted({record for key in keys for record in held.get(key, ())})
    waiting = _pages_waiting(archive_root, fha_config, keys, folder)
    planned = [(at, _RUN.planned[key]) for at in waiting if (key := os.path.normcase(at)) in _RUN.planned] \
        if dry_run and _RUN is not None else []
    if census and not records and waiting and (len(waiting) > 1 or not planned):
        shown = _rel(waiting[0], archive_root)
        raise ProcessError(
            f'{folder.name} is one more entry on a page that is still in your inbox, in '
            + ' and in '.join(_rel(at, archive_root) for at in waiting) + '. File that first, then this one: '
            f'`{_fha(f"process {shell_quote(shown)}")}`. To file this one as a source of its own, '
            f'add the line `attach_to: none` just below the first `---` line of {_rel(notes, archive_root)}. Nothing was changed.')

    found = []
    for target in [*({'record_path': r, 'old_text': read_text_exact(r), 'home': None, 'folder': ''} for r in records),
                   *({'record_path': p['record'], 'old_text': p['text'], 'home': p['home'], 'folder': _rel(at, archive_root)}
                     for at, p in planned)]:
        meta = parse_frontmatter_strict(target['old_text']) or {}
        rtype = str(meta.get('source_type') or '')
        sid = fmt_id_display(str(meta['id']))
        found.append({**target, 'sid': sid, 'shown': target['folder'] or sid, 'page': True,
                      'planned': target['record_path'] not in records,
                      'mark': _restricted_type_of(meta.get('restricted')),
                      'source_type': rtype if rtype in SOURCE_TYPES else None,
                      'files': [resolve_path(str(entry['file']), fha_config, archive_root)
                                for entry in _one_or_more(meta.get('files'))
                                if isinstance(entry, dict) and entry.get('file')]})
    for one in found:
        _refuse_entry_twice(archive_root, folder, assets, one['sid'], one['files'], dry_run=dry_run)
    alone = 'so this is filed as a source of its own.'
    only_census = ('Only entries on one census sheet are put together without asking: any other page can hold records '
                   f'of different events, {alone}')
    ids = ', '.join(one['shown'] for one in found)          # an id only a preview gave is no use to him
    if not found:
        if waiting and not census:
            at = _rel(waiting[0], archive_root)
            return None, f'Its page image is in {at} too. {only_census}', ('', at)
        return None, f'{_why_no_page(archive_root, unread, keys)}, {alone}', None
    mark = _restricted_type_of(sidecar_meta.get('restricted'))
    fits = [one for one in found if _mark_covers(mark, one['mark'])]
    if not fits:
        return None, (f'Its page image is in {ids} too, but '
                      f'{_why_marks_part(mark, found[0]["mark"], found[0]["shown"])}, {alone}'), None
    may_join = ('' if fits[0]['folder'] else fits[0]['sid']), fits[0]['folder']
    if not census or any(one['source_type'] != 'census' for one in found):
        return None, f'Its page image is in {ids} too. {only_census}', may_join
    if len(found) > 1:
        return None, (f'Its page image is in more than one source ({ids}), and the tools cannot tell which one this '
                      f'entry belongs with, {alone}'), may_join
    if source_type is not None or source_date is not None:
        raise ProcessError(
            f'{folder.name} is one more entry on a page you have already as {ids}, which has its own type and '
            'date, so --type and --date do not apply. Drop them, or add the line `attach_to: none` just below the first `---` line of '
            f'{_rel(notes, archive_root)} to file it as a source of its own. Nothing was changed.')
    return found[0], '', None


def _mark_covers(entry: str | None, source: str | None) -> bool:
    """Whether an entry with this `restricted:` mark (`_restricted_type_of`) is
    kept at least as private in a source with that one.

    A source has one mark for all its files. The order is read from what an
    export opens (SPEC §19, §21): no mark is shown, `true` and any other word
    open with --include-restricted, `by-request` never opens. `dna` names a
    kind of evidence too, so DNA is with DNA only."""
    if 'dna' in (entry, source):
        return entry == source
    rank = {None: 0, 'by-request': 2}
    return rank.get(source, 1) >= rank.get(entry, 1)


def _why_marks_part(entry: str | None, source: str | None, shown: str) -> str:
    """Why an entry may not go into that source (`_mark_covers`), in his words."""
    return (f'the new one is {_mark_shown(entry)} and {shown} is {_mark_shown(source)}. '
            + ('DNA material and other records are never put in one source' if 'dna' in (entry, source) else
               'A source has one mark for all its files, and the new one would no longer be kept as private as you marked it'))


def _mark_shown(mark: str | None) -> str:
    """A `restricted:` mark (`_restricted_type_of`) as he reads it."""
    return 'not restricted' if mark is None else f'marked `restricted: {"true" if mark == "plain" else mark}`'


def _held_from_other_site(archive_root: Path, fha_config: dict, record, sid: str, title: str, *,
                          dry_run: bool, unread: list[str]) -> dict | None:
    """The source that looks like this capture's record saved from another
    website, with the line that says so, or None.

    For him: he has a census entry from FamilySearch and files the same entry
    from Ancestry. Kept as two sources the one record counts twice, and this
    tells him while he has it in hand. It is filed all the same, since only he
    can say that the two are one. The rule is that of lint W162
    (`_lib.one_record_two_sites`) without the person in common, whom a new
    capture often does not name yet. A source of the same batch counts too: the
    index has not read it, and before it is filed it has no id he could type.
    A `restricted:` source is passed over: `fha source merge` refuses two
    records with different marks. When several match (two men of one name and
    age) it names them and gives no command, since a guess could join him to
    the wrong man. `unread` takes the records it could not read.
    """
    matches = {sid: (fmt_id_display(sid), '', str(meta.get('title') or ''), str(meta.get('source_date') or ''))
               for sid, meta in held_from_other_site(archive_root, fha_config, record,
                                                     None if _RUN is None else _RUN.site_subjects, unread)}
    run = [] if _RUN is None else [*_RUN.planned.values()] if dry_run else _RUN.filed
    for one in run:
        if one.get('site_record') and one_record_two_sites(record, one['site_record']):
            new = dry_run and (not one.get('joins') or one.get('joins_new'))
            its_id, its_folder = (None, one['folder']) if new else (fmt_id_display(one['source_id']), '')
            key = normalize_id(one['source_id'])
            if new:         # an entry that joins a sheet of this batch is in the source the sheet's folder becomes
                its_folder = next((r['folder'] for r in run if not r.get('joins') and r.get('folder')
                                   and normalize_id(r['source_id']) == key), its_folder)
            matches.setdefault(key,
                               (its_id, its_folder, str(one['title']), one['site_record'].date))
    if not matches:
        return None
    # The likeliest first: the same day, then the title most like this one.
    likely = sorted(matches.values(), key=lambda one: (
        one[3] != record.date, -difflib.SequenceMatcher(None, one[2].casefold(), title.casefold()).ratio()))
    site = RECORD_SITE_NAMES[next(name for name in RECORD_SITE_NAMES if name != record.site)]
    its_id = its_title = command = None
    if len(likely) == 1:
        its_id, its_folder, its_title, _date = likely[0]
        command = _fha(f'source merge {its_id or "<its id>"} {"<the id of this one>" if dry_run else sid} --dry-run')
        said = f'This looks like {its_id or its_folder}, saved from {site}: "{its_title}". ' + (
            f'Once {"it is" if its_id else "both are"} filed, `{command}` shows what joining them would do.' if dry_run
            else f'To see what joining them would do, run `{command}`.')
    else:
        named = [f'{one[0] or one[1]}, "{one[2]}"' for one in likely[:3]]
        if len(likely) > 3:
            named.append(f'and {len(likely) - 3} more')
        said = (f'This looks like one of {len(likely)} records saved from {site}: {"; ".join(named)}. '
                'Open them to see which one it is, if any.')
    return {'source_id': None if dry_run else sid, 'held': its_id, 'title': its_title, 'site': site,
            'command': command, 'said': said,
            'matches': [{'held': one[0], 'folder': one[1] or None, 'title': one[2]} for one in likely]}


def _held_volume(
    archive_root: Path, fha_config: dict, filed_text: str, sid: str, *, dry_run: bool,
) -> dict | None:
    """The book source that already holds this volume, with the line that
    says so, or None.

    For him: he saved page 114 in the spring and page 236 today, or now has
    the whole book. One volume is one source (SPEC §14), so the run says which
    source it is and how to join them. It is filed all the same, since only he
    can say the two are one volume. `_lib.same_book_volume` decides. Only a
    held book with the same title, or whose record names this one's scanned
    item, is read to ask it. A book of this batch counts too. A `restricted:`
    record is passed over, as `fha source merge` refuses two records with
    different marks.
    """
    meta = parse_frontmatter_strict(filed_text) or {}
    key = book_title_key(meta.get('title'))
    if (str(meta.get('source_type') or '').strip().lower() != 'book' or not key
            or _restricted_type_of(meta.get('restricted')) is not None):
        return None
    held: list[tuple[str, str]] = []
    items = [one for found in book_volume_ids(meta).values() for one in found]
    texts = _RUN.book_texts if _RUN is not None else {}
    conn = _open_index_for_lookup(archive_root, ('sources',))
    if conn is not None:
        try:
            rows = conn.execute("SELECT id, path, title FROM sources WHERE source_type = 'book' "
                                'AND restricted = 0 ORDER BY id').fetchall()
        finally:
            conn.close()
        for other, path, title in rows:
            if normalize_id(other) == normalize_id(sid):
                continue
            titled = book_title_key(title) == key
            if not titled and not items:
                continue
            with contextlib.suppress(Exception):
                record = Path(archive_root) / path.replace('\\', '/')
                if not titled:
                    if path not in texts:
                        texts[path] = record.read_text(encoding='utf-8', errors='replace').lower()
                    if not any(item in texts[path] for item in items):
                        continue
                theirs = read_record(record)['meta']
                if same_book_volume(meta, theirs):
                    held.append((fmt_id_display(other), str(theirs.get('title') or '')))
    if not held and _RUN is not None:
        for one in [*_RUN.planned.values()] if dry_run else _RUN.filed:
            theirs = one.get('book')
            if (theirs and normalize_id(one['source_id']) != normalize_id(sid)
                    and _restricted_type_of(theirs.get('restricted')) is None
                    and same_book_volume(meta, theirs)):
                # A preview has no id for it that he could type yet.
                held.append(('' if dry_run else fmt_id_display(one['source_id']),
                             str(theirs.get('title') or '')))
                break
    if not held:
        return None
    its_id, its_title = held[0]
    mine = '<the id of this one>' if dry_run else sid
    command = _fha(f'source merge {its_id or "<its id>"} {mine} --same-book --dry-run')
    already = (f'filed as {its_id}' if its_id else 'in this batch')
    said = (f'This book volume is already {already}: "{its_title}". One volume is one source. '
            + (f'Once this is filed, `{command}` shows what joining them would do.' if dry_run
               else f'To see what joining them would do, run `{command}`.'))
    return {'source_id': None if dry_run else sid, 'held': its_id or None, 'title': its_title,
            'site': None, 'command': command, 'said': said,
            'matches': [{'held': i or None, 'folder': None, 'title': t} for i, t in held]}


def _say_held_volume(
    archive_root: Path, fha_config: dict, filed_text: str, sid: str, report: dict | None, *,
    dry_run: bool,
) -> None:
    """`_held_volume` for a file filed by itself: print the line and keep it
    in the report. It only advises, so nothing in it may stop the filing."""
    with contextlib.suppress(Exception):
        found = _held_volume(archive_root, fha_config, filed_text, sid, dry_run=dry_run)
        if report is not None:
            report.update(book=parse_frontmatter_strict(filed_text), looks_like=found)
            if _RUN is not None and not dry_run:
                report.setdefault('source_id', sid)
                _RUN.filed.append(report)
        if found is not None:
            print(f'[dry-run] {found["said"]}' if dry_run else found['said'])


def _bundle_attach_target(
    archive_root: Path, sidecar_meta: dict, folder: Path, *,
    source_type: str | None, source_date: str | None,
    fha_config: dict | None = None, assets=(), dry_run: bool = False,
) -> dict | None:
    """The existing source a bundle's notes say its files join, or None.

    For him: when he captures the next FamilySearch film image of a deed he
    already holds, the capture panel asks whether it belongs with that
    source, and on his yes the bundle's notes carry `attach_to: s-…`
    (TOOLING_INGESTION §1.2). Filed as a new source, the one deed would be
    two sources.

    Everything that could stop the attach is checked here, before anything
    moves: the value must be a source id, the source must exist and read
    cleanly, `--type` and `--date` (which describe a new source) must not be
    given, the source must be at least as restricted as the bundle
    (`_mark_covers`), so that no privacy mark is weakened on the way in, and
    the bundle's site data must name a FamilySearch film image within two
    of one the source already holds on the same film (`_film_positions`),
    so a mistyped or hand-edited s-id cannot fold a different record in.
    A source that has the page image this capture's entry is on passes too:
    that is how he picks one when two sources have the page, or joins two
    entries on a page that is no census sheet (`_same_page_target`). `attach_to: none` joins nothing.
    Returns {sid, record_path, old_text, source_type, files, page}: `files`
    are the ones that source has, `page` says the page is what ties them.
    """
    raw = sidecar_meta.get('attach_to')
    if raw is None or str(raw).strip() == '' or _own_source_asked(sidecar_meta):
        return None
    shown = str(raw).strip()
    instead = (f'delete the attach_to line from {folder.name}/notes.md to file these files as a '
               'new source instead, then process the folder again. Nothing was changed.')
    if id_type_of(shown) != 'S':
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to "{shown}", which is not a '
            f'source id (one looks like s-0a1b2c3d4e). Correct it, or {instead}')
    sid = fmt_id_display(shown)
    if source_type is not None or source_date is not None:
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid} (attach_to), which '
            'already has its own type and date, so --type and --date do not apply. Drop them, '
            f'or {instead}')
    record_path = _find_record_for_sid(archive_root, sid)
    if record_path is None:
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid} (attach_to), but there '
            f'is no source {sid} in sources/. Run `{_fha(f"find {sid}")}` to see where it went (a '
            f'source merged into another is found under the one it joined), or {instead}')
    try:
        old_text = read_text_exact(record_path)
    except (OSError, UnicodeDecodeError) as e:
        raise ProcessError(
            f'{_rel(record_path, archive_root)} could not be read ({e}), so nothing was added '
            f'to it. Run `{_fha("lint")}` to see what is wrong with it, or {instead}') from e
    meta = parse_frontmatter_strict(old_text)
    if not isinstance(meta, dict):
        raise ProcessError(
            f'the details at the top of {_rel(record_path, archive_root)} cannot be read, so '
            f'nothing was added to it. Run `{_fha("lint")}` to see what is wrong, or {instead}')
    mark, its_mark = (_restricted_type_of(m.get('restricted')) for m in (sidecar_meta, meta))
    if not _mark_covers(mark, its_mark):
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid} (attach_to), but '
            f'{_why_marks_part(mark, its_mark, sid)}. Change the mark of {sid} first, or {instead}')
    # The one-event-one-source guard: the panel only offers a source that
    # holds an image of the same film within two of this one, and the notes
    # line can be edited by hand, so the same is checked here against the
    # files themselves. A wrong yes would merge two records into one source.
    data = [a for a in assets if a.suffix.lower() == '.json']
    entry_on = _page_keys(data, has_picture=False)[1]
    pages, unread = _pages_held(archive_root, fha_config or {}) if entry_on else ({}, [])
    page = any(record_path in pages.get(key, ()) for key in entry_on)
    here = _film_positions(data)
    if entry_on and not here and not page:
        damaged = [_rel(path, archive_root) for record, path in unread if record == record_path]
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid} (attach_to), but '
            + (f'the site data of {sid}, {", ".join(damaged)}, is damaged and cannot be read, so the tools cannot tell '
               'whether it has the page this entry is on. Put that file right first' if damaged else
               f'nothing in {sid} says that it has the page this entry is on. Check the s-id')
            + f', or {instead}')
    if not here and not page:
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid} (attach_to), but they '
            'carry no FamilySearch film and image number, and attach_to is only for the next '
            'image of a film record you already hold. To add files to a source by hand, use '
            f'`{_fha(f"process <a file of {sid}> --more <file> <role>")}`, or {instead}')
    held = [resolve_path(str(entry['file']), fha_config or {}, archive_root)
            for entry in meta.get('files') or [] if isinstance(entry, dict) and entry.get('file')]
    if page:
        _refuse_entry_twice(archive_root, folder, assets, sid, held, dry_run=dry_run)
    there = _film_positions(path for path in held if path.suffix.lower() == '.json')
    if not page and not any(d == hd and abs(n - hn) <= _ATTACH_SPAN for d, n in here for hd, hn in there):
        shown_here = ', '.join(f'film {d} image {n}' for d, n in here)
        shown_there = (', '.join(f'film {d} image {n}' for d, n in there)
                       or 'no FamilySearch film image')
        raise ProcessError(
            f'the notes in {folder.name} say to add these files ({shown_here}) to {sid} '
            f'(attach_to), but {sid} holds {shown_there}, not an image of the same film within '
            f'{_ATTACH_SPAN} of this one, so they may be a different record. Check the s-id, or '
            f'{instead}')
    rtype = str(meta.get('source_type') or '')
    return {'sid': sid, 'record_path': record_path, 'old_text': old_text,
            'source_type': rtype if rtype in SOURCE_TYPES else None, 'files': held, 'page': page, 'mark': its_mark}


def _people_given(record_text: str, people: list[str], archive_root: Path,
                  fha_config: dict) -> tuple[str, list[str]]:
    """The record with each of these people it does not list yet added to its
    `people:`, or as it was when they cannot be added without losing something
    he typed there; and those who could not be."""
    listed = _one_or_more((parse_frontmatter_strict(record_text) or {}).get('people'))
    has = {normalize_id(m.group(0)) for m in ID_RE.finditer(str(listed))}
    names = record_display_names(archive_root, people)
    said = {' '.join(str(ref).casefold().split()) for ref in link_field_refs(listed)}
    new = [p for p in people if normalize_id(p) not in has
           and ' '.join(names.get(normalize_id(p), p).casefold().split()) not in said]
    text = record_text
    with contextlib.suppress(ValueError, yaml.YAMLError):
        for line in link_list_lines('people', new, names, links=_links_for(archive_root, fha_config))[1:]:
            text = _append_file_entry(text, [line], 'people')
    before, after = parse_frontmatter_strict(record_text) or {}, parse_frontmatter_strict(text) or {}
    got = _one_or_more(after.pop('people', None))
    before.pop('people', None)
    kept = after == before and got[:len(listed)] == listed and len(got) == len(listed) + len(new)
    return (text, []) if kept and not comments_dropped(record_text, text) else (record_text, new)


def _given_to_source(record_text: str, meta: dict) -> tuple[str, set[str]]:
    """What the notes of a folder (`meta`) give the source it joins: that record with each web address it
    has not got added to its `external_links:`, and the names of what else they say and it does not, which
    goes into its Notes. So does an address it has, when the notes give another day it was looked at, and
    any when its own are written in a way fha cannot add to."""
    def address(link: dict) -> str:
        return link['url'].strip().rstrip('/').lower()

    def plain(value) -> str:
        return ' '.join(str(value).lower().split())

    source, links = parse_frontmatter_strict(record_text) or {}, _sidecar_external_links(meta)
    has = {address(link): link for link in _sidecar_external_links(source)}
    new = {address(link): {k: v for k, v in link.items() if v} for link in links if address(link) not in has}
    text = record_text
    with contextlib.suppress(ValueError, yaml.YAMLError):
        for link in new.values():
            text = _append_file_entry(text, _render_file_entry(link), 'external_links')
    whole = {**source, 'external_links': [*_one_or_more(source.get('external_links')), *new.values()]}
    if new and parse_frontmatter_strict(text) == whole and not comments_dropped(record_text, text):
        has |= new
    else:
        text = record_text
    unused = {name for name in _NOTES_ITS_OWN if meta.get(name) and plain(meta[name]) != plain(source.get(name))}
    if any(address(link) not in has or str(link.get('accessed') or '') not in (
            '', str(has[address(link)].get('accessed') or '')) for link in links):
        unused.add('external_links')
    return text, unused


def _attached_record_text(
    old_text: str, entries: list[dict], *, record_label: str,
    bundle_title: str, citation: str | None, notes_body: str, page: bool = False,
) -> str:
    """An existing source record with a bundle's files and notes added.

    For him: the record still says everything it said, its main file stays
    its main file, and its Notes gain one dated line saying which capture
    these files came from, that capture's citation and its notes, so the
    second image of a deed is cited in the same record as the first.

    Text surgery, never a YAML round-trip (`_append_file_entry`), so his
    comments and field order survive. Checked before anything is written:
    the frontmatter must read back with exactly these entries added and
    nothing else changed, and the `## Claims` block must be as sound as it
    was; else ProcessError, and the bundle is left as it is.
    """
    text = old_text
    try:
        for entry in entries:
            text = _append_file_entry(text, _render_file_entry(entry))
    except ValueError as e:
        raise ProcessError(
            f'the files could not be listed in {record_label} ({e}), so nothing was moved. Run '
            f'`{_fha("lint")}` to see what is wrong with that record, then process the folder again.') from e
    lines = text.split('\n')
    span = frontmatter_fence_span(lines)
    body_start = (span[1] + 1) if span is not None else 0
    cr = '\r' if '\r\n' in old_text else ''
    count = f'{len(entries)} file{"" if len(entries) == 1 else "s"}'
    pieces = [f'Added {_today()} from the capture "{bundle_title}" ({count}), '
              + ('another entry on the page this source holds.' if page else
                 'which you said belongs with this source.')]
    if citation and citation.strip() not in (notes_body or ''):
        pieces.append(f'Its citation: {citation.strip()}')
    if (notes_body or '').strip():
        pieces.append(notes_body.strip())
    for piece in pieces:
        lines, _, _ = append_paragraph_to_section(
            lines, body_start, 'Notes', piece, cr, is_placeholder=source_notes_is_unfilled)
    new_text = '\n'.join(lines)

    before = parse_frontmatter_strict(old_text) or {}
    after = parse_frontmatter_strict(new_text) or {}
    old_files = before.get('files') if isinstance(before.get('files'), list) else []
    new_files = after.get('files') if isinstance(after.get('files'), list) else []
    rest_kept = ({k: v for k, v in before.items() if k != 'files'}
                 == {k: v for k, v in after.items() if k != 'files'})
    added = [str(f.get('file')) if isinstance(f, dict) else None for f in new_files[len(old_files):]]
    if (not rest_kept or new_files[:len(old_files)] != old_files
            or added != [str(e['file']) for e in entries]):
        raise ProcessError(
            f'the files could not be listed in {record_label} safely (the details at its top '
            f'would not read back as planned), so nothing was moved. Run `{_fha("lint --format-write")}` '
            'to tidy it, then process the folder again.')
    if claims_edit_problem(old_text) is None and claims_edit_problem(new_text) is not None:
        raise ProcessError(
            f'adding the notes would leave the Claims block of {record_label} broken, so nothing '
            'was moved. Open the record and check it by hand, then process the folder again.')
    return new_text


def process_bundle(
    archive_root: Path,
    fha_config: dict,
    folder: Path,
    *,
    source_date: str | None,
    dry_run: bool,
    source_type: str | None = None,
    title: str | None = None,
    slug: str | None = None,
    backup: OriginalBackup | None = None,
    photo_dest_dir: Path | None = None,
    offer_dest: bool = True,
    people: list[str] | None = None,
    source_id: str | None = None,
    report: dict | None = None,
    make_again: bool = False,
    shown_joins: tuple | None = None,
) -> int:
    """Dissolve a `notes.md` bundle folder into one source (SPEC §12.1).

    A bundle is a folder of related assets plus a bare `notes.md` stub - e.g. a
    recording and its transcript, or a photo and its document of provenance. One
    S-id covers the whole set. Each asset is filed to its proper root: documents
    are renamed `{slug}[-{role}]_{S-id}.{ext}` and moved under the documents root
    (provenance kept as `original_filename`); photos are moved under the photos
    root **without renaming** and carry the SOURCE: keyword. One record is
    scaffolded from the notes (frontmatter hints → §14 fields, prose → ## Notes),
    its `files:` lists every asset, and the emptied bundle folder is deleted.

    Destination: two or more documents land together in the source's own
    folder, `documents/{type}/{slug}_{s-id}/` (SPEC §12.1), so a person
    browsing the drive sees one capture's files side by side; a single
    document files flat in `documents/{type}/`. Photos go to
    `photo_dest_dir`, the library folder `--dest` names (#275), already
    checked by `_validate_dest_subpath`, else into the library's filing
    folder (`_photo_filing_folder`). The inbox bundle
    folder itself goes away once emptied: the minted S-id, carried in every
    file's name or keyword, is what binds the assets.

    `source_type` is `--type`. It outranks the notes' own `source_type:` hint,
    which outranks the all-photos inference, and it decides each asset's root
    as well as the record's type - so a bundle of census page scans is filed
    as records whatever their suffix (#59).

    `title` and `slug` are `--title` and `--slug`: what he types for this
    folder outranks the title a web capture left in the notes. They name a
    new source only, so with `attach_to:` they are not used, and it says so.

    `people` (`--people`) goes into the record's `people:` list, and into each
    photo of the bundle as a keyword, as for a photo filed on its own. With
    `attach_to:` it is refused: that source has its own list.

    Transactional: every move/rename/keyword-embed registers an undo and the
    record write is last; any failure unwinds everything so a failed dissolution
    leaves the bundle exactly as it was.

    `attach_to: s-…` in the notes (TOOLING_INGESTION §1.2) files the bundle
    into that existing source instead of minting one: he captured the next
    image of a deed he already holds and said it belongs there. The files
    are filed and named exactly as for a new source but under that s-id,
    none of them becomes the main file, the record gains one `files:` entry
    each and the web addresses it has not got, and the rest of the notes is
    added to its `## Notes`. Everything else the record says is left as it is
    (`_bundle_attach_target`, `_given_to_source`, `_attached_record_text`).

    An entry on a census page a source here has already (`same_image_as` in
    its site data) joins that source the same way without being told
    (`_same_page_target`), and `people` go into its `people:` list too.
    `shown_joins` is what a batch's preview showed of the source it joins (its
    id, `restricted:` mark and type), or () for none: when that is not so any
    more, nothing is filed.

    `source_id`/`report` are `process_document`'s mint-override/report-back
    pair, for a batch, which files the folder under the id its preview showed.
    With `make_again`, a folder with files that carry the id of a source that
    is not there (he put back what a cut-short filing had moved out) is filed
    under that id. A file that carries the id of the source it is to join
    (`attach_to:`) joins it, unless that source has the same file already.
    """
    notes_path = folder / 'notes.md'
    sidecar_meta, _ = _read_sidecar(notes_path, bundle=True)

    unsupported = sorted(
        p.name for p in folder.iterdir()
        if not p.is_file() and p.name.lower() != 'notes.md'
    )
    if unsupported:
        names = ', '.join(unsupported)
        raise ProcessError(
            f'bundle folder {folder.name} contains unsupported non-file entries: {names}. '
            'Move nested folders out before processing the bundle.'
        )

    assets = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.name.lower() != 'notes.md'
    )
    if not assets:
        raise ProcessError(f'bundle folder {folder.name} has a notes.md but no asset files.')

    in_folder = {os.path.normcase(a.name): a.name for a in assets}     # Windows takes `Page.PDF` for `page.pdf`
    file_hints = {in_folder.get(os.path.normcase(name), name): hint
                  for name, hint in _bundle_file_hints(sidecar_meta).items()}
    missing_hints = sorted(name for name in file_hints if not (folder / name).is_file())
    if missing_hints:
        names = ', '.join(missing_hints)
        # He may have put back a page that a cut-short filing had moved out and named.
        renamed = ', '.join(a.name for a in assets if _filename_has_source_id(a))
        raise ProcessError(
            f"the notes in {folder.name} name a file that is no longer in that folder: {names}. "
            + (f'fha gave {renamed} its name. If that is the same file, give it back the name '
               f'{missing_hints[0]}, then process the folder again. Nothing was changed.' if renamed else
               'If you already filed it (for example with `fha process ... --more`), this folder has '
               'nothing left to file: delete it. If you renamed it, change the name in the folder\'s '
               'notes.md to match, then process the folder again. Nothing was changed.'))

    attach = _bundle_attach_target(archive_root, sidecar_meta, folder,
                                   source_type=source_type, source_date=source_date,
                                   fha_config=fha_config, assets=assets, dry_run=dry_run)
    apart, may_join, unlisted, by_itself = '', None, '', False
    if attach is None:
        attach, apart, may_join = _same_page_target(
            archive_root, fha_config, folder, sidecar_meta, assets,
            source_type=source_type, source_date=source_date, dry_run=dry_run)
        by_itself = attach is not None
    same_page = attach is not None and attach['page']
    takes_mark = ''
    if attach is not None and attach['mark'] != _restricted_type_of(sidecar_meta.get('restricted')):
        takes_mark = (f'What is added takes on the mark of {attach["sid"]}, {_mark_shown(attach["mark"])[7:]}, and is '
                      'kept out of what you share as the rest of that source is.')
    joins = (attach['sid'], attach['mark'], attach['source_type']) if attach is not None else ()
    if shown_joins is not None and shown_joins != joins:
        raise ProcessError(f'the source {folder.name} goes into is not as the preview showed it, because the '
                           'archive changed since. Run the command again to see where it goes now. Nothing was changed.')

    if attach is not None and people and not same_page:
        sid_shown = fmt_id_display(attach['sid'])
        raise ProcessError(
            f'the notes in {folder.name} say to add these files to {sid_shown} (attach_to), which '
            f'has its own list of people. Drop --people, and add them to the `people:` line of '
            f'{_rel(attach["record_path"], archive_root)} if they belong there. Nothing was changed.')
    if attach is not None and (title or slug):
        # That source keeps its own title; the files and the note added to it
        # go by the capture's, so he can tell which capture they came from.
        set_title = _fha(f'source set-title {fmt_id_display(attach["sid"])} "New title"')
        print(f'--title and --slug name a new source, so they were not used: these files join '
              f'{fmt_id_display(attach["sid"])}, which keeps its title. To change that, run '
              f'`{set_title}`.')
        title = slug = None
    if attach is None:
        _, notes_body = _read_notes(notes_path, folder.name, report, dry_run, bundle=True, title=title,
                                    source_type=source_type, source_date=source_date)
    else:
        joined_text, unused = _given_to_source(attach['old_text'], sidecar_meta)
        _, notes_body = _read_sidecar(notes_path, bundle=True, unused=unused)
        and_link = 'their web address to its external_links and ' if joined_text != attach['old_text'] else ''
        if same_page:
            known = scan_person_record_ids(archive_root)
            named = [fmt_id_display(ref) for ref in link_field_refs(_one_or_more(sidecar_meta.get('people')))
                     if id_type_of(ref) == 'P' and normalize_id(ref) in known]
            wanted = list(dict.fromkeys([*(people or []), *named]))
            with_people, left = _people_given(joined_text, wanted, archive_root, fha_config)
            if with_people != joined_text:
                joined_text, and_link = with_people, f'the people to its people list, {and_link}'
            if left:
                notes_body = f'{notes_body}\n\nPeople in this entry: {", ".join(left)}'.strip()
                add = _fha(f'source set {attach["sid"]} --add-person {",".join(left)}')
                unlisted = (f'The people list of {attach["sid"]} is written in a way that filing does not add to, so '
                            f'{", ".join(left)} {"goes" if len(left) == 1 else "go"} into its Notes and not into that '
                            f'list. To add {"that person" if len(left) == 1 else "them"} once this is filed, run '
                            f'`{add}`.')
    final_title = title or (
        str(sidecar_meta['title']) if sidecar_meta.get('title')
        else _title_from_name(folder.name))
    final_slug = _derive_slug(slug, final_title, folder)

    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    documents_root = resolve_path('documents', fha_config, archive_root)
    # The type decides the whole bundle: one S-id, one source_type, and one
    # root per asset. `--type` outranks the notes' `source_type:` hint, which
    # outranks the all-photos inference - the same precedence the single-file
    # path uses, so a bundle of census page scans does not land in the photo
    # library on the strength of their .jpg suffix (#59).
    stated_type = source_type
    if attach is not None:
        # The files join a source that already has its type.
        stated_type = attach['source_type']
    if stated_type is None:
        hinted_type = sidecar_meta.get('source_type')
        if hinted_type:
            hinted_type = str(hinted_type)
            if hinted_type not in SOURCE_TYPES:
                raise ProcessError(
                    f"{notes_path.name} hints {format_source_type_error(hinted_type)} "
                    'Fix the notes before processing the bundle.'
                )
            stated_type = hinted_type
    bundle_rule = None
    if stated_type is None:
        # The bundle folder's standing type in the inbox (#294), matched by
        # its notes.md's path as a file inside the folder would be - so a
        # bundle at `inbox/Postcards/` itself is covered by `Postcards/**` -
        # and announced by the folder's name.
        stated_type = _intake_default_type(notes_path, fha_config, archive_root,
                                           dry_run=dry_run, shown=folder)
        if stated_type is not None:
            bundle_rule = _intake_default(notes_path, fha_config, archive_root)[1]
    asset_kinds = {a: classify_asset(a, fha_config, archive_root, source_type=stated_type)
                   for a in assets}

    if photo_dest_dir is not None and not any(k == 'photo' for k in asset_kinds.values()):
        # A flag accepted and then ignored is the confident-wrong-answer
        # class (#59): --dest names a photo-library folder, and this bundle
        # files nothing there.
        if bundle_rule is not None:
            dest_shown = photo_dest_dir.name
            raise ProcessError(
                f'--dest chooses the photo-library folder for a bundle\'s photos, and '
                f"{folder.name} is being filed as a document - type {stated_type} from "
                f"intake_defaults '{bundle_rule}'. Drop --dest to file it that way, or pass "
                f'--type photo --dest {dest_shown} to file its photos as photos. Nothing was '
                'changed.')
        raise ProcessError(
            f'--dest chooses the photo-library folder for a bundle\'s photos, and '
            f'{folder.name} holds no photos - its files are filed with your documents - '
            'so drop --dest. Nothing was changed.')

    # No folder named: the bundle's photos go into the library's filing
    # folder, checked before anything moves (a bad setting refuses).
    into_filing_folder = photo_dest_dir is None and any(
        k == 'photo' for k in asset_kinds.values())
    if into_filing_folder:
        photo_dest_dir = _photo_filing_folder(archive_root, fha_config, offer_dest=offer_dest)

    source_type = stated_type or _DEFAULT_DOCUMENT_TYPE
    if stated_type is None and asset_kinds \
            and all(kind == 'photo' for kind in asset_kinds.values()):
        source_type = _PHOTO_SOURCE_TYPE
    if source_type == 'book':
        _printed_page_roles(folder, file_hints)

    hinted_primary = [
        a for a in assets
        if _hint_is_main(file_hints.get(a.name, {}))
    ]
    if len(hinted_primary) > 1:
        names = ', '.join(a.name for a in hinted_primary)
        raise ProcessError(f'bundle notes mark multiple primary files: {names}.')

    # Primary: honor an explicit stub hint, else prefer the plain photo scan,
    # otherwise what a document opens with. Files joining a source keep its
    # main file: none of them becomes one.
    names = parts_of_one_item(assets, lambda p: parse_media_filename(p.stem))
    photo_assets = [a for a in assets if asset_kinds[a] == 'photo']
    if attach is not None:
        primary = None
    elif hinted_primary:
        primary = hinted_primary[0]
    elif photo_assets:
        primary = select_variation_primary(photo_assets, names.__getitem__)
    else:
        primary = _document_opens_with(assets, names)

    # The id each file carries inside it already, and the people in each photo.
    # An id that no source has is the one this folder gets.
    carries: dict[Path, str | None] = {}
    tagged: dict[Path, set[str]] = {}
    again: str | None = None
    for asset in assets:
        _refuse_half_written(asset)
        if asset_kinds[asset] == 'photo':
            carries[asset], tagged[asset] = _read_photo_ids(asset, dry_run)
        else:
            carries[asset] = _document_source_keyword(asset)
        for found in {carries[asset], _filename_has_source_id(asset)} if attach is None else ():
            lost = _id_to_file_again(archive_root, fha_config, asset, found, make_again, folder=folder)
            if lost and again not in (None, lost):
                raise ProcessError(
                    f'{folder.name} holds files that carry two ids, {fmt_id_display(again)} and '
                    f'{fmt_id_display(lost)}, and a folder is filed as one source. Take the files of '
                    'one of them out, file the folder, then file those. Nothing was changed.')
            again = lost or again
    if attach is not None:
        # A page that carries the id of the source it joins was on its way there
        # when a filing was cut short, unless it is one that source has already.
        again = normalize_id(attach['sid'])
    has_already = {a for a in assets if attach is not None and carries[a] == again
                   and any(same_file_bytes(a, held) for held in attach['files'])}

    sid = (attach['sid'] if attach is not None else fmt_id_display(again) if again
           else _mint_one_source_id(archive_root, source_id=source_id))
    if may_join:
        its_id, its_folder = may_join
        if its_id:
            apart += (f' If the two are one record, add the line `attach_to: {its_id}` just below the first `---` line of '
                      f'{_rel(notes_path, archive_root)} before you file it.' if dry_run else
                      ' If the two are one record, make them one source with '
                      f'`{_fha(f"source merge {its_id} {sid}")}`.')
        elif dry_run:
            apart += (f' If the two are one record, file {its_folder} first, then add a line `attach_to:` with the id '
                      f'it was given, just below the first `---` line of {_rel(notes_path, archive_root)}, and file this '
                      'one. Or file both '
                      f'as they are, and make them one with `{_fha("source merge <its id> <the id of this one>")}`.')
        else:
            apart += (f' If the two are one record, make them one source once {its_folder} is filed '
                      f'too: `{_fha(f"source merge <its id> {sid}")}`.')
    # A bundle's documents stay together in the source's own folder,
    # `documents/{type}/{slug}_{s-id}/`, so the pages of one capture are not
    # scattered among every other source of that type (SPEC §12.1). A bundle
    # with one document and its photos files it flat, as a single file may.
    # Files joining an existing source follow that source's own files
    # (`_documents_home_for_existing_source`); the one file that has to move
    # into a new folder first is `first_move`.
    doc_count = sum(1 for kind in asset_kinds.values() if kind == 'document')
    first_move = None
    if attach is not None and doc_count:
        attach_meta = parse_frontmatter_strict(attach['old_text']) or {}
        doc_dir, first_move = _documents_home_for_existing_source(
            archive_root, fha_config, attach['record_path'], attach_meta,
            attach['old_text'], sid, adding=doc_count)
        doc_dir = attach.get('home') or doc_dir         # its files are on their way there
    elif doc_count >= SOURCE_FOLDER_MIN_FILES:
        doc_dir = source_documents_folder(documents_root, source_type, f'{final_slug}_{sid}')
    else:
        doc_dir = documents_root / source_documents_type_folder(source_type)

    # A JPEG saved as `.jfif` is filed as `.jpg`, or `-2.jpg` when another file
    # of the folder has that name. A folder already in the photo library or the
    # documents folder is the owner's own arrangement, so its names stay.
    filed_already = any(
        _filed_under(folder, resolve_path(alias, fha_config, archive_root), fha_config,
                     archive_root, root_label=f'{alias} root')
        for alias in ('documents', _PHOTO_DIR))
    filing_names: dict[Path, str] = {}
    names_taken = {a.name.lower() for a in assets}
    for asset in assets:
        name = asset.name if filed_already else jpeg_filing_name(asset)
        if name != asset.name:
            name = free_filing_name(name, names_taken)
            names_taken.add(name.lower())
        filing_names[asset] = name

    # Plan every asset's destination + inventory entry before touching disk, so a
    # collision is caught (and previewed) before any move happens.
    plan = []  # each: {src, kind, dest, embed(bool), entry}
    for asset in assets:
        kind = asset_kinds[asset]
        is_primary = asset == primary
        hint = file_hints.get(asset.name, {})
        filing_name = filing_names[asset]
        # What it was called, unless its name is one a cut-short filing gave it.
        named = _without_retired_sid(asset, frozenset({again}) if again else frozenset())
        original_name = hint.get('original_filename') or (
            asset.name if (kind == 'document' and named == asset) or filing_name != asset.name else None)
        if kind == 'photo':
            role, copy = _variation_role_copy(asset, is_primary, in_bundle=names[asset])
            role = _hint_role(hint) or role
            copy = hint.get('copy') or copy
            # Photos are never renamed; they go where --dest says, else into
            # the filing folder (and the output says which).
            dest = photo_dest_dir / filing_name
            entry = {'file': path_to_alias(dest, _PHOTO_DIR, fha_config, archive_root),
                     'role': role, 'is_primary': is_primary}
            if copy:
                entry['copy'] = copy
            if original_name:
                entry['original_filename'] = original_name
            plan.append({'src': asset, 'kind': 'photo', 'dest': dest, 'embed': True, 'entry': entry})
        else:
            # The main document keeps the bare name it always had; its role
            # is only what a stub hint says it is (SPEC §14: `is_primary:
            # true` marks it, never `role: primary`).
            role = _hint_role(hint) or (
                None if is_primary else (bundle_role(names[asset] if named == asset else
                                                     parse_media_filename(named.stem)) or 'attachment')
            )
            copy = hint.get('copy')
            base = _bundle_file_slug(named.stem, role, final_slug)
            suffix = f'-{_slugify(role)}' if role else ''
            if copy:
                suffix = f'-{_slugify(copy)}{suffix}'
            # Never two files under one name: a title-named file and one
            # whose own name is the title slug, or two generic names of one
            # role, would otherwise land on the same destination and the
            # second move would overwrite the first scan. Compared without
            # case, as Windows and macOS see names. Files joining a source
            # also never land on a name it already has on disk.
            taken = {item['dest'].name.lower() for item in plan
                     if item['kind'] == 'document'}
            if first_move is not None:
                taken.add(first_move['dest'].name.lower())
            file_suffix = Path(filing_name).suffix
            new_name = f'{base}{suffix}_{sid}{file_suffix}'
            n = 2
            while new_name.lower() in taken or (attach is not None and (
                    (doc_dir / new_name).exists() or (dry_run and _taken_in_batch(doc_dir / new_name)))):
                new_name = f'{base}-{n}{suffix}_{sid}{file_suffix}'
                n += 1
            dest = doc_dir / new_name
            entry = {'file': path_to_alias(dest, 'documents', fha_config, archive_root),
                     'role': role, 'original_filename': original_name}
            if copy:
                entry['copy'] = copy
            if is_primary:
                entry['is_primary'] = True
            plan.append({'src': asset, 'kind': 'document', 'dest': dest,
                         'embed': _document_takes_keyword(dest) and carries[asset] is None,
                         'entry': entry})

    for item in plan:
        _refuse_half_written(item['dest'])
        if item['dest'].exists() and item['kind'] == 'photo':
            # A photo of that name is already filed: a second copy of it, or a
            # different photo that shares its name - said plainly, with the
            # source that holds it. The filed original is never renamed.
            named = (f'{item["src"].name} is a JPEG, so it is filed as {item["dest"].name}: '
                     if item['dest'].name != item['src'].name else '')
            raise ProcessError(named + _photo_already_filed_message(
                archive_root, fha_config, item['dest'], item['src'], folder,
                named_in_notes=item['src'].name in file_hints))
        if item['dest'].exists():
            raise ProcessError(f'destination already exists: {item["dest"].name}')
        existing = carries[item['src']]
        if item['kind'] == 'document' and existing and (existing != again or item['src'] in has_already):
            raise ProcessError(
                f'{item["src"].name} already carries SOURCE: {fmt_id_display(existing)} '
                'inside the file, so it was processed before - another program has '
                'probably changed its name. Take it out of the bundle (run '
                f'`{_fha(f"find {fmt_id_display(existing)}")}` to see the record it belongs to), then '
                'process the bundle again. Nothing was changed.')
        if item['kind'] == 'photo':
            item['new_people'] = [p for p in people or []
                                  if normalize_id(p) not in tagged[item['src']]]
            item['to_write'] = None if existing else sid        # the source keyword it lacks
            item['embed'] = not existing or bool(item['new_people'])
            if existing and (existing != again or item['src'] in has_already):
                raise ProcessError(
                    f'{item["src"].name} already carries SOURCE: {fmt_id_display(existing)}; '
                    'the bundle looks partly processed. Attach remaining files with --more '
                    'or remove the stale bundle before processing.'
                )

    if attach is not None:
        record_path = attach['record_path']
    else:
        record_path = archive_root / 'sources' / _record_subdir(source_type) / f'{final_slug}_{sid}.md'
        if record_path.exists():
            raise ProcessError(f'record already exists: {_rel(record_path, archive_root)}')

    # A folder that is filed where it lies in the archive may hold files that
    # other records list by hand; the one it joins (`attach_to:`) is not such a one.
    follow = []
    if filed_already:
        moves = [(path_to_alias(item['src'], alias, fha_config, archive_root), item['src'], item['entry']['file'])
                 for item in plan for alias in ('documents', _PHOTO_DIR)
                 if item['src'] != item['dest']
                 and _is_under(item['src'], resolve_path(alias, fha_config, archive_root))]
        follow = _records_that_follow(
            archive_root, fha_config, _who_lists(archive_root, [old for old, _src, _new in moves]), moves)
        if any(one.path == record_path for one in follow):
            raise ProcessError(f'{_rel(record_path, archive_root)} lists a file of {folder.name} already, where it '
                               'is now. Take that line out of the record, or that file out of the folder, then '
                               'process the folder again. Nothing was changed.')

    if report is not None:
        joined = parse_frontmatter_strict(attach['old_text']) or {} if attach is not None else {}
        report.update(follow=[one.shown for one in follow], source_id=sid, title=joined.get('title') or final_title, type=source_type,
                      record=record_path, joins=joins, first_move=first_move,
                      same_page=same_page, joins_new=bool(attach and attach.get('planned')), apart=' '.join(filter(None, [apart, takes_mark, unlisted])),
                      files=[(item['src'], item['dest']) for item in plan])

    text = _attached_record_text(
        joined_text, [item['entry'] for item in plan],
        record_label=_rel(record_path, archive_root), bundle_title=final_title,
        citation=_sidecar_str(sidecar_meta, 'citation'), notes_body=notes_body, page=same_page,
    ) if attach is not None else _scaffold_text(
        sid, final_title, source_type, [item['entry'] for item in plan],
        notes_body=notes_body,
        people=people or None,
        people_names=_people_names(archive_root, people),
        links=_links_for(archive_root, fha_config),
        **_fields_from_notes(sidecar_meta, notes_path.name, source_date),
    )
    if first_move is not None:
        text, moved_lines = _rewrite_file_line(
            text, first_move['old_alias'], first_move['new_alias'])
        if moved_lines != 1:
            raise ProcessError(
                f'{_rel(record_path, archive_root)} lists {first_move["old_alias"]} in a way '
                'fha cannot rewrite exactly, so it cannot be moved into the source\'s own '
                f'folder. Run `{_fha("lint")}` to find the spot, fix it by hand, then process the '
                'bundle again. Nothing was changed.')

    # The record as it will read once filed, so that this and lint W162 see the same.
    # It only advises, so nothing that goes wrong in it may stop the filing.
    looks_like = record = None
    unread: list[str] = []
    files_at = {item['entry']['file']: item['src'] for item in plan}
    if (attach is None or _RUN is not None) and any(a.suffix.lower() == '.json' for a in assets):
        before = {} if _RUN is None or not dry_run else {
            alias: src for planned in _RUN.planned.values() for alias, src in planned.get('files_at', {}).items()}
        with contextlib.suppress(Exception):
            filed_as = parse_frontmatter_strict(text) or {}
            if _restricted_type_of(filed_as.get('restricted')) is None:
                record = source_site_record(filed_as, site_data_reader(
                    archive_root, fha_config, files_at={**before, **files_at}))
            if record is not None and attach is None and not _own_source_asked(sidecar_meta):
                looks_like = _held_from_other_site(archive_root, fha_config, record, sid,
                                                   str(filed_as.get('title') or ''), dry_run=dry_run, unread=unread)
    book = None
    if attach is None:
        with contextlib.suppress(Exception):
            book = parse_frontmatter_strict(text)
            if looks_like is None and not _own_source_asked(sidecar_meta):
                looks_like = _held_volume(archive_root, fha_config, text, sid, dry_run=dry_run)
    not_compared = '' if not unread else (
        f'Could not read {", ".join(unread)}, so this was not compared with {"it" if len(unread) == 1 else "them"}. '
        f'Open {"it" if len(unread) == 1 else "each"} in a text editor and save it as UTF-8; if that does not help, '
        f'`{_fha("lint")}` says what is wrong.')

    if report is not None:
        report.update(text=text, home=doc_dir if doc_count >= SOURCE_FOLDER_MIN_FILES else None,
                      site_record=record, files_at=files_at, folder=_rel(folder, archive_root), looks_like=looks_like,
                      book=book,
                      not_compared=not_compared)
    into = ''
    if attach is not None:
        its_title = (parse_frontmatter_strict(attach['old_text']) or {}).get('title')
        into = f'{sid}, "{its_title}"' if its_title else sid
    counted = f'{len(assets)} file{"" if len(assets) == 1 else "s"}'

    # The files the keyword goes into, so a safety-copy warning names the
    # right kind of file (PR #287).
    embed_targets = [item['dest'] for item in plan if item['embed']]
    filing_shown = (_filing_folder_shown(photo_dest_dir, fha_config, archive_root)
                    if into_filing_folder else '')
    rename_notes = [jpeg_filing_note(item['src'].name, item['dest'].name) for item in plan
                    if filing_names[item['src']] != item['src'].name]
    if dry_run:
        if any(item['embed'] for item in plan):
            _open_backup(archive_root, fha_config, backup, embed_targets)
        if same_page:
            print(f'[dry-run] Would add the entry "{final_title}" ({counted}) to {into}, which you already have: '
                  'it is on the same page, so no second source is made')
            print('[dry-run] To file it as a source of its own instead, add the line `attach_to: none` just '
                  f'below the first `---` line of {_rel(notes_path, archive_root)}')
        elif attach is not None:
            print(f'[dry-run] Would add {len(assets)} files from bundle {folder.name} to {sid}, '
                  'the source you said they belong with')
        else:
            if apart:
                print(f'[dry-run] {apart}')
            _say_which_id(sid, again, dry_run=True, what=f' for bundle {folder.name} ({len(assets)} files)')
        if first_move is not None:
            print(f'[dry-run] Would make the folder {_rel(doc_dir, archive_root)} for this '
                  f'source\'s files and move {_rel(first_move["src"], archive_root)} into it')
        for item in plan:
            if item['kind'] == 'photo':
                verb = 'move + embed SOURCE in' if item['to_write'] else 'move'
            elif item['embed']:
                verb = 'rename + file + embed SOURCE in'
            else:
                verb = 'rename + file'
            where = ''
            if item['kind'] == 'photo' and into_filing_folder:
                where = f' (filed in {filing_shown} in your photo library'
                where += ('; add --dest FOLDER to file it elsewhere)' if offer_dest else ')')
            print(f'[dry-run] Would {verb} {item["src"].name} -> '
                  f'{_rel(item["dest"], archive_root)}{where}')
        for note in rename_notes:
            print(f'[dry-run] {note}')
        _say_who_follows(follow, dry_run=True)
        if attach is not None:
            print(f'[dry-run] Would list them in {_rel(record_path, archive_root)} and add {and_link}'
                  'their notes to its Notes')
            for said in filter(None, [takes_mark, unlisted]):
                print(f'[dry-run] {said}')
        else:
            print(f'[dry-run] Would scaffold {_rel(record_path, archive_root)}')
            if people:
                print(f'[dry-run] people: {", ".join(people)}'
                      + (' (keyword on every photo)' if photo_assets else ''))
        print(f'[dry-run] Would remove the emptied bundle folder {folder.name}')
        if looks_like is not None:
            print(f'[dry-run] {looks_like["said"]}')
        if not_compared:
            print(f'[dry-run] {not_compared}')
        return EXIT_CLEAN

    # Only when the bundle holds a file to keyword (a photo, or a document in
    # a format that holds metadata): a bundle of recordings and transcripts
    # is renamed and filed, never written into.
    if any(item['embed'] for item in plan):
        backup = _open_backup(archive_root, fha_config, backup, embed_targets)
    undo: list = []
    embedded: list[tuple[Path, str | None, list[str]]] = []
    keyword_warnings: list[str] = []
    undo_copies: list[Path] = []
    notes_text = notes_path.read_text(encoding='utf-8')
    # A --dest or filing folder this run creates in the photo library is
    # removed again if the run rolls back: the library is the owner's to
    # arrange.
    created_dest_dirs: list[Path] = []
    if photo_dest_dir is not None:
        probe = photo_dest_dir
        while not probe.exists() and probe != probe.parent and probe != photos_root:
            created_dest_dirs.append(probe)
            probe = probe.parent
    try:
        if first_move is not None:
            _make_folder_for(doc_dir, undo)
            first_src, first_dest = first_move['src'], first_move['dest']
            first_src.rename(first_dest)
            undo.append((f'move {first_dest.name} back to {_rel(first_src, archive_root)}',
                         lambda s=first_src, d=first_dest: d.rename(s)))
        for item in plan:
            _make_folder_for(item['dest'].parent, undo)
            src, dest = item['src'], item['dest']
            src.rename(dest)
            _same_file_now_at(src, dest)
            undo.append((f'move {dest.name} back to {src.name}',
                         lambda s=src, d=dest: d.rename(s)))
            if item['embed'] and item['kind'] == 'document':
                # A document's filename already carries the S-id, so a keyword
                # that cannot be written warns rather than failing the bundle.
                warning, undo_copy = _embed_document_keyword(dest, sid, backup=backup)
                if warning is not None:
                    keyword_warnings.append(warning)
                    item['embed'] = False
                else:
                    undo_copies.append(undo_copy)
                    undo.append((f'remove the SOURCE: {sid} keyword from {dest.name}',
                                 _document_keyword_undo(dest, undo_copy)))
            elif item['embed']:
                err = _tag_photo(dest, item['to_write'], item['new_people'], backup=backup)
                if err is not None:
                    raise RuntimeError(f'exiftool could not embed SOURCE keyword in {dest.name}: {err}')
                embedded.append((dest, item['to_write'], item['new_people']))
        _write_records_that_follow(follow, undo)
        if attach is not None:
            # Atomic: this REPLACES a complete record, so a failed write must
            # never leave a fragment where it was.
            old_record_text = attach['old_text']
            write_text_exact_atomic(record_path, reapply_newline(text, old_record_text))
            undo.append((f'put {record_path.name} back as it was',
                         lambda: write_text_exact_atomic(record_path, old_record_text)))
        else:
            _write_new_record(record_path, text)
            undo.append((f'delete the half-written record {record_path.name}',
                         lambda: record_path.unlink(missing_ok=True)))

        # Dissolve the now-asset-free folder: remove the notes stub, then rmdir.
        notes_path.unlink()
        undo.append((f'restore the bundle notes stub {notes_path.name}',
                     lambda p=notes_path, text=notes_text: p.write_text(text, encoding='utf-8')))
        folder.rmdir()
    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C mid-run is not a rollback (that path stays as it was), but the
        # private pre-write copies must not be left behind in TEMP (#253 review).
        _discard_undo_copies(undo_copies)
        raise
    except Exception as e:
        # Keyword removals and the file/record undos are all best-effort, and any
        # that fail are reported: a file left in its destination or a keyword left
        # on a photo with no record is a real inconsistency, not a clean rollback.
        failed: list[str] = []
        for dest, written, extra in reversed(embedded):
            try:
                kw_err = _untag_photo(dest, written, extra, backup=backup)
            except RuntimeError as kw_exc:
                kw_err = str(kw_exc)
            if kw_err is not None:
                failed.append(f'remove the SOURCE: {sid} keyword from {dest.name} ({kw_err})')
        failed.extend(_run_undo(undo))
        _remove_empty_dirs(created_dest_dirs)
        if failed:
            if report is not None:
                report['rollback_incomplete'] = True
            print(f'ERROR: filing the bundle failed, and the rollback could not '
                  f'finish: {e}', file=sys.stderr)
            print(could_not_undo(failed, _lint_names_it()), file=sys.stderr)
        else:
            print(f'ERROR: filing the bundle failed, rolled back: {e}', file=sys.stderr)
        return EXIT_FAILURE

    _discard_undo_copies(undo_copies)
    if _RUN is not None and report is not None:
        _RUN.filed.append(report)
    if _RUN is not None and _RUN.pages is not None:
        for key in _page_keys((item['dest'] for item in plan if item['dest'].suffix.lower() == '.json'),
                              has_picture=any(_is_picture(item['dest'].name) for item in plan))[0]:
            if record_path not in _RUN.pages[0].setdefault(key, []):
                _RUN.pages[0][key].append(record_path)
    if backup is not None:
        _flush_backup_messages(backup)
    if same_page:
        print(f'Added the entry "{final_title}" ({counted}) to {into}, the source you already had: it is on the '
              'same page' + (f'. An entry of another household on this sheet joins {sid} too; the line `attach_to: none` '
                             'just below the first `---` line of a folder\'s notes.md keeps one apart.' if by_itself else ''))
    elif attach is not None:
        print(f'Added {len(assets)} files from bundle {folder.name} to {sid}, '
              'the source you said they belong with')
    if attach is not None:
        if first_move is not None:
            print(f'Made the folder {_rel(doc_dir, archive_root)} for this source\'s files '
                  f'and moved {first_move["src"].name} into it')
    else:
        if apart:
            print(apart)
        _say_which_id(sid, again, dry_run=False, what=f' for bundle {folder.name}')
    for item in plan:
        if item['kind'] == 'photo':
            print(f'Filed {item["src"].name} -> {_rel(item["dest"], archive_root)} '
                  f'(SOURCE: {sid}' + (', not renamed)' if item['dest'].name == item['src'].name else ')'))
        elif item['embed']:
            print(f'Filed {item["src"].name} -> {_rel(item["dest"], archive_root)} '
                  f'(SOURCE: {sid} embedded)')
        else:
            print(f'Filed {item["src"].name} -> {_rel(item["dest"], archive_root)}')
    for note in rename_notes:
        print(note)
    if into_filing_folder:
        # Said on the live run, not only the dry run: the owner sorts the
        # filing folder in his photo tool, so he needs to know what is there.
        print(f'The photos are filed in {filing_shown} in your photo library.'
              + (' Next time, add --dest FOLDER to file a bundle\'s photos into a folder '
                 'of your choosing.' if offer_dest else ''))
    for warning in keyword_warnings:
        print(warning, file=sys.stderr)
    _say_who_follows(follow, dry_run=False)
    if attach is not None:
        print(f'Listed them in {_rel(record_path, archive_root)} and added {and_link}their notes to its Notes')
        for said in filter(None, [takes_mark, unlisted]):
            print(said)
    else:
        print(f'Scaffolded {_rel(record_path, archive_root)} with {len(assets)} files')
        if people:
            print(f'Listed people: {", ".join(people)}'
                  + (' (keyword on every photo)' if photo_assets else ''))
    print(f'Removed the emptied bundle folder {folder.name}')
    if looks_like is not None:
        print(looks_like['said'])
    if not_compared:
        print(not_compared)
    return EXIT_CLEAN


# ── DNA restriction on an existing source (Codex PR #145 review, finding 1) ──
# A DNA attachment names the WHOLE source it lands on as DNA material, not
# just the one file: `fha packet` decides what to copy per SOURCE, not per
# file (packet.py's `_source_copy_plan` copies every asset belonging to an
# INCLUDED source). An unrestricted source that gains a DNA attachment via
# `--more --type dna` would therefore ship that file the moment the source
# itself ships - under `--include-restricted` alone, or under no flag at all
# if the source carried no marker before - defeating the no-override
# `restricted: dna` contract (AGENTS.md #6, TOOLING §1, SPEC §19) that every
# other DNA path already keeps (`fha process --type dna` on a NEW primary file
# forces `restricted:` before scaffolding, SPEC §8.5.5, lint E017). These two
# helpers extend that same promise to an EXISTING source: `_attach_more_engine`
# reads the record once up front and calls them from whichever branch (photo
# or document) and whichever exit path (fresh attach, dry-run preview, or the
# document branch's idempotent-retry no-op) ends up writing.

def _restricted_type_of(value) -> str | None:
    """Normalize a raw `restricted:` value to its type, or None when
    unrestricted.

    A local twin of packet.py's own `_restricted_type` (tools never import
    tools, TOOLING §15) - duplicated rather than shared so the two readers
    agree on the SAME contract without a cross-tool import: an absent/false
    value is unrestricted, a plain truthy value is the type 'plain', and any
    other string is its own type ('dna', 'by-request', …), lowercased. Feed it
    a `parse_frontmatter_strict` value (uncoerced YAML) - the same source
    packet.py's `_record_restriction` reads from - not `read_record`'s
    string-coerced meta, or a real YAML `true` would fail the `value in
    (True, 'true')` check.
    """
    if value in (None, False, '', 'false'):
        return None
    if value in (True, 'true'):
        return 'plain'
    return str(value).strip().lower() or 'plain'



# YAML permits the block scalar's chomping indicator (`+`/`-`) and its
# explicit indentation indicator (a digit 1-9) in EITHER order - `|2-` and
# `|-2` are the same header. `[+-]?\d*` alone only accepted chomp-then-digit
# (adversarial review, round-2 audit: `|2-` failed to match, so
# `_frontmatter_key_span` fell back to header-only replacement for that
# order - the original bug, for that narrower shape; caught in practice by
# `_force_dna_restriction_text`'s own re-parse safety net rather than by
# this regex, which is the point of tightening it here rather than relying
# on that net to keep catching it by accident). `(?:[+-]?\d?|\d[+-]?)`
# accepts both orders, each indicator at most once.
#
# YAML also lets a "node property" - an anchor (`&name`) and/or a type tag
# (`!!str`, a bare `!`, or a custom `!tag`) - precede the block indicator on
# the same line, in EITHER order (the YAML grammar allows both
# tag-then-anchor and anchor-then-tag): `restricted: &privacy >-` or
# `restricted: !!str |` are both valid hand-authored YAML (issue #169
# followup, finding 2 - a Codex P2 against this branch's own round-1 fix).
# Without recognizing these, `_frontmatter_key_span` never even detects a
# block scalar is opening, falls back to header-only replacement, and the
# re-parse safety net below correctly refuses rather than corrupt - but that
# means a VALID restricted: shape gets a false "cannot safely rewrite"
# refusal instead of a clean upgrade. `(?:&\S+|!\S*)` matches either
# property form; up to two tokens (one of each kind, in either order) are
# accepted before the indicator. This is deliberately permissive rather than
# a full YAML grammar - anything it does not confidently recognize still
# falls through to the existing safe single-line treatment, and the
# re-parse safety net below still refuses rather than corrupts if this ever
# over-matches.
_NODE_PROPERTY = r'(?:&\S+|!\S*)'
# The indentation digit is captured under two different group names - one
# per order the chomp/indent indicators can appear in (`indent_a` for
# chomp-then-digit, `indent_b` for digit-then-chomp) - rather than one
# shared name, since Python's `re` (unlike the third-party `regex` module)
# rejects a duplicate group name even across alternation branches that can
# never both match. `_explicit_block_indent` reads whichever one matched.
_BLOCK_SCALAR_HEADER_RE = re.compile(
    r'^(?:' + _NODE_PROPERTY + r'\s+){0,2}[|>]'
    r'(?:[+-]?(?P<indent_a>\d)?|(?P<indent_b>\d)[+-]?)'
    r'(?:\s*#.*)?$'
)
_NODE_PROPERTY_TOKEN_RE = re.compile(r'^' + _NODE_PROPERTY + r'$')


def _explicit_block_indent(header_match: re.Match) -> int | None:
    """Return the explicit indentation indicator (the `2` in `|2`, `>2-`, or
    `|-2`) from an already-matched `_BLOCK_SCALAR_HEADER_RE` header, or None
    if the header carries no explicit indentation indicator - in which case
    the content's indentation is established by its own first continuation
    line instead (issue #169 followup review round 2, post-merge Codex pass
    on #175 - distinct from this file's own round-1 "finding N" comments,
    which numbered a different, earlier batch).

    Reading the digit out of the REGEX MATCH - rather than, say, scanning
    `body` for any digit character - matters because a node property token
    can itself legally contain digits (`&privacy2`): a bare digit-scan over
    the whole header body would mistake that anchor's own name for an
    indentation indicator. The match's `indent_a`/`indent_b` groups are
    anchored to the block indicator's own position in the grammar, so they
    can only ever capture the real indentation digit, never a node
    property's text.
    """
    digit = header_match.group('indent_a') or header_match.group('indent_b')
    return int(digit) if digit else None


def _quote_closes_in(text: str, quote: str) -> bool:
    """True if `text` - everything after a YAML quoted scalar's OPENING
    quote character, whether that is the rest of the same physical line or
    an entire later continuation line - contains that scalar's closing
    `quote` character.

    A quoted scalar can wrap across multiple physical lines (issue #169
    followup review round 2, post-merge Codex pass on #175: `restricted:
    "dead` on one line, an indented `name"` closing it on the next - valid
    hand-authored YAML), so knowing the header line's own quote is
    unterminated is not enough; each following line has to be checked the
    same way until the real close is found. The two quote styles disagree
    on how a LITERAL quote character
    is escaped inside the scalar, so both rules are honored here: a
    double-quoted scalar escapes one with a backslash (`\\"`, which does not
    close the scalar - skip both characters), while a single-quoted scalar
    escapes one by doubling it (`''`, also skipped as a pair) and gives
    backslash no special meaning at all.
    """
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote == '"' and ch == '\\':
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def _leading_yaml_anchor(value_body: str) -> str | None:
    """Return the anchor name (without its leading `&`) if `value_body` -
    the text of a `key:` line after the colon - opens with a YAML anchor
    node property, else None.

    A human can put an anchor on ANY value, not just a block scalar's own
    header (`restricted: &privacy >-`, but just as validly a one-line
    `restricted: &privacy true`) - up to two node properties (an anchor
    and/or a type tag), in either order, may precede the actual scalar per
    the YAML grammar `_BLOCK_SCALAR_HEADER_RE` already leans on. Scanning
    stops at the first token that is not itself a node property, so a plain
    value's own text is never mistaken for one - `_leading_yaml_anchor('true')`
    is None, and `_leading_yaml_anchor('&privacy true')` is `'privacy'`.

    A caller that REPLACES the whole value outright (issue #169 followup
    review, finding 1) needs this to keep any alias ELSEWHERE in the same
    document valid: `note: *privacy` resolves to whatever `&privacy` points
    at, so dropping the anchor along with the old value leaves that alias
    referencing nothing - not a corruption THIS value caused, but one this
    value's replacement would inflict on a different field entirely. Only
    the anchor is returned - a type tag has no alias pointing at it, so
    there is nothing about it that a value replacement needs to preserve.
    """
    anchor = None
    for tok in value_body.split():
        if not _NODE_PROPERTY_TOKEN_RE.match(tok):
            break
        if tok.startswith('&'):
            anchor = tok[1:]
    return anchor


def _frontmatter_key_span(lines: list[str], start: int, end: int, key: str) -> tuple[int, int] | None:
    """Return the (first, last) line indexes - inclusive, within [start, end) -
    of a top-level frontmatter key's FULL value, or None if `key:` is absent.

    Most frontmatter scalars live on one line, but YAML also lets a value
    open a block scalar (`key: >-` / `|` / `|-` / `|+`, or a bare trailing
    colon that opens a nested block) whose real text continues on the
    following more-indented - or blank - lines. A caller that touches only
    the header line and drops the continuation produces frontmatter that
    still STARTS with a valid-looking `key: value` line but is malformed YAML
    underneath (issue #169, finding 1) - exactly the failure this span-aware
    lookup exists to avoid, by handing the caller the whole span to replace
    as one unit. `source_type:` never takes this shape (SOURCE_TYPES is a
    closed set of single tokens a human cannot author as a block scalar), so
    `_rewrite_source_type_line` has no matching gap and does not need this
    helper; `restricted:` does, since a human can hand-author any YAML scalar
    there, block form included.

    A block scalar's content sits at ONE fixed indentation level - established
    by its own first non-blank continuation line, not by the parent `key:`'s
    column - and only lines indented at least that far (or genuinely blank)
    belong to it. A line indented less than that, but still indented more
    than column 0, sits OUTSIDE the scalar: valid YAML, most often a comment
    a human placed there at a shallower indent than the value itself (issue
    #169 followup review, finding 5). The old loop below swallowed every
    whitespace-prefixed line into the span regardless of how little it was
    indented, so replacing the span silently deleted that comment even though
    it was never part of the value - and the belt-and-suspenders re-parse in
    `_force_dna_restriction_text` could not catch the loss, since the
    resulting YAML (comment gone, everything else intact) is perfectly valid.
    Tracking the established content indentation and stopping the moment a
    non-blank line falls short of it keeps that comment (and anything else
    genuinely outside the scalar) out of the deleted span.

    That "established by its own first continuation line" rule has one
    exception the YAML grammar itself carves out: an EXPLICIT indentation
    indicator on the header (`restricted: |2`) declares the content
    indentation outright, rather than leaving it to be inferred from the
    first continuation line (issue #169 followup review round 2, post-merge
    Codex pass on #175). A valid hand-authored scalar can then have its
    first content line indented deeper than the declared value (say, 4
    spaces) with a LATER line sitting exactly at the declared indent (2) -
    both legitimately belong to the scalar, but deriving content_indent from
    the first line's own 4-space indentation instead of the declared 2 made
    the second line look outdented and wrongly ended the span early,
    leaving part of the old value behind after the rewrite. When the header
    carries an explicit indicator, `content_indent` is seeded from THAT
    value before the loop runs, instead of from the first continuation
    line's own indentation.

    A block scalar is not the only way a value can span multiple physical
    lines: a QUOTED scalar (single- or double-quoted) can also wrap, with
    the closing quote arriving on a later, indented line (`restricted:
    "dead` / `name"` - issue #169 followup review round 2). Neither quote
    style was recognized as continuing before, so the span stopped at the
    header line and the rewrite left the dangling continuation behind.
    """
    for i in range(start, end):
        raw = lines[i].rstrip('\r')
        if not raw.startswith(key + ':'):
            continue
        body = raw[len(key) + 1:].strip()
        last = i
        header_match = _BLOCK_SCALAR_HEADER_RE.match(body)
        if body == '' or header_match:
            content_indent = _explicit_block_indent(header_match) if header_match else None
            j = i + 1
            while j < end:
                nxt = lines[j].rstrip('\r')
                if nxt.strip() == '':
                    j += 1
                    continue
                if nxt[:1] not in (' ', '\t'):
                    break
                indent = len(nxt) - len(nxt.lstrip(' \t'))
                if content_indent is None:
                    content_indent = indent
                elif indent < content_indent:
                    break       # outdented relative to the scalar's own content - not part of it
                last = j
                j += 1
        elif body and body[0] in ('"', "'") and not _quote_closes_in(body[1:], body[0]):
            quote = body[0]
            j = i + 1
            while j < end:
                nxt = lines[j].rstrip('\r')
                last = j
                if _quote_closes_in(nxt, quote):
                    break
                j += 1
        return i, last
    return None


def _force_dna_restriction_text(
    record_text: str, *, record_label: str | None = None,
) -> tuple[str, bool]:
    """Set the record's `restricted:` marker to `dna`, unless it already
    carries one that protects at least as well. Returns (new_text, changed).

    Already-sufficient markers are left alone: `dna` needs no upgrade, and
    `by-request` is MORE restrictive (never opens under any flag, where `dna`
    opens with `--include-restricted --include-dna`) - downgrading it to `dna` would be a
    regression dressed up as a fix. Anything else - absent, plain `true`, or a
    different free-text type such as `deadname` - opens under
    `--include-restricted` alone today, which is exactly the gap a DNA
    attachment cannot be allowed to leave open.

    Text surgery, not a YAML round-trip, so a human's field order and
    comments elsewhere in the frontmatter survive untouched - the same
    discipline `_rewrite_source_type_line` and `_lib.append_file_entry_to_record`
    already apply here, including the CRLF-faithful line-ending handling
    (`append_file_entry_to_record`'s docstring): every line this function
    introduces carries the record's own ending, so a CRLF-authored record
    never comes out with a bare-LF island exactly where the edit landed. A
    record with no parseable frontmatter fence is left untouched (nothing
    safe to edit) rather than guessed at.

    The `restricted:` value may itself be a multi-line YAML block scalar
    (e.g. `restricted: >-` with an indented `true` on the next line) -
    `_frontmatter_key_span` locates the WHOLE span so it can be replaced as
    one unit, rather than leaving an orphaned continuation line behind
    (issue #169, finding 1: a Codex P2 from PR #161's review that was
    tracked rather than fixed in the moment). Belt-and-suspenders past that:
    the rewritten text is re-parsed before it is trusted, and this function
    refuses (raises ProcessError, original text untouched) rather than hand
    the caller frontmatter that would not actually read back as
    `restricted: dna` - the same "refuse rather than corrupt" posture
    `process_refile` applies to its own record surgery via its own
    `parse_frontmatter_strict(final_text)` re-parse.

    When the value being replaced carried a YAML anchor (`restricted:
    &privacy >-`), the replacement line keeps it (`restricted: &privacy
    dna`) instead of dropping it (issue #169 followup review, finding 1):
    valid hand-authored YAML can point an alias at that anchor from ANOTHER
    field entirely (`note: *privacy`), and an alias with no matching anchor
    is itself invalid YAML - the belt-and-suspenders re-parse below would
    then refuse a document whose human-authored shape was never wrong in
    the first place. `&privacy dna` still parses to the plain string `dna`
    for THIS field, and now leaves `*privacy` resolving to that same string
    rather than to nothing.
    """
    meta = parse_frontmatter_strict(record_text) or {}
    if _restricted_type_of(meta.get('restricted')) in ('dna', 'by-request'):
        return record_text, False
    lines = record_text.split('\n')
    cr = '\r' if '\r\n' in record_text else ''
    fence_idx = [i for i, ln in enumerate(lines)
                 if ln.rstrip('\r').lstrip('\ufeff') == '---']
    if len(fence_idx) < 2:
        return record_text, False
    start, end = fence_idx[0], fence_idx[1]
    span = _frontmatter_key_span(lines, start + 1, end, 'restricted')
    if span is None:
        new_lines = list(lines)
        new_lines[end:end] = ['restricted: dna' + cr]
    else:
        first, last = span
        old_body = lines[first].rstrip('\r')[len('restricted') + 1:].strip()
        anchor = _leading_yaml_anchor(old_body)
        replacement = f'restricted: &{anchor} dna' if anchor else 'restricted: dna'
        new_lines = lines[:first] + [replacement + cr] + lines[last + 1:]
    new_text = '\n'.join(new_lines)
    reparsed = parse_frontmatter_strict(new_text)
    if reparsed is None or _restricted_type_of(reparsed.get('restricted')) != 'dna':
        where = f' in {record_label}' if record_label else ''
        raise ProcessError(
            f'refusing: forcing restricted: dna{where} would not read back '
            'cleanly - the restricted: value may use a YAML form this '
            'surgical rewrite could not safely replace. Fix restricted: by '
            'hand to a plain `restricted: dna` line, then re-run. '
            'Nothing was written.'
        )
    return new_text, True


def _preflight_dna_restriction_before_relocation(
    archive_root: Path,
    fha_config: dict,
    primary_path: Path,
    real_path: Path | None,
    *,
    dry_run: bool,
    source_type: str | None,
    source_id: str | None = None,
) -> None:
    """Best-effort preflight for `attach_more`: when `--type dna` is in play,
    validate the record's `restricted:` rewrite BEFORE `_relocate_from_inbox`
    ever moves an inbox-sourced `--more` file out of `inbox/`.

    `_attach_more_engine`'s own photo/document branches already preflight
    `_force_dna_restriction_text` ahead of their own irreversible-ish
    mutations (the exiftool embed / the rename) - but by the time execution
    reaches EITHER branch, `attach_more`'s own wrapper has already relocated
    an inbox-sourced `--more` file into its asset root (issue #169 followup
    review, finding 2). A refusal from `_force_dna_restriction_text` still
    gets the relocation undone - `attach_more`'s `except Exception:` around
    the engine call below already does that - but recovery then depends on
    THAT undo (another filesystem move) succeeding too; an undo that itself
    hits an OSError would leave a failed command's attachment stranded
    outside the inbox regardless of how carefully the engine ordered its own
    mutations. Running this validation-only pass first means the relocation
    - and any dependency on undoing it - never happens at all when the
    rewrite would refuse.

    This resolves the primary's S-id and its record the same way
    `_attach_more_engine` does, but ONLY to learn whether
    `_force_dna_restriction_text` would refuse; the rewritten text is
    discarded, and the engine re-reads the record fresh afterward. Every
    OTHER failure mode this touches - primary not processed, no record
    found, record unreadable - is swallowed here rather than raised: those
    are unrelated to this finding and already get their own undo-on-failure
    handling exactly as before, so raising early for them here would only
    change their existing messages/exit codes for no reason this finding
    asks for. Only `_force_dna_restriction_text`'s own refusal - the one
    mutation-ordering hazard this preflight exists to catch - is allowed to
    propagate out of this function.
    """
    if (source_type or '').strip().lower() != 'dna':
        return
    try:
        primary_on_disk = real_path if real_path is not None else primary_path
        if source_id is not None:
            raw_sid = source_id
        elif dry_run and classify_asset(primary_path, fha_config, archive_root) == 'photo':
            try:
                raw_sid = _read_source_keyword(primary_on_disk)
            except RuntimeError:
                return
        else:
            raw_sid = _source_id_of(primary_path, fha_config, archive_root)
        if raw_sid is None:
            return
        sid = fmt_id_display(raw_sid)
        record_path = _find_record_for_sid(archive_root, sid)
        if record_path is None:
            return
        record_text = read_text_exact(record_path)
    except (OSError, UnicodeDecodeError, ProcessError):
        return
    meta = parse_frontmatter_strict(record_text) or {}
    if _restricted_type_of(meta.get('restricted')) in ('dna', 'by-request'):
        return
    # Validation only: the rewritten text is discarded. A refusal here IS the
    # ordering hazard this preflight exists to catch, and propagates to
    # `attach_more`'s caller before anything has been relocated.
    _force_dna_restriction_text(record_text, record_label=_rel(record_path, archive_root))


def attach_more(
    archive_root: Path,
    fha_config: dict,
    primary_path: Path,
    more_file: Path,
    role: str,
    copy: str | None,
    *,
    dry_run: bool,
    real_path: Path | None = None,
    backup: OriginalBackup | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
) -> int:
    """`--more`: attach an additional file to an existing source record.

    The positional `primary_path` is an already-processed asset; its S-id comes
    from the embedded SOURCE keyword (photo) or the `_{S-id}` filename suffix
    (document), or from the record that lists it when it carries none, as in a
    source that was typed by hand. `source_id` is the id he named it by, and
    then nothing else is asked. The attached file is identity-marked the same way its own root
    demands - keyword for a photo (no rename), `-{role}_{S-id}` rename for a
    document - and a `files:` entry is appended to the located record.

    `real_path` is the primary's real on-disk location when a dry-run inbox
    relocation made `primary_path` virtual (the process_photo contract). Only
    the keyword read below uses it; an inbox-staged primary is unprocessed, so
    the preview then refuses with the same "not a processed source" answer the
    live run gives, instead of a spurious read failure.

    `source_type` is the CLI's own validated `--type` (e.g. `fha process
    <primary> --more page-2.jpg page-2 --type census`) - the SAME rule "an
    explicit --type wins" that the primary file's own classification honors
    (`classify_asset`'s docstring). Before this, a `--more` file's root was
    decided purely by extension, so `--type census` on a `.jpg` attachment was
    silently accepted and then ignored: the page landed in `photos/` with a
    PHOTO keyword instead of being filed and renamed as a document page under
    `documents/census/`, the same class of bug issue #59 already fixed for
    the primary file's own classification.

    This is a thin wrapper: `--more`'s FILE argument is documented (and used,
    per the CLI's own example) as a plain path into `inbox/`, but until #111
    every downstream check assumed it was already filed - `process_photo`/
    `process_document` get their own inbox-relocation from `_run_process`
    before they are ever called, and `attach_more` had no equivalent at all.
    Relocating `more_file` HERE, in the one function that owns its whole
    lifecycle, mirrors that same dance (`_relocate_from_inbox`) rather than
    threading it through the CLI dispatcher a second time. Any non-clean
    result from the engine below - a refusal or a raised exception alike -
    undoes the relocation, so a failed attach never leaves the file stranded
    outside the inbox with nothing to show for it (the same "undo the move
    too" rule `_run_process` already applies to the primary).

    `_preflight_dna_restriction_before_relocation` runs BEFORE that
    relocation, not after (issue #169 followup review, finding 2): an
    explicit `--type dna` whose `restricted:` rewrite would refuse must not
    depend on the relocation's own undo succeeding to keep an inbox-sourced
    file from being stranded outside `inbox/` - see that function's
    docstring for why "moved then undone" is not equivalent to "never
    moved" here.
    """
    if source_type is None:
        # An inbox attachment gets its folder's standing type (#294), used
        # exactly as --type would be - including the DNA preflight below.
        source_type = _intake_default_type(more_file, fha_config, archive_root,
                                           dry_run=dry_run)
    _preflight_dna_restriction_before_relocation(
        archive_root, fha_config, primary_path, real_path,
        dry_run=dry_run, source_type=source_type, source_id=source_id)
    pre_move_more = more_file
    capture_folder = _capture_folder_of(more_file, fha_config, archive_root)
    capture_hint = _capture_hint(capture_folder, more_file)
    if copy is None and capture_hint.get('role', '').lower() == role.lower():
        # The capture's notes say which copy this is; typing the role alone
        # must not lose that.
        copy = capture_hint.get('copy')
    # Another print of a filed photo under that photo's own name (a larger
    # download of a shared Ancestry photo): it enters the photo library as
    # that print - "{name}-b.jpg" for `front:b` - beside the one it copies.
    print_name = (f'{more_file.stem}-{copy}{Path(jpeg_filing_name(more_file)).suffix}'
                  if copy and re.fullmatch(r'[a-z0-9]{1,12}', str(copy), re.I) else None)
    more_kind = _more_file_kind(archive_root, fha_config, primary_path, more_file,
                                source_type=source_type)
    more_file, _, more_relocate_undo = _relocate_from_inbox(
        archive_root, fha_config, more_file, None,
        source_type=source_type, dry_run=dry_run, name_if_taken=print_name,
        kind=more_kind,
        photo_dest_dir=_photo_primary_folder(archive_root, fha_config, primary_path, more_kind),
        taken_hint=(
            'a photo of that name is already in that folder of your photo library. Give this '
            'one a copy letter so it is filed under its own name, e.g. `--more '
            f'"{_typed_path(pre_move_more, fha_config, archive_root)}" {_slugify(role)}:b`, '
            'or rename it in the inbox first.'))
    more_real_path = pre_move_more if dry_run and more_file != pre_move_more else None
    try:
        rc = _attach_more_engine(
            archive_root, fha_config, primary_path, more_file, role, copy,
            dry_run=dry_run, real_path=real_path, more_real_path=more_real_path,
            backup=backup, source_type=source_type, more_kind=more_kind,
            more_shown=_typed_path(pre_move_more, fha_config, archive_root),
            more_original_name=(_attached_original_name(pre_move_more, more_file)
                                or capture_hint.get('original_filename')),
            was_filed=more_file == pre_move_more, source_id=source_id,
        )
    except Exception:
        if more_relocate_undo is not None:
            more_relocate_undo()
        raise
    if rc != EXIT_CLEAN and more_relocate_undo is not None:
        more_relocate_undo()
    elif more_relocate_undo is not None:
        # Said only now, once the attach has succeeded: a refusal above put
        # the file back, and its last word must not say it was kept (#277).
        more_relocate_undo.report()
    if rc == EXIT_CLEAN and capture_folder is not None:
        _keep_capture_together(capture_folder, pre_move_more, fha_config, archive_root,
                               dry_run=dry_run)
    return rc


def _capture_folder_of(file_path: Path, fha_config: dict, archive_root: Path) -> Path | None:
    """The inbox bundle folder (one holding a `notes.md`) a file sits in, or None."""
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    folder = file_path.parent
    if (_same_dir(folder, inbox_root) or not _is_under(folder, inbox_root)
            or _is_under(folder, inbox_root / _INBOX_PROCESSED_DIRNAME)
            or not (folder / 'notes.md').is_file()):
        return None
    return folder


def _capture_hint(folder: Path | None, file_path: Path) -> dict:
    """What a bundle's notes say about one of its files ({} when nothing, or
    when they cannot be read: they stay in the inbox to be looked at)."""
    if folder is None:
        return {}
    try:
        return _bundle_file_hints(_read_sidecar(folder / 'notes.md', bundle=True)[0]).get(
            file_path.name, {})
    except ProcessError:
        return {}


def _keep_capture_together(folder: Path, attached: Path, fha_config: dict, archive_root: Path,
                           *, dry_run: bool) -> None:
    """After `--more` took a file out of a bundle folder: keep the bundle whole.

    The attached file's original is kept under `inbox/processed/`, so a
    capture whose files were all attached used to end up in two folders, its
    notes alone in the inbox and everything else parked. When the last file
    has gone the notes follow it, and the emptied inbox folder is removed.
    While other files wait they and the notes stay, and the output says so: a
    file nobody has filed must never leave the inbox. The attach has already
    succeeded, so a move that fails is reported, never a failure.
    """
    shown = _inbox_shown(folder, fha_config, archive_root)
    waiting = sorted(p.name for p in folder.iterdir()
                     if p.name.lower() != 'notes.md' and p.name != attached.name)
    if waiting:
        print(f'{"[dry-run] " if dry_run else ""}Still waiting in {shown}: {", ".join(waiting)}')
        return
    notes = folder / 'notes.md'
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    parked = inbox_root / _INBOX_PROCESSED_DIRNAME / inbox_park_relpath(
        notes.resolve().relative_to(inbox_root.resolve()), inbox_triage_dirs(fha_config)[0])
    if dry_run:
        print(f'[dry-run] Would move its notes.md to {_rel(parked, archive_root)} too, as no other '
              'file of that folder is left')
        return
    if parked.exists():
        print(f'The notes in {shown} were left there: {_rel(parked, archive_root)} already exists.')
        return
    try:
        parked.parent.mkdir(parents=True, exist_ok=True)
        _move_file(notes, parked)
        folder.rmdir()
    except OSError as e:
        print(f'WARNING: the file was attached, but the emptied folder {shown} could not be '
              f'cleared: {e}', file=sys.stderr)
        return
    print(f'That was the last file in {shown}, so its notes are kept with it at '
          f'{_rel(parked, archive_root)}. They were not added to the record.')


def _photo_primary_folder(
    archive_root: Path, fha_config: dict, primary_path: Path, more_kind: str,
) -> Path | None:
    """The photo-library folder a `--more` photo joins: its primary's own.

    The back of a photo filed into `photos/Cemetery Visit 2021/` belongs
    beside it (PR #287 review), and so does the back of a photo at the top
    of the library: the library's top itself is returned then, so the back
    does not go into the filing folder away from its front. None when the
    attachment is not a photo or the primary is not in the photo library;
    then the relocation files it into the filing folder and says so.
    """
    if more_kind != 'photo':
        return None
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    if not _filed_under(primary_path, photos_root, fha_config, archive_root,
                        root_label='photos root'):
        return None
    return primary_path.parent


def _more_file_kind(
    archive_root: Path,
    fha_config: dict,
    primary_path: Path,
    more_file: Path,
    *,
    source_type: str | None,
) -> str:
    """'photo' or 'document': which root a `--more` file is filed in.

    The file's own answer (`classify_asset`: where it lives, then `--type`,
    then its extension) is right for a file that is already filed, and for
    any file joining a photo source. It is wrong for a page joining a
    record: page 2 of a letter, scanned as a `.tif`, has a photo
    extension, so it went into the photo library - loose, under its scan
    name, listed as `photos/...` beside the letter's `documents/...` - which
    is the misfiling SPEC §12.1 exists to prevent and only `fha process
    refile` can undo (#274). So when the source's primary lives in the
    documents root, a file not yet in either root (the inbox case) goes
    there too, and is filed beside the primary.

    Two answers are left alone. A photo already in the photo library stays
    a photo: `fha process` never carries a file out of it (SPEC §12.1) - but
    a non-image sitting there (a `.md` note, a `.pdf`) is a document, so it
    is refused with the move-it-into-the-inbox advice instead of failing on
    a keyword write the format cannot take. And
    an explicit `--type photo` is the human saying this one is a photograph
    (a snapshot that came in the envelope), so it is filed as one.
    """
    kind = classify_asset(more_file, fha_config, archive_root, source_type=source_type)
    if kind == 'document':
        return kind
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    if _filed_under(more_file, photos_root, fha_config, archive_root, root_label='photos root'):
        # A note or a PDF saved into the photo library is not a photo, and
        # exiftool cannot keyword it as one: it is attached as a document,
        # which refuses plainly because it is not in the documents root.
        return 'document' if _is_known_non_image(more_file) else kind
    if (source_type or '').strip().lower() == _PHOTO_SOURCE_TYPE:
        return kind
    documents_root = resolve_path('documents', fha_config, archive_root)
    if _filed_under(primary_path, documents_root, fha_config, archive_root,
                    root_label='documents root'):
        return 'document'
    return kind


_attachment_base = attachment_base
_strip_sid_suffix = strip_sid_suffix


def _outside_roots_message(
    file_path: Path,
    archive_root: Path,
    fha_config: dict,
    *,
    root: Path,
    root_label: str,
    doing: str,
) -> str:
    """Why a file cannot be filed or attached from where it sits, and the fix.

    The usual case is a file that is in none of the archive's folders and
    not in the inbox either - a camera picture on the desktop, or a file in
    the archive's own `inbox/` folder when `roots: inbox:` points somewhere
    else. The fix is to move it into the inbox, where every `fha process`
    entrypoint knows how to file it (#274). The old wording named the
    photos or documents root as the place to put it, and following that
    advice by hand is exactly how a record page ends up in the photo library.

    A file that IS in the inbox, or in another of the archive's folders,
    reaching this check gets the plain root-mismatch wording instead, since
    "move it into the inbox" would be wrong advice for it. `doing` is the
    tail of the sentence: "processing", "attaching it".
    """
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    if root_label == 'documents root' and _filed_under(
            file_path, photos_root, fha_config, archive_root, root_label='photos root'):
        return (f'{file_path.name} is in your photo library, but it is not a photo, so it '
                'belongs with your documents - and fha does not move files out of the photo '
                f'library itself. Move it into the inbox ({_rel(inbox_root, archive_root)}) '
                f'first, then run this again. Nothing was changed.')
    if any(_is_under(file_path, resolve_path(alias, fha_config, archive_root))
           for alias in ASSET_ROOT_ALIASES):
        return (f'{file_path.name} is not under the configured {root_label} '
                f'({_rel(root, archive_root)}); file it there before {doing} - '
                'a record outside the asset roots cannot be expressed as a portable alias path.')
    return (f"{file_path.name} isn't in your inbox ({_rel(inbox_root, archive_root)}) or in "
            "the archive's folders. Move it into the inbox first, then run this again.")


def _transcript_marker_note(more_file: Path, role: str | None, shown: str) -> str:
    """The one line `--more` prints when the file it attaches is a transcript
    whose draft marker the family site would read as damaged ("" otherwise).

    The site leaves such a transcription off its page whole, and until now
    nothing said so before the site was built (#818). `fha lint` says the same
    thing as W209; both ask `_lib.check_transcript_markers`, so they agree."""
    # Only a file the site prints as the record's words (the same list the
    # site and lint read), so a role the site never prints is left alone.
    if not source_text_files([{'path': more_file.name, 'role': role or ''}]):
        return ''
    try:
        marks = check_transcript_markers(more_file.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError):
        return ''
    if marks.problem is None:
        return ''
    return (f'WARNING: the draft marker in {shown} is damaged, {marks.problem} '
            f'Fix the file, then run `{_fha("lint")}` to check it.')


def _attach_more_engine(
    archive_root: Path,
    fha_config: dict,
    primary_path: Path,
    more_file: Path,
    role: str,
    copy: str | None,
    *,
    dry_run: bool,
    real_path: Path | None,
    more_real_path: Path | None,
    backup: OriginalBackup | None,
    source_type: str | None = None,
    more_kind: str | None = None,
    more_shown: str | None = None,
    more_original_name: str | None = None,
    was_filed: bool = False,
    source_id: str | None = None,
) -> int:
    """The `--more` attach logic proper, run against `more_file`'s resolved
    location (`attach_more`'s inbox-relocation wrapper has already moved it,
    or confirmed it needs no move). Split out so that wrapper has a single
    call site to undo the relocation on any non-clean result, rather than
    threading the undo through every one of this function's several
    raise/return points.

    `more_real_path` is `more_file`'s pre-move location on a DRY-RUN
    relocation (nothing moved, `more_file` names a destination that does not
    exist yet) - the same `real_path` contract `process_photo` already uses
    for the PRIMARY, extended to the `--more` file. Every on-disk read below
    targets it; every destination-shaped use (alias, rename target, printed
    path) keeps using `more_file`.

    `source_type` is the CLI's own `--type`, passed straight through to
    `classify_asset` for `more_file` - see `attach_more`'s docstring. It plays
    no part in classifying `primary_path` (already a processed source; its
    root was decided when IT was filed).

    `more_kind` is `attach_more`'s answer from `_more_file_kind`, the same
    one its inbox relocation filed by, so the file is marked and listed for
    the root it was actually put in (#274). Classified here when absent.

    `more_shown` is the file as the human can type it again after a refusal
    has put it back (`inbox/x/b.jpg`), for the suggested command.
    `more_original_name` is the `.jfif` name of a file filed as `.jpg`.
    `was_filed` says that `more_file` lay in the documents folder or the photo
    library already, so another record may list it. `source_id` is the source
    when he named it by its id.
    """
    more_on_disk = more_real_path if more_real_path is not None else more_file
    _refuse_half_written(more_on_disk)
    # SPEC §14: `is_primary: true` alone marks the main file. `--more FILE
    # primary:LABEL` attaches another copy of the main file (a second
    # digitization): it is listed by its copy: label with no role line, and
    # named with no role word - never a second `role: primary`.
    file_role = _hint_role({'role': role})
    role_lines = [f'    role: {_yaml_inline(file_role)}'] if file_role else []
    role_said = f'role: {file_role}' if file_role else 'another copy of the main file'
    if copy:
        role_said += f', copy: {copy}'
    # _source_id_of reads the primary's embedded SOURCE keyword via exiftool when
    # it's a photo. The documented dry-run contract is "no exiftool call" - a
    # machine without exiftool on PATH must still get a preview here, so only
    # dry-run degrades that read failure to a warning and stops the preview
    # rather than raising; the live path still needs the real read.
    primary_on_disk = real_path if real_path is not None else primary_path
    if source_id is not None:
        raw_sid = source_id
    elif dry_run and classify_asset(primary_path, fha_config, archive_root) == 'photo':
        try:
            raw_sid = _read_source_keyword(primary_on_disk)
        except RuntimeError as e:
            print(f'WARNING: could not read existing keywords from {primary_on_disk.name}: {e}',
                  file=sys.stderr)
            print('[dry-run] Cannot determine the existing S-id without exiftool; '
                  'nothing more to preview.')
            return EXIT_CLEAN
    else:
        raw_sid = _source_id_of(primary_path, fha_config, archive_root)
    if raw_sid is None:
        raw_sid = _source_that_lists(archive_root, fha_config, primary_path)
    if raw_sid is None:
        raise ProcessError(
            f'{primary_path.name} is not a processed source (no S-id in keyword or '
            'filename, and no record lists it). Process it first, then attach more files to it.'
        )
    # _source_id_of returns the lowercase body form; normalize to the canonical
    # display form ('S-xxxx') so the keyword we embed / filename we rename to
    # matches the casing the primary already carries.
    sid = fmt_id_display(raw_sid)

    record_path = _find_record_for_sid(archive_root, sid)
    if record_path is None:
        raise ProcessError(f'no source record found for {fmt_id_display(sid)} under sources/.')
    if (_filename_has_source_id(primary_path) is None
            and classify_asset(primary_path, fha_config, archive_root) == 'document'):
        print(f'{primary_path.name} has no id in its name. {_rel(record_path, archive_root)} lists it, so it '
              'keeps its name and its place.')

    if more_kind is None:
        more_kind = _more_file_kind(archive_root, fha_config, primary_path, more_file,
                                    source_type=source_type)

    # #1 (Codex PR #145 review, P1): an explicit --type dna on a --more
    # attachment must not leave the SOURCE record itself unrestricted.
    # `fha packet` decides what to copy per SOURCE, not per file
    # (packet.py's `_source_copy_plan` copies every asset belonging to an
    # INCLUDED source), so a source that stayed unrestricted after gaining a
    # DNA attachment would ship that file under `--include-restricted`
    # alone - or under no flag at all - defeating the no-override
    # `restricted: dna` contract (AGENTS.md #6, TOOLING §1, SPEC §19) every
    # other DNA path already keeps (`fha process --type dna` on a NEW
    # primary forces it, SPEC §8.5.5, lint E017). Read the record once, up
    # front, so both branches below - and the document branch's
    # idempotent-retry check - see the same answer; `_restricted_type_of` is
    # a local twin of packet.py's own `_restricted_type` (tools never import
    # tools, TOOLING §15) so the two readers agree on what already counts as
    # sufficiently restricted.
    try:
        record_text_for_check = read_text_exact(record_path)
    except (OSError, UnicodeDecodeError) as e:
        print(f'ERROR: could not read {_rel(record_path, archive_root)}: {e}', file=sys.stderr)
        return EXIT_FAILURE
    meta_for_check = parse_frontmatter_strict(record_text_for_check) or {}
    if not isinstance(meta_for_check.get('files') or [], list):
        raise ProcessError(
            f'The `files:` line of {_rel(record_path, archive_root)} is not a list, so nothing can be '
            'added to it. Write one `- file: ...` entry per line under it (compare another '
            'source), then run this again. Nothing was changed.')
    needs_dna_upgrade = (
        (source_type or '').strip().lower() == 'dna'
        and _restricted_type_of(meta_for_check.get('restricted')) not in ('dna', 'by-request')
    )

    if more_kind == 'photo':
        photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
        _require_contained(
            more_file, photos_root, root_label='photos root',
            message=_outside_roots_message(
                more_file, archive_root, fha_config, root=photos_root,
                root_label='photos root', doing='attaching it'),
        )
        if dry_run:
            try:
                more_existing = _read_source_keyword(more_on_disk)
            except RuntimeError as e:
                print(f'WARNING: could not read existing keywords from {more_file.name}: {e}',
                      file=sys.stderr)
                more_existing = None
        else:
            more_existing = _read_source_keyword(more_on_disk)
        new_alias = path_to_alias(more_file, _PHOTO_DIR, fha_config, archive_root)
        # A photo that carries this source's own id, but is not on its record, is
        # one a cut-short filing had reached: only the record lacks it.
        if more_existing and more_existing != sid.lower():
            shown = fmt_id_display(more_existing)
            raise ProcessError(
                f'{more_file.name} already carries SOURCE: {shown}, so it belongs to that source, not '
                f'{sid}. Run `{_fha(f"find {shown}")}` to see the record it belongs to. Nothing was changed.')
        if not more_existing:
            _refuse_its_own_file(archive_root, fha_config, record_path, meta_for_check, more_file)
        if more_existing and any(
                isinstance(e, dict) and str(e.get('file') or '').replace('\\', '/') == new_alias
                for e in meta_for_check.get('files') or []):
            raise ProcessError(f'{more_file.name} is attached to {_rel(record_path, archive_root)} '
                               'already. Nothing was changed.')
        to_write = None if more_existing else sid       # the source keyword it lacks
        entry = [f'  - file: {_yaml_inline(new_alias)}', *role_lines]
        if copy:
            entry.append(f'    copy: {_yaml_inline(copy)}')
        if more_original_name:
            entry.append(f'    original_filename: {_yaml_inline(more_original_name)}')
        if dry_run:
            _open_backup(archive_root, fha_config, backup, None if to_write else [])
            if to_write:
                print(f'[dry-run] Would embed SOURCE: {sid} in {more_file.name} (no rename)')
            if needs_dna_upgrade:
                _, dna_would_change = _force_dna_restriction_text(
                    record_text_for_check, record_label=_rel(record_path, archive_root))
                if dna_would_change:
                    print(f'[dry-run] Would set restricted: dna on '
                          f'{_rel(record_path, archive_root)} (required for the attached '
                          'DNA file).')
            print(f'[dry-run] Would add files: entry ({role_said}) to '
                  f'{_rel(record_path, archive_root)}')
            return EXIT_CLEAN
        # Read the record before writing the keyword: if the read fails
        # (permission issue, transient I/O error, non-UTF-8 record), nothing
        # has been written to the photo yet, so there's nothing to roll back.
        try:
            old_text = read_text_exact(record_path)
        except (OSError, UnicodeDecodeError) as e:
            print(f'ERROR: could not read {_rel(record_path, archive_root)}: {e}',
                  file=sys.stderr)
            return EXIT_FAILURE
        # Compute and validate the rewritten record BEFORE the exiftool embed
        # below - an irreversible-ish filesystem mutation that would
        # otherwise depend on rollback if the rewrite then turned out to be
        # unsafe. `_force_dna_restriction_text` can refuse (raise
        # ProcessError) on a `restricted:` value it cannot rewrite with
        # confidence (issue #169, finding 2); preflighting it here - before
        # any mutation - means that refusal no longer depends on the
        # exiftool-remove rollback below succeeding (issue #169 followup
        # review, finding 4). Nothing has touched the photo or the record if
        # this raises.
        new_text = old_text
        dna_restriction_set = False
        if needs_dna_upgrade:
            new_text, dna_restriction_set = _force_dna_restriction_text(
                new_text, record_label=_rel(record_path, archive_root))
        try:
            new_text = _append_file_entry(new_text, entry)
        except Exception as e:
            # Also preflighted, ahead of the embed: an unparseable record
            # (e.g. malformed frontmatter) can only be discovered by actually
            # trying to append the entry, but discovering it HERE - before
            # anything has touched the photo - means there is nothing to roll
            # back; the old ordering embedded the keyword first and would
            # have had to undo it for this same failure.
            print(f'ERROR: could not add files: entry to '
                  f'{_rel(record_path, archive_root)}: {e}', file=sys.stderr)
            return EXIT_FAILURE
        backup = _open_backup(archive_root, fha_config, backup, None if to_write else [])
        err = _tag_photo(more_file, to_write, [], backup=backup)
        if err is not None:
            print(f'ERROR: exiftool could not embed SOURCE keyword in {more_file.name}: {err}',
                  file=sys.stderr)
            return EXIT_FAILURE
        try:
            # Atomic, unlike the scaffolding writes above: those CREATE a record
            # and their undo unlinks the partial, but this one REPLACES a
            # complete source record to add one files: entry. A truncating write
            # here would trade the whole record for a fragment, and the rollback
            # below would be trying to restore a file the failure had already
            # destroyed.
            write_text_exact_atomic(record_path, reapply_newline(new_text, old_text))
        except Exception as e:
            try:
                rollback_err = _untag_photo(more_file, to_write, [], backup=backup)
            except RuntimeError as rollback_exc:
                rollback_err = str(rollback_exc)
            try:
                write_text_exact_atomic(record_path, old_text)
            except Exception:
                pass
            print(f'ERROR: attach failed after keyword write: {e}', file=sys.stderr)
            if rollback_err is None:
                if to_write:
                    print(f'Rolled back SOURCE: {sid} from {more_file.name}.', file=sys.stderr)
            else:
                print(f'WARNING: could not roll back SOURCE: {sid} from {more_file.name}: '
                      f'{rollback_err}', file=sys.stderr)
            return EXIT_FAILURE
        _flush_backup_messages(backup)
        if to_write:
            print(f'Embedded SOURCE: {sid} in {more_file.name} (not renamed)')
        if dna_restriction_set:
            print(f'Set restricted: dna on {_rel(record_path, archive_root)} '
                  '(required for the attached DNA file).')
        print(f'Added files: entry ({role_said}) to {_rel(record_path, archive_root)}')
        return EXIT_CLEAN

    # Document: rename to share the record's S-id with a -role suffix - unless
    # the file already carries THIS source's S-id, which happens whenever it
    # was named on the archive's own recommended companion convention
    # (`<stem>-transcript_S-<id>.md`) before being attached (#108). The guard
    # stays for anything else: a file already bearing a DIFFERENT S-id looks
    # filed for another source, which is exactly the silent-re-processing
    # case it exists to catch.
    existing_doc_sid = _filename_has_source_id(more_file)
    # An S-id this record retired in a merge (#300) is in its own `aliases:`,
    # so a file named or keyworded with it belongs HERE: it is renamed into
    # this source's grammar and re-keyworded, the old name kept as
    # `original_filename:`.
    # Only an id with no record of its own counts: while the other record
    # still exists, its files are its own (#300 review).
    retired_sids = frozenset(
        r for r in _retired_source_ids(meta_for_check, sid)
        if _find_record_for_sid(archive_root, r) is None)
    named_for_retired = existing_doc_sid in retired_sids
    if named_for_retired:
        existing_doc_sid = None
    # The name is one carrier; the keyword inside the file is another (#252).
    # A scan another program renamed still says which source it belongs to,
    # and attaching it here would give one file two sources (#253 review).
    # Checked before any rename or write.
    embedded_doc_sid = _document_source_keyword(more_on_disk)
    if (embedded_doc_sid is not None and embedded_doc_sid != sid.lower()
            and embedded_doc_sid not in retired_sids):
        shown = fmt_id_display(embedded_doc_sid)
        raise ProcessError(
            f'{more_file.name} already carries SOURCE: {shown} inside the file, so it '
            f'belongs to that source, not {sid} - another program has probably '
            'changed its name. Attaching it here would give one file two sources. '
            f'Run `{_fha(f"find {shown}")}` to see the record it belongs to. Nothing was '
            'changed.')
    if existing_doc_sid is not None and existing_doc_sid != sid.lower():
        raise ProcessError(
            f'{more_file.name} already carries a different S-id '
            f'({fmt_id_display(existing_doc_sid)}, not {fmt_id_display(sid)}); it looks filed for '
            'another source. Attach it to that source, or rename it, before attaching it here.'
        )
    already_named = existing_doc_sid is not None
    documents_root = resolve_path('documents', fha_config, archive_root)
    _require_contained(
        more_file, documents_root, root_label='documents root',
        message=_outside_roots_message(
            more_file, archive_root, fha_config, root=documents_root,
            root_label='documents root', doing='attaching it'),
    )
    if already_named:
        # Already named exactly right (#108) - keep the name as-is rather than
        # recomputing base+suffix+sid, which would either duplicate the role
        # word already baked into the stem or double the S-id suffix.
        new_name = more_file.name
    else:
        base = _attachment_base(_without_retired_sid(more_file, retired_sids),
                                meta_for_check, record_path, sid, file_role, copy)
        suffix = f'-{_slugify(file_role)}' if file_role else ''
        if copy:
            suffix = f'-{_slugify(copy)}{suffix}'
        new_name = f'{base}{suffix}_{sid}{more_file.suffix}'
    # The two pages of one letter sit together on the drive (SPEC §12.1). A
    # pre-filed attachment renames in place; one at the documents root's top
    # level files with its source: into the source's own folder when it has
    # one; when its only document sits flat in its type folder, that folder
    # is made and the first file moves in beside the new one (`first_move`);
    # beside its documents when they sit in a folder the human made; else
    # into documents/{type}/.
    first_move = None
    old_alias = path_to_alias(more_file, 'documents', fha_config, archive_root)
    listing: dict = {}

    def who_lists(alias: str) -> dict:
        # The records are asked once, for the first file and for this one.
        if alias not in listing:
            listing.update(_who_lists(archive_root, [alias, old_alias] if was_filed else [alias], record_path))
        return listing

    if more_file.parent.resolve() == documents_root.resolve():
        dest_dir, first_move = _documents_home_for_existing_source(
            archive_root, fha_config, record_path, meta_for_check, record_text_for_check,
            sid, adding=1, anchor=primary_path, listed=lambda alias: bool(who_lists(alias)[alias]))
        new_path = dest_dir / new_name
    else:
        new_path = more_file.with_name(new_name)
    # already_named may still need a MOVE (a file staged in inbox/ and
    # relocated flat to documents/ root, then filed beside its primary) even
    # though it needs no RENAME - the two are independent (#108 + #111).
    needs_move = new_path.resolve() != more_file.resolve()
    if needs_move:
        _refuse_its_own_file(archive_root, fha_config, record_path, meta_for_check, more_file)
    new_alias = path_to_alias(new_path, 'documents', fha_config, archive_root)

    # #2 fix: the no-rename path above (#108) accepts ANY file already
    # carrying this source's own S-id - including one that is ALREADY listed
    # in the record's own files: (an already-attached transcript, or even the
    # primary file itself, re-offered under a different role spelling).
    # Without this check, retrying the identical --more command exits clean
    # while silently appending a DUPLICATE alias entry - or, worse, a second
    # entry for the same physical file carrying a CONFLICTING role. Checked
    # here (before any write, and before the dry-run branch below) so a
    # dry-run preview and a live run agree on the outcome, and an idempotent
    # retry never reaches the rename/move logic at all.
    #
    # `record_text_for_check`/`meta_for_check` (read_text_exact +
    # parse_frontmatter_strict, not read_record) come from the shared read
    # near the top of this function (the DNA-restriction check, finding 1,
    # needed the same record read before this function knew which branch it
    # was in) - an unparseable frontmatter there already fell back to `{}`,
    # so the duplicate check below just finds no `files:` list rather than
    # inventing a new refusal class this finding did not ask for.
    existing_entries = [e for e in (meta_for_check.get('files') or [])
                        if isinstance(e, dict) and e.get('file')]
    new_alias_norm = new_alias.replace('\\', '/')
    existing_match = next(
        (e for e in existing_entries
         if str(e['file']).replace('\\', '/') == new_alias_norm),
        None,
    )
    if named_for_retired or embedded_doc_sid in retired_sids:
        # A file the record already lists under its old name (the usual state
        # right after a hand merge) is attached already; renaming it here
        # would leave that entry pointing at a file that is gone.
        try:
            current_alias = path_to_alias(more_file, 'documents', fha_config,
                                          archive_root).replace('\\', '/')
        except Exception:
            current_alias = None
        if current_alias and any(str(e['file']).replace('\\', '/') == current_alias
                                 for e in existing_entries):
            raise ProcessError(
                f'{more_file.name} is already listed in this record\'s files: under '
                'its old name, so it is attached already. Nothing was changed.')
    if existing_match is not None and files_entry_is_main(existing_match):
        # The source's own main file is never re-attached as a companion of
        # itself, whatever role was asked for.
        raise ProcessError(
            f'{new_alias} is already the main file of {_rel(record_path, archive_root)}, '
            'so it cannot also be attached to it. Nothing was changed.')
    if existing_match is not None:
        existing_role = files_entry_role(existing_match) or 'attachment'
        existing_copy = str(existing_match.get('copy') or '').strip() or None
        requested_role = file_role or 'attachment'
        requested_copy = (copy or '').strip() or None
        if existing_role == requested_role and existing_copy == requested_copy:
            # #3 (Codex PR #145 review): the alias/role/copy lining up with an
            # already-listed entry is only a genuine repeat of an
            # already-completed command when the supplied file IS ALREADY at
            # the listed destination (`not needs_move`). Before this, ANY
            # alias match short-circuited here, so a record whose listed file
            # had gone missing from disk - with a same-named REPLACEMENT
            # still sitting untouched under its own name - reported "already
            # attached, nothing to do" without ever moving the replacement
            # into place or touching the record: a false success that left
            # the hole exactly as it was.
            if not needs_move:
                if needs_dna_upgrade:
                    new_text, changed = _force_dna_restriction_text(
                        record_text_for_check, record_label=_rel(record_path, archive_root))
                    if dry_run:
                        if changed:
                            print(f'[dry-run] Would set restricted: dna on '
                                  f'{_rel(record_path, archive_root)} (required for the '
                                  'attached DNA file).')
                    elif changed:
                        try:
                            write_text_exact_atomic(
                                record_path, reapply_newline(new_text, record_text_for_check))
                        except OSError as e:
                            print(f'ERROR: could not write '
                                  f'{_rel(record_path, archive_root)}: {e}', file=sys.stderr)
                            return EXIT_FAILURE
                        print(f'Set restricted: dna on {_rel(record_path, archive_root)} '
                              '(required for the attached DNA file).')
                print(f"{more_file.name} is already attached to "
                      f"{_rel(record_path, archive_root)} as role '{existing_role}'"
                      + (f' (copy: {existing_copy})' if existing_copy else '')
                      + ' - nothing to do.')
                return EXIT_CLEAN
            if new_path.exists():
                raise ProcessError(
                    f'destination file already exists: {new_path.name} - '
                    f'{new_alias} is already listed in {_rel(record_path, archive_root)} as '
                    f"role '{existing_role}'"
                    + (f' (copy: {existing_copy})' if existing_copy else '')
                    + ', and a different file already sits at that path. Attachments '
                    'are named for their source, so a second file with the same '
                    'role needs its own role or a copy letter, e.g. '
                    f'`--more "{more_shown or more_file.name}" {_slugify(role)}:b`. '
                    'Nothing was changed.'
                )
            raise ProcessError(
                f'{new_alias} is already listed in {_rel(record_path, archive_root)} as '
                f"role '{existing_role}'"
                + (f' (copy: {existing_copy})' if existing_copy else '')
                + f', but that file is missing from disk, and {more_file.name} is a '
                'different file still sitting where it was - not yet moved into place. '
                'If it is meant to replace the missing file, remove the stale files: '
                'entry from the record by hand and re-run this command to attach it '
                'fresh; if the original was simply misplaced, put it back at the '
                'listed path instead.'
            )
        raise ProcessError(
            f'{new_alias} is already listed in {_rel(record_path, archive_root)} as '
            f"role '{existing_role}'"
            + (f' (copy: {existing_copy})' if existing_copy else '')
            + f", which conflicts with the requested role '{requested_role}'"
            + (f' (copy: {requested_copy})' if requested_copy else '')
            + '. Edit the record by hand if this is intentional, or attach a different file.'
        )

    entry = [f'  - file: {_yaml_inline(new_alias)}', *role_lines]
    if copy:
        entry.append(f'    copy: {_yaml_inline(copy)}')
    entry.append(f'    original_filename: {_yaml_inline(more_original_name or more_file.name)}')

    if needs_move and new_path.exists():
        # Attachments are named for the source, so two given the same role
        # (two pages both called `page`) would share a name; the copy
        # letter in SPEC §13's grammar is what tells them apart.
        raise ProcessError(
            f'destination file already exists: {new_path.name} - this source already '
            f'has a file named for the role {role!r}'
            + (f' (copy {copy})' if copy else '') + '. Give this one its own role or '
            f'a copy letter, e.g. `--more "{more_shown or more_file.name}" {_slugify(role)}:b`, '
            'then run it again. Nothing was changed.')
    if first_move is not None and first_move['dest'].name.lower() == new_name.lower():
        raise ProcessError(
            f'{new_name} is the name this source\'s main file already has, so the two '
            'cannot share its folder. Give this one its own role or a copy letter, e.g. '
            f'`--more "{more_shown or more_file.name}" {_slugify(role)}:b`, then run it '
            'again. Nothing was changed.')

    follow: list[_AlsoLists] = []
    if was_filed and needs_move:
        follow = _records_that_follow(archive_root, fha_config, who_lists(old_alias),
                                      [(old_alias, more_file, new_alias)])

    more_dest_display = (new_name if new_path.parent == more_file.parent
                         else _rel(new_path, archive_root))
    takes_keyword = _document_takes_keyword(new_path)
    marker_note = _transcript_marker_note(more_file, file_role, more_dest_display)

    if dry_run:
        if takes_keyword:
            _open_backup(archive_root, fha_config, backup, [new_path])
        if first_move is not None:
            print(f'[dry-run] Would make the folder {_rel(new_path.parent, archive_root)} for '
                  f'this source\'s files and move {first_move["src"].name} into it')
        if needs_move:
            print(f'[dry-run] Would rename {more_file.name} -> {more_dest_display}')
        else:
            print(f"[dry-run] {more_file.name} already carries this source's S-id; keeping its name.")
        if takes_keyword:
            print(f'[dry-run] Would embed SOURCE: {sid} in {new_name}')
        if needs_dna_upgrade:
            # Validate the rewrite here too, not just on the live path
            # (issue #169 followup review, finding 3): `_force_dna_
            # restriction_text` can refuse (raise ProcessError) on a
            # `restricted:` value it cannot rewrite with confidence, and
            # running that validation only live let `--dry-run` promise an
            # update it could not actually deliver - the live run would
            # begin the rename, then fail and roll it back, while the
            # preview had reported clean. This call is pure text surgery (no
            # filesystem side effects), so calling it here for its outcome
            # is safe during a dry run; a refusal now shows up identically
            # in preview and in the live run.
            _, dna_would_change = _force_dna_restriction_text(
                record_text_for_check, record_label=_rel(record_path, archive_root))
            if dna_would_change:
                print(f'[dry-run] Would set restricted: dna on {_rel(record_path, archive_root)} '
                      '(required for the attached DNA file).')
        _say_who_follows(follow, dry_run=True)
        print(f'[dry-run] Would add files: entry ({role_said}) to '
              f'{_rel(record_path, archive_root)}')
        if marker_note:
            print(marker_note)
        return EXIT_CLEAN

    undo: list = []
    try:
        old_text = read_text_exact(record_path)
    except (OSError, UnicodeDecodeError) as e:
        print(f'ERROR: could not read {_rel(record_path, archive_root)}: {e}', file=sys.stderr)
        return EXIT_FAILURE
    # Compute and validate the rewritten record BEFORE the rename below - the
    # documents-root counterpart to the photo branch's own preflight above
    # (issue #169 followup review, finding 4): a refusal from
    # `_force_dna_restriction_text` must not depend on the rename-undo below
    # succeeding. Nothing on disk has moved yet if this raises.
    new_text = old_text
    dna_restriction_set = False
    if needs_dna_upgrade:
        new_text, dna_restriction_set = _force_dna_restriction_text(
            new_text, record_label=_rel(record_path, archive_root))
    try:
        new_text = _append_file_entry(new_text, entry)
    except Exception as e:
        # Also preflighted, ahead of the rename: an unparseable record (e.g.
        # malformed frontmatter) can only be discovered by actually trying to
        # append the entry, but discovering it HERE - before anything on
        # disk has moved - means there is nothing to roll back; the old
        # ordering renamed the file first and would have had to undo that
        # for this same failure.
        print(f'ERROR: could not add files: entry to '
              f'{_rel(record_path, archive_root)}: {e}', file=sys.stderr)
        return EXIT_FAILURE
    if first_move is not None:
        new_text, moved_lines = _rewrite_file_line(
            new_text, first_move['old_alias'], first_move['new_alias'])
        if moved_lines != 1:
            print(f'ERROR: {_rel(record_path, archive_root)} changed while this ran, so '
                  f'{first_move["old_alias"]} could not be moved into the source\'s own '
                  'folder. Run the same command again. Nothing was changed.', file=sys.stderr)
            return EXIT_FAILURE
    keyword_warning: str | None = None
    undo_copies: list[Path] = []
    if takes_keyword:
        backup = _open_backup(archive_root, fha_config, backup, [new_path])
    try:
        if first_move is not None:
            _make_folder_for(new_path.parent, undo)
            first_src, first_dest = first_move['src'], first_move['dest']
            first_src.rename(first_dest)
            undo.append((f'move {first_dest.name} back to {_rel(first_src, archive_root)}',
                         lambda: first_dest.rename(first_src)))
        if needs_move:
            _make_folder_for(new_path.parent, undo)
            more_file.rename(new_path)
            undo.append((f'move {new_path.name} back to {more_file.name}',
                         lambda: new_path.rename(more_file)))
        if takes_keyword:
            keyword_warning, undo_copy = _embed_document_keyword(
                new_path, sid, backup=backup, retired=retired_sids)
            if keyword_warning is None:
                undo_copies.append(undo_copy)
                undo.append((f'remove the SOURCE: {sid} keyword from {new_path.name}',
                             _document_keyword_undo(new_path, undo_copy)))
        _write_records_that_follow(follow, undo)
        # Atomic for the same reason as the photos branch above: an existing
        # source record is being replaced, not created.
        write_text_exact_atomic(record_path, reapply_newline(new_text, old_text))
    except (KeyboardInterrupt, SystemExit):
        # Ctrl+C mid-run is not a rollback (that path stays as it was), but the
        # private pre-write copies must not be left behind in TEMP (#253 review).
        _discard_undo_copies(undo_copies)
        raise
    except Exception as e:
        # Undo the record entry and the rename best-effort, but keep any failure:
        # a file left renamed while the record no longer lists it is inconsistent,
        # so the owner is told rather than shown a false "rolled back".
        failed: list[str] = []
        try:
            write_text_exact_atomic(record_path, old_text)
        except Exception as rec_exc:
            failed.append(f'restore {record_path.name} ({rec_exc})')
        failed.extend(_run_undo(undo))
        if failed:
            print(f'ERROR: attach failed, and the rollback could not finish: {e}',
                  file=sys.stderr)
            print(could_not_undo(failed, f'run `{_fha("doctor")}` to see what is off; `{_fha("reconcile")}` '
                                         're-ties a renamed file to its record.'), file=sys.stderr)
        else:
            print(f'ERROR: attach failed, rolled back: {e}', file=sys.stderr)
        return EXIT_FAILURE
    _discard_undo_copies(undo_copies)
    if takes_keyword:
        _flush_backup_messages(backup)
    if first_move is not None:
        print(f'Made the folder {_rel(new_path.parent, archive_root)} for this source\'s '
              f'files and moved {first_move["src"].name} into it')
    if needs_move:
        print(f'Renamed {more_file.name} -> {more_dest_display}')
    else:
        print(f'Kept {more_file.name} (already named for this source)')
    if takes_keyword and keyword_warning is None:
        print(f'Embedded SOURCE: {sid} in {new_name}')
    if keyword_warning is not None:
        print(keyword_warning, file=sys.stderr)
    if dna_restriction_set:
        print(f'Set restricted: dna on {_rel(record_path, archive_root)} '
              '(required for the attached DNA file).')
    _say_who_follows(follow, dry_run=False)
    print(f'Added files: entry ({role_said}) to {_rel(record_path, archive_root)}')
    if marker_note:
        print(marker_note)
    return EXIT_CLEAN


# ── Refile (the sanctioned cross-root correction move) ───────────────────────
#
# SPEC §12.1's law is that filing out of the inbox is the ONE sanctioned move
# of an original, and §13 adds that a filed documents-root file is renamed
# exactly once while a photos-root file is never renamed at all. `fha process
# refile` is the owner-approved carve-out (usage feedback item 3, 2026-07-23):
# the sanctioned CROSS-ROOT correction for a filing decision that turned out
# wrong - a scan processed as a document that belongs in the photo library, or
# a photo that is really a record. Within-root reorganization is NOT this verb:
# that stays free (folders are projection) and `fha reconcile` heals it.

def _stdin_is_interactive() -> bool:
    """Whether a [y/N] confirmation can actually be answered (tests patch this).

    A seam rather than a bare `sys.stdin.isatty()` call at the use site so the
    photos->documents confirm gate can be exercised both ways without a TTY.
    """
    return sys.stdin.isatty()


_run_undo = run_undo_steps


def _move_file(src: Path, dest: Path) -> None:
    """Move one file, falling back to copy+delete across filesystems.

    `Path.rename` is atomic but only works within one filesystem, and refile
    exists precisely for archives whose documents and photos roots live on
    different drives (SPEC §12.4 external roots). The fallback copies bytes and
    timestamps then removes the source; a failed copy removes the partial
    destination first so an interrupted move never leaves two half-files.
    """
    try:
        src.rename(dest)
        return
    except OSError:
        pass
    try:
        shutil.copy2(src, dest)
    except Exception:
        # Best-effort: drop the partial copy, but never let a failure to remove
        # it (a locked handle on Windows) MASK the real copy error - re-raise the
        # copy failure. A partial that survives is caught by the caller's
        # residual-partial guard, which checks `dest` after a failed forward move
        # and names the stray so no rollback is reported as clean.
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    try:
        src.unlink()
    except Exception:
        # The copy landed but the source could not be removed (a locked handle
        # on Windows, say). Keep the ORIGINAL as the sole copy and drop the
        # partial destination, so an interrupted move never leaves two files
        # and the caller's rollback can still remove any folders it created.
        dest.unlink(missing_ok=True)
        raise


# Shared with `fha source merge` through _lib (value-exact, comment kept).
_scalar_value = split_file_line_value
_rewrite_file_line = rewrite_file_line


def _file_line_count(text: str) -> int:
    """Count `file:` inventory lines - the refuse-rather-than-corrupt guard.

    The rewritten record must carry exactly as many `file:` lines as before
    (reconcile.py's `_apply` discipline); any drift means the surgery touched
    more than the one entry and the write must be refused, file untouched.
    """
    return sum(1 for ln in text.split('\n')
               if ln.strip().startswith(('file:', '- file:')))


def _validate_dest_subpath(root: Path, dest: str, root_label: str,
                           fha_config: dict | None = None,
                           inbox_root: Path | None = None,
                           what: str = '--dest') -> Path:
    """Validate a `--dest SUBPATH` and return the directory it names under `root`.

    Mirrors person.py's `_validate_into_folder` containment discipline: no
    absolute paths, no '.'/'..' steps, and the resolved result must sit INSIDE
    the resolved root - the resolve() check is what stops a Windows
    drive-relative spelling ('C:1880s') and any other escape the string tests
    cannot see. A leading '{root_label}/' is forgiven (the natural spelling
    when copying a path out of a record). The directory need not exist yet -
    refile creates it.

    `what` names the thing being checked in every refusal: `--dest` for the
    flag, or the filing folder (`_photo_filing_folder`), whose refusals give
    an fha.yaml line as their example instead of a flag.
    """
    if what == '--dest':
        example = '--dest 1880s' if root_label == _PHOTO_DIR else '--dest census'
    else:
        example = f'photos_filing_folder: {_PHOTO_FILING_FOLDER_DEFAULT}'
    raw = str(dest).strip().replace('\\', '/')
    if not raw:
        raise ProcessError(
            f'{what} needs a folder path under the {root_label} root, e.g. {example}.')
    if Path(raw).is_absolute() or (len(raw) > 1 and raw[1] == ':'):
        raise ProcessError(
            f'{what} {dest!r} is an absolute path. Name a folder under the '
            f'{root_label} root instead, e.g. {example}.')
    if raw.lower().startswith(root_label + '/'):
        raw = raw[len(root_label) + 1:]
    parts = [p for p in raw.strip('/').split('/') if p]
    if not parts or any(p in ('.', '..') for p in parts):
        raise ProcessError(
            f'{what} {dest!r} does not name a folder under the {root_label} root ('
            f'no ".." or "." steps), e.g. {example}.')
    if any(p != p.rstrip('. ') for p in parts):
        raise ProcessError(
            f'{what} {dest!r} has a folder name ending in a dot or space. '
            'Windows silently strips those on disk, so the record would name a '
            f'folder that does not exist. Drop the trailing character, e.g. {example}.')
    dest_dir = root.joinpath(*parts)
    try:
        dest_dir.resolve().relative_to(root.resolve())
    except (ValueError, OSError, RuntimeError):
        # RuntimeError joins ValueError/OSError here for the same reason as
        # `_is_under` above (issue #170 finding 2): a symlink loop under
        # --dest raises RuntimeError from `.resolve()`, not ValueError/
        # OSError, and without it here this refusal was a raw traceback
        # instead of the clean message every other containment failure
        # already gets.
        raise ProcessError(
            f'{what} {dest!r} does not resolve to a folder inside the '
            f'{root_label} root. Name a plain subfolder, e.g. {example}.')
    if inbox_root is not None and _is_under(dest_dir, inbox_root):
        # SPEC §12.4's example nests the inbox inside the photos root; a
        # folder of it (processed/ included) is not a library folder.
        raise ProcessError(
            f'{what} {dest!r} is your inbox, not part of your photo library. Name a '
            f'library folder instead, e.g. {example}. Nothing was moved.')
    if root_label == _PHOTO_DIR and fha_config is not None:
        # A photo filed under a `photos_ignore:` folder is one the catalog
        # never sees - not searchable, not taggable, not on the site.
        try:
            patterns = photos_ignore_patterns(fha_config)
        except RuntimeError:
            patterns = []  # a malformed photos_ignore is photoindex's to report
        if patterns:
            is_ignored = photos_ignore_matcher(patterns)
            # Every folder down to --dest, then a stand-in file inside it:
            # `Phone Backups/*` skips the files inside the folder, not the
            # folder. A stand-in, not the real file names, so a file-type
            # pattern (`*.tif`) never blames a folder that is fine.
            planned = ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]
            planned.append('/'.join(parts + [_IGNORE_PROBE_NAME]))
            for folder in planned:
                if is_ignored(folder):
                    match = next((pat for pat in patterns
                                  if photos_ignore_matcher([pat])(folder)), folder)
                    raise ProcessError(
                        f'{what} {dest!r} is inside a folder fha.yaml tells the photo catalog '
                        f'to skip (photos_ignore: {match!r}), so a photo filed there would '
                        'never be found by photo search, tagging or the site. Name another '
                        'folder, or take that pattern out of photos_ignore. Nothing was moved.')
    return dest_dir


def _photo_filing_folder(archive_root: Path, fha_config: dict,
                         offer_dest: bool = True) -> Path:
    """The photo-library folder a photo is filed into when no folder is named.

    Photos the archive files out of the inbox (or refiles into the library)
    without `--dest` all go into one folder, `_from-archive` unless fha.yaml's
    `photos_filing_folder:` names another, so they do not pile up loose at
    the top of a library the owner arranges himself. The folder is checked
    as `--dest` is (`_validate_dest_subpath`: relative, no `..`, inside the
    library, not the inbox), and the folder itself must not be one
    `photos_ignore:` skips. The files going into it are not checked against
    `photos_ignore:`: a pattern such as `*.tif` skips a kind of file in the
    catalog, which says nothing against the folder, and such a file was
    always filed without a refusal. A bad folder refuses the filing with the
    fix named rather than falling back to the top: a photo filed somewhere
    he did not expect is harder to find than a refusal is to fix. The fix is
    worded for whether fha.yaml has the line at all (a blank or missing key
    means the default, and there is then no line to fix). A whole number
    (`photos_filing_folder: 2024`) is read as that folder name. The folder
    is not created here; the caller creates it when it files. `offer_dest`
    is False for a caller that cannot pass `--dest` (the workbench), so the
    refusal does not suggest it there.
    """
    value, is_set = photo_filing_folder_setting(fha_config)
    dest_hint = (', or add --dest FOLDER to choose a folder for this filing'
                 if offer_dest else '')
    if is_set:
        fix = (f'Fix that line in fha.yaml (or remove it to use '
               f'{_PHOTO_FILING_FOLDER_DEFAULT}){dest_hint}. Nothing was moved.')
    else:
        fix = ('Add a line `photos_filing_folder: FOLDER` to fha.yaml naming another '
               f'folder of your photo library{dest_hint}. Nothing was moved.')
    if not isinstance(value, str):
        raise ProcessError(
            f'photos_filing_folder: in fha.yaml must be one folder of your photo library, '
            f'e.g. photos_filing_folder: {_PHOTO_FILING_FOLDER_DEFAULT}. {fix}')
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    what = 'photos_filing_folder:' if is_set else 'the filing folder'
    try:
        # fha_config=None: photos_ignore is checked below, against the
        # folder only.
        folder = _validate_dest_subpath(
            photos_root, value, _PHOTO_DIR, None,
            inbox_root=resolve_path('inbox', fha_config, archive_root), what=what)
    except ProcessError as e:
        reason = str(e).removesuffix(' Nothing was moved.')
        raise ProcessError(f'fha.yaml says {reason} {fix}' if is_set else f'{reason} {fix}') from e
    try:
        patterns = photos_ignore_patterns(fha_config)
    except RuntimeError:
        patterns = []  # a malformed photos_ignore is photoindex's to report
    if patterns:
        parts = folder.relative_to(photos_root).parts
        # Each folder down to it, then a stand-in file inside it, so a
        # `_from-archive/*` pattern (it skips the files, not the folder) is
        # caught while a file-type pattern (`*.tif`) is not.
        planned = ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]
        planned.append('/'.join(parts + (_IGNORE_PROBE_NAME,)))
        for sub in planned:
            match = next((pat for pat in patterns if photos_ignore_matcher([pat])(sub)), None)
            if match is None:
                continue
            skipped = (f"which photos_ignore: {match!r} in fha.yaml tells the photo catalog to "
                       'skip, so photos filed there would never be found by photo search, '
                       'tagging or the site.')
            if is_set:
                raise ProcessError(
                    f'fha.yaml says photos_filing_folder: {value!r}, a folder {skipped} Name '
                    f'another folder on that line, or change photos_ignore{dest_hint}. '
                    'Nothing was moved.')
            raise ProcessError(
                f'The archive files photos into {_PHOTO_FILING_FOLDER_DEFAULT} in your photo '
                f'library, {skipped} Add a line `photos_filing_folder: FOLDER` to fha.yaml '
                f'naming another folder, or change photos_ignore{dest_hint}. Nothing was moved.')
    return folder


# A neutral file name standing in for "a photo filed in this folder" when
# testing photos_ignore: no extension, so no file-type pattern matches it.
_IGNORE_PROBE_NAME = 'fha-filing-check'


def _filing_folder_shown(folder: Path, fha_config: dict, archive_root: Path) -> str:
    """The filing folder as the owner reads it: its path inside the photo
    library (`_from-archive`), whatever drive the library lives on."""
    photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    try:
        return folder.relative_to(photos_root).as_posix()
    except ValueError:
        return folder.name


def _refile_pick_entry(entries: list[dict], file_name: str | None, record_name: str) -> dict:
    """Choose which `files:` inventory entry refile moves - never by guessing.

    With `--file NAME`: the entry whose basename (or full stored path) matches,
    refused with the candidate list when nothing (or more than one thing)
    matches. Without it: the single non-derived entry, the overwhelmingly
    common case. Anything else - several files, or only `derived: true`
    artifacts - refuses and lists the names, because moving the wrong file
    quietly would be worse than asking. A derived entry (an extracted-text
    companion, a corrected transcript) may legitimately be refiled, but only
    when named explicitly; it is never the default pick.
    """
    def _posix(entry: dict) -> str:
        # Normalize a stored alias to POSIX separators before deriving its
        # basename. Aliases are forward-slash by contract, but a record written
        # on Windows may carry backslashes ('documents\\letters\\scan.pdf'); on
        # POSIX, Path('documents\\letters\\scan.pdf').name is the whole string,
        # so an un-normalized `--file scan.pdf` lookup would miss a listed file
        # and refuse. Mirrors the reconcile refile selector's normalization.
        return str(entry['file']).replace('\\', '/')

    def _names() -> str:
        return ', '.join(PurePosixPath(_posix(e)).name for e in entries)

    if file_name:
        wanted = str(file_name).replace('\\', '/')
        matches = [
            e for e in entries
            if PurePosixPath(_posix(e)).name == wanted
            or _posix(e) == wanted
        ]
        if not matches:
            raise ProcessError(
                f'--file {file_name!r} does not match any file listed by '
                f'{record_name}. Its files are: {_names()}.')
        if len(matches) > 1:
            raise ProcessError(
                f'--file {file_name!r} matches more than one entry in '
                f'{record_name} - name the full stored path instead, e.g. '
                f'--file "{matches[0]["file"]}".')
        return matches[0]

    candidates = [e for e in entries if not e.get('derived')]
    if len(candidates) == 1:
        return candidates[0]
    raise ProcessError(
        f'{record_name} lists {len(entries)} files, so the one to move must be '
        f'named: add --file NAME. Its files are: {_names()}.')


def _photo_library_name(src: Path, entry: dict) -> str:
    """The last-chance rename for a documents->photos crossing.

    After the move the file is a photos-root file and is NEVER renamed again
    (SPEC §13), so this is the one legal moment to shed the processing name.
    The recorded `original_filename` wins when present - the exact name the
    human filed it under. Otherwise the `_{S-id}` suffix is stripped, along
    with the entry's own `-{role}`/`-{copy}` suffixes per the §13 grammar
    (`{slug}[-{copy}][-{role}]_{S-id}`), so no S-id jargon lands in the photo
    library. Stripping is entry-driven, not guessed from the stem, so a slug
    that legitimately ends in a role-like word is never mangled.

    A JPEG saved as `.jfif` or `.jpe` enters the photo library as `.jpg`, as
    one coming in from the inbox does (`_lib.jpeg_filing_name`).
    """
    suffix_now = Path(jpeg_filing_name(src)).suffix
    original = entry.get('original_filename')
    if original:
        name = str(original)
        # original_filename is human-editable data used verbatim as a write
        # target, so it gets the same containment discipline as --dest: a bare
        # filename only. PureWindowsPath('.name') catches '/', '\\', '..' steps,
        # and drive-relative 'C:' spellings in one comparison.
        if not name or PureWindowsPath(name).name != name:
            raise ProcessError(
                f'original_filename {name!r} in the record is not a bare '
                'filename - refile will not follow path separators or drive '
                'prefixes. Fix the entry by hand to the plain name, then re-run.')
        # Intake already filed it as .jpg, or it is a JPEG still under the old ending.
        if suffix_now.lower() in ('.jpg', '.jpeg') and Path(name).suffix.lower() in JPEG_ALIAS_SUFFIXES:
            return Path(name).with_suffix(suffix_now).name
        return name
    stem = src.stem
    m = _FILENAME_SOURCE_ID_RE.search(stem)
    if m:
        stem = stem[:m.start()]
    role = files_entry_role(entry)
    if role:
        suffix = '-' + _slugify(role)
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
    copy = entry.get('copy')
    if copy:
        suffix = '-' + _slugify(str(copy))
        if stem.endswith(suffix):
            stem = stem[:-len(suffix)]
    return f'{stem or "photo"}{suffix_now}'


def _rewrite_source_type_line(text: str, old_type: str, new_type: str) -> tuple[str, int]:
    """Rewrite the frontmatter's `source_type:` value, value-exactly.

    The same discipline `_rewrite_file_line` applies to a `files:` entry, and
    for the same reason: a substring replace would also hit the word inside a
    citation, a note, or a claim value. The scan is confined to the
    frontmatter fence and matches only a top-level `source_type:` line whose
    value is the one the record was read as - a quoted or extra-spaced
    spelling still matches, a trailing YAML comment is carried across
    untouched. Returns (new_text, matches); the caller refuses on anything but
    exactly one, and re-parses the result before writing.
    """
    lines = text.split('\n')
    bounds = frontmatter_fence_span(lines)
    if bounds is None:
        return text, 0
    start, end = bounds
    matched = 0
    out = list(lines)
    for i in range(start + 1, end):
        line = lines[i]
        if not line.startswith('source_type:'):
            continue
        body = line[len('source_type:'):].rstrip('\r')
        cr = '\r' if line.endswith('\r') else ''
        # A ' #' opens a YAML comment; keep the human's note exactly as written.
        hash_at = body.find(' #')
        value, comment = (body, '') if hash_at == -1 else (body[:hash_at], body[hash_at:])
        if value.strip().strip('\'"') != old_type:
            continue
        matched += 1
        out[i] = f'source_type: {new_type}{comment}{cr}'
    return '\n'.join(out), matched


def process_refile(
    archive_root: Path,
    fha_config: dict,
    source_id: str,
    *,
    to: str,
    file_name: str | None = None,
    dest: str | None = None,
    new_type: str | None = None,
    dry_run: bool = False,
    assume_yes: bool = False,
    backup: OriginalBackup | None = None,
    report: dict | None = None,
) -> int:
    """Move one of a source's files to the other asset root - the correction verb.

    `report`, when given, gets 'refiled': True once the move has landed, so
    the command line knows the index has something to catch up with.

    The sanctioned CROSS-ROOT move (SPEC §12.1 carve-out): a file filed to the
    wrong root at processing is moved to the right one, its identity carriers
    re-established for the destination root's rules, and the record updated in
    the same transaction. Refuses when the file is already under the target
    root - within-root moves are free and healed by `fha reconcile`, not this.

    documents -> photos (`--to photos`): `--dest` is REQUIRED (the tool never
    invents photo-library organization); the file is renamed back to its
    photo-library name (`_photo_library_name` - the one legal rename moment,
    since photos-root files are never renamed after the crossing) and the
    `SOURCE:` keyword is embedded where the format supports it. A missing
    exiftool or an unsupported format WARNS and proceeds - the inventory still
    carries identity, and refusing would strand the correction.

    photos -> documents (`--to documents`): the move breaks the external photo
    catalog's knowledge of the file, so it confirms first ([y/N], or --yes);
    the file is renamed INTO the §13 grammar `{slug}[-{copy}][-{role}]_{S-id}`
    and lands in `--dest` or `documents/{type}/` (the TOOLING §6 convention). The
    embedded SOURCE keyword is deliberately NOT stripped - it is harmless in
    the documents root and stripping would be a second risky write for zero
    correctness gain. `original_filename` is NOT added to the entry (that
    would need multi-key entry surgery, out of scope for v1); the dated Notes
    line carries the old name instead.

    Record updates are one atomic text write: the value-exact `file:` line
    rewrite (never substring - sibling entries must survive) plus a dated
    provenance paragraph appended to `## Notes` via the shared
    `append_paragraph_to_section` engine, both computed BEFORE anything moves
    so an unmatchable line refuses up front instead of rolling back. Line
    endings are preserved exactly (read_text_exact/write_text_exact_atomic).

    `new_type` (`--type`) retypes the source in the same step: the record
    moves to `sources/{type}/` and its other documents-root files move to
    the new type's folder with it (`_retype_document_moves`, SPEC §12.1).
    Same-root moves stay out of scope (reconcile's domain).

    Returns 0 on success or dry-run, 1 when the record is not found, 3 on any
    refusal or rolled-back failure (raised as ProcessError for the CLI layer
    where convenient). Transactional: every filesystem effect registers an
    undo and any failure unwinds them in reverse.
    """
    if not (is_valid_id(source_id) and id_type_of(source_id) == 'S'):
        raise ProcessError(
            f'{source_id!r} is not a valid source ID. s-ids look like '
            's-2b3c4d5e6f: an s, a dash and 10 characters from the '
            'archive alphabet (0-9 and lowercase a-z, except i, l, o, u). '
            f'Run `{_fha("find <a word from the title>")}` to look one up.')
    sid = fmt_id_display(normalize_id(source_id))
    if new_type is not None:
        # Pure argument validation, so it belongs beside the S-id check rather
        # than down among the record-aware refusals.
        new_type = str(new_type).strip().lower()
        if new_type not in SOURCE_TYPES:
            raise ProcessError(
                f'{format_source_type_error(new_type, where="--type")} Nothing was moved.')

    record_path = find_source_record_path(archive_root, sid)
    if record_path is None:
        print(f'No source record found for {sid} under sources/ - check the id '
              f'with `{_fha(f"find {sid}")}`.', file=sys.stderr)
        return EXIT_WARNINGS

    rec = read_record(record_path, on_decode_error=lambda p: None)
    if rec['undecodable']:
        raise ProcessError(
            f'{record_path.name} is not saved as UTF-8 text, so its files: '
            'inventory could not be read. Nothing was moved - open it and save '
            'it again choosing UTF-8 (in Notepad: Save As, then pick UTF-8 from '
            'the Encoding menu), then re-run.')
    if rec.get('parse_errors'):
        raise ProcessError(
            f'{record_path.name} has malformed frontmatter, so its files: '
            f'inventory cannot be trusted. Run `{_fha("lint")}` and fix it, then re-run.')
    meta = rec.get('meta') or {}
    entries = [e for e in (meta.get('files') or []) if isinstance(e, dict) and e.get('file')]
    if not entries:
        raise ProcessError(
            f'{record_path.name} lists no files - nothing to refile. '
            'A pointer-only source has no asset in the archive.')

    entry = _refile_pick_entry(entries, file_name, record_path.name)
    stored_alias = str(entry['file'])
    alias_norm = stored_alias.replace('\\', '/')
    alias_root = alias_norm.split('/', 1)[0]
    if alias_root not in ('documents', _PHOTO_DIR):
        raise ProcessError(
            f'{record_path.name} stores {stored_alias!r}, which is not under the '
            'photos or documents root - fix the entry by hand, then re-run.')
    if alias_root == to:
        raise ProcessError(
            f'{Path(alias_norm).name} is already under the {to} root. Refile only '
            'moves a file ACROSS roots (photos <-> documents); to reorganize '
            'within a root, move the file in your file browser and run '
            f'`{_fha("reconcile")}` to re-tie it to its record.')

    src = resolve_path(stored_alias, fha_config, archive_root)

    # P1 (audit finding, mirrors the #147-review fix to `fha source
    # clear-keyword`): the `alias_root` check above only confirms the alias
    # STARTS WITH 'documents'/'photos' AS TEXT - a hand-edited or corrupted
    # entry like 'documents/../../outside.tif' passes that check, but
    # `resolve_path` joins the alias onto the configured root with plain path
    # arithmetic and does not itself guard against a '..' segment (or a
    # doubled separator) carrying the result outside that root. Resolve both
    # sides and refuse before touching the filesystem at all if the target
    # does not actually land beneath the root it claims to be under -
    # otherwise refile would move (or, on the copy+unlink fallback, delete)
    # a file that was never part of this archive.
    #
    # The symlink-loop check runs FIRST, unconditionally - not only inside
    # the `not _is_under(...)` branch below - as of round-11 audit
    # (post-merge Codex review of #197, finding 5): on Python 3.13+,
    # `Path.resolve()`'s non-strict mode (what `_is_under` uses) stopped
    # raising for a genuine symlink loop at all - it silently returns a
    # best-effort, still-unresolved path instead (see
    # `_resolve_hits_symlink_loop`'s own docstring). A broken inventory
    # symlink can leave that best-effort path textually unchanged and
    # still sitting under `claimed_root`, so `_is_under` reports it
    # contained (True) even though nothing was actually resolved through
    # the loop - and since `not _is_under(...)` is then False, the loop
    # check that used to live inside this branch never ran at all. Control
    # fell through to `if not src.is_file():` below, whose `.is_file()`
    # DOES follow the loop for real (a genuine OS-level stat) and fails,
    # producing "is not on disk" - true only in the sense that nothing
    # could be reached, but the wrong diagnosis and the wrong remedy: the
    # file is likely sitting exactly where it belongs, and what needs
    # fixing is the broken symlink, not a `files:` entry or a missing
    # drive. Checking the loop before ever consulting `_is_under`'s result
    # - success or failure alike - closes that gap for both Python's
    # resolve() eras at once.
    claimed_root = resolve_path(alias_root, fha_config, archive_root)
    if _resolve_hits_symlink_loop(src) or _resolve_hits_symlink_loop(claimed_root):
        raise ProcessError(
            f'{stored_alias} could not be checked against the configured '
            f'{alias_root} root - this looks like a symlink loop, most '
            'likely from a corrupted or maliciously crafted filesystem '
            f'entry, not a mistyped files: entry in {record_path.name}. '
            'Find and fix or remove the offending symlink, then retry. '
            'Nothing was moved.')
    if not _is_under(src, claimed_root):
        raise ProcessError(
            f'{stored_alias} resolves outside the configured {alias_root} '
            f'folder ({claimed_root}) - this looks like a hand-edited files: '
            f'entry gone wrong (a `..` segment or a doubled slash). Fix the '
            f'entry in {record_path.name} by hand, then retry. Nothing was '
            'moved.')

    if not src.is_file():
        # A moved photo is found by the SOURCE: keyword inside it (#289),
        # routed as lint's E011 is: the reconcile command that can work here,
        # or the hand edit when neither a current catalog nor exiftool exists.
        if alias_root != _PHOTO_DIR:
            fix = (f'run `{_fha("reconcile")}` first so the record points at its real '
                   'location, then re-run')
        else:
            route = photo_reconcile_route(archive_root, fha_config)
            if route == 'none':
                fix = (f'edit the `file: {stored_alias}` line in {record_path.name} '
                       "to the photo's new path under photos/ (exiftool is not "
                       'installed, so reconcile cannot find it), then re-run')
            else:
                flag = '' if route == 'catalog' else ' --with-exif'
                fix = (f'run `{_fha(f"reconcile{flag}")}` first so the record points at '
                       'its real location, then re-run')
        raise ProcessError(
            f'{stored_alias} is not on disk. If the {alias_root} folder lives on '
            f'an external drive, plug it in; if the file was moved, {fix}.')

    _refuse_half_written(src)

    # P1 (audit finding, same source as above): confirm the file this would
    # move actually IS the requested source's own asset before touching it.
    # Inventory drift - a hand-edited or stale files: entry that still names a
    # file since reassigned to (or always belonging to) a DIFFERENT source -
    # can point one source's refile at another source's file, silently
    # relocating it (and rewriting the WRONG record's files: entry to claim
    # it) while the other source's own record is left pointing at nothing.
    # documents-root identity rides in the filename's own `_{S-id}` suffix
    # (SPEC §13 - the same convention `_filename_has_source_id`/`--more`
    # already check), and every `fha process`-produced documents-root file
    # carries it unconditionally, so its absence is refused exactly like
    # `fha source clear-keyword`'s own identity check treats a missing
    # marker. `fha reconcile` cannot repair THIS drift, though (round-2 audit
    # finding): it only re-links a `files:` entry whose stored path no longer
    # resolves on disk (TOOLING §9), and `src.is_file()` above already
    # confirmed this one does resolve - the entry is not stale, it is simply
    # wrong. The message below names the exact hand-edit instead of a command
    # that would run clean and change nothing, leaving the human to retry
    # forever.
    #
    # photos-root files are never renamed, so there is no filename signal
    # there - identity rides in the embedded SOURCE: keyword(s) instead, read
    # via `_read_all_source_keywords` (not the single-value
    # `_read_source_keyword`) so a SECOND, conflicting value - e.g. one in
    # Keywords, a different one in Subject, from a hand-edited or corrupted
    # field - is never missed just because the FIRST value happened to match
    # (round-2 audit finding: accepting on the first match let refile move an
    # ambiguous file while the OTHER named source's own inventory silently
    # kept pointing at nothing). ANY present-and-different value is refused
    # (unambiguous drift: this file is on record, at least in part, as
    # belonging to another source); a photo with no keyword at all is left to
    # the weaker (but still-fixed) containment check above rather than
    # refused on an inference this verb cannot confirm - the same "verify
    # what can actually be verified" posture refile already takes for the
    # keyword it embeds at the destination, so this verb gains no hard new
    # dependency.
    #
    # A read FAILURE is not the same as "no keyword" and must not be treated
    # as one (the P1 half of the round-2 audit finding): only
    # `ExiftoolUnavailableError` - exiftool itself missing from the machine -
    # earns the soft-fail down to the containment check, because that machine
    # truly cannot learn anything about the file. Every OTHER read failure
    # (exiftool present but this file rejected as corrupt/unsupported, or
    # invalid JSON on its stdout) means exiftool DID run and simply could not
    # confirm this file's identity; treating that the same as "no keyword
    # present" let a photo that actually carries another source's embedded id
    # slip through unverified and get moved/relabelled as this source's
    # asset. Refuse instead - the human can inspect the file (or fix whatever
    # exiftool choked on) and retry.
    if alias_root == 'documents':
        filename_sid = _filename_has_source_id(src)
        if filename_sid != sid.lower():
            carried = fmt_id_display(filename_sid) if filename_sid else 'no source id at all'
            raise ProcessError(
                f"{stored_alias}'s own filename carries {carried}, not {sid} - "
                f"{record_path.name}'s files: entry looks like inventory drift "
                f'(it names a file that belongs to a different source), and '
                f'moving it would relocate the WRONG document. `{_fha("reconcile")}` '
                'cannot fix this: it only re-links a files: entry whose path no '
                f'longer resolves on disk, and {stored_alias} still resolves - '
                'it is simply the wrong file for this record. Fix it by hand: '
                f'open {record_path.name}, find the `files:` entry `file: '
                f'{stored_alias}`, and either point it at the correct on-disk '
                f'file for this source (one whose own filename ends `_{sid}`) '
                'or delete the entry if no such file exists. Nothing was moved.')
        if to == _PHOTO_DIR:
            # The move ends with a SOURCE: write into this file; a second,
            # different ID already inside it must refuse first (#253 sweep).
            _refuse_if_document_belongs_elsewhere(src, sid, role='the file to refile')
    else:
        try:
            embedded_sids = _read_all_source_keywords(src)
        except ExiftoolUnavailableError:
            embedded_sids = []
        except RuntimeError as e:
            raise ProcessError(
                f'{stored_alias} could not be read to confirm which source it '
                f'belongs to ({e}) - refusing to move it without checking, '
                'since a hidden identity conflict would relocate the WRONG '
                'photo. Make sure exiftool can open the file (it may be '
                'corrupt or an unsupported format), then retry. Nothing was '
                'moved.') from e
        conflicting = sorted({s for s in embedded_sids if s != sid.lower()})
        if conflicting:
            # Same dead-end shape as the documents-root branch above (issue
            # #170 finding 3, round-3 audit): `fha reconcile` re-ties a
            # photos-alias entry only when its photo is MISSING from disk
            # (#289), and this one is on disk - it just carries another
            # source's keyword. Suggesting reconcile here would run clean and
            # change nothing, leaving the human to retry forever. Name the
            # exact entry to fix by hand instead.
            carried = ', '.join(fmt_id_display(s) for s in conflicting)
            raise ProcessError(
                f"{stored_alias}'s own embedded SOURCE keyword(s) carry "
                f'{carried}, not {sid} - '
                f"{record_path.name}'s files: entry looks like inventory "
                f'drift (it names a file that belongs to a different '
                f'source), and moving it would relocate the WRONG photo. '
                f'`{_fha("reconcile")}` cannot fix this: it only re-ties a files: '
                f'entry whose photo is missing from disk, and {stored_alias} '
                'is still there - it is simply the wrong photo for this '
                f'record. Fix it by hand: open '
                f'{record_path.name}, find the `files:` entry `file: '
                f'{stored_alias}`, and either point it at the correct '
                f'on-disk photo for this source (untagged, or whose '
                f'embedded SOURCE keyword already names {sid} - either is '
                f'fine) or delete the entry if no such photo exists. '
                'Nothing was moved.')

    # The source's type, resolved. A type that is wrong for the destination
    # root is part of the misfiling this verb corrects, so refile carries the
    # type across with the file rather than leaving it as a hand-edit
    # `fha lint` never flags (#59). Placed after the refusals above so
    # "already under the documents root" and "not on disk" keep their own,
    # better-fitting messages.
    current_type = str(meta.get('source_type') or _DEFAULT_DOCUMENT_TYPE).strip()
    current_type = current_type or _DEFAULT_DOCUMENT_TYPE
    if new_type is None and to == 'documents' and current_type == _PHOTO_SOURCE_TYPE:
        # The junk-folder case: with the record still typed `photo`, the default
        # destination would be a `documents/photos/` folder invented for the
        # purpose, and the record would stay in `sources/photos/` describing
        # something that is no longer in the photo library. What it is instead
        # is not derivable - a census sheet and a deed scan look identical to a
        # tool - so ask rather than guess, in the only way a command line can:
        # name the flag and a real example.
        raise ProcessError(
            f'{record_path.name} is still typed photo, and a scan that leaves the '
            'photo library is not a family photo any more. Say what kind of record '
            'it is and refile will carry the type across with the file, e.g. '
            f'`{_fha(f"process refile {sid} --to documents --type census")}`. '
            f'Valid types: {source_type_list()}. Nothing was moved.')
    resolved_type = new_type or current_type

    # Plan the destination. Both directions compute everything - destination
    # directory, final name, record surgery - before any byte moves, so every
    # refusal happens with the archive untouched.
    filing_note: str | None = None
    if to == _PHOTO_DIR:
        photos_root = resolve_path(_PHOTO_DIR, fha_config, archive_root)
        if not photos_root.is_dir():
            # The destination root must be REACHABLE before planning. Without this,
            # the later dest_dir.mkdir(parents=True) would recreate an unplugged
            # external drive's mount path on the local disk and move the original
            # into it - hiding the file under the real drive when it reconnects.
            raise ProcessError(
                f'the photos root is not reachable at {photos_root} - if it lives '
                'on an external drive, plug it in, then re-run. (Refusing rather '
                'than recreating the mount path on the local disk, which would '
                'strand the file when the drive reconnects.)')
        new_name = _photo_library_name(src, entry)
        if dest:
            dest_dir = _validate_dest_subpath(
                photos_root, dest, _PHOTO_DIR, fha_config,
                inbox_root=resolve_path('inbox', fha_config, archive_root))
        else:
            # No folder named: the library's filing folder, as for a photo
            # filed out of the inbox. The owner sorts it from there.
            dest_dir = _photo_filing_folder(archive_root, fha_config)
            filing_note = (f'The folder is {_filing_folder_shown(dest_dir, fha_config, archive_root)} '
                           'in your photo library, where the archive files a photo when no '
                           'folder is named; add --dest FOLDER to choose another, e.g. '
                           '--dest 1880s.')
    else:
        documents_root = resolve_path('documents', fha_config, archive_root)
        if not documents_root.is_dir():
            # Same reachability guard as the photos direction: never recreate an
            # offline root's mount path on the local disk under the moved file.
            raise ProcessError(
                f'the documents root is not reachable at {documents_root} - if it '
                'lives on an external drive, plug it in, then re-run. (Refusing '
                'rather than recreating the mount path on the local disk, which '
                'would strand the file when the drive reconnects.)')
        if dest:
            dest_dir = _validate_dest_subpath(documents_root, dest, 'documents')
        else:
            dest_dir = documents_root / source_documents_type_folder(resolved_type)
        rec_stem = record_path.stem
        m = _FILENAME_SOURCE_ID_RE.search(rec_stem)
        slug = rec_stem[:m.start()] if m else _slugify(rec_stem)
        # The main file takes the record's bare name, as it always has,
        # even when its role says what it is (`front`).
        suffix = ''
        role = files_entry_role(entry)
        if role and not files_entry_is_main(entry):
            suffix = f'-{_slugify(role)}'
        copy = entry.get('copy')
        if copy:
            suffix = f'-{_slugify(str(copy))}{suffix}'
        new_name = f'{slug}{suffix}_{sid}{src.suffix}'

    # Asked once for every file that may move: it can take opening every record.
    listing = _who_lists(archive_root, {stored_alias, *(
        str(e['file']) for e in entries if resolved_type != current_type)}, record_path)

    # A retype carries the source's other documents to the new type's folder
    # in the same step, and a file coming into the documents root joins the
    # source's own folder when it has one, so its files stay together.
    retype_moves = (_retype_document_moves(archive_root, fha_config, record_path, entries,
                                           entry, sid, current_type, resolved_type, listing)
                    if resolved_type != current_type else [])
    if to == 'documents' and not dest:
        own_folder = source_documents_folder(documents_root, resolved_type, record_path.stem)
        moved_to = {m['old_alias']: m['dest'] for m in retype_moves}
        for other in entries:
            other_alias = str(other.get('file') or '')
            if other is entry or other_alias.replace('\\', '/').split('/', 1)[0] != 'documents':
                continue
            final = moved_to.get(other_alias) or resolve_path(other_alias, fha_config, archive_root)
            if _same_dir(final.parent, own_folder) or final.parent == own_folder:
                dest_dir = own_folder
                break

    dest_path = dest_dir / new_name
    if dest_path.exists() or any(m['dest'] == dest_path for m in retype_moves):
        raise ProcessError(
            f'destination already exists: {_rel(dest_path, archive_root)} - '
            'move or rename that file first, then re-run.')
    new_alias = path_to_alias(dest_path, to, fha_config, archive_root)
    follow = _records_that_follow(archive_root, fha_config, listing, [(stored_alias, src, new_alias)])

    # Record surgery, computed up front: the value-exact file: line rewrite
    # plus the dated Notes provenance paragraph, as ONE new text.
    old_text = read_text_exact(record_path)
    rewritten, matched = _rewrite_file_line(old_text, stored_alias, new_alias)
    if matched == 0:
        raise ProcessError(
            f'{record_path.name}: could not find the files: line for '
            f'{stored_alias!r} - the entry may be spelled differently in the '
            f'raw text. Fix it by hand or run `{_fha("lint")}`, then re-run. '
            'Nothing was moved.')
    if matched > 1:
        raise ProcessError(
            f'{record_path.name} lists {stored_alias!r} on more than one files: '
            'line, so the rewrite cannot know which entry to touch - refusing. '
            f'Fix the duplicate entry by hand (`{_fha("lint")}` names the spot), then '
            're-run. Nothing was moved.')
    if _file_line_count(rewritten) != _file_line_count(old_text):
        raise ProcessError(
            f'{record_path.name}: rewriting the files: entry would change the '
            'shape of its files: list - refusing. Fix the entry by hand '
            f'(`{_fha("lint")}` names the spot). Nothing was moved.')

    # A re-type is two writes that must not come apart: the frontmatter field,
    # and the record file's own folder (SPEC §14 files a source at
    # `sources/{type}/`). Both are planned here, before any byte moves, so a
    # collision refuses with the archive untouched.
    new_record_path: Path | None = None
    dna_marked = False
    if resolved_type != current_type:
        rewritten, type_matched = _rewrite_source_type_line(
            rewritten, current_type, resolved_type)
        if type_matched != 1:
            raise ProcessError(
                f'{record_path.name}: could not find its single `source_type: '
                f'{current_type}` line to rewrite - the record may spell it '
                f'differently, or list it twice. Fix it by hand (`{_fha("lint")}` names '
                'the spot), then re-run. Nothing was moved.')
        if resolved_type == 'dna':
            rewritten, dna_marked = _force_dna_restriction_text(
                rewritten, record_label=_rel(record_path, archive_root))
        new_record_path = (archive_root / 'sources' / _record_subdir(resolved_type)
                           / record_path.name)
        if new_record_path.exists():
            raise ProcessError(
                f'the record cannot move to {_rel(new_record_path, archive_root)} - '
                'a file is already there. Move or rename it first, then re-run. '
                'Nothing was moved.')
    for move in retype_moves:
        rewritten, moved_lines = _rewrite_file_line(
            rewritten, move['old_alias'], move['new_alias'])
        if moved_lines != 1:
            raise ProcessError(
                f'{record_path.name}: could not find a single files: line for '
                f'{move["old_alias"]!r} to point at its new type\'s folder. Fix it by hand '
                f'(`{_fha("lint")}` names the spot), then re-run. Nothing was moved.')
    if _file_line_count(rewritten) != _file_line_count(old_text):
        raise ProcessError(
            f'{record_path.name}: rewriting the files: entries would change the '
            'shape of its files: list, so nothing was done. Fix the entry by hand '
            f'(`{_fha("lint")}` names the spot). Nothing was moved.')

    if to == _PHOTO_DIR:
        note = (f'Refiled {_today()}: {stored_alias} -> {new_alias} '
                '(fha process refile). The file was living in the records '
                'drawer but belongs with the photo library.')
    else:
        note = (f'Refiled {_today()}: {stored_alias} -> {new_alias} '
                '(fha process refile). The photo was living in the photo '
                'library but belongs with the records; it was previously '
                f'named {src.name}.')

    if resolved_type != current_type:
        note += (f' Its type was corrected from {current_type} to {resolved_type}, '
                 f'so the record moved to sources/{_record_subdir(resolved_type)}/ '
                 'with it.')
        if retype_moves:
            note += (f' Its other files moved to documents/'
                     f'{source_documents_type_folder(resolved_type)}/ too.')

    rew_lines = rewritten.split('\n')
    bounds = frontmatter_fence_span(rew_lines)
    body_start = (bounds[1] + 1) if bounds is not None else 0
    cr = '\r' if '\r\n' in old_text else ''
    new_lines, _created, _old = append_paragraph_to_section(
        rew_lines, body_start, 'Notes', note, cr,
        is_placeholder=source_notes_is_unfilled)
    final_text = '\n'.join(new_lines)

    # Belt-and-braces guards (the run_source_note / claim-writer posture): the
    # edit must leave a sound Claims block sound, and the rewritten frontmatter
    # must round-trip to the NEW alias exactly. A value-check, not a parse-check:
    # a YAML-hostile path (a ' #' that opens a comment) can still PARSE while
    # silently truncating the value, so the guard confirms the parsed files:
    # list actually carries new_alias once and no longer carries the old one.
    if claims_edit_problem(old_text) is None and claims_edit_problem(final_text) is not None:
        raise ProcessError(
            f'refusing: the edit would leave {record_path.name}\'s ## Claims '
            'block broken. Nothing was moved or written - open the record and '
            f'check it by hand, then run `{_fha("lint")}`.')
    reparsed = parse_frontmatter_strict(final_text)
    reparsed_files = ([str(e.get('file', '')) for e in (reparsed.get('files') or [])
                       if isinstance(e, dict)] if reparsed else [])
    if reparsed is None or reparsed_files.count(new_alias) != 1 or stored_alias in reparsed_files:
        raise ProcessError(
            f'refusing: the new path {new_alias!r} would not survive cleanly in '
            f'{record_path.name} - use a simpler --dest (letters, digits, '
            'hyphens). Nothing was moved or written.')
    # Only when this run rewrote the type: a record that never carried a
    # `source_type:` line is a lint problem, not a reason to refuse a move
    # this verb was not asked to re-type.
    if new_record_path is not None and str(reparsed.get('source_type') or '') != resolved_type:
        raise ProcessError(
            f'refusing: {record_path.name} would not read back as source_type '
            f'{resolved_type} after the edit. Open the record and check its '
            'source_type line by hand, then re-run. Nothing was moved or written.')

    embed_keyword = to == _PHOTO_DIR
    keyword_supported = dest_path.suffix.lower() in PHOTO_EXTENSIONS

    # A scan that stays home for somebody set aside is listed by its path.
    moves = {stored_alias: new_alias, **{m['old_alias']: m['new_alias'] for m in retype_moves}}
    held_lists = held_photos_moved(archive_root, moves)

    if dry_run:
        if embed_keyword and keyword_supported:
            _open_backup(archive_root, fha_config, backup)
        if to == 'documents':
            print('[dry-run] Note: your photo tool (Lightroom) would show this '
                  'photo as missing after the move - removing it from the '
                  'catalog stays your job; fha never touches the catalog.')
        if not dest_dir.exists():
            print(f'[dry-run] Would create {_rel(dest_dir, archive_root)}/')
        print(f'[dry-run] Would move {stored_alias} -> {new_alias}')
        if filing_note:
            print(f'[dry-run] {filing_note}')
        if src.name != new_name:
            why = ('restoring its photo-library name' if to == _PHOTO_DIR
                   else 'renaming it into the {slug}_{S-id} grammar')
            print(f'[dry-run] Would rename {src.name} -> {new_name} at the crossing ({why})')
        if embed_keyword:
            if keyword_supported:
                print(f'[dry-run] Would embed the SOURCE: {sid} keyword in {new_name}')
            else:
                print(f'[dry-run] Keywords are not supported for {src.suffix} files - '
                      'the record\'s files: inventory would carry the identity alone.')
        print(f'[dry-run] Would rewrite the files: entry in '
              f'{_rel(record_path, archive_root)}: {stored_alias} -> {new_alias}')
        _say_who_follows(follow, dry_run=True)
        for move in retype_moves:
            print(f'[dry-run] Would move {move["old_alias"]} -> {move["new_alias"]} '
                  f'(the {resolved_type} folder, with its record)')
        for path, _before, _after in held_lists:
            print('[dry-run] Would write its new path on the list of photos that stay home in '
                  f'{_rel(path, archive_root)}')
        if new_record_path is not None:
            print(f'[dry-run] Would retype the record {current_type} -> {resolved_type} '
                  f'and move it to {_rel(new_record_path, archive_root)}')
        if dna_marked:
            print('[dry-run] Would set restricted: dna on it, which keeps a DNA record out of what you share')
        print(f'[dry-run] Would add a Notes line: {note}')
        return EXIT_CLEAN

    # photos -> documents breaks the external catalog's knowledge of the file:
    # warn, then require a human yes (or --yes) before anything moves.
    if to == 'documents':
        print('Your photo tool (Lightroom) will show this photo as missing '
              'after the move - remove it from your catalog yourself; fha '
              'never touches the catalog.')
        if not assume_yes:
            if not _stdin_is_interactive():
                raise ProcessError(
                    'moving a photo out of the photo library needs a '
                    'confirmation, and there is no one here to ask. Re-run '
                    'with --yes to confirm.')
            try:
                answer = _prompt('Move it out of the photo library? [y/N] ').strip().lower()
            except EOFError:
                # No answer is reachable (a closed stdin, or a scheduler run
                # where isatty() lies). That is truly non-interactive: refuse
                # with the same crafted cause and next step, not the generic
                # catch-all's misleading "run fha lint".
                raise ProcessError(
                    'moving a photo out of the photo library needs a '
                    'confirmation, and there is no one here to ask. Re-run '
                    'with --yes to confirm.')
            if answer not in ('y', 'yes'):
                print('Not refiled - nothing changed.')
                return EXIT_CLEAN

    # Explicit transactional state, not a list of opaque undo lambdas: a rollback
    # that hits a snag (the asset drive unplugged mid-undo) has to tell the owner
    # WHERE the file ended up and WHERE the record points, and only named state
    # can say that. The order below is the fix for the reviewer-named hazard - the
    # file is moved back BEFORE the record is rewritten, and the record is then
    # pointed at the file's REAL location, so a rollback that cannot finish still
    # leaves the file and the record agreeing (a consistent archive) instead of a
    # record pointing at a now-missing old path while the file sits in the
    # destination root - a split a file browser never surfaces.
    created_dirs: list[Path] = []
    record_moved = False
    file_moved = False
    retype_moved: list[dict] = []
    followed: list[tuple] = []          # an undo step for each other record written
    keyword_warning: str | None = None
    keyword_embedded = False
    # One policy object for the whole transaction: the forward keyword write and
    # the rollback that strips it must share it, or the run would take two
    # safety copies and say "no safety copies are being kept" twice. Opened only
    # when this refile actually writes into the file - a move to the documents
    # root renames and never touches the file's contents, so warning about
    # safety copies there would be about a risk this run does not run.
    if embed_keyword and keyword_supported:
        backup = _open_backup(archive_root, fha_config, backup)
    try:
        # Track which destination folders this run creates, so a rollback can
        # remove them again (deepest-first, once the file has moved back out).
        probe = dest_dir
        while not probe.exists() and probe != probe.parent:
            created_dirs.append(probe)
            probe = probe.parent
        dest_dir.mkdir(parents=True, exist_ok=True)

        _move_file(src, dest_path)
        file_moved = True

        for move in retype_moves:
            probe = move['dest'].parent
            while not probe.exists() and probe != probe.parent:
                created_dirs.append(probe)
                probe = probe.parent
            move['dest'].parent.mkdir(parents=True, exist_ok=True)
            _move_file(move['src'], move['dest'])
            retype_moved.append(move)

        if embed_keyword:
            if not keyword_supported:
                keyword_warning = (
                    f'WARNING: keywords are not supported for {src.suffix} files, '
                    f'so the SOURCE: {sid} keyword was not embedded in {new_name}. '
                    'The record\'s files: inventory still carries the identity.')
            elif _carries_own_source_keyword(dest_path, sid):
                # An older fha already wrote this source's keyword, perhaps as
                # `SOURCE: S-…`. Writing the lowercase spelling beside it would
                # show one source twice in every photo program, so the file
                # is left as it is: it already names its source.
                pass
            else:
                try:
                    err = _run_exiftool_embed_source(
                        dest_path, sid, backup=backup)
                except RuntimeError as e:
                    keyword_warning = (
                        f'WARNING: {e}\nThe SOURCE: {sid} keyword was not '
                        f'embedded in {new_name} - the record\'s files: '
                        'inventory still carries the identity. Install '
                        'exiftool and re-process the keyword later.')
                else:
                    if err is not None:
                        keyword_warning = (
                            f'WARNING: exiftool could not embed the SOURCE '
                            f'keyword in {new_name}: {err}. The record\'s '
                            'files: inventory still carries the identity.')
                    else:
                        keyword_embedded = True

        # Atomic (temp + os.replace): refile is documented as one atomic
        # transaction (TOOLING §6 refile), so a mid-write failure after the asset has
        # moved must leave the record fully written or untouched, never torn.
        write_text_exact_atomic(record_path, reapply_newline(final_text, old_text))
        _write_records_that_follow(follow, followed)

        # The record's own move comes last: it is the cheapest step to undo
        # (a rename back), and doing it after the text write means the write
        # above always has one, known target.
        if new_record_path is not None:
            probe = new_record_path.parent
            while not probe.exists() and probe != probe.parent:
                created_dirs.append(probe)
                probe = probe.parent
            new_record_path.parent.mkdir(parents=True, exist_ok=True)
            record_path.rename(new_record_path)
            record_moved = True

        for path, _before, after in held_lists:
            write_text_exact_atomic(path, after)
    except Exception as e:
        # Best-effort rollback that never claims more than it did. Every step is
        # attempted even when an earlier one fails, failures are collected rather
        # than swallowed, and the record is written LAST, pointing at wherever the
        # file actually is now.
        undone: list[str] = []
        move_back_error: Exception | None = None
        keyword_cleanup_error: str | None = None

        # 1. Strip the SOURCE keyword this run embedded, targeting the destination
        #    where the file still sits (before the move-back), so the removal lands
        #    on the file's current path and undoes exactly what the embed added.
        if keyword_embedded:
            try:
                kw_err = _run_exiftool_remove_source(
                    dest_path, sid, backup=backup)
            except RuntimeError as kw_exc:
                kw_err = str(kw_exc)
            if kw_err is None:
                undone.append(f'removed the SOURCE: {sid} keyword from {new_name}')
            else:
                # The embed landed but its inverse failed: the file still carries
                # metadata THIS run added. Keep the error - a rollback that moved
                # the file home and restored the record is NOT clean while that
                # keyword remains, and the clean-branch report below must say so
                # rather than claim "nothing changed".
                keyword_cleanup_error = kw_err

        # 2. Move the file home. If the asset drive vanished this fails here, and
        #    file_home stays at the destination so step 3 points the record at the
        #    file's real location instead of the now-missing old one.
        file_home = src
        if file_moved:
            try:
                _move_file(dest_path, src)
                undone.append(f'moved {new_name} back to {_rel(src, archive_root)}')
            except Exception as move_exc:
                file_home = dest_path
                move_back_error = move_exc

        # 2a. Move the files that followed the retype back to the old type's
        #     folder, so every line of the record step 3 writes names a file
        #     that is really there. When the main file could not go back, the
        #     record keeps its refiled text, so these stay at their new places
        #     with it. One that cannot go back is written into the restored
        #     record where it actually is, and named below.
        retype_stuck: list[str] = []
        retype_left: list[dict] = []
        if file_home == src:
            for move in reversed(retype_moved):
                try:
                    _move_file(move['dest'], move['src'])
                    undone.append(f'moved {move["dest"].name} back to '
                                  f'{_rel(move["src"], archive_root)}')
                except Exception:
                    retype_stuck.append(_rel(move['dest'], archive_root))
                    retype_left.append(move)

        # 2b. Put the record file back in its own folder before step 3 writes to
        #     it, so the restore lands on the record's real path either way. If
        #     even that fails, step 3 writes wherever the record actually is.
        record_home = record_path
        if record_moved and new_record_path is not None and new_record_path.exists():
            try:
                new_record_path.rename(record_path)
                undone.append(f'moved the record back to {_rel(record_path, archive_root)}')
            except OSError:
                record_home = new_record_path

        # 3. Point the record at the file's real location. Move-back done -> old
        #    alias (a full undo); move-back failed -> the file is still in the
        #    destination, so the record must point THERE to keep the archive
        #    consistent. Writing the record last means a failed move-back can never
        #    strand the record on the missing old path.
        if file_home == src:
            record_text = old_text
            for move in retype_left:
                record_text = _rewrite_file_line(
                    record_text, move['old_alias'], move['new_alias'])[0]
        else:
            record_text = reapply_newline(final_text, old_text)
            # The refiled text points every planned retype move at the new
            # folder; one that never happened keeps its old line.
            for move in retype_moves:
                if move not in retype_moved:
                    record_text = _rewrite_file_line(
                        record_text, move['new_alias'], move['old_alias'])[0]
        record_consistent = True
        try:
            # Atomic, same as the forward write: the rollback restore must not
            # be able to tear the record it is trying to make whole.
            write_text_exact_atomic(record_home, record_text)
        except Exception:
            record_consistent = False
        # A list of photos that stay home has each file where the record has it.
        gone = {m['old_alias'] for m in (retype_left if file_home == src else retype_moved)}
        if file_home != src:
            gone.add(stored_alias)
        where = dict((old, new) if old in gone else (new, old) for old, new in moves.items())
        with contextlib.suppress(OSError):
            for path, _before, after in held_photos_moved(archive_root, where):
                write_text_exact_atomic(path, after)

        # 3a. The other records that list the file say where it is now, as this one does.
        if file_home != src:
            followed = [(f'point {one.shown} at the file', lambda one=one: write_text_exact_atomic(
                one.path, reapply_newline(one.new, one.old))) for one in follow[len(followed):]]
        follow_failed = _run_undo(followed)

        # 3b. A forward move that failed mid-copy can leave a partial destination
        #     file that `_move_file` could not remove (a locked handle on Windows).
        #     It is not `file_moved`, so steps 1-3 never touched it; remove it now,
        #     and if that still fails, name it so no report below claims a clean
        #     rollback while an orphan sits in the destination root. Done before
        #     step 4 so clearing the stray lets a created folder rmdir cleanly.
        stray_partial: str | None = None
        if not file_moved and dest_path.exists():
            try:
                dest_path.unlink()
            except OSError:
                stray_partial = _rel(dest_path, archive_root)

        # 4. Drop any now-empty folders this run created (deepest first). One that
        #    still holds the stranded file simply stays - it is reported below.
        for d in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass

        rel_record = _rel(record_home, archive_root)
        if retype_stuck and record_consistent:
            print('WARNING: these files could not be moved back and are still at '
                  + ', '.join(retype_stuck) + f'; {rel_record} lists them there, so '
                  'nothing is lost.', file=sys.stderr)
        elif retype_stuck:
            print('WARNING: these files could not be moved back and are still at '
                  + ', '.join(retype_stuck) + f', but {rel_record} could not be '
                  f'updated to say so. Once the record is restored, run `{_fha("reconcile")}` '
                  'to re-tie them to it.', file=sys.stderr)
        if follow_failed:
            print('WARNING: ' + could_not_undo(follow_failed, 'open each of those records and set its files: line to '
                                               f'{stored_alias if file_home == src else new_alias}.'), file=sys.stderr)
        if move_back_error is None and record_consistent:
            # File is home AND the record was restored to its pre-refile text:
            # the only state that is truly a clean, complete rollback. Both
            # conditions matter - a successful move-back with a FAILED record
            # restore (below) leaves the record truncated, and calling that
            # "nothing changed" would send the owner away from a damaged file.
            print(f'ERROR: refile failed, rolled back: {e}', file=sys.stderr)
            if undone:
                print('Undone: ' + '; '.join(undone) + '.', file=sys.stderr)
            if stray_partial is not None:
                # The record is back to its original text, but the failed copy's
                # partial destination could not be removed - name it and the
                # manual step so this is not read as "nothing changed".
                print(f'{rel_record} is unchanged, but a partial copy was left at '
                      f'{stray_partial} and could not be removed automatically - '
                      f'remove it by hand (e.g. `rm {stray_partial}`), then re-run.',
                      file=sys.stderr)
            elif keyword_cleanup_error is not None:
                # Record and file location are restored, but the SOURCE: keyword
                # this run embedded could not be stripped - the file at its home
                # path still carries metadata the failed command added. Name it
                # and the exact exiftool cleanup instead of "nothing changed".
                rel_home = _rel(file_home, archive_root)
                print(f'{rel_record} is unchanged and the file is back at {rel_home}, '
                      f'but the SOURCE: {sid} keyword this run embedded could not be '
                      f'removed ({keyword_cleanup_error}) - the file still carries it. '
                      f'Remove it by hand: `exiftool -IPTC:Keywords-="SOURCE: {sid}" '
                      f'-XMP-dc:Subject-="SOURCE: {sid}" '
                      f'-XMP-lr:HierarchicalSubject-="SOURCE: {sid}" '
                      f'-overwrite_original_in_place "{rel_home}"`, then re-run.',
                      file=sys.stderr)
            elif not retype_stuck and not follow_failed:
                print(f'Nothing was left changed in {rel_record}.', file=sys.stderr)
            return EXIT_FAILURE

        if move_back_error is None:
            # The file is back home, but rewriting the record to its original
            # text failed, so the record on disk is truncated or half-written
            # while the file sits at its original location. Never report this as
            # a clean rollback: name the damaged record and the one recovery that
            # makes it whole, the pre-refile text from `fha undo` or a backup.
            rel_src = _rel(src, archive_root)
            print(f'ERROR: refile failed and the record could not be restored: {e}',
                  file=sys.stderr)
            if undone:
                print('Done during rollback: ' + '; '.join(undone) + '.', file=sys.stderr)
            print(f'The file is back at its original location ({rel_src}), but '
                  f'{rel_record} is damaged: its original text could not be written '
                  'back and the record may be truncated.', file=sys.stderr)
            print(f'Next: put {rel_record} back with `{_fha("undo")}`, or from a backup, then '
                  f'run `{_fha("lint")}` to confirm the record is whole again.', file=sys.stderr)
            return EXIT_FAILURE

        # The move-back could not finish. Report the true on-disk state plainly.
        rel_dest = _rel(dest_path, archive_root)
        rel_src = _rel(src, archive_root)
        print(f'ERROR: refile failed, and the file could not be moved back: {e}',
              file=sys.stderr)
        print(f'The {alias_root} location did not answer while moving the file '
              f'home: {move_back_error}', file=sys.stderr)
        if undone:
            print('Done during rollback: ' + '; '.join(undone) + '.', file=sys.stderr)
        if record_consistent:
            # Healed to a consistent "still refiled" state: file at the destination,
            # record points at the destination. Honest - the refile stands - and
            # the reverse command is the one clean way to finish undoing it later.
            print(f'To keep the archive consistent, the file was LEFT at {rel_dest} '
                  f'and {rel_record} now points there. Nothing is broken, but the '
                  'refile you were undoing is still in place.', file=sys.stderr)
            reverse = f'process refile {sid} --to {alias_root}'
            if alias_root == _PHOTO_DIR:
                reverse += ' --dest <folder>'
            print(f'Next: reconnect the {alias_root} location, then run '
                  f'`{_fha(reverse)}` to move it back.', file=sys.stderr)
        else:
            # Could not even re-point the record: a genuine split. Spell out both
            # halves and the manual repair so the owner is never left guessing.
            print(f'WARNING: the archive is now INCONSISTENT: the file is at '
                  f'{rel_dest}, but {rel_record} still lists {stored_alias} '
                  f'({rel_src}), which is not where the file is.', file=sys.stderr)
            print(f'Next: reconnect the {alias_root} location, move {rel_dest} back '
                  f'to {rel_src} by hand, then run `{_fha("reconcile")}` to re-tie the '
                  f'record to the file. Run `{_fha("doctor")}` to confirm it is clean '
                  'again.', file=sys.stderr)
        return EXIT_FAILURE

    if backup is not None:
        _flush_backup_messages(backup)
    print(f'Refiled {stored_alias} -> {new_alias}')
    if src.name != new_name:
        print(f'Renamed {src.name} -> {new_name} at the crossing')
    if keyword_embedded:
        print(f'Embedded SOURCE: {sid} in {new_name}')
    if keyword_warning:
        print(keyword_warning, file=sys.stderr)
    final_record_path = new_record_path if record_moved else record_path
    print(f'Updated the files: entry and added a Notes line in '
          f'{_rel(final_record_path, archive_root)}')
    _say_who_follows(follow, dry_run=False)
    if record_moved and new_record_path is not None:
        print(f'Retyped the source {current_type} -> {resolved_type} and moved its '
              f'record to {_rel(new_record_path, archive_root)}')
    if dna_marked:
        print('Set restricted: dna on it, which keeps a DNA record out of what you share')
    for move in retype_moved:
        print(f'Moved {move["old_alias"]} -> {move["new_alias"]} with it')
    for path, _before, _after in held_lists:
        print(f'Wrote its new path on the list of photos that stay home in {_rel(path, archive_root)}')
    # The source's old folder, emptied by the moves above, goes too: an empty
    # folder named after the source left in the old type folder only makes
    # him wonder what was lost. rmdir never removes a folder that still holds
    # anything (a file of his own stays, and so does the folder).
    for old_folder in {m['src'].parent for m in retype_moved
                       if m['src'].parent.name == record_path.stem}:
        try:
            old_folder.rmdir()
        except OSError:
            pass
    # The index line comes from `_cmd_refile`, after the index has had its
    # chance to catch up with the move itself (#658 write-through).
    print(f'Next: run `{_fha("photoindex")}` to refresh the photo catalog'
          + (' (this file is new to it).' if to == _PHOTO_DIR
             else ' (its old row clears on the next scan).'))
    if filing_note:
        print(filing_note)
    if to == _PHOTO_DIR:
        print(f'Your photo tool (Lightroom) does not know about this file yet - '
              f'import/synchronize {_rel(dest_dir, archive_root)}/ there.')
    if report is not None:
        report['refiled'] = True
    return EXIT_CLEAN


def _source_id_of(file_path: Path, fha_config: dict, archive_root: Path) -> str | None:
    """The S-id naming an already-processed asset: keyword (photo) or filename (doc)."""
    if classify_asset(file_path, fha_config, archive_root) == 'photo':
        return _read_source_keyword(file_path)
    return _filename_has_source_id(file_path)


def _refuse_its_own_file(archive_root: Path, fha_config: dict, record_path: Path, meta: dict, path: Path) -> None:
    """Refuse to attach a file that this record lists already, as one typed by
    hand may: renamed, its old line would point at nothing."""
    alias = _listed_as(archive_root, fha_config, path)
    files = meta.get('files') if isinstance(meta.get('files'), list) else []
    spelled = [str(entry.get('file') or '') for entry in files if isinstance(entry, dict)]
    if alias is not None and _records_of(archive_root, fha_config, path, {alias: [
            (record_path, [s for s in spelled if same_spelling(s, alias)])]}):
        raise ProcessError(f'{alias} is on this source already: {_rel(record_path, archive_root)} lists it. '
                           'Nothing was changed.')


def _source_that_lists(archive_root: Path, fha_config: dict, path: Path) -> str | None:
    """The source of a file that carries no id, by the record that lists it, as
    when he typed that record by hand. None when no record does. With more than
    one he has to say which he means."""
    records = _records_of(archive_root, fha_config, path, _listing_where_they_lie(archive_root, fha_config, [path]))
    if len(records) > 1:
        raise ProcessError(f'{path.name} is listed in more than one record: {" and ".join(records)}. Name the source '
                           'by its id instead of by this file. Nothing was changed.')
    if not records:
        return None
    try:
        meta = parse_frontmatter_strict(read_text_exact(archive_root / records[0])) or {}
    except (OSError, UnicodeDecodeError):
        meta = {}
    sid = str(meta.get('id') or '').strip()
    if id_type_of(sid) != 'S':
        raise ProcessError(f'{path.name} is listed in {records[0]}, but that record has no id: line that can be '
                           f'read. Run `{_fha("lint")}` to see what is wrong. Nothing was changed.')
    return sid


def _mint_one_source_id(archive_root: Path, source_id: str | None = None) -> str:
    """Mint one fresh S-id through the shared `_lib` ID minter, or reuse an
    already-minted one.

    The ID CLI and process tool both call the same `_lib.mint_ids` helper so
    there is one Crockford alphabet and one collision-checking path, while
    still honoring the rule that tools do not import other tools.

    Called in `--dry-run` too: minting only looks (it reserves
    nothing), so previewing the real S-id a live run would assign is safe.

    `source_id` is NOT a CLI flag - `fha process` always mints its own id,
    same as before. It exists for a caller (`fha serve`'s process.file verb)
    that already ran this SAME function once as a dry run and is now
    re-running it live: reusing that earlier call's minted id here means
    Apply commits exactly the source the human previewed, instead of
    `mint_ids` drawing a fresh random id on the second call (the same
    preview/apply mismatch already fixed for person.new/claim.new - P2 codex
    finding, round 7, PR #30). Still collision-checked against the whole
    tree, same as a freshly-minted id would be - a stale preview (something
    else changed the archive in between) is refused, not silently reused.
    """
    if source_id:
        if not (is_valid_id(source_id) and id_type_of(source_id) == 'S'):
            raise ProcessError(f'{source_id!r} is not a valid s-id. s-ids look like s-2b3c4d5e6f.')
        sid = normalize_id(source_id)
        if _RUN is not None and sid in _RUN.previewed:
            return fmt_id_display(sid)      # given out by this batch's own preview
        if ids_in_use(archive_root, [sid]):
            raise ProcessError(
                f'{fmt_id_display(sid)} already exists in the archive - the earlier '
                'preview is stale (something else changed since). Preview again, '
                'then apply.')
        return fmt_id_display(sid)
    # mint_ids returns the canonical display form ('S-xxxxxxxxxx', uppercase type
    # prefix) that every on-disk record, filename, and SOURCE keyword uses
    # (SPEC §13, the example archive). Keep it - do not lowercase for writing.
    if _RUN is not None:
        sid = mint_ids('S', 1, archive_root, used=_RUN.ids)[0]
        _RUN.previewed.add(normalize_id(sid))
        return sid
    return mint_ids('S', 1, archive_root)[0]


def _rel(path: Path, archive_root: Path) -> str:
    """Display a path relative to the archive root when possible, else as posix.

    Also falls back on `RuntimeError` (issue #170 finding 2, extended -
    Codex review round-8 audit), not just `ValueError`/`OSError`: every
    "not under the configured root" `ProcessError` message in this file
    calls `_rel(root, archive_root)` to show the root's location, and that
    call is built EAGERLY as part of the message string - even when the
    containment check that triggered it (`_require_contained`/
    `_is_under_strict`) is about to prefer a different, symlink-specific
    error instead. Before this, a symlink loop on `root` itself made this
    display call raise an uncaught `RuntimeError` while constructing the
    (ultimately discarded) genuine-failure message, crashing with a raw
    traceback instead of ever reaching the clean symlink-loop refusal -
    the exact failure mode `_is_under` was already fixed to avoid (round-3
    audit), reached here through a different function. A path that cannot
    be resolved for display, loop or otherwise, is shown as-is.
    """
    try:
        return path.resolve().relative_to(archive_root.resolve()).as_posix()
    except (ValueError, OSError, RuntimeError):
        return path.as_posix()


# ── Several files at once (TOOLING §6 "Several at once") ─────────────────────
#
# Fifty scans, one preview, one yes. Every item is filed by the same code that
# files it on its own (`_run_process`): the preview is that code's dry run, and
# the filing is its live run with the id the preview showed. Only the looking
# is shared (`_BatchRun`): one exiftool read, one list of the ids
# given out, one index update at the end. Reading may run side by side; ids, moves
# and records are strictly one item after another.

_BATCH_READERS = 3      # files read side by side: more only slows a spinning disk

# What Windows leaves in a folder by itself, and what a photo program or a phone
# keeps beside a photo about it; a pattern passes them by.
_NOT_HIS_FILES = frozenset({'thumbs.db', 'ehthumbs.db'})
_NOT_HIS_KINDS = frozenset({'.ini', '.xmp', '.aae'})


class _BatchRun:
    """What a batch reads once and every item of it uses.

    `names` and `links` are read again when others had a turn (`names_now`).
    `keywords` holds what exiftool read in each file, with the file's size and
    time: an entry counts only while both still match, so a file changed since
    is read again, by itself. `ids` says which IDs are in use, the ones this
    batch has given out (`previewed`) included.
    """

    def __init__(self, archive_root: Path, fha_config: dict, people: list[str]) -> None:
        self.archive_root, self.fha_config, self.people = archive_root, fha_config, people
        self.read_names()
        self.backup = OriginalBackup(archive_root, fha_config)
        self.ids = IdsInUse(archive_root)
        self.previewed: set[str] = set()
        self.keywords: dict[str, tuple[int, int, list[str]]] = {}
        self.no_exiftool: str | None = None
        self.filed_already: list[str] = []          # the items' files that lie in the archive, as listed
        self.kept: list[Path] = []                  # where the originals of the item in hand are kept
        self.claimed: dict[str, _BatchItem] = {}    # a place a file goes to -> the item that takes it
        self.planned: dict[str, dict] = {}          # a folder in the preview -> what it becomes (`report`)
        self.filed: list[dict] = []                 # the folders filed so far, the same way
        self.book_texts: dict[str, str] = {}        # held book records read, for `_held_volume`
        self.site_subjects: dict = {}               # whose entries the held sources have (`held_from_other_site`)

    def read_names(self) -> None:
        """Those of `people`, and the file names that links are written with."""
        self.turn = turns_had()
        self.names = record_display_names(self.archive_root, self.people)
        self.links = link_writer(self.archive_root, self.fha_config)
        self.lists: dict[str, list] = {}
        self.pages: tuple[dict[str, list[Path]], list] | None = None     # `_pages_held`

    def who_lists(self, aliases: Iterable[str]) -> dict[str, list]:
        """`_who_lists`, asked once for the files of every item, and again when
        others had a turn."""
        self.names_now()
        aliases = list(aliases)
        if missing := {a: [] for a in (*self.filed_already, *aliases) if a not in self.lists}:
            for record, alias, spelled in records_listing(self.archive_root, missing, tell=_say_it_takes_long):
                missing[alias].append((record, spelled))
            self.lists |= missing
        return {alias: self.lists[alias] for alias in aliases}

    def names_now(self) -> _BatchRun:
        """It, with the names as they are now: somebody may have corrected one
        while others had a turn."""
        if self.turn != turns_had():
            self.read_names()
        return self

    def remember(self, path: Path, values: list[str]) -> None:
        with contextlib.suppress(OSError):
            seen = path.stat()
            self.keywords[os.path.normcase(path)] = (seen.st_size, seen.st_mtime_ns, values)

    def recall(self, path: Path) -> list[str] | None:
        held = self.keywords.get(os.path.normcase(path))
        if held is None:
            return None
        try:
            seen = path.stat()
        except OSError:
            return None
        return list(held[2]) if held[:2] == (seen.st_size, seen.st_mtime_ns) else None


# The batch being filed, or None: every other run reads for itself, as always.
_RUN: _BatchRun | None = None


def _same_file_now_at(old: Path, new: Path) -> None:
    """The file read as `old` is now at `new` (copied or renamed, not changed),
    so a batch need not start exiftool to read it again."""
    if _RUN is not None and (held := _RUN.keywords.get(os.path.normcase(old))) is not None:
        _RUN.keywords[os.path.normcase(new)] = held


def _taken_in_batch(dest: Path) -> bool:
    """Whether an item shown before this one takes that name: when this one's
    turn comes the file is there, so the preview has to count it now."""
    return _RUN is not None and os.path.normcase(dest) in _RUN.claimed


def _people_names(archive_root: Path, people: list[str] | None) -> dict[str, str]:
    return _RUN.names_now().names if _RUN is not None else record_display_names(archive_root, people or [])


def _links_for(archive_root: Path, fha_config: dict) -> LinkWriter:
    return _RUN.names_now().links if _RUN is not None else link_writer(archive_root, fha_config)


def _read_many_keywords(paths: list[Path]) -> dict[Path, list[str]]:
    """`_lib.read_many_keywords`, by the name tests replace."""
    return read_many_keywords(paths, command='fha process')


@dataclasses.dataclass
class _BatchItem:
    """One thing a batch files: a file (with its back or its variations), a
    folder with a notes.md, or a notes file with no file of its own."""
    path: Path
    shown: str
    members: list[Path] = dataclasses.field(default_factory=list)   # the rest of a variation set
    files: list[Path] = dataclasses.field(default_factory=list)     # every file it takes, to compare
    others: list[Path] = dataclasses.field(default_factory=list)    # notes that leave with them
    empty: list[Path] = dataclasses.field(default_factory=list)     # and those of a back that say nothing
    kind: str = ''          # 'folder' (with a notes.md), 'document', or 'set': a photo with its variations
    seen: dict = dataclasses.field(default_factory=dict)            # `state` when it was looked at
    copies: dict = dataclasses.field(default_factory=dict)          # its file -> the copy he has of it
    report: dict = dataclasses.field(default_factory=dict)          # filled by the engine that ran
    why: str = ''                                                   # why it was not filed
    by_itself: bool = False     # a set, and he named its files and nothing else: as one file named by itself
    waits: str = ''             # what he has to say or do first, when it is not one he has already
    apart: str = ''             # what he can do instead of that, unless he has every file of it
    noted: bool = False         # and that is about the notes of its back, or of another of the set
    parts: list[_BatchItem] = dataclasses.field(default_factory=list)   # a photo and its back that is a document

    @property
    def name(self) -> str:
        """What it is called in every list: the file, and what goes with it."""
        if self.kind == 'folder' or len(self.files) < 2:
            return self.shown
        return f'{self.shown} with {", ".join(p.name for p in self.files if p != self.path)}'

    @property
    def moves_to(self) -> list[Path]:
        """Where its files go, but for one that is keyworded where it lies."""
        here = {os.path.normcase(p) for p in self.files}
        return [dest for _old, dest in self.report.get('files', ()) if os.path.normcase(dest) not in here]

    def state(self) -> dict[Path, tuple[int, int] | None]:
        """The size and time of each file of it (None when one is not there),
        notes and all, with whatever has come in since and would go with it."""
        paths = {*self.files, *self.others, *self.empty}
        with contextlib.suppress(OSError, ProcessError):
            if self.kind == 'folder':
                paths |= set(self.path.iterdir())
            else:
                paths |= {_find_sidecar(path) for path in self.files}
                if self.kind == 'document':
                    paths.add(_find_back_sibling(self.path))
                elif self.kind == 'set':
                    near = _photo_variation_siblings(self.path)
                    paths |= {*near, *map(_find_sidecar, near)}
        return {path: size_and_time(path) for path in paths if path is not None}

    def changed(self) -> str | None:
        """What about it is not as it was in the preview, or None."""
        now = self.state()
        for path in sorted({*self.seen, *now}):
            if now.get(path) != self.seen.get(path):
                return f'{path.name} ' + ('is gone' if now.get(path) is None else
                                          'has changed' if path in self.seen else 'was added')
        return None


def _filing_many(args: argparse.Namespace) -> bool:
    """Whether this command names several things (or a pattern that may)."""
    raw = getattr(args, 'file', None)
    return isinstance(raw, list) and (len(raw) > 1 or (
        re.search(r'[*?]', raw[0]) is not None and not Path(raw[0]).exists()))


def _pattern_matches(raw: str, archive_root: Path, fha_config: dict) -> list[Path]:
    """The files and folders a `*` or `?` pattern names, looked for in the same
    places a plain name is (`_resolve_input_file`): as typed, under the root it
    begins with, then under the archive. Windows does not expand a pattern
    itself. What is not his to file is left out: hidden and system files,
    templates, and the originals kept in `inbox/processed/`."""
    places = [Path(raw)]
    if not Path(raw).is_absolute():
        if raw.replace('\\', '/').split('/', 1)[0] in ASSET_ROOT_ALIASES:
            places.append(resolve_path(raw, fha_config, archive_root))
        places.append(archive_root / raw)
    kept = resolve_path('inbox', fha_config, archive_root) / _INBOX_PROCESSED_DIRNAME
    for place in places:
        found = [Path(hit) for hit in glob.glob(str(place).replace('[', '[[]'))]
        found = [p for p in found if not p.name.startswith('.') and p.name.lower() not in _NOT_HIS_FILES
                 and p.suffix.lower() not in _NOT_HIS_KINDS and not is_template_file(p) and not _is_under(p, kept)
                 and photo_of_exiftool_tmp(p) not in found]
        if found:
            return sorted(found, key=lambda p: str(p).lower())
    return []


def _batch_items(
    args: argparse.Namespace, archive_root: Path, fha_config: dict, source_type: str | None,
) -> tuple[list[_BatchItem], list[tuple[str, str]]]:
    """What the names given come to: (the items, what is not one with the reason).

    Each thing is one item however often it is named: a file and its notes, a
    document and its back, a capture folder and the files in it, and with
    `--variants one` the variations of one photo.
    """
    skipped: list[tuple[str, str]] = []
    paths: dict[str, Path] = {}

    def shown(path: Path) -> str:
        return _typed_path(path, fha_config, archive_root)

    for raw in args.file:
        found: list[Path] = []
        problem = None
        try:
            found_one, problem = _resolve_input_file(raw, archive_root, fha_config=fha_config)
            if found_one is not None:
                found = [found_one]
            elif re.search(r'[*?]', raw):
                found = [p.resolve() for p in _pattern_matches(raw, archive_root, fha_config)]
                problem = 'nothing there matches this pattern.'
        except ProcessError as e:
            problem = str(e)
        if not found:
            skipped.append((raw, str(problem)))
        for path in found:
            if (printed := str(path).encode('utf-8', 'replace').decode('utf-8')) != str(path):
                skipped.append((Path(printed).name, 'its name has a broken character in it, shown here as "?". '
                                'Give it another name, then file it'))
                continue
            try:
                if path.is_dir():
                    if not (path / 'notes.md').is_file():
                        if path.name != _INBOX_PROCESSED_DIRNAME:
                            command = _command_for_all_in(args, path, archive_root, fha_config)
                            skipped.append((shown(path), 'it is a folder of separate files. To file them, name '
                                            f'them with a pattern: `{command}`'))
                        continue
                elif (folder := _capture_folder_of(path, fha_config, archive_root)) is not None:
                    path = folder
                elif _is_sidecar_path(path):
                    path = _companion_for_sidecar(path) or path
            except ProcessError as e:
                skipped.append((shown(path), str(e)))
                continue
            paths.setdefault(os.path.normcase(path), path)

    items: dict[str, _BatchItem] = {}
    backs: set[str] = set()
    sets: dict[tuple[str, str], list[str]] = {}
    back_documents: dict[tuple[str, str], str] = {}     # the backs that go in as a document
    for key, path in paths.items():
        item = items[key] = _BatchItem(path, shown(path))
        if path.is_dir():
            item.kind = 'folder'
            item.files = sorted(p for p in path.iterdir() if p.is_file() and p.name.lower() != 'notes.md')
            item.others = [path / 'notes.md']
            continue
        sidecar = _find_sidecar(path)
        if _is_sidecar_path(path):
            item.others = [path]
            continue
        item.files, item.others = [path], [sidecar] if sidecar is not None else []
        try:
            stated = _stated_type(path, source_type, fha_config, archive_root)
            kind = classify_asset(path, fha_config, archive_root, source_type=stated)
            if kind == 'photo' and _is_known_non_image(path):
                continue                    # a note among his photos: its own preview refuses it
            if kind == 'photo':
                item.kind = 'set' if args.variants == 'one' else ''
                stem = grouping_stem(parse_media_filename(path.stem))
                sets.setdefault((os.path.normcase(path.parent), stem), []).append(key)
                continue
            item.kind = 'document'
            name = parse_media_filename(path.stem)
            if name.part_kind == 'back' and not is_second_version(name):
                back_documents[(os.path.normcase(path.parent), grouping_stem(name))] = key
            if (back := _find_back_sibling(path, stated)) is not None:
                item.files.append(back)
                item.empty = [notes for notes in [_find_sidecar(back)] if notes is not None]
                backs.add(os.path.normcase(back))
        except _BackNotJoined as e:         # its own preview says why, and the back waits with it
            item.files += e.backs
            item.others += [notes for back in e.backs if (notes := _find_sidecar(back)) is not None]
            backs.update(os.path.normcase(back) for back in e.backs)
        except ProcessError:
            pass                            # its own preview says it again, as the reason
    for key in backs:
        items.pop(key, None)
    if args.variants != 'separate':
        for (folder, stem), in_set in sets.items():
            keys = [key for key in in_set if key in items]      # a back may have gone with its document
            if not keys:
                continue
            if (back := back_documents.get((folder, stem))) in items and (front := next(
                    (items[key] for key in keys if _may_have_a_back(items[key].path)), None)) is not None:
                waits = _back_of_another_kind(args, front, items[back], archive_root, fha_config)
                parts = [items.pop(key) for key in [*keys, back]]
                items[os.path.normcase(front.path)] = _BatchItem(
                    front.path, front.shown, files=[front.path, *(i.path for i in parts if i is not front)],
                    waits=waits, parts=parts)
                continue
            if len(keys) == 1:
                continue
            group = [items.pop(key) for key in keys]
            lead = select_variation_primary([i.path for i in group], lambda p: parse_media_filename(p.stem))
            item = next(i for i in group if i.path == lead)
            item.members = [i.path for i in group if i is not item]
            item.files = [item.path, *item.members]
            item.empty = [notes for i in group if i is not item for notes in i.others]
            items[os.path.normcase(item.path)] = item
            if noted := _notes_it_would_lose(item.path, item.members, source_type):
                item.noted = True
                item.waits, item.apart = _notes_come_first(args, item, noted, archive_root, fha_config)
            elif args.variants is None:
                item.waits = _variants_question(args, item.files, item.files, archive_root, fha_config)
    # What lies in his library goes first: of a photo there and a copy of it in
    # the inbox, the copy is the one left out.
    inbox = resolve_path('inbox', fha_config, archive_root)
    for item in items.values():
        item.seen = item.state()
        item.by_itself = (item.kind == 'set' and len(items) == 1 and not skipped
                          and len(args.file) == len(item.files) > 1)
    return sorted(items.values(), key=lambda i: _is_under(i.path, inbox)), skipped


def _notes_it_would_lose(main: Path, others: list[Path], source_type: str | None) -> list[tuple[Path, Path]]:
    """Each of the `others` of a set, with its notes, when those say something:
    one source for the set takes its words from the notes of the main photo."""
    stated = source_type or _sidecar_hinted_source_type(_find_sidecar(main))
    return [(path, notes) for path in others
            if (notes := _find_sidecar(path)) is not None and _notes_say_something(notes, path, stated)]


def _notes_come_first(args: argparse.Namespace, item: _BatchItem, noted: list[tuple[Path, Path]],
                      archive_root: Path, fha_config: dict) -> tuple[str, str]:
    """Why a set cannot be one source yet, and the command that files it as
    several now. That one is no use for files he has already: each would be
    left out as a copy."""
    names = '' if args.variants else (f'the names say {" and ".join(p.name for p in item.files)} may be one photo '
                                      f'({_batch_type(item.files)[1]}), but ')
    separate = _command_for(args, item.files, archive_root, fha_config, variants='separate')
    return (names + '; '.join(f'{_typed_path(path, fha_config, archive_root)} has notes of its own'
                              for path, _notes in noted)
            + f', which one source for the set would lose. Copy what they say into {item.path.stem}.notes.md, '
            f'beside the main photo, delete {" and ".join(notes.name for _path, notes in noted)}, and run this '
            f'again', f'. Or give them a source each: `{separate}`')


def _variants_question(args: argparse.Namespace, files: list[Path], waiting: list[Path],
                       archive_root: Path, fha_config: dict) -> str:
    """Why a set of variations waits for his word, and how to give it. The
    commands name those of its files that are still to be filed, and no other
    set: `--variants` holds for every set in a pile."""
    one, separate = (_command_for(args, waiting, archive_root, fha_config, variants=answer)
                     for answer in ('one', 'separate'))
    return (f'the names say {" and ".join(p.name for p in files)} may be one photo ({_batch_type(files)[1]}). '
            f'To file them as one source, run `{one}`. For a source each, run `{separate}`. If one of them is '
            'filed already, attach the other to it with --more')


def _back_of_another_kind(args: argparse.Namespace, front: _BatchItem, back: _BatchItem,
                          archive_root: Path, fha_config: dict) -> str:
    """Why a photo waits with the back that would be filed as a document. The
    command names the front alone, since `--type` holds for every file named.
    It is not given while something about the back would stop it."""
    try:
        _find_back_sibling(front.path, 'letter')
    except _BackNotJoined as e:
        return (f'{front.path.name} would be filed as a photo and {back.path.name} as a document, so the two sides '
                f'would be two sources, and they cannot be filed as one yet: {e}')
    command = _command_for(args, [front.path], archive_root, fha_config, source_type='letter')
    return (f'{front.path.name} would be filed as a photo and {back.path.name} as a document, so the two sides '
            f'would be two sources. To file them as one, run `{command}`, with what it is in place of letter if it '
            'is something else. To keep them apart, file each by itself')


# The last `front` or `back` in a file name that stands as a word of its own.
_SIDE_WORD_RE = re.compile(r'(.*)(?<![^\W\d_])(front|back)(?![^\W\d_])(.*)', re.IGNORECASE)


def _sides_filed_apart(ready: list[_BatchItem]) -> list[str]:
    """A line for each two files that would be two records though their names
    differ only in `front` and `back`: `Thomas J front.jpg` and `Thomas J
    back.jpg`, where the word stands after a space, or `front (1).jpg`, where
    it is not the end of the name. What they are is for him to say, so nothing
    is joined. The names in the line are ones that are read as two sides."""
    sides: dict[tuple[str, ...], dict[str, _BatchItem]] = {}
    for item in ready:
        if len(item.files) == 1 and item.path in item.files and (said := _SIDE_WORD_RE.fullmatch(item.path.stem)):
            before, side, after = (part.casefold() for part in said.groups())
            sides.setdefault((os.path.normcase(item.path.parent), before, after), {}).setdefault(side, item)
    lines = []
    for pair in sides.values():
        front, back = pair.get('front'), pair.get('back')
        if front is None or back is None or not is_back_scan_candidate(back.path):
            continue
        before, _side, after = _SIDE_WORD_RE.fullmatch(front.path.stem).groups()
        name = re.sub(r'[\W_]+', '-', f'{before}-{after}').strip('-')
        as_front = Path(f'{name}-front')
        if not name or parse_media_filename(as_front.name).base_id != name or not _may_have_a_back(as_front):
            name = f'{name}-scan'.lstrip('-')      # `Thomas-J-front` is read as the front of print J
        if front.path.stem.casefold() == f'{name}-front'.casefold():
            continue                               # it is something else that keeps these two apart
        lines.append(
            f'{front.shown} and {back.shown} would be two records. If they are the two sides of one item, name '
            f'them {name}-front{front.path.suffix} and {name}-back{back.path.suffix}, then look again.'
            + (f' Give {" and ".join(notes.name for notes in front.others)} the name {name}-front.notes.md.'
               if front.others else '')
            + (f' Copy anything you wrote in {" and ".join(notes.name for notes in back.others)} into the notes '
               'of the front, and delete it.' if back.others else ''))
    return lines


def _run_batch_item(args: argparse.Namespace, item: _BatchItem, *, dry_run: bool,
                    told: set[str]) -> int:
    """One item through the ordinary single-file code. Its own printing is
    held back: `item.report` has what it did, `item.why` why it could not, and
    a warning is passed on once, not once for every file it is true of."""
    sid, joins = item.report.get('source_id'), item.report.get('joins')
    item.report, item.why = {}, ''
    one = argparse.Namespace(**{
        **vars(args), 'file': str(item.path), 'dry_run': dry_run, 'source_id': sid,
        'shown_joins': None if dry_run else joins,
        'title': None, 'slug': None, 'more': None, 'batch_item': item})
    _RUN.kept = []
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = int(_run_process(one))
        except KeyboardInterrupt:
            if dry_run:
                raise                       # stopping at the preview stops everything
            print('ERROR: it was stopped part way.', file=sys.stderr)
            rc = EXIT_FAILURE
        except Exception as e:  # noqa: BLE001 - one item never stops the others
            print(f'ERROR: {e}', file=sys.stderr)
            rc = EXIT_FAILURE
    why: list[str] = []
    for line in err.getvalue().splitlines():
        if line.startswith('WARNING: '):
            if line not in told and not (dry_run and _RUN.no_exiftool and _RUN.no_exiftool in line):
                told.add(line)
                print(line, file=sys.stderr)
        elif line.strip():
            why.append(line.removeprefix('ERROR: ').strip())
    item.why = ' '.join(why) or ('' if rc == EXIT_CLEAN else 'it could not be filed.')
    return rc


def _left_half_done(item: _BatchItem) -> bool:
    """Whether an item that failed is not back exactly as it was."""
    left = item.moves_to
    if item.report.get('rollback_incomplete') or any(exiftool_tmp_of(p).exists() for p in [*item.files, *left]):
        return True                         # (exiftool was cut off in one: the preview lets no such file through)
    if not all(p.is_file() for p in [*item.files, *item.others, *item.empty]):
        return True
    record = item.report.get('record')
    if record is not None and not item.report.get('joins'):
        left.append(record)
    return any(p.exists() for p in left)


def _look_for_copies(item: _BatchItem, held: HeldFiles) -> list[str]:
    """Fill `item.copies` with the copy he has of each of its files; returns
    what to say of a file that came in once before but is not held now."""
    notes: list[str] = []
    for path in item.files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size and (copy := held.find(path, size) or held.filed_by_name(path, size)) is not None:
            item.copies[path] = copy
        elif size and ((earlier := held.came_before(path, size)) is not None or path in held.edited):
            notes.append(f'{item.shown}: {held.before_words(path, earlier)}')
    return notes


def _same_as_words(path: Path, copy: Path, going: dict[Path, str], archive_root: Path) -> str:
    said = ('the same file as' if path.suffix.lower() == '.pdf' or same_file_bytes(path, copy) else
            'the same picture as' if picture_fingerprint(path) is not None else
            'the original of')              # known by its name (`HeldFiles.filed_by_name`)
    return f'{said} ' + (f'{going[copy]}, which is in this batch too' if copy in going
                         else f'{_rel(copy, archive_root)}, which you already have')


def _which_he_has(item: _BatchItem, going: dict[Path, str], archive_root: Path) -> str:
    """The files of an item that he has already, and where."""
    return '; '.join(f'{path.name if len(item.files) > 1 else "it"} is '
                     f'{_same_as_words(path, copy, going, archive_root)}' for path, copy in item.copies.items())


def _copies_with_no_source(item: _BatchItem, going: dict[Path, str], fha_config: dict,
                           archive_root: Path) -> list[Path]:
    """The copies he has of an item that have no source yet: no id in the file
    or its name, and on no record. When exiftool cannot read one it is not
    known, and none is named."""
    copies = [copy for copy in item.copies.values() if copy not in going]
    listing = _listing_where_they_lie(archive_root, fha_config, copies)
    with contextlib.suppress(ProcessError, RuntimeError):
        return [copy for copy in copies if not _records_of(archive_root, fha_config, copy, listing)
                and _source_id_of(copy, fha_config, archive_root) is None]
    return []


def _why_a_double(args: argparse.Namespace, item: _BatchItem, going: dict[Path, str], fha_config: dict,
                  archive_root: Path, told: set[str]) -> str:
    """Why an item he has already is left out, and what he can do.

    A copy that lies in his library with no source yet is the one to file:
    filing this one would put a second copy beside it. Else he can file this
    one all the same, or is told what stands in the way of that.
    """
    why = _which_he_has(item, going, archive_root)
    if item.others:
        why += (f'. It has notes of its own, in {" and ".join(notes.name for notes in item.others)}, so read '
                'those before you delete it')
    copies = [copy for copy in item.copies.values() if copy not in going]
    for copy in copies:
        if (photo := photo_of_exiftool_tmp(copy)) is not None:
            return leftover_words(photo, f' and file {photo.name}')
    loose = _copies_with_no_source(item, going, fha_config, archive_root) if item.kind != 'folder' else []
    in_inbox = _is_under(item.path, resolve_path('inbox', fha_config, archive_root))
    if in_inbox and loose and len(loose) == len(copies):
        return f'{why}. {_file_the_copies(args, item, copies, archive_root, fha_config)}'
    if loose and len(loose) < len(copies):
        held = next(copy for copy in copies if copy not in loose)
        try:
            sid = _source_id_of(held, fha_config, archive_root) or _source_that_lists(archive_root, fha_config, held)
        except ProcessError as e:
            return f'{why}. {e}'
        add = ', then '.join(
            '`' + _fha_to_paste(f'process {sid} --more {shell_quote(_typed_path(copy, fha_config, archive_root))} '
                                f'{_variation_role_copy(copy, False)[0]}') + '`' for copy in loose)
        return (f'{why}. {" and ".join(copy.name for copy in loose)} has no source yet, so add it to the source of '
                f'the other: {add}')
    if item.noted:
        return f'{why}. It cannot be filed as it is: {item.waits}'
    if item.members:
        args = argparse.Namespace(**{**vars(args), 'variants': 'one'})
    held = _that_hold(args, item.path, archive_root, fha_config)
    if _run_batch_item(held, item, dry_run=True, told=told) != EXIT_CLEAN:
        return f'{why}. It cannot be filed as it is: {item.why}'
    if (taken := _taken_by_another(item)) is not None:
        reason = _same_name_in_batch(args, item, *taken, archive_root, fha_config)
        return f'{why}. It cannot be filed as it is: {reason}'
    return (f'{why}. To file it all the same, name it on its own: '
            f'`{_command_for(args, [item.path, *item.members], archive_root, fha_config)}`')


def _beside_in_library(copy: Path, archive_root: Path, fha_config: dict) -> list[Path]:
    """The photos that are filed with this copy, by their names."""
    return (_photo_variation_siblings(copy) if classify_asset(copy, fha_config, archive_root) == 'photo' else [])


def _file_the_copies(args: argparse.Namespace, item: _BatchItem, copies: list[Path],
                     archive_root: Path, fha_config: dict) -> str:
    """How to file the copies he has, which have no source yet, instead of
    this. The first one takes the others along, but not when the names of a
    front and its back do not say that they belong together: then each other
    one is attached to it. A document gets a new name when it is filed, so its
    source is named by the id that he then sees."""
    beside = [path for copy in copies for path in _beside_in_library(copy, archive_root, fha_config)
              if path not in copies]
    if why := _why_on_record(archive_root, fha_config, [*beside, *copies],
                             _listing_where_they_lie(archive_root, fha_config, beside)):
        return why                              # the commands below would be refused
    main, *others = copies
    if len({(copy.parent, grouping_stem(parse_media_filename(copy.stem))) for copy in copies}) == 1:
        command = _command_for(args, [main], archive_root, fha_config,
                               variants='one' if others else args.variants)
        return f'The copy you have has no source yet, so file that one instead: `{command}`'
    parts = {copy: path for path, copy in item.copies.items()}
    stays = classify_asset(main, fha_config, archive_root) == 'photo'
    source = shell_quote(_typed_path(main, fha_config, archive_root)) if stays else '<its s-id>'
    steps = [_command_for(args, [main], archive_root, fha_config, variants=None)]
    for copy in others:
        role, letter = _variation_role_copy(parts[copy], False)
        steps.append(_fha_to_paste(
            f'process {source} --more {shell_quote(_typed_path(copy, fha_config, archive_root))} '
            f'{role}{f":{letter}" if letter else ""}'))
    return (f'The copies you have, {" and ".join(_rel(copy, archive_root) for copy in copies)}, have no source yet, '
            'so file those instead: ' + ', then '.join(f'`{step}`' for step in steps)
            + ('' if stays else ', with the s-id that the first one shows'))


def _say_he_has_it(args: argparse.Namespace, path: Path, back: Path | None, near: list[Path],
                   archive_root: Path, fha_config: dict) -> dict:
    """Say of a file named by itself that he has it already, and in which
    source, before anything is written. A pile leaves such a file where it is
    and says to name it by itself, so here filing goes on. It may still be
    refused, so nothing here says that it is filed. Returns who lists it, the
    files `near` it and the copies (`_who_lists`), so that the records are asked once."""
    item = _BatchItem(path, _typed_path(path, fha_config, archive_root), files=[path, *([back] if back else [])])
    held = HeldFiles(archive_root, fha_config, resolve_path('inbox', fha_config, archive_root),
                     inbox=False, every_kind=True)
    try:
        held.wait_for(item.files)
        _look_for_copies(item, held)
    finally:
        held.close()
    copies = list(dict.fromkeys(item.copies.values()))
    listing = _listing_where_they_lie(archive_root, fha_config, [path, *near, *copies])
    if not copies:
        return listing
    records = {at: _records_of(archive_root, fha_config, at, listing) for at in [path, *copies]}
    for one, copy in item.copies.items():
        print(f'Note: {_typed_path(one, fha_config, archive_root)} is {_same_as_words(one, copy, {}, archive_root)}.'
              + (f' It is listed in {" and ".join(records[copy])}.' if records[copy] else ''))
    sid = _filename_has_source_id(path)
    loose = not any(records[copy] for copy in copies)
    if records[path] or (sid and _find_record_for_sid(archive_root, sid) is not None):
        print('This one has a source already, so there is nothing to file.')
    elif loose and _listed_as(archive_root, fha_config, path) is not None:
        print('No record lists either of them yet.')    # each would send him to the other
    else:
        print('If you file this one as well, you have the same file twice.'
              + (f' {_file_the_copies(args, item, copies, archive_root, fha_config)}'
                 if len(_copies_with_no_source(item, {}, fha_config, archive_root)) == len(item.files) else ''))
    return listing


def _show_item(number: int, item: _BatchItem, archive_root: Path) -> None:
    report = item.report
    print(f'\n{number:>3}. {item.name}' + (f' ({len(item.files)} files)' if item.kind == 'folder' else ''))
    if report.get('joins'):
        print(f'       joins {report["source_id"]}, "{report["title"]}"'
              + (': it is another entry on the page that source has' if report.get('same_page') else ''))
        if report.get('same_page'):
            print(f'       (for a source of its own, add the line `attach_to: none` just below the first `---` line of '
                  f'{item.shown}/notes.md)')
    else:
        print(f'       a new source: {report["title"]} ({report["type"]})')
    for dest in item.moves_to:
        print(f'       goes to {_rel(dest, archive_root)}')
    if report.get('first_move'):
        print(f'       {_rel(report["first_move"]["src"], archive_root)} moves into that folder too')
    for shown in report.get('follow', ()):
        print(f'       {shown} lists that file too, and its files: line follows')
    if not report['files']:
        print('       no file to move: its notes become the record')
    elif not item.moves_to:
        print('       stays where it is')
    like = report.get('looks_like') or {}
    for said in (*report.get('replaced', ()), *filter(None, [report.get('apart'), like.get('said'),
                                                                report.get('not_compared')])):
        print(f'       {said}')


def _what_happens_to_his_files(
    ready: list[_BatchItem], photos: Path, archive_root: Path, fha_config: dict,
) -> list[str]:
    """What filing these writes into his files, and what is deleted, moved or kept, a line for each."""
    inbox = resolve_path('inbox', fha_config, archive_root)
    kept = [i for i in ready if _is_under(i.path, inbox) and i.kind != 'folder' and i.files]
    written = [old.name for i in ready for old, dest in i.report['files']
               if _is_under(dest, photos) or _document_takes_keyword(dest)]
    lines = []
    if written and not _RUN.no_exiftool:
        lines.append(f'The source id is written into {len(written)} {"file" if len(written) == 1 else "files"}: '
                     f'{", ".join(written)}.')
    for items, then in (([i for i in ready if i not in kept], ' and then deleted'), (kept, '')):
        if names := [_typed_path(notes, fha_config, archive_root) for i in items for notes in i.others]:
            lines.append(f'{len(names)} notes ' + ('file is read into its record' if len(names) == 1 else
                         'files are read into their records') + f'{then}: {", ".join(names)}.')
        if names := [_typed_path(notes, fha_config, archive_root) for i in items for notes in i.empty]:
            lines.append((f'{len(names)} notes file has' if len(names) == 1 else f'{len(names)} notes files have')
                         + f' nothing in {"it" if len(names) == 1 else "them"} but the file name, so nothing is read '
                         f'from {"it" if len(names) == 1 else "them"}{then}: {", ".join(names)}.')
    if kept:
        lines.append('The files as they came are kept in inbox/processed/.' + (
            ' Those of a folder are moved instead.' if any(i.kind == 'folder' for i in ready) else ''))
    return ['', *lines] if lines else []


def _to_paste(text: str) -> str:
    """One line, with every command in it as it has to be typed: a reason is
    worded for one file by itself, and PowerShell refuses a bare `fha`. One
    that _lib worded has no `--root` yet."""
    return re.sub('`fha ([^`]*)`', lambda said: f'`{_fha_to_paste(said[1])}`', ' '.join(text.split()))


def _list_with_reasons(rows: list[tuple[str, str]]) -> None:
    for name, why in rows:
        print(f'  {name}\n       {_to_paste(why)}')


@contextlib.contextmanager
def _finish_the_item_first():
    """Ctrl+C while filing waits for the item in hand, exiftool too: stopping
    inside one could leave a file moved and its record unwritten. Yields a
    function that says whether he asked to stop."""
    asked: list[bool] = []
    screen = sys.stderr                     # an item's own printing is held back while it runs

    def stop(_signum, _frame) -> None:
        if not asked:
            print('\nStopping as soon as the item in hand is finished.', file=screen)
        asked.append(True)

    try:
        before = signal.signal(signal.SIGINT, stop)
    except ValueError:                      # not the main thread: nothing to catch there
        yield lambda: False
        return
    try:
        with exiftool_apart():
            yield lambda: bool(asked)
    finally:
        signal.signal(signal.SIGINT, before)


def process_batch(args: argparse.Namespace) -> int:
    """`fha process` with several files, folders or a pattern: one preview, one
    yes, then each item filed in turn (TOOLING §6).

    Exit codes: 0 everything filed (or previewed, or he said no); 1 some were
    left out or not reached; 2 or 3 when an item failed, or nothing could be
    filed.
    """
    global _RUN
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    if is_working_copy(archive_root):
        print('fha process is not available in working-copy mode - the photo and document files are on '
              'the main machine. Run this command there.', file=sys.stderr)
        return EXIT_CLEAN
    for flag, value in (('--title', args.title), ('--slug', args.slug), ('--more', args.more)):
        if value:
            print(f'ERROR: {flag} is for one source, and you named several files. Drop it, or file that one '
                  'on its own. Nothing was changed.', file=sys.stderr)
            return EXIT_ERRORS
    source_type = str(args.source_type).strip().lower() if args.source_type is not None else None
    try:
        # What is wrong for every item is said once, not as every item's reason.
        if source_type is not None and source_type not in SOURCE_TYPES:
            raise ProcessError(format_source_type_error(source_type, where='--type'))
        if args.source_date and normalize_date(args.source_date) is None:
            raise ProcessError(format_edtf_error(args.source_date, field='--date'))
        if args.dest is not None:
            _validate_dest_subpath(
                resolve_path(_PHOTO_DIR, fha_config, archive_root), args.dest, _PHOTO_DIR, fha_config,
                inbox_root=resolve_path('inbox', fha_config, archive_root))
        people = _parse_people_ids(args.people, archive_root)
    except ProcessError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS

    try:
        try:
            let_others_in()                 # until he has said yes, this only looks
            items, skipped = _batch_items(args, archive_root, fha_config, source_type)
            if files := sum(len(item.files) for item in items):
                print(f'Looking at {files} {"file" if files == 1 else "files"} and comparing '
                      f'{"it" if files == 1 else "them"} with your archive...', flush=True)
            _RUN = _BatchRun(archive_root, fha_config, people)
            _RUN.filed_already = [alias for item in items for p in item.files
                                  if (alias := _listed_as(archive_root, fha_config, p)) is not None]
            answer, ready, told = _preview_and_ask(args, items, skipped, archive_root, fha_config)
            if answer is not None:
                return answer
            if refused := have_turn_back():
                print(refused, file=sys.stderr)
                return EXIT_FAILURE
        except KeyboardInterrupt:
            print('\nStopped. Nothing was filed.')
            return EXIT_WARNINGS
        return _file_batch(args, ready, skipped, told, archive_root, fha_config)
    finally:
        _RUN = None


def _all_look_like(items: list[_BatchItem]) -> list[dict]:
    """What `_held_from_other_site` found for these, for `run_process`'s data."""
    return [like for item in items if (like := item.report.get('looks_like'))]


def _files_in(items: list[_BatchItem]) -> int:
    """How many files these are. Notes with no file of their own count as one."""
    return sum(max(1, len(item.files)) for item in items)


def _what_he_saw(args: argparse.Namespace, ready: list[_BatchItem]) -> str:
    """The list in short, for `--expect`: how many files, and a digest of each
    of them with its size and time, its notes, what it becomes and where it
    goes. A new source gets another id at every look, so that is left out."""
    seen: list = [args.people, args.source_date, args.physical_location]
    for item in ready:
        report, sid = item.report, item.report['source_id']
        goes = [str(dest) for dest in item.moves_to]
        if not report.get('joins') or report.get('joins_new'):
            goes, sid = [dest.replace(sid, '') for dest in goes], ''
        seen += [item.shown, sorted(item.seen.items()), report['title'], report['type'], sid, goes,
                 (report.get('joins') or ())[1:],       # the mark and type of the source it joins
                 report.get('first_move')]
    return f'{_files_in(ready)}-{hashlib.sha256(repr(seen).encode("utf-8", "replace")).hexdigest()[:8]}'


def _command_to_file(args: argparse.Namespace, ready: list[_BatchItem]) -> str:
    """The command that files what the preview showed, to paste or to run for
    him. `--expect` holds it to that: his inbox may be another by then."""
    return f'{_typed_again(args)} --yes --expect {_what_he_saw(args, ready)}'


def _typed_again(args: argparse.Namespace, names: list[str] | None = None) -> str:
    """The command as he typed it, but for --dry-run, --yes and --expect. With
    `names`, for those files instead. For one item it is `_command_for` that
    leaves out what does not hold for it."""
    words = [*(args.file if names is None else names)]
    for flag, option in (('--type', 'source_type'), ('--title', 'title'), ('--slug', 'slug'),
                         ('--date', 'source_date'), ('--people', 'people'),
                         ('--physical-location', 'physical_location'), ('--dest', 'dest'),
                         ('--variants', 'variants'), ('--root', 'root')):
        value = getattr(args, option, None) if option != 'root' else _TYPED_ROOT
        if value is not None:
            words += [flag, value]
    typed = [shell_quote(word) for word in words]
    # A pattern is for fha to work out, whichever shell this is pasted into.
    typed = [f'"{word}"' if set(word) & set('*?') and word[0] not in '"\'' else word for word in typed]
    return ' '.join([fha_launcher(), 'process', *typed])


def _that_hold(args: argparse.Namespace, path: Path, archive_root: Path, fha_config: dict,
               **instead: str | None) -> argparse.Namespace:
    """What he typed, less the options that `path` would be refused for when it
    is filed. `instead` gives an option another value first.

    `--physical-location` is for documents, `--variants` for photos, and
    `--dest` for photos that leave the inbox. A folder with a notes.md takes
    neither of the first two, and a folder of separate files keeps an option
    that holds for any of them. It is the file named that counts: a copy in the
    photo library is a photo, whatever the one in the inbox is filed as.
    """
    held = argparse.Namespace(**{**vars(args), **instead})
    bundle = (path / 'notes.md').is_file()
    kinds: set[str] = set()
    for one in path.iterdir() if path.is_dir() else [path]:
        if one.is_dir():
            kinds.add('folder')             # not looked into, so every option is kept
        elif one.name.lower() != 'notes.md' and not _is_sidecar_path(one):
            stated = _stated_type(path if bundle else one, held.source_type, fha_config, archive_root)
            kinds.add(classify_asset(one, fha_config, archive_root, source_type=stated))
    if bundle or kinds == {'photo'}:
        held.physical_location = None
    if bundle or kinds == {'document'}:
        held.variants = None
    if kinds == {'document'} or not _is_under(path, resolve_path('inbox', fha_config, archive_root)):
        held.dest = None
    return held


def _command_for(args: argparse.Namespace, files: list[Path], archive_root: Path, fha_config: dict,
                 **instead: str | None) -> str:
    """The command that files one item, by the files or the folder to name for
    it, the main one first, with every option he typed that holds for it.
    `--title` and `--slug` are for one file or folder named by itself."""
    if len(files) > 1:
        instead |= {'title': None, 'slug': None}
    return _typed_again(_that_hold(args, files[0], archive_root, fha_config, **instead),
                        [_typed_path(path, fha_config, archive_root) for path in files])


def _command_for_all_in(args: argparse.Namespace, folder: Path, archive_root: Path, fha_config: dict) -> str:
    """The command that files each file of a folder, which is a pile and takes
    no `--title` or `--slug`."""
    held = _that_hold(args, folder, archive_root, fha_config, title=None, slug=None)
    return _typed_again(held, [f'{_typed_path(folder, fha_config, archive_root)}/*'])


def _preview_and_ask(
    args: argparse.Namespace, items: list[_BatchItem], skipped: list[tuple[str, str]],
    archive_root: Path, fha_config: dict,
) -> tuple[int | None, list[_BatchItem], set[str]]:
    """Show what the batch would do and get the one yes.

    Returns (exit code to stop with, or None to go on and file; the items that
    can be filed; the warnings already shown). `skipped` gains what is left
    out, and why.
    """
    told: set[str] = set()
    photos = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    ready: list[_BatchItem] = []
    doubles: list[_BatchItem] = []
    notes: list[str] = []
    held = HeldFiles(archive_root, fha_config, resolve_path('inbox', fha_config, archive_root),
                     inbox=False, every_kind=True)
    try:
        _read_ahead(items, held)
        held.wait_for(p for item in items for p in item.files)
        going: dict[Path, str] = {}         # a file being filed -> the item it is in
        claimed = _RUN.claimed
        # An entry whose page is in another folder comes after that folder, whose source it joins.
        items.sort(key=lambda item: item.kind == 'folder' and bool(_page_keys(
            (p for p in item.files if p.suffix.lower() == '.json'), has_picture=False)[1]))
        for item in items:
            if why := _filed_apart(args, archive_root, fha_config, item.path):
                skipped.append((item.name, why))
                continue
            # The back of a document has a refusal of its own (`_refuse_listed_back`).
            named = ([] if item.kind == 'folder' or not item.files else
                     [item.path] if item.kind == 'document' else item.files)
            if why := _why_on_record(archive_root, fha_config, named,
                                     _listing_where_they_lie(archive_root, fha_config, named)):
                skipped.append((item.name, why))
                held.turn_over(item.files)
                continue
            said = _look_for_copies(item, held)
            held.turn_over(item.files)
            # A double only when he has every file of it: a folder that brings
            # one new page beside a scan he has is still filed.
            if item.files and len(item.copies) == len(item.files) and not (
                    item.by_itself and not _copies_with_no_source(item, going, fha_config, archive_root)):
                for part in item.parts:
                    part.copies = {path: item.copies[path] for path in part.files}
                doubles += item.parts or [item]
                continue
            has = f'{_which_he_has(item, going, archive_root)}; ' if item.copies else ''
            if item.waits:
                all_his = len(item.copies) == len(item.files)
                skipped.append((item.name, has + item.waits + ('' if all_his else item.apart)))
                continue
            rc = _run_batch_item(args, item, dry_run=True, told=told)
            if rc == EXIT_CLEAN and _RUN.no_exiftool and any(
                    _is_under(dest, photos) for _old, dest in item.report['files']):
                item.why, rc = _RUN.no_exiftool, EXIT_FAILURE       # a photo cannot take its id
            if rc != EXIT_CLEAN:
                skipped.append((item.name, has + item.why))
                continue
            if (taken := _taken_by_another(item)) is not None:
                skipped.append((item.name, has + _same_name_in_batch(
                    args, item, *taken, archive_root, fha_config)))
                continue
            claimed.update(dict.fromkeys(map(os.path.normcase, _places_it_takes(item)), item))
            if (first := item.report.get('first_move')) and claimed.setdefault(
                    os.path.normcase(first['dest']), item) is not item:
                item.report['first_move'] = None        # another folder joins that source, and moves it
            going.update(dict.fromkeys(item.files, item.shown))
            held.taken += [(p.stat().st_size, p) for p in item.files]
            notes += said + [f'{item.shown}: {path.name} is {_same_as_words(path, copy, going, archive_root)}.'
                             for path, copy in item.copies.items()]
            ready.append(item)
            _RUN.planned[os.path.normcase(item.path)] = item.report
        _remember_keywords([copy for item in doubles for copy in item.copies.values()
                            if copy not in going and _is_under(copy, photos)])
        # Asked here for all of them at once, for `_why_a_double`.
        copies = [copy for item in doubles for copy in item.copies.values() if copy not in going]
        _listing_where_they_lie(archive_root, fha_config, [
            *copies, *(p for copy in copies for p in _beside_in_library(copy, archive_root, fha_config))])
        skipped += [(item.name, _why_a_double(args, item, going, fha_config, archive_root, told))
                    for item in doubles]
        if ready:
            notes += held.notes
            if args.variants != 'separate':
                notes += _sides_filed_apart(ready)
    finally:
        held.close()

    if ready:
        count = _files_in(ready)
        print(f'\n{len(ready)} {"item" if len(ready) == 1 else "items"} to file'
              + (f' ({count} files):' if count != len(ready) else ':'))
        for number, item in enumerate(ready, 1):
            _show_item(number, item, archive_root)
        if _RUN.people:
            print('\nPeople named in every one: ' + ', '.join(
                f'{_RUN.names.get(normalize_id(p), "")} ({p})'.strip() for p in _RUN.people))
        for line in _what_happens_to_his_files(ready, photos, archive_root, fha_config):
            print(line)
    if skipped:
        print(f'\nLeft where {"it is" if len(skipped) == 1 else "they are"} ({len(skipped)}):')
        _list_with_reasons(skipped)
    if notes:
        print('\nWorth knowing first:')
        for note in notes:
            print(f'  {_to_paste(note)}')
    _flush_backup_messages(_RUN.backup, wait=False)

    args.result_looks_like = _all_look_like(ready) if args.dry_run else []
    stop = None
    if not ready:
        print('\nNothing here can be filed.')
        stop = EXIT_ERRORS
    elif args.dry_run:
        print(f'\nThis was a preview: nothing was written. To file {"it" if len(ready) == 1 else "them"}, run:\n'
              f'  {_command_to_file(args, ready)}')
        stop = EXIT_WARNINGS if skipped else EXIT_CLEAN
    elif args.expect is not None and args.expect != _what_he_saw(args, ready):
        was = args.expect.partition('-')[0]
        print('\nERROR: nothing was filed. ' + (
            f'The yes was for {was} {"file" if was == "1" else "files"}, and now {count} would be filed: something '
            'came in or went away since the preview.' if was.isdigit() and was != str(count) else
            'Something in it is not as it was in the preview the yes was for: a file, its notes, or where it goes.')
            + f' Look at the list above, and if it is right, run:\n  {_command_to_file(args, ready)}', file=sys.stderr)
        stop = EXIT_ERRORS
    elif not args.yes:
        answer = None
        if _stdin_is_interactive():
            with contextlib.suppress(EOFError):
                answer = _prompt(f'\nFile {"this item" if len(ready) == 1 else f"these {len(ready)} items"}? '
                                 '[y/N] ').strip().lower()
        if answer is None:
            print('\nERROR: there is no one here to answer, so nothing was filed. To file what is listed '
                  f'above, run:\n  {_command_to_file(args, ready)}', file=sys.stderr)
            stop = EXIT_ERRORS
        elif answer not in ('y', 'yes'):
            print('Nothing was filed.')
            stop = EXIT_CLEAN
    return stop, ready, told


def _remember_keywords(paths: list[Path]) -> None:
    """Read these files' keywords by one exiftool run, for `_RUN` to hand out."""
    try:
        for path, values in (_read_many_keywords(paths) if paths else {}).items():
            _RUN.remember(path, values)
    except ExiftoolUnavailableError as e:
        _RUN.no_exiftool = str(e)


def _read_ahead(items: list[_BatchItem], held: HeldFiles) -> None:
    """Read what every item needs before the first is looked at: the keywords,
    by one exiftool run, beside the pictures' fingerprints."""
    files = [p for item in items for p in item.files]
    keyworded = [p for p in files if _is_photo_ext(p) or _document_takes_keyword(p)]
    pictures = [p for p in files if p.suffix.lower() in PHOTO_EXTENSIONS]
    with concurrent.futures.ThreadPoolExecutor(max_workers=_BATCH_READERS) as readers:
        reading = readers.submit(_remember_keywords, keyworded)
        held.fingerprints.update(zip(pictures, readers.map(picture_fingerprint, pictures)))
        reading.result()


def _places_it_takes(item: _BatchItem) -> list[Path]:
    """Where the files of the item just previewed go, and where their originals are kept."""
    return [*(dest for _old, dest in item.report['files']), *_RUN.kept]


def _taken_by_another(item: _BatchItem) -> tuple[_BatchItem, Path] | None:
    """The item of this batch that takes one of its places first, and the place."""
    here = {os.path.normcase(p) for p in item.files}
    return next(((_RUN.claimed[key], place) for place in _places_it_takes(item)
                 if (key := os.path.normcase(place)) in _RUN.claimed and key not in here), None)


def _same_name_in_batch(args: argparse.Namespace, item: _BatchItem, first: _BatchItem, place: Path,
                        archive_root: Path, fha_config: dict) -> str:
    """Two items of one batch would land on one name: the later one waits."""
    photos = resolve_path(_PHOTO_DIR, fha_config, archive_root)
    inbox = resolve_path('inbox', fha_config, archive_root)
    why = f'{first.shown} is in this batch too and would take the same place, {_rel(place, archive_root)}. '
    if _is_under(place, photos) and not _is_under(place, inbox):
        what = 'its photos' if item.kind == 'folder' else 'this one'
        return why + (f'File {what} into another folder of your photo library: '
                      f'`{_into_another_folder(args, item.path, item, archive_root, fha_config)}`')
    return why + 'Give this one another name in the inbox, then file it'


def _into_another_folder(args: argparse.Namespace, path: Path, item: _BatchItem | None,
                         archive_root: Path, fha_config: dict) -> str:
    """The command for photos whose name is taken where they were going: the
    same thing with a `--dest` where it is free."""
    files = [path, *(item.members if item is not None else ())]
    folder = item is not None and item.kind == 'folder'
    return _command_for(args, files, archive_root, fha_config,
                        source_type=args.source_type if folder else _PHOTO_SOURCE_TYPE,
                        dest=_free_dest(path, item.files if folder else files, archive_root, fha_config))


def _cut_short(archive_root: Path, typed_root: str | None = None) -> list[dict]:
    """The filings that were cut short and are not put back, as `fha undo`
    knows them. Nothing that goes wrong here may stop a filing."""
    with contextlib.suppress(Exception):
        from undo import cut_off_now
        return cut_off_now(archive_root, filings=True, typed_root=typed_root)
    return []


def _say_what_was_cut_short(args: argparse.Namespace) -> None:
    """Name the item an earlier run was at when it was cut short, and how to
    put it back. `_filed_apart` leaves out what belongs to it until then."""
    args.cut_short = _cut_short(Path(args.root) if args.root else find_archive_root(), _TYPED_ROOT)
    for cut in args.cut_short:
        if 'text' in cut:
            print(f'WARNING: {cut["text"]} Run `{cut["command"]}` {cut["how"]}.\n', file=sys.stderr)


def _filed_with(args: argparse.Namespace, archive_root: Path, fha_config: dict, path: Path) -> list[Path]:
    """The files that are filed when this file or folder is: with a file go its
    notes, its back and its variations."""
    if path.is_dir():
        return [p for p in path.iterdir() if p.is_file()]
    source_type = str(getattr(args, 'source_type', None) or '').strip().lower() or None
    named = argparse.Namespace(file=[str(path)], variants='one')
    return [p for item in _batch_items(named, archive_root, fha_config, source_type)[0]
            for p, seen in item.seen.items() if seen]


def _filed_apart(args: argparse.Namespace, archive_root: Path, fha_config: dict, path: Path) -> str | None:
    """Why this file or folder is not filed now: a file of it is one of an item
    whose filing was cut short, and that is to be put back first. Once he has
    gone on with that one some other way, all of its files may be filed
    together, but never some without the others."""
    cuts = getattr(args, 'cut_short', None)
    if cuts is None:                                # the workbench
        cuts = _cut_short(archive_root)
    if not any(cut['files'] for cut in cuts):
        return None
    mine = {os.path.normcase(os.path.realpath(p)) for p in _filed_with(args, archive_root, fha_config, path)}
    for cut in cuts:
        held = [bool(places & mine) for places in cut['files']]
        if any(held) and ('text' in cut or not all(held)):
            return f'{cut["why"]} Run `{cut["command"]}`.'
    return None


# What to do when filing something failed and left it half done. The command for
# that is the last line of all (`undo_log.recording`).
_UNDO_FIRST = 'Put it back as it was first, with the command below, then run this one again.'


def _file_batch(args: argparse.Namespace, ready: list[_BatchItem], skipped: list[tuple[str, str]],
                told: set[str], archive_root: Path, fha_config: dict) -> int:
    """File the items one after another, update the index once, and say which
    were filed and which were not. Other commands have a turn in between, so
    each item is looked at again just before it is filed."""
    filed: list[_BatchItem] = []
    failed: list[tuple[str, str]] = []
    altered: list[tuple[str, str]] = []
    worst, reached, unsafe, kept, refused = EXIT_CLEAN, 0, False, False, None
    print()
    with _finish_the_item_first() as stopping:
        for number, item in enumerate(ready, 1):
            if stopping() or unsafe or (refused := between_two_parts(stopping)) or stopping():
                break
            reached = number
            if (what := item.changed()) is not None:
                altered.append((item.name, what))
                print(f'{number:>3} of {len(ready)}  {item.name} was left alone: {what}')
                continue
            first = item.report.get('first_move')
            files = [p for p, seen in item.seen.items() if seen] + ([first['src']] if first else [])
            with one_part(item.shown, len(ready), files) as not_put_back:
                rc = _run_batch_item(args, item, dry_run=False, told=told)
                unsafe = rc != EXIT_CLEAN and _left_half_done(item)
                kept = unsafe and not_put_back()
            if rc == EXIT_CLEAN:
                filed.append(item)
                where = ', '.join(_rel(dest, archive_root) for dest in item.moves_to)
                print(f'{number:>3} of {len(ready)}  {item.name} -> {where or item.report["source_id"]}')
                if like := item.report.get('looks_like'):
                    print(f'       {like["said"]}')
                if item.report.get('not_compared'):
                    print(f'       {item.report["not_compared"]}')
                continue
            worst = max(worst, rc)
            failed.append((item.name, item.why))
            print(f'{number:>3} of {len(ready)}  {item.name} was not filed: {_to_paste(item.why)}')
        args.result_looks_like = _all_look_like(filed)
        _flush_backup_messages(_RUN.backup, wait=False)
        let_others_in()
        if filed:
            print_index_after_write(archive_root, 'fha process')
        if refused and not stopping():
            print(f'\nThe filing stopped before {ready[reached].name}. {refused} Then file the rest, '
                  'which are named below.')

    waiting = ready[reached:]
    print(f'\nFiled {len(filed)} of {len(ready)}.')
    if failed:
        if unsafe:
            *failed, last = failed
            print('\nThis one failed and could not be put back as it was, so the filing stopped there:')
            _list_with_reasons([last])
            if kept:
                print(_UNDO_FIRST)
        if failed:
            print('\nFailed, and left where they were:')
            _list_with_reasons(failed)
    if altered:
        print('\nLeft alone, because they changed after the preview. Run the command again to look at them:')
        _list_with_reasons(altered)
    if waiting:
        print('\nNot reached, and left where they were:')
        for item in waiting:
            print(f'  {item.name}')
    if skipped:
        print('\nLeft out, for the reasons in the preview:')
        for name, _why in skipped:
            print(f'  {name}')
    return worst or (EXIT_WARNINGS if altered or waiting or skipped else EXIT_CLEAN)


# ── CLI ───────────────────────────────────────────────────────────────────────

def _is_scan(file_path: Path, sidecar_meta: dict) -> bool:
    """Whether a document being filed is a scan of something on paper: an
    image or a PDF, and not a web capture (a stub naming where online it came
    from has no paper original in the family to ask about)."""
    if file_path.suffix.lower() not in PHOTO_EXTENSIONS | {'.pdf'}:
        return False
    return not (sidecar_meta.get('external_links') or sidecar_meta.get('url')
                or sidecar_meta.get('asset_elsewhere'))


def _holder_in(physical_location) -> str | None:
    """The name in a `physical_location:`, which is a name or `{holder, as_of}` (SPEC A.6)."""
    return physical_location.get('holder') if isinstance(physical_location, dict) else physical_location


def _ask_physical_location(file_path: Path) -> str | None:
    """Ask once who keeps the paper original of a scan (SPEC A.6). The
    answer is a name; Enter (or no answer at all) skips."""
    try:
        answer = _prompt(
            f'Who keeps the original of {file_path.name}? '
            '(a name, e.g. Aunt Ruth - or press Enter to skip) ').strip()
    except EOFError:
        return None
    return answer or None


def _prompt(message: str) -> str:
    """Read one line of interactive input (monkeypatched in tests).

    Folder triage and the variation one/separate/skip choice both go through
    this single seam so tests can drive the interactive flows without a TTY, and
    so there is one place that owns reading from the human.
    """
    return input(message)


def _resolve_input_file(
    raw: str,
    archive_root: Path,
    *,
    require_file: bool = False,
    what: str = 'file',
    fha_config: dict | None = None,
) -> tuple[Path | None, str | None]:
    """Resolve a user-typed asset path: as typed first, then under the archive root.

    A path that starts with a root's name - `photos/…`, `documents/…`,
    `inbox/…`, the alias form every record stores and every printed `fha
    process` command uses - is also looked for under that root as fha.yaml
    configures it (`fha_config`), so it works when the photo library or the
    inbox lives outside the archive folder (PR #258 round 6).

    The docs tell the user to run commands from the workshop folder (the
    PARENT of the archive), so the path they naturally type is the one they
    see inside the archive - "inbox/scan.jpg" - which misses relative to where
    the command actually runs. Forgiving-input doctrine (AGENTS.md): the path as
    typed always wins when it exists; a relative path that misses is retried
    under the resolved archive root before erroring, so the natural spelling
    works from the workshop folder, from inside the archive, and from anywhere
    --root points home. An absolute path is never retried - it can only mean
    one place.

    `require_file` is for --more, which attaches one regular file, so only a
    file satisfies its lookup; the FILE positional also accepts folders
    (triage and bundle modes) and checks plain existence. `what` names the
    argument in the error ('file' or '--more file').

    Returns (resolved_path, None) on a hit, or (None, message) on a miss; the
    message names every location searched plus the next step, because a bare
    "file not found" leaves a non-technical user nowhere to go.

    Raises `ProcessError` instead when RESOLVING the path itself - not
    finding it - is what fails: a symlink loop under either candidate
    location (adversarial review of PR #170, extended - every other
    containment/resolution check in this file already distinguishes "not
    there" from "could not even be checked because of a broken symlink" via
    `_resolve_hits_symlink_loop`; this is the one caller of a bare
    `Path.resolve()` in the whole module that still did not, so a symlink
    loop under the very first file a user names crashed with a raw,
    unhelpful `RuntimeError` before any of that hardening ever ran).
    """
    def found(p: Path) -> bool:
        return p.is_file() if require_file else p.exists()

    def resolved(p: Path, *, where: str) -> Path:
        if _resolve_hits_symlink_loop(p):
            raise ProcessError(
                f'{what} could not be resolved {where}: {raw} - this looks '
                'like a symlink loop, not a missing file. Find and fix (or '
                'remove) the broken symlink, then retry.'
            )
        return p.resolve()

    if os.name == 'nt' and '"' in raw:          # no name can have one: "inbox\\my scans\\" was typed
        return None, (f'{what} not found: {raw}. Leave off the \\ before the closing quotation mark: '
                      'Windows reads the two, and the rest of the line, as part of the name')
    raw_path = Path(raw)
    primary = resolved(raw_path, where='as typed')
    if found(primary):
        return primary, None
    if not raw_path.is_absolute() and fha_config is not None:
        first = raw.replace('\\', '/').split('/', 1)[0]
        if first in ASSET_ROOT_ALIASES:
            mapped = resolved(resolve_path(raw, fha_config, archive_root), where=f'in your {first} folder')
            if found(mapped):
                return mapped, None
    if not raw_path.is_absolute():
        retry = resolved(archive_root / raw_path, where='inside your archive')
        # retry == primary when the command already runs from the archive root
        # itself; a second look at the same spot would name one place twice.
        if retry != primary:
            if found(retry):
                return retry, None
            return None, (
                f'{what} not found: {raw}\n'
                f'  Looked here: {primary}\n'
                f'  and inside your archive: {retry}\n'
                '  Try the path as you see it inside your archive folder, '
                'e.g. inbox/scan.jpg.'
            )
    return None, f'{what} not found: {raw}'


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
File a new document or photo into the archive with a permanent ID.

  fha process <file>                        File one document or photo
  fha process <photo> --more <file> ROLE    Attach another file to its source
  fha process s-4f5f215e60 --more <file> back
                                            The same, naming the source by its id
  fha process refile <s-id> --to photos|documents [--dest SUB]
                                            Move a filed file to the other root
  fha process <photo> --variants one        A photo with its back beside it: file
                                            both as one source without being asked
                                            (or --variants separate)
  fha process <photo> --dest "Cemetery Visit 2021"
                                            File an inbox photo into that folder of
                                            your photo library (default: _from-archive)
  fha process "inbox/scans/*"               File many at once: one preview of them
  fha process <file> <file> <folder>        all, one question, then each is filed
                                            (--yes files them without asking)
  fha process <file> --dry-run              Preview, write nothing

Documents are renamed with their new ID (the old name is kept as provenance);
photos are never renamed. This step is mechanical; drafting claims and
reviewing them come after, through the process-source and review-claims skills."""


_REFILE_CLI_DESCRIPTION = """\
Move a filed source file to the other asset root to correct how it was filed.

  fha process refile s-2b3c4d5e6f --to photos --dest 1880s    records drawer -> photo library
  fha process refile s-2b3c4d5e6f --to documents --type census   photo library -> records
  fha process refile s-2b3c4d5e6f --file scan-back.jpg --to photos --dest 1880s

Fixes a filing decision after the fact: a scan processed as a document that
belongs in the photo library, or a photo that is really a record. The file is
moved, renamed for its new root's rules, and the source record updated, all in
one transaction. Reorganizing within a root is not this command: move files
freely and run `fha reconcile`. Preview with --dry-run first."""


def _triage_folder_refusal(
    args: argparse.Namespace, archive_root: Path, fha_config: dict, folder: Path, *,
    source_type: str | None = None,
) -> str | None:
    """Why a triage folder (no notes.md) cannot be processed as asked, or None.

    Triage works on photos that are already in the photo library: it
    keywords them where they sit and moves nothing. A folder still in the
    inbox therefore cannot be triaged - every photo in it would be refused
    one by one, after the selection prompt - so it is refused up front with
    the ways that do work: one photo on its own, with `--dest` to choose its
    folder (#275), or all of them by a pattern. `--dest` on a folder already in the library
    would move nothing, so it is refused rather than silently ignored.
    """
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    # The same photos triage would offer (process_folder's own filter).
    photos = sorted(
        p for p in folder.iterdir()
        if p.is_file() and _is_photo_ext(p)
        and not _is_sidecar_path(p) and not _filename_has_source_id(p))
    if photos and _is_under(folder, inbox_root):
        at_once = ('To file everything in it with one yes, run '
                   f'`{_command_for_all_in(args, folder, archive_root, fha_config)}`. ')
        # The example is a whole item, front and back: a photo with its
        # variations, or the main scan of a record, which takes its back along.
        stem = grouping_stem(parse_media_filename(photos[0].stem))
        files = [p for p in photos if grouping_stem(parse_media_filename(p.stem)) == stem]
        main = select_variation_primary(files, lambda p: parse_media_filename(p.stem))
        files = [main, *(p for p in files if p != main)]
        if classify_asset(main, fha_config, archive_root, source_type=_stated_type(
                main, source_type, fha_config, archive_root)) == 'document':
            files = [main]
        variants = args.variants or ('one' if len(files) > 1 else None)
        if variants == 'one' and _notes_it_would_lose(main, files[1:], source_type):
            variants = 'separate'           # as one it would be refused
        command = _command_for(args, files, archive_root, fha_config, variants=variants)
        # It keeps what was said: an explicit --type, or a stub's own type
        # hint, is never replaced with `--type photo`.
        if source_type and source_type != _PHOTO_SOURCE_TYPE:
            return (f'{folder.name} is a folder in your inbox. To file one of its files, '
                    f'run `{command}`. {at_once}(A folder '
                    'holding a notes.md is filed whole, as one source.) Nothing was changed.')
        if not source_type and _sidecar_hinted_source_type(_find_sidecar(main)):
            return (f'{folder.name} is a folder in your inbox. To file one of its files, '
                    f'run `{command}`, which its notes file types. {at_once}(A '
                    'folder holding a notes.md is filed whole, as one source.) Nothing was '
                    'changed.')
        hit = None if source_type else _intake_default(main, fha_config, archive_root)
        if hit is not None and hit[0] != _PHOTO_SOURCE_TYPE:
            return (f'{folder.name} is a folder in your inbox. To file one of its files, '
                    f'run `{command}`, '
                    f"which intake_defaults '{hit[1]}' files as type {hit[0]}. {at_once}(A folder holding "
                    'a notes.md is filed whole, as one source.) Nothing was changed.')
        command = _command_for(
            args, files, archive_root, fha_config, variants=variants, source_type=_PHOTO_SOURCE_TYPE,
            dest=args.dest or _free_dest(main, files, archive_root, fha_config))
        return (f'{folder.name} is a folder in your inbox. To file one photo into the folder of your '
                f'photo library you choose, run `{command}`. {at_once}'
                '(A folder holding a notes.md is filed whole, as one source.) Nothing was changed.')
    if args.dest is not None:
        return (f'--dest chooses where a photo goes when it is filed out of the inbox. The '
                f'photos in {folder.name} are processed where they are and nothing in '
                'the folder moves, so drop --dest. To move photos within your photo library, '
                f'move them yourself, then run `{_fha("reconcile")}`.')
    return None


def _refuse_dest_for(
    archive_root: Path, fha_config: dict, file_path: Path,
    source_type: str | None, dest: str, *, rule: str | None = None,
) -> None:
    """Refuse `--dest` on a single file it cannot apply to (#275).

    `--dest` picks the photo-library folder for a photo leaving the inbox.
    On a file already filed it would move nothing, and on a document it
    would be ignored (documents are filed under `documents/{type}/`), so
    both are refused before anything moves rather than accepted in silence
    - a flag accepted and then ignored is the confident-wrong-answer class
    this project treats as the cardinal sin (#59).
    """
    inbox_root = resolve_path('inbox', fha_config, archive_root)
    if not any(_is_under(file_path, resolve_path(alias, fha_config, archive_root))
               for alias in ASSET_ROOT_ALIASES):
        raise ProcessError(_outside_roots_message(
            file_path, archive_root, fha_config, root=inbox_root,
            root_label='inbox', doing='processing'))
    if not _is_under(file_path, inbox_root):
        raise ProcessError(
            f'--dest chooses where a photo goes when it is filed out of the inbox, and '
            f'{file_path.name} is not in the inbox, so nothing would move - drop --dest. To '
            'move a photo within your photo library, move it yourself, then run '
            f'`{_fha("reconcile")}`.')
    if classify_asset(file_path, fha_config, archive_root, source_type=source_type) != 'photo':
        if rule is not None:
            raise ProcessError(
                f'--dest chooses a folder of your photo library, and {file_path.name} is being '
                f"filed as a document - type {source_type} from intake_defaults '{rule}'. Drop "
                f'--dest to file it that way, or pass --type photo --dest {dest} to file it '
                'as a photo.')
        raise ProcessError(
            f'--dest chooses a folder of your photo library, and {file_path.name} is being '
            'filed as a document (into the documents folder for its type), so drop --dest.')


def build_process_refile_parser() -> argparse.ArgumentParser:
    """The `fha process refile` parser, exposed for fha.py's early interception.

    `fha process` takes a positional FILE, so its parser would read 'refile' as
    a file path and choke on the S-id that follows. The dispatcher intercepts
    `fha process refile …` before argparse ever sees it and routes it here -
    the same mechanism `fha claim new` and `fha gedcom import` use
    (`fha.py::_intercept_process_refile`). `python tools/process.py refile …`
    reaches it through `_standalone_main`'s own leading-token check.
    """
    p = argparse.ArgumentParser(
        prog='fha process refile',
        description=_REFILE_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('source_id', metavar='s-id',
                   help='The source whose file is filed in the wrong root, e.g. s-2b3c4d5e6f')
    p.add_argument('--to', required=True, choices=('photos', 'documents'),
                   help='Which root the file belongs in')
    p.add_argument('--file', metavar='NAME', dest='file_name',
                   help='Which of the record\'s files to move, by name; needed '
                        'only when the record lists more than one')
    p.add_argument('--dest', metavar='SUBPATH',
                   help='Destination folder under the target root, e.g. "1880s" or '
                        '"Family/Hartley". With --to photos it defaults to the photo '
                        'library\'s filing folder (_from-archive, or fha.yaml\'s '
                        'photos_filing_folder:); with --to documents it defaults to the '
                        'source\'s own folder when it has one, otherwise documents/{type}/')
    p.add_argument('--type', metavar='TYPE', dest='new_type',
                   help='What kind of source this really is, e.g. census. Rewrites '
                        'source_type: and moves the record to sources/{type}/ in the '
                        'same transaction; the source\'s other documents move to '
                        'documents/{type}/ with it. Required with --to documents when the '
                        'record is still typed photo, because a scan leaving the photo '
                        'library is not a family photo any more')
    p.add_argument('--yes', action='store_true',
                   help='Skip the photo-catalog confirmation (--to documents)')
    p.add_argument('--dry-run', action='store_true', help='Preview without writing')
    p.add_argument('--root', metavar='PATH', help='Archive root')
    p.set_defaults(func=_cmd_refile)
    return p


@contextlib.contextmanager
def _root_as_typed(args: argparse.Namespace):
    """While this command runs, the commands it prints carry its `--root`."""
    global _TYPED_ROOT
    before, _TYPED_ROOT = _TYPED_ROOT, os.path.abspath(args.root) if args.root else None
    try:
        yield
    finally:
        _TYPED_ROOT = before


def _cmd_refile(args: argparse.Namespace) -> int:
    with _root_as_typed(args):
        return _refile(args)


def _refile(args: argparse.Namespace) -> int:
    """CLI wrapper for `process_refile`: root/config/working-copy gates + rendering.

    Exit codes (the refile contract, narrower than the main process command's):
    0 success or dry-run, 1 record-not-found or working-copy mode, 3 every
    refusal and any rolled-back failure. All exceptions are translated to plain
    text here - no traceback ever reaches the user.
    """
    archive_root = resolve_root_arg(args, command='fha process refile')
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    if is_working_copy(archive_root):
        print('fha process refile is not available in working-copy mode - '
              'the photo and document files are on the main machine. '
              'Run this command there.', file=sys.stderr)
        return EXIT_WARNINGS
    dry_run = bool(getattr(args, 'dry_run', False))
    report: dict = {}
    try:
        rc = process_refile(
            archive_root, fha_config, args.source_id,
            to=args.to,
            file_name=getattr(args, 'file_name', None),
            dest=getattr(args, 'dest', None),
            new_type=getattr(args, 'new_type', None),
            dry_run=dry_run,
            assume_yes=bool(getattr(args, 'yes', False)),
            report=report,
        )
    except (ProcessError, RuntimeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    except Exception as e:
        # Planning is read-only, so an unexpected failure here changed nothing;
        # the transactional block inside process_refile handles its own rollback.
        print(f'ERROR: refile hit an unexpected problem: {e}. '
              f'Run `{_fha("lint")}` to check the record, then re-run.', file=sys.stderr)
        return EXIT_FAILURE
    if report.get('refiled') and not dry_run:
        print_index_after_write(
            archive_root, 'fha process refile',
            reminder=f'Next: run `{_fha("index")}` so searches see the new location.')
    return rc


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'process',
        help='File a scan or photo and make its record',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_cmd_process)


def _cmd_process(args: argparse.Namespace) -> int:
    with _root_as_typed(args):
        return _process(args)


def _process(args: argparse.Namespace) -> int:
    """`fha process` on the command line: the intake flow, then the index
    catches up with whatever it filed (#658 write-through). A folder or a
    variation set files several sources and is caught up once, at the end;
    the path manifest finds what was written, moves included. `fha serve`
    calls `run_process` and does its own reindex."""
    _say_what_was_cut_short(args)
    if _filing_many(args):
        return process_batch(args)          # it updates the index itself, once
    if getattr(args, 'expect', None) is not None:
        print('ERROR: --expect is for the list of a preview of several files, and you named one. Leave it out. '
              'Nothing was changed.', file=sys.stderr)
        return EXIT_ERRORS
    rc = _run_process(args)
    if getattr(args, 'dry_run', False) or rc not in (EXIT_CLEAN, EXIT_WARNINGS):
        return rc
    archive_root = resolve_root_arg(args)
    if archive_root is not None and not is_working_copy(archive_root):
        print_index_after_write(archive_root, 'fha process')
    return rc


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('file', metavar='FILE', nargs='+',
                   help='Asset file to process (or the processed asset, with --more); '
                        'a folder triages its photos, or files a notes.md bundle as one source. '
                        'Name several files and bundle folders, or a pattern such as '
                        '"inbox/scans/*", to see one preview and file them all with one yes. '
                        'Put the names before the options')
    p.add_argument('--root', metavar='PATH', help='Archive root')
    p.add_argument('--type', metavar='TYPE', dest='source_type',
                   help=f'What kind of source this is, e.g. census (default: '
                        f'{_DEFAULT_DOCUMENT_TYPE}). Any type but photo files the '
                        'asset in the documents root whatever its extension, so a '
                        'scanned record supplied as a .jpg is filed as a record. A '
                        'file already in the photo library is never moved out of it: '
                        'the record is typed as asked and `fha process refile` is '
                        'named as the way to move the file')
    p.add_argument('--title', metavar='TITLE', help='Source title (also seeds the slug)')
    p.add_argument('--slug', metavar='SLUG', help='Explicit filename slug')
    p.add_argument('--date', metavar='DATE', dest='source_date',
                   help="Source date, e.g. 1880, 1880-06-15, or 'about 1880'")
    p.add_argument('--more', nargs=2, metavar=('FILE', 'ROLE'),
                   help='Attach FILE to an existing source as ROLE[:copy], e.g. back or '
                        'record:b. The source is named first, by its s-id or by one of '
                        'its files')
    p.add_argument('--dest', metavar='SUBPATH',
                   help='The folder of your photo library to file a photo into, '
                        'when filing it out of the inbox, e.g. '
                        '--dest "Cemetery Visit 2021". Without it the photo is '
                        'filed in the library\'s _from-archive folder (or the folder '
                        'fha.yaml\'s photos_filing_folder: names). Also applies to the '
                        'photos of a notes.md bundle folder')
    p.add_argument('--people', metavar='p-ids',
                   help='Comma-separated p-ids of the people in this photo, document or '
                        'notes.md bundle folder, e.g. "p-de957bcda1,p-ab3c8f0e12". They go '
                        'into the record\'s people: list, and into each photo as a keyword. '
                        'Use `fha photoindex tag-person` to tag photos already processed.')
    p.add_argument('--physical-location', metavar='HOLDER', dest='physical_location',
                   help='Who keeps the paper original of a scanned document, e.g. '
                        '"Aunt Ruth". It is recorded on the source with the current month as the date. '
                        'Without it you are asked when filing a scan '
                        '(press Enter to skip)')
    p.add_argument('--variants', choices=('one', 'separate'),
                   help='When the photo has variations beside it (a back, a second '
                        'print, a crop), process them as one source or as separate '
                        'sources without being asked: the answer to the '
                        '[one / separate / skip] question, for scripts and agents')
    p.add_argument('--yes', action='store_true',
                   help='With several files: file them without asking, after the preview. '
                        'One file is never asked about')
    p.add_argument('--expect', metavar='LIST',
                   help='With several files: file them only if everything is as it was in the preview you '
                        'looked at. If a file, its notes or where it goes is not the same, nothing is filed. '
                        'The preview of --dry-run ends with the command, with what to give here in it')
    p.add_argument('--dry-run', action='store_true', help='Preview without writing')


def run_process(args: argparse.Namespace) -> Result:
    """Structured entry point for `fha process`; returns a Result.

    `fha process` is an interactive intake flow - it prints its plan and prompts
    the human inline (the `_prompt`/variation-set seams), and the asset
    relocate/rename operations register their own undo callbacks and roll back on
    failure (e.g. `relocate_undo()` above). Per the structured-result contract,
    those prompts, their narration, and the rollback machinery stay exactly where
    they are (a deferred Phase-3 concern). This wraps the flow's exit code into a
    Result (Result == int, so callers/tests comparing against EXIT_* keep
    working); the per-file rename/undo detail is reported inline by the flow.

    `data` is {'status': 'working-copy'} on that one refusal, else
    {'source_id': str | None} - the S-id `_run_process` minted (or reused via
    a `fha serve`-only `args.source_id` override; see `_mint_one_source_id`)
    on the branch that actually ran, or None for a mode that mints nothing
    (--more, a folder/bundle, a real photo variation set - TOOLING §6's
    interactive one/separate/skip prompt, which `fha serve` cannot drive), and
    'looks_like': one entry for each capture that looks like a source held from
    another website (`_held_from_other_site`), usually none.
    """
    archive_root = resolve_root_arg(args)
    if archive_root is not None and is_working_copy(archive_root):
        # A working-copy refusal is a warning-level Result, not a failure: it
        # succeeded at the only thing it can do here (declining safely and
        # pointing at the main archive), so ok stays True and the exit is clean.
        # data.status='working-copy' is the machine discriminator for headless
        # callers that need to know nothing was filed (TOOLING §13d).
        return Result(
            ok=True,
            exit_code=EXIT_CLEAN,
            data={'status': 'working-copy'},
        ).add(
            'warning',
            'fha process is not available in working-copy mode - '
            'the photo and document files are on the main machine. '
            'Run this command there.',
        )
    exit_code = process_batch(args) if _filing_many(args) else _run_process(args)
    return Result(
        ok=(exit_code not in (EXIT_ERRORS, EXIT_FAILURE)), exit_code=exit_code,
        data={'source_id': getattr(args, 'result_source_id', None),
              'looks_like': getattr(args, 'result_looks_like', None) or []},
    )


def _say_why_not(e: ProcessError, args: argparse.Namespace, item: _BatchItem | None,
                 archive_root: Path, fha_config: dict) -> int:
    """Print why something was refused. A file that carries a lost id gets the
    command that files it by itself, with what he typed."""
    if isinstance(e, _NoSourceHasItsId):
        files = [item.path, *item.members] if item is not None else [e.path]
        path, folder = (_typed_path(at, fha_config, archive_root) if at is not None else None
                        for at in (e.path, e.folder))
        e = lost_source_words(e.sid, [path], folder=folder, command=_command_for(
            args, files, archive_root, fha_config, source_type=args.source_type or (
                None if folder else type_of_filed_document(path))))
    print(f'ERROR: {e}', file=sys.stderr)
    return EXIT_ERRORS


def _run_process(args: argparse.Namespace) -> int:
    if isinstance(args.file, list):
        args.file = args.file[0]            # one name; several go to `process_batch`
    # Set when this is one item of a batch: what the item is made of, and where
    # the engine's report goes.
    item: _BatchItem | None = getattr(args, 'batch_item', None)
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    # A malformed `inbox_triage_dirs:` is said once, plainly, and filing goes
    # on: the bad entries are simply not applied (#290).
    _, triage_warning = inbox_triage_dirs(fha_config)
    if triage_warning:
        print(f'WARNING: {triage_warning}', file=sys.stderr)
    # The same for `intake_defaults:` (#294): a bad rule is skipped, said once.
    for intake_warning in intake_default_rules(fha_config)[1]:
        print(f'WARNING: {intake_warning}', file=sys.stderr)

    if is_working_copy(archive_root):
        print(
            'fha process is not available in working-copy mode - '
            'the photo and document files are on the main machine. '
            'Run this command there.',
            file=sys.stderr,
        )
        return EXIT_CLEAN

    dry_run = bool(getattr(args, 'dry_run', False))

    # Resolve to an absolute path before any alias derivation: a relative path
    # run from inside an asset subdirectory (`cd documents/census && fha
    # process deed.pdf`) can't otherwise be related back to the resolved
    # documents/photos roots, and path_to_alias() would fall back to storing
    # the bare relative name instead of the real alias-form path. The lookup
    # is forgiving: a relative path that misses from here is retried under the
    # archive root, so the cheat-sheet spelling ("inbox/scan.jpg" typed from
    # the workshop folder) just works.
    try:
        file_path, path_error = _resolve_input_file(args.file, archive_root, fha_config=fha_config)
    except ProcessError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    if file_path is None and getattr(args, 'more', None):
        try:
            file_path = _moved_into_source_folder(args.file, archive_root, fha_config)
            if file_path is None and (file_path := _main_file_of_source(args.file, archive_root, fha_config)):
                args.join_source = args.file.strip()
        except ProcessError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_ERRORS
    if file_path is None:
        print(f'ERROR: {path_error}', file=sys.stderr)
        return EXIT_ERRORS
    if (photo := photo_of_exiftool_tmp(file_path)) is not None:
        print(f'ERROR: {leftover_words(photo, f" and file {photo.name}")}', file=sys.stderr)
        return EXIT_ERRORS
    more = getattr(args, 'more', None)
    if item is None and not more and (why := _filed_apart(args, archive_root, fha_config, file_path)):
        print(f'ERROR: {why} Nothing was changed.', file=sys.stderr)
        return EXIT_ERRORS
    if item is not None or dry_run or (file_path.is_dir() and not (file_path / 'notes.md').is_file()):
        return _file_this(args, item, archive_root, fha_config, file_path)    # (a folder in many parts)
    name, files = more[0] if more else args.file, []
    with contextlib.suppress(Exception):            # they are only for when this is cut short
        path = file_path if not more else _resolve_input_file(
            more[0], archive_root, require_file=True, fha_config=fha_config)[0]
        name = _typed_path(path, fha_config, archive_root)
        files = [path] if more else _filed_with(args, archive_root, fha_config, path)
    with one_part(name, 1, files) as not_put_back:
        rc = EXIT_FAILURE
        try:
            rc = _file_this(args, item, archive_root, fha_config, file_path)
        finally:
            if rc not in (EXIT_CLEAN, EXIT_WARNINGS) and not_put_back():
                print(_UNDO_FIRST, file=sys.stderr)
    return rc


def _file_this(args: argparse.Namespace, item: _BatchItem | None, archive_root: Path, fha_config: dict,
               file_path: Path) -> int:
    """File the one thing that was named, or preview it: a file, a folder, or
    with `--more` a file that joins a source."""
    dry_run = bool(getattr(args, 'dry_run', False))
    by_name = item is None or item.by_itself        # he named it, and not as one of many
    # Not a CLI flag (`_add_arguments` never registers it) - only `fha serve`'s
    # process.file verb sets it on the Namespace it builds by hand, threading
    # back an earlier dry-run's minted id so Apply commits exactly the source
    # previewed (see `_mint_one_source_id`). `mint_report` is the matching
    # output side: filled with the id actually used by whichever of the three
    # single-file branches below runs, then copied onto `args` just before
    # returning so `run_process` can read it into `Result.data` without
    # `_run_process` itself changing its plain-int return contract (two
    # existing tests call it directly and expect a bare int back).
    source_id_override = getattr(args, 'source_id', None)
    mint_report: dict = item.report if item is not None else {}
    # A title or slug of spaces is no title.
    args.title = (getattr(args, 'title', None) or '').strip() or None
    args.slug = (getattr(args, 'slug', None) or '').strip() or None
    source_date = getattr(args, 'source_date', None)
    normalized_source_date = normalize_date(source_date) if source_date else None
    if source_date and normalized_source_date is None:
        print(f'ERROR: {format_edtf_error(source_date, field="--date")}', file=sys.stderr)
        return EXIT_ERRORS
    source_date = normalized_source_date
    if source_date and args.more:
        print(
            'ERROR: --date sets the source date while processing a new source. '
            'With --more, edit the existing source record instead.',
            file=sys.stderr,
        )
        return EXIT_ERRORS

    # Validate --type once, before any file I/O and before any branch. It used
    # to be checked only inside the document branch, so an unknown --type on an
    # image was accepted in silence along with everything else the flag said
    # (#59); the vocabulary is the same one whatever the file turns out to be
    # (SPEC §14), so the check belongs here.
    source_type = getattr(args, 'source_type', None)
    if source_type is not None:
        source_type = str(source_type).strip().lower()
        if source_type not in SOURCE_TYPES:
            print(f'ERROR: {format_source_type_error(source_type, where="--type")}',
                  file=sys.stderr)
            return EXIT_ERRORS

    # Parse --people early so a bad P-id fails fast (before any file I/O).
    try:
        people = (_RUN.people if item is not None else
                  _parse_people_ids(getattr(args, 'people', None), archive_root))
    except ProcessError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS
    if people and args.more:
        print(
            'ERROR: --people is for new sources. With --more, use '
            f'`{_fha("photoindex tag-person")}` to add people to already-processed photos.',
            file=sys.stderr,
        )
        return EXIT_ERRORS

    # --physical-location answers the one question asked when a scanned
    # document is filed; it names the paper original of a NEW document.
    physical_location = str(getattr(args, 'physical_location', None) or '').strip() or None
    if physical_location and (args.more or file_path.is_dir()):
        print('ERROR: --physical-location records who keeps the original of one '
              'scanned document as it is filed. For a source that already exists, '
              'or a folder, add a `physical_location:` to the record by hand '
              '(holder: and as_of:).', file=sys.stderr)
        return EXIT_ERRORS

    variants = args.variants = getattr(args, 'variants', None)      # the workbench has no such option
    if variants and args.more:
        print('ERROR: --variants answers the "one source or separate?" question for '
              'a photo with variations beside it. With --more you are attaching one '
              'file to a source that already exists, so drop --variants.',
              file=sys.stderr)
        return EXIT_ERRORS

    # --dest names a folder of the photo library for a photo being filed out
    # of the inbox (#275). Checked here, before anything moves, with the
    # same containment rule `fha process refile --dest` uses.
    dest = args.dest = getattr(args, 'dest', None)
    photo_dest_dir: Path | None = None
    # Not a CLI flag: `fha serve`'s process.file verb sets it False, because
    # the workbench has no way to send --dest, so advice to add it would be a
    # dead end there (PR #287 review).
    offer_dest = bool(getattr(args, 'offer_dest', True)) and not args.more
    if dest is not None:
        if args.more:
            print('ERROR: --dest chooses the photo-library folder for a new photo. '
                  'With --more you are attaching a file to a source that already '
                  'exists, so drop --dest.', file=sys.stderr)
            return EXIT_ERRORS
        try:
            photo_dest_dir = _validate_dest_subpath(
                resolve_path(_PHOTO_DIR, fha_config, archive_root), dest, _PHOTO_DIR,
                fha_config, inbox_root=resolve_path('inbox', fha_config, archive_root))
        except ProcessError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_ERRORS

    # Folder modes (TOOLING §6): a folder holding a bare notes.md is a
    # source-stub bundle that dissolves into one source; any other folder is a
    # triage target whose unprocessed photos are ranked and offered for
    # selection. --more attaches a single file, so it does not pair with a folder.
    if file_path.is_dir():
        if args.more:
            print('ERROR: --more attaches a single file, not a folder.', file=sys.stderr)
            return EXIT_ERRORS
        try:
            if (file_path / 'notes.md').is_file():
                rc = process_bundle(
                    archive_root, fha_config, file_path,
                    source_date=source_date, dry_run=dry_run,
                    source_type=source_type, title=args.title, slug=args.slug,
                    photo_dest_dir=photo_dest_dir, offer_dest=offer_dest, people=people,
                    source_id=source_id_override, report=mint_report, make_again=by_name,
                    shown_joins=getattr(args, 'shown_joins', None),
                )
                if rc == EXIT_CLEAN and mint_report.get('looks_like'):
                    args.result_looks_like = [mint_report['looks_like']]
                return rc
            if people:
                raise ProcessError(
                    f'{file_path.name} is a folder of separate photos, and --people would name the '
                    'same people in every one. File the photos they are in by name, with --people, '
                    f'or tag them afterwards with `{_fha("photoindex tag-person")}`.')
            refusal = _triage_folder_refusal(
                args, archive_root, fha_config, file_path, source_type=source_type)
            if refusal is not None:
                print(f'ERROR: {refusal}', file=sys.stderr)
                return EXIT_ERRORS
            return process_folder(
                archive_root, fha_config, file_path,
                source_date=source_date, dry_run=dry_run,
                source_type=source_type, variants=variants,
            )
        except ProcessError as e:
            return _say_why_not(e, args, item, archive_root, fha_config)
        except RuntimeError as e:
            print(f'ERROR: {e}', file=sys.stderr)
            return EXIT_FAILURE

    if not file_path.is_file():
        print(f'ERROR: not a regular file: {args.file}', file=sys.stderr)
        return EXIT_ERRORS

    sidecar_path: Path | None = None
    try:
        if _is_sidecar_path(file_path):
            companion = _companion_for_sidecar(file_path)
            if companion is None:
                if args.more:
                    print('ERROR: --more attaches a file to a record with an asset; '
                          'a pointer-only source has none.', file=sys.stderr)
                    return EXIT_ERRORS
                if dest is not None:
                    print(f'ERROR: --dest chooses the photo-library folder for a photo, and '
                          f'{file_path.name} files no photo - it records a source whose file '
                          'is kept elsewhere - so drop --dest. Nothing was changed.',
                          file=sys.stderr)
                    return EXIT_ERRORS
                rc = process_pointer_only(
                    archive_root, fha_config, file_path,
                    source_type=source_type, slug=args.slug, title=args.title,
                    source_date=source_date, dry_run=dry_run,
                    source_id=source_id_override, report=mint_report, people=people,
                )
                args.result_source_id = mint_report.get('source_id')
                return rc
            sidecar_path = file_path
            file_path = companion
        else:
            sidecar_path = _find_sidecar(file_path)
        pre_move_path = file_path
        # Resolve --type/the sidecar hint to the SAME effective classification
        # _relocate_from_inbox would derive internally, and pass it explicitly
        # rather than let the primary and (below) any back-sibling relocation
        # each re-derive their own answer. Before this, a back sibling's
        # relocation call had no sidecar to hint from (a back scan carries no
        # sidecar of its own) and fell back to the raw --type (often None),
        # so a sidecar-hinted document primary (e.g. `census.jpg` + a stub
        # saying `source_type: census`) could route to documents/ while its
        # `-back` sibling, seeing no hint, routed to photos/ instead - two
        # different roots for one physical item (#113 follow-up).
        rule_used = None
        if (source_type is None and not args.more
                and _sidecar_hinted_source_type(sidecar_path) is None):
            # The archive's standing rule for this inbox folder (#294),
            # treated exactly as --type from here on.
            source_type = _intake_default_type(file_path, fha_config, archive_root,
                                               dry_run=dry_run)
            if source_type is not None:
                rule_used = _intake_default(file_path, fha_config, archive_root)[1]
        relocate_type = source_type or _sidecar_hinted_source_type(sidecar_path)
        if dest is not None:
            _refuse_dest_for(archive_root, fha_config, file_path, relocate_type, dest,
                             rule=rule_used)
        listing: dict = {}
        if not args.more:
            photo = classify_asset(file_path, fha_config, archive_root, source_type=relocate_type) == 'photo'
            back = None if photo else _find_back_sibling(file_path, relocate_type)
            near = _photo_variation_siblings(file_path) if photo else [back] if back else []
            listing = (_say_he_has_it(args, file_path, back, near, archive_root, fha_config) if item is None else
                       _listing_where_they_lie(archive_root, fha_config, [file_path, *near]))
            if why := _why_on_record(archive_root, fha_config, [file_path], listing):
                raise ProcessError(why)
        with_dest = functools.partial(
            _into_another_folder, args, pre_move_path, item, archive_root, fha_config) if offer_dest else None
        file_path, sidecar_path, relocate_undo = _relocate_from_inbox(
            archive_root, fha_config, file_path, sidecar_path,
            source_type=relocate_type, dry_run=dry_run,
            photo_dest_dir=photo_dest_dir, with_dest=with_dest,
        )
    except ProcessError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_ERRORS

    # A dry-run relocation is virtual: nothing moved, and file_path now names a
    # destination that does not exist yet. Every preview read below (embedded
    # keywords, sidecar hints, variation grouping) must therefore target the
    # file's real pre-move location, or the preview describes a different plan
    # than the live run executes. real_path stays None on a live relocation
    # (the bytes really are at file_path now) and when no relocation happened.
    real_path = pre_move_path if dry_run and file_path != pre_move_path else None
    original_name = _name_before_filing(pre_move_path, file_path)

    # An unambiguous `-back`/`_back` sibling (#113) may still be sitting
    # wherever the PRIMARY itself was found - its own inbox folder, if that is
    # where it came from - so it needs the identical inbox-relocation dance
    # the primary just got, run here rather than inside process_document,
    # which has no way to know the primary's pre-move location once it has
    # already been relocated. Set (and undone) alongside relocate_undo below;
    # stays None whenever nothing is found (the common case, and every path
    # other than a plain single document).
    back_relocate_undo = None
    back_sibling = None
    # The rest of a variation set filed as one item of a batch, each moved out
    # of the inbox as the main photo was.
    member_undos: list[_InboxRelocation | None] = []

    def put_back() -> None:
        for undo in (relocate_undo, back_relocate_undo, *member_undos):
            if undo is not None:
                undo()

    # The relocation above runs before process_document/process_photo's own
    # validation (e.g. dna's documents/dna/ requirement) and transactions, so
    # any non-clean outcome below - refusal or rollback alike - must undo the
    # move too, or a failed command would still leave the asset filed out of
    # the inbox.
    try:
        if args.more:
            # Same forgiving lookup as the FILE positional, narrowed to regular
            # files - --more attaches exactly one file to an existing source.
            more_file, more_error = _resolve_input_file(
                args.more[0], archive_root, require_file=True, what='--more file', fha_config=fha_config)
            role_spec = args.more[1]
            if more_file is None:
                print(f'ERROR: {more_error}', file=sys.stderr)
                rc = EXIT_ERRORS
            else:
                role, _, copy = role_spec.partition(':')
                role = role.strip() or 'attachment'
                copy = copy.strip() or None
                rc = attach_more(archive_root, fha_config, file_path, more_file,
                                  role, copy, dry_run=dry_run, real_path=real_path,
                                  source_type=source_type, source_id=getattr(args, 'join_source', None))
        else:
            kind = classify_asset(file_path, fha_config, archive_root,
                                  source_type=source_type)
            if kind == 'photo' and _is_known_non_image(file_path):
                # A note or a PDF saved into the photo library: classify
                # calls it a photo because of where it sits, but it cannot
                # take a photo keyword, and fha never moves a file out of
                # the library itself.
                raise ProcessError(_outside_roots_message(
                    file_path, archive_root, fha_config,
                    root=resolve_path('documents', fha_config, archive_root),
                    root_label='documents root', doing='processing'))
            if kind == 'photo' and physical_location:
                raise ProcessError(
                    f'--physical-location is for a scanned document, and '
                    f'{file_path.name} is being filed as a photo. Drop the flag, or '
                    'pass --type with the kind of record it is to file it as a document.')
            if kind == 'photo':
                # Tier-1 variation detection: a single photo may have
                # front/back/crop/copy siblings sitting beside it.
                # _process_variation_set processes a lone photo straight
                # through and only prompts when the directory actually holds
                # a sibling set. On a dry-run relocation the scan runs over
                # the destination directory (the same one live would scan
                # after moving) and file_path stands in for the moved file.
                siblings = _photo_variation_siblings(file_path)
                real_paths = {file_path: real_path} if real_path is not None else {}
                original_names = {file_path: original_name} if original_name else {}
                alone = len(siblings) == 1
                if variants == 'separate' and (item is not None or file_path != pre_move_path):
                    siblings = [file_path]      # out of the inbox each photo of a set is filed by its own name
                # The others lie in his library, so a record may list one of them.
                others = [p for p in siblings if p != file_path]
                listing |= _listing_where_they_lie(archive_root, fha_config, [
                    p for p in others if _listed_as(archive_root, fha_config, p) not in listing])
                if why := _why_on_record(archive_root, fha_config, [*others, file_path], listing):
                    raise ProcessError(why)
                empty_notes: list[Path] = []    # of the others in the set, which say nothing (`_batch_items`)
                if item is not None:
                    # A batch never stops to ask: without his word the set waits.
                    if variants is None and len(siblings) > 1:
                        raise ProcessError(_variants_question(
                            args, siblings, [item.path], archive_root, fha_config))
                    # Read first: the notes leave the inbox with their photo.
                    names_before = {member: _attached_original_name(member, member) for member in item.members}
                    for member in item.members:
                        at, notes, undo = _relocate_from_inbox(
                            archive_root, fha_config, member, _find_sidecar(member),
                            source_type=relocate_type, dry_run=dry_run,
                            photo_dest_dir=photo_dest_dir, with_dest=with_dest)
                        member_undos.append(undo)
                        if notes is not None:
                            empty_notes.append(notes)
                        if at not in siblings:
                            siblings.append(at)
                        if dry_run and at != member:
                            real_paths[at] = member
                        if before := names_before[member] or _name_before_filing(member, at):
                            original_names[at] = before
                left = [p.name for p in _photo_variation_siblings(pre_move_path) if p != pre_move_path] if (
                    variants and item is None and file_path != pre_move_path) else []
                if left:
                    print(f'Note: this is {pre_move_path.name} alone. {" and ".join(left)} beside it in the inbox '
                          f'{"was" if len(left) == 1 else "were"} not filed with it.')
                elif variants and alone and len(siblings) == 1:
                    print(f'Note: --variants {variants} has nothing to decide - no '
                          f'variations were found beside {file_path.name}, so it is '
                          'processed on its own.')
                rc = _process_variation_set(
                    archive_root, fha_config, siblings,
                    slug=args.slug, title=args.title, source_date=source_date,
                    dry_run=dry_run, source_type=source_type, people=people or None,
                    real_paths=real_paths or None,
                    source_id=source_id_override, report=mint_report,
                    variants=variants,
                    original_names=original_names or None, make_again=by_name,
                    empty_notes=empty_notes,
                )
            else:
                if variants and item is None:
                    print(f'ERROR: --variants is for photos with variations beside them. '
                          f'{file_path.name} is being filed as a document, whose back '
                          'scan (if any) is attached automatically - drop --variants.',
                          file=sys.stderr)
                    rc = EXIT_ERRORS
                else:
                    back_src = _find_back_sibling(pre_move_path, relocate_type)
                    back_original_name = back_notes = None
                    if back_src is not None:
                        _refuse_listed_back(archive_root, fha_config, pre_move_path, back_src, listing)
                        on_disk = real_path or file_path
                        lost = _id_to_file_again(
                            archive_root, fha_config, on_disk, _filename_has_source_id(on_disk)
                            or _document_source_keyword(on_disk), by_name)
                        _refuse_if_document_belongs_elsewhere(back_src, lost, role='the back scan beside it')
                        # Same resolved classification as the primary's own
                        # relocation just above (relocate_type, not the raw
                        # --type) - see that call's comment. Without this the
                        # back lost the primary's hint and could land in the
                        # wrong root (#1 above). The notes `fha capture` wrote
                        # beside a bare scan leave the inbox with it, so what
                        # they say it was saved as is read first.
                        back_original_name = _attached_original_name(
                            back_src, back_src.with_name(jpeg_filing_name(back_src)))
                        back_sibling, back_notes, back_relocate_undo = _relocate_from_inbox(
                            archive_root, fha_config, back_src, _find_sidecar(back_src),
                            source_type=relocate_type, dry_run=dry_run, kind='document',
                        )
                    rc = process_document(
                        archive_root, fha_config, file_path,
                        source_type=source_type or _DEFAULT_DOCUMENT_TYPE,
                        slug=args.slug, title=args.title,
                        source_date=source_date, dry_run=dry_run,
                        real_path=real_path,
                        source_id=source_id_override, report=mint_report,
                        back_sibling=back_sibling, back_notes=back_notes, look_for_back=False,
                        physical_location=physical_location,
                        ask_physical_location=(physical_location is None and item is None
                                               and _stdin_is_interactive()),
                        original_name=original_name, back_original_name=back_original_name,
                        people=people, make_again=by_name, listing=listing,
                    )
        if rc != EXIT_CLEAN:
            put_back()
        if rc == EXIT_CLEAN and mint_report.get('skipped') and relocate_undo is not None:
            # "skip" at the variation prompt filed nothing: the photo goes back
            # where it came from, rather than sitting in the library with no
            # record while its original waits in inbox/processed/.
            relocate_undo()
            print(f'Put {pre_move_path.name} back in the inbox - nothing was filed.')
        elif rc == EXIT_CLEAN:
            # Only now, once nothing below can refuse: a refused run put the
            # file back in the inbox, and the line saying it was kept must not
            # be its last word (#277).
            _report_relocations(relocate_undo, back_relocate_undo)
        args.result_source_id = mint_report.get('source_id')
        if rc == EXIT_CLEAN and mint_report.get('looks_like'):
            args.result_looks_like = [mint_report['looks_like']]
        return rc
    except ProcessError as e:
        put_back()
        return _say_why_not(e, args, item, archive_root, fha_config)
    except RuntimeError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        put_back()
        return EXIT_FAILURE
    except Exception:
        # Nothing planned for: the file still goes back to the inbox first.
        put_back()
        raise


# ── Standalone ────────────────────────────────────────────────────────────────

def _standalone_main(argv: list[str] | None = None) -> int:
    argv = list(argv) if argv is not None else sys.argv[1:]
    # 'refile' leads its own subcommand (the S-id follows it), so a leading
    # token check is enough here; the full flag-tolerant routing for
    # `fha process [--root …] refile …` lives in fha.py's interceptor.
    if argv and argv[0] == 'refile':
        args = build_process_refile_parser().parse_args(argv[1:])
        return _cmd_refile(args)
    parser = argparse.ArgumentParser(
        prog='fha process',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(parser)
    args = parser.parse_args(argv)
    return _cmd_process(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
