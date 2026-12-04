#!/usr/bin/env python3
"""
site.py - fha site: the static-HTML family explorer (TOOLING §12).

  fha site [--out PATH] [--standalone | --linked] [--dry-run] [--root PATH]

ARCHITECTURE OVERVIEW
----------------------
`fha site` renders the whole archive as a browsable, fully-relative-link
website that opens straight from `file://` - no server, no CDN, no JS
framework. It is a *snapshot*, not a live view: structured data is read from
`.cache/index.sqlite` (so the site is exactly as fresh as the last
`fha index`), prose (biography, Stories) is read from the curated person
`.md` file, the citation text is read from the source `.md` frontmatter
(the index does not carry it), and the photo strip is read from
`.cache/photos.sqlite` when present. Prose still inside `<!-- AI-DRAFT … -->`
markers is not yet content (AGENTS.md: it stays there "until the human
accepts it" via `fha confirm draft`), so both build modes exclude it - and a
DAMAGED marker (e.g. a missing `-->`) withholds that person's Biography and
Stories entirely, with a warning naming the file: when draft can no longer be
told from accepted prose, publishing nothing is the only safe rendering.

Two build modes, one generator:
  - `--standalone` (default): the safe-to-share snapshot. Living/unknown
    persons - and `restricted` persons (any value, SPEC §21) - get no page and
    render as "Living Person"; restricted, DNA, and `rights.publication_ok:
    false` sources get no page and render as "Restricted - not included in this
    publication"; a single `restricted` claim is withheld even when its source
    publishes; a restricted name (a deadname) resolves internally but redacts to
    the person's unrestricted display name (SPEC §18); image assets become
    web-optimized, EXIF-stripped derivatives copied into `site/media/` so the
    snapshot depends on nothing outside itself.
  - `--linked`: a fast *local* developer preview. Real archive paths (no
    copies), no redaction guarantees. Never hand this folder to anyone.

This file ships the whole publication suite (TOOLING §12): foundations (query
layer, Jinja2, source page), the curated person page, place and
discoveries pages, the home page (surname A-Z + discoveries teaser, and the
standalone link/page symmetry enforced by the page-set design below),
interactive trees ( - a vendored, dependency-free renderer fed the neutral tree
JSON through a single adapter seam), and #115 (home page redesign: the home
page's centrepiece is now a marriage-aware ancestor pedigree - the same static
SVG engine the person page already used, scaled to a configurable depth and
re-seeded per build mode - not the interactive descendant explorer, which
moved to a per-person opt-in link; see `_SiteBuilder._build_home_pedigree`).

Two optional panels, both off unless fha.yaml `site:` turns them on: a
completeness ring on each curated person page (`completeness_rings`, drawn by
`_lib.completeness_ring_svg` from `_lib.person_completeness`) and "This month
in the family" on the home page (`calendar`, from
`_lib.family_calendar_events`). Both pass through this file's own privacy
rules, not the engines' flags alone. The workbench (`fha serve`, the owner's
private view) always shows the ring, with a pointer under each gap to what
would fill it, and puts "This week in the family" on its home page in place
of the month panel (`_lib.family_calendar_week`, the week `fha report`
shows, living relatives included).

Note what the page-set design is and is not. It guarantees that this site
never LINKS to a page it did not build; it does not check whether a page
SHOULD have been built, and there is no separate audit pass that does. So
every input to the page-set decision has to be right on its own, and the ones
read from disk (`_load_restriction_markers`) fail closed: a person or source
record this build could not read is treated as restricted and withheld, with a
warning naming the file. A missing privacy marker is indistinguishable from no
privacy marker, and only one of those two readings is safe to publish.

WHY A LIBRARY FUNCTION (`run_site`): mirrors packet/report - a testable
`run_site(archive_root, out_dir, ...) -> dict` core, with a thin CLI handler
that turns the result into exit codes and stdout. Tests drive `run_site`
against a synthetic index without touching the real archive.

REDACTION IS COMPUTED ONCE, UP FRONT. `_SiteBuilder` decides the set of
person/source/place pages that will exist *before* rendering any page, so every
token-swap and every cross-link consults the same authoritative set: a page
is linked iff it is in that set. A page that isn't generated is never linked
to (the link/page symmetry rule, enforced here from the start).

DEPENDENCIES. Jinja2 (templates) is required. Pillow (PIL) is *optional*:
standalone image derivatives use it when present; when absent, standalone
simply omits images with a plain note rather than copying originals (which
would leak the EXIF the snapshot is meant to strip). `--linked` never needs
PIL.

CODE MAP
--------
  Prose / HTML
    _escape                    - html.escape shorthand
    (strip_unaccepted_drafts   - drop `<!-- AI-DRAFT … -->` prose + AI markers,
                                 fail-closed on damaged markers - lives in _lib)
    _safe_link_href            - markdown-link scheme allowlist (stored-XSS guard)
    _prose_to_html             - minimal stdlib markdown→HTML (no md library)
    _inline_html               - inline pass: links, [ID] tokens, **bold**;
                                 also where `_scrub_internal_encoding` runs
                                 (per literal span, after links are matched)
    _rendered_boundary_char    - the real first visible character of a
                                 construct's OWN rendered HTML, not its
                                 pre-render label - `_inline_html`'s spacing
                                 decisions read this, not a guess
    _scrub_internal_encoding   - drop a bare (C-xxxx) parenthetical / translate
                                 a [..YYYY] "before" bracket (or a two-sided
                                 [..YYYY]/YYYY interval) or a standalone
                                 [YYYY..] "after" bracket / redact a bare
                                 [PSCLHE]-xxxxxxxxxx citation id (`_BARE_ID_RE`,
                                 a defense-in-depth backstop for a citation
                                 that leaked past `_INLINE_RE` unmatched) in
                                 free-text claim values, wherever one reaches
                                 a reader-facing page (prose, timeline,
                                 source/place claims tables, person summary
                                 vitals)
    _extract_section           - pull one `## Heading` section body from a record
    _question_block_body       - a '## Q:' block's body, heading dropped, cut
                                 before the next heading of any kind (#117)

  Dates
    _decade_header             - EDTF date → "1880s" decade label (timeline grouping)

  Places
    _place_leading_component   - a place label's text before its first top-level
                                 comma (parentheticals stripped first) - "Millbrook"
                                 out of "Millbrook, Dutchess County, New York"
    _place_leading_parts       - the leading component split on "and" into its
                                 coordinate names ("Trinidad and Tobago" ->
                                 ["Trinidad", "Tobago"]), or the component itself
                                 when it names one place, not a compound
    _match_place_words         - whole-word, loose-punctuation search for one
                                 label's words in a sentence; span or None
    _match_coordinated_place_parts - like `_match_place_words`, but for >= 2
                                 coordinate parts: requires them to appear in
                                 order as ONE "part1 ... and ... part2" mention
                                 (parenthetical elaboration allowed around the
                                 "and"), not just anywhere independently (#127
                                 reopened, finding 2 follow-up)
    _place_mention_span        - where a claim's own sentence already names its
                                 place (so the timeline prints it once, linked)
    _place_trailing_remainder  - the label's droppable qualifier ("Dutchess
                                 County, New York") to print as a sentence
                                 continuation when the place has no linkable
                                 page - the fuller name would otherwise vanish
                                 with no link to recover it (#127 reopened,
                                 finding 1 follow-up)

  Image derivatives
    _PIL_AVAILABLE             - is Pillow importable?
    _picture_bytes             - the one recipe: resized, EXIF-stripped bytes
    _make_derivative           - write that copy to media/, in this process (standalone)
    _picture_job               - a worker's job: the same bytes, made in another
                                 process (#239), reached via _lib.site_picture_job
    _auto_picture_workers,     - how many workers: processors, free memory, and
    _picture_workers_setting     fha.yaml `site.picture_workers` (1 = one at a time)
    _site_switch               - an on/off fha.yaml `site:` setting (the two
                                 optional panels, off unless it says yes; search,
                                 on unless it says no)
    _site_contact_email        - fha.yaml `site: contact_email`: the address behind
                                 each person page's "Tell me what you know" link
    _PicturePool               - the worker processes: start lazily, fall back to
                                 in-process if they cannot run, stop on Ctrl+C
    _DerivativeCache           - saved copies of those derivatives in
                                 .cache/site-derivatives/, reused by the next
                                 build while the original is unchanged, keyed by
                                 its fha.yaml root + path inside it (a moved
                                 drive still matches, #240); also `.failed`
                                 notes for scans that could not be made
    _real_path                 - one spelling per file (links, drive mappings,
                                 Windows letter case) for those keys
    _warn_as_raised_at         - replay a worker's warning through the raising
                                 module's registry (shown once, as one at a time)

  Static charts (person page + home page, #115)
    _render_fan_svg            - radial ancestor fan, self-contained SVG
    _fan_rings, _fan_fit_arc,  - the fan's rings (curved or radial by arc
    _fan_fit_radial              length) and each label's lines and size
    _chart_year                - the year a chart prints for a date
    _ancestor_branch           - Ahnentafel slot → paternal(1)/maternal(2) line
    _render_pedigree_svg       - horizontal family chart: siblings/children -
                                 subject/spouse(s) - N ancestor generations,
                                 self-contained SVG (person page: 2 generations,
                                 no siblings; home page, #115: configurable
                                 depth, siblings, branch coloring, axis label)

  Photo-catalog keys
    _live_alias                - the real path under a reconcile 'MISSING:' key
    _is_missing_key            - is this catalog key a photo that is not on disk?
    _under_ignored_path        - does a photos-root path fall under photos_ignore:?
    _under_ignored_dir         - the same, for an absolute folder (sifts the
                                 unreadable list before it can spoil a count)

  Paths / hrefs
    _rel_href                  - relative href from a page dir to a target file
    _page_filename             - id → 'p-xxx.html' / 's-xxx.html'
    _json_for_script           - JSON serialized safe for inline <script> embedding
    _journey_when              - a family-map stop's year and sort key: the middle of its date
    _journey_years             - the map's year slider ends, from the stops
    _journey_note              - the map's "Not on the lines: ..." sentence

  Site search (the spelling rule; the builder's search methods are below)
    _search_fold: text -> search words (accents, old spellings, doubled
        letters); the browser runs the same steps
    _search_fold_table: that rule as data for vendor/fha-search.js
    _search_tokens, _search_year: one entry's `t` words; a date's year
    _search_data_js: `window.FHA_SEARCH = ...;`, sorted, script-safe

  Index pages (the builder's index methods are below)
    _href_id, _index_plain, _index_count_text, _source_type_label: a link's
        id, the sort key and count line fha-index.js matches, a type's label

  Source pages (census answers, SPEC §14)
    _census_fields             - one census year's data file (tools/census_fields/):
                                 each heading's group, code meanings and the claim
                                 types it supports
    _census_heading_key, _census_code_key, _census_name_column: matching helpers
    _reliability_words         - "Original record, firsthand information"
    _role_words                - a person's part in a record in plain words
    _source_card_line          - the line under a record in the Sources index

  Interactive tree (per-person since #115) + shared chart redaction
    _apex_ancestor             - #115: repurposed from "deepest ancestor of
                                 root_person" (the old home-tree seed) to the
                                 home pedigree's redaction-safe hub walk -
                                 closest non-living/non-redacted ancestor
    _build_tree_data           - BFS relationships → neutral tree JSON + url + redaction
    _tree_node, _person_vitals - one redacted node; its birth/death labels
                                 (scoped to the person's OWN vitals, #126)
    _chart_entry               - one redacted {name,url,dates} node; shared by the
                                 Ahnentafel walk and the family-wings walk below
    _tree_card_kind            - shared site: 'shown', 'private' (living adult)
                                 or 'omit' for one person in a tree
    _build_ahnentafel          - parent-edge walk → Ahnentafel map (fan + pedigree),
                                 already generation-agnostic (unchanged by #115)
    _build_family_wings        - spouse/child edges → pedigree's family-chart
                                 columns; `include_siblings` (#115) adds a third
                                 list for the home pedigree hub only
    _hub_siblings              - #115: the home pedigree hub's own siblings -
                                 everyone else sharing one of its recorded parents
    _make_tree_ctx             - build a tree, write data/tree_*.json, return template ctx
    _copy_vendor               - copy the vendored renderer/adapter into the site

  Builder
    _SiteBuilder               - holds conn, mode, maps, page sets, jinja env
      .prepare                 - load persons/sources, decide which pages exist
      ._decide_places          - ask `_lib.restricted_places` which places a shared
                                 build holds back (SPEC §15); the linked preview
                                 asks a shared twin (`_public_twin`) and marks them
      ._public_place           - a restricted place walked up to the first public one
      ._shared_place           - a claim's place as a shared build names it: a
                                 restricted one as its nearest public parent
      ._load_open_questions    - index open '## Q:' blocks by referenced person
                                 id (#117; linked-or-workbench, see build_person_page)
      ._claim_is_own_vital     - is this vital claim a record OF this person,
                                 or of a relative it also names? (roles:, #126)
      ._person_summary         - the Born/Died/Married infobox, own vitals only
      ._completeness_context   - site.completeness_rings: the completeness
                                 engine's index read, once per build, with the
                                 claims a shared build withholds set aside
      ._claim_is_private       - restricted claim or hard-restricted source,
                                 status aside (the completeness context)
      ._person_completeness    - one person page's ring + legend, or None for
                                 anyone the site withholds (every build); in
                                 the workbench, what would fill each gap
      ._person_open_questions  - this person's open questions, rendered
      .render_token            - one [ID] token → HTML (link / redaction / mark)
      ._derive                 - a media/ web picture: the saved copy when the
                                 original is unchanged, else made fresh (and saved)
                                 - by a worker when there are workers (#239)
      ._land_picture           - write a worker's picture into media/ and the cache,
                                 in hand-over order; a failure asks for a serial rebuild
      .build_source_page       - source page: scan viewer, key facts, citation,
                                 household, claims, transcription, notes, files
      ._source_household       - a census household's table and every answer,
                                 withheld people's rows left out without a trace
      ._source_texts           - the transcription and translation a page may print
      ._kin_line               - "Thomas Hartley's granddaughter", or ''
      ._claim_mark             - a claim against the person's page: agrees, says
                                 less, or conflicts (fha compare's rule)
      ._source_people_named    - "People named": part in the record and tie
      ._related_sources        - same event, same head of household
      .build_person_page       - person page; also builds `family_tree`
                                 (#115: the interactive explorer, demoted here
                                 as a per-person opt-in link)
      ._home_pedigree_depth    - #115: site.home_pedigree_generations, clamped
      ._build_home_pedigree    - #115: resolve the redaction-safe hub, build
                                 and render the home page's ancestor pedigree
      .build_index_page        - home page: surname index, discoveries teaser,
                                 sources/places nav, and the home pedigree (#115)
      ._family_calendar        - site.calendar: every month's events for the
                                 home page's "This month in the family"
      ._calendar_event_is_shown - the site's own privacy rules, per event
      ._calendar_event_entry   - one calendar line, people linked
      .build_wall_calendar_page - site.calendar: calendar.html, the whole year
          as a wall calendar, a small face beside each name
      ._workbench_week         - workbench only: "This week in the family",
                                 the next seven days, everyone named
      ._vitals_cached: `_person_vitals`, once per person per build
      ._public_other_names: the other names a person can be searched by
      ._search_entries: what the search box can find (published pages
          only, behind the site's gates and the shared export reader)
      .build_search_page: data/search-data.js and search.html
      ._kin_words: how a person is related to the home person, once each
      ._maiden_form / ._distinguishing_line: "Edith Louise (Hartley)
          Bradford" and the line that tells two of one name apart
      ._link_sources: the people and places each record is listed under
      .build_people_index / .build_sources_index / .build_events_index /
          .build_places_index (._place_parent, ._place_tree): people.html,
          sources.html + data/sources-data.js, events.html, places.html, the
          indexes for archives of thousands (TOOLING §12, "Indexes")
      ._graves / .build_graves_page: graves.html, every family grave by
          burial place with map and directions links
      ._map_data / .build_map_page: map.html, a pin at each place with a
          map position where the records put family, drawn offline by
          vendor/fha-map.js over the vendored world outline
      ._whats_new / .build_whats_new_page: whats-new.html (site.whats_new),
          what was accepted each month, shown facts only
      ._surname_groups / .build_surname_pages: surnames/*.html, one page per
          family name the build shows a person for
      ._map_traveller / ._map_journeys / ._map_life: each dead person's
          journey on the map, stop by stop in date order
      ._photo_strip_keep: which photos any automatic surface shows, one per
          physical photo (._group_may_ship, ._group_withheld,
          ._group_related_redacted, ._group_face_names_redacted)
      ._photo_page_groups / .build_photo_page: photos/photo-*.html, one
          page per photo with a home: versions, face boxes (._photo_faces),
          people, evidence, the back, details, where it appears
      ._page_count: the page count `run` and --dry-run both report
      .run                     - orchestrate: prepare, build all pages, write

  Core / CLI
    _site_payload              - build (and, if a worker's picture failed, build
                                 again one picture at a time), return the result dict
    run_site                   - library entry point
    _unowned_output_reason     - refuse a non-empty --out fha site didn't create
    _cmd_site, register, _standalone_main
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import html
import io
import json
import math
import os
import posixpath
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unicodedata
import warnings
from collections import deque
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote as _urlquote

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    site_photo_settings, is_publish_keyword, related_keyword_target,
    anchor_seconds,
    _chart_year, _chart_bare_year,
    claim_date_order_sql,
    place_hierarchy_at,
    place_tie_years,   # a claim's years at a place, as the place page shows them
    _place_country,
    census_country_key,
    COMPLETENESS_CHECK_LABELS,
    COMPLETENESS_STATE_WORDS,
    completeness_context,
    completeness_public_phrase,
    completeness_ring_svg,
    calendar_years_ago_phrase,
    family_calendar_events,
    family_calendar_week,
    family_calendar_year,
    wall_month_html,
    person_completeness,
    PARKED_CLAIM_SQL,
    CLAIM_UNWORDED,
    CLAIM_WITHHELD,
    EventPrivacyRules,
    PublicEvent,
    LIVING_PERSON_LABEL,
    RESTRICTED_PERSON_LABEL,
    event_privacy_rules,
    public_events,
    read_events,
    unlink_event_links,
    claim_people_verdict,
    PLACE_DERIVED,
    PlaceRestriction,
    SharedPlaceNames,
    place_restriction_words,
    restricted_places,
    PLACE_PAGE_PUBLISHED_SECTIONS,
    place_page_path,
    prose_person_anonymizer,
    public_prose_sections,
    prose_section,
    read_household,
    place_page_orphan_region_ends,
    claim_subjects,
    claim_role_pairs,
    claim_place_parts,
    place_within_chain,
    roles_by_person,
    same_fact_records_disagree,
    spouse_parties,
    SOURCE_TYPES,
    apply_private_fence,
    withhold_private_and_drafts,
    ASSET_ROOT_ALIASES,
    bracket_given_name,
    claim_is_own_vital,
    VITAL_SUBJECT_ROLES,
    age_between,
    parse_frontmatter_strict,
    age_phrase,
    family_life_events,
    own_line_age_text,
    repeats_family_event,
    kin_graph,
    edtf_bounds, edtf_bounds_strict,
    is_placeholder_name,
    person_surname,
    place_note_slug,
    research_search_links,
    research_search_terms,
    vital_pick_key,
    configure_utf8_stdout,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    extract_bare_ids,
    family_key,
    family_keys,
    build_ahnentafel_map,
    FhaConfigError,
    place_history_context, place_history_phrase, place_visits_from_rows, insert_context_rows,
    fmt_id_display,
    contribution_mailto,
    kin_graph,
    kin_relationship,
    person_life_dates,
    resolve_root_generation,
    root_generation_seed_position,
    humanize_edtf as _humanize_edtf,
    id_type_of,
    is_genetic_parent_subtype,
    is_known_adult,
    is_valid_edtf,
    is_valid_id,
    is_working_copy,
    line_confidence,
    load_fha_yaml,
    stronger_confidence,
    weaker_confidence,
    index_merge_survivors,
    merge_chain,
    carried_living_message,
    living_carried_to_survivors,
    RECORDING_SUFFIXES,
    copy_recording_without_tags,
    recording_ok_marked,
    recording_verdict,
    restricted_with_survivors,
    merge_pointer,
    merge_survivor,
    normalize_id,
    person_other_name_entries,
    open_index_db,
    parse_filename,
    parse_questions,
    question_state,
    path_to_alias,
    person_section_is_unfilled,
    photoindex_status,
    photos_ignore_matcher,
    photos_ignore_patterns,
    pip_command,
    PROVISIONAL_VITAL_FIELDS,
    person_restricted_names,
    person_other_name_entries,
    export_privacy,
    person_withheld,
    public_source_sql,
    ACCENT_FOLD,
    fold_accents,
    read_record,
    read_restriction_marker,
    read_text_or_report,
    replace_with_retry,
    resolve_path,
    resolve_root_arg,
    Result,
    site_picture_job,
    split_log_entries,
    link_field_refs,
    link_parts,
    resolve_typed_ref,
    strip_link_wrapper,
    same_name_key,
    strip_unaccepted_drafts,
    unreadable_dir_recorder,
    walk_files,)

configure_utf8_stdout()

try:  # Jinja2 is a required dependency for this tool (TOOLING §12); guard the
    # import only so the CLI can print a plain install hint instead of a traceback.
    import jinja2
except ModuleNotFoundError:  # pragma: no cover - exercised via the CLI guard
    jinja2 = None  # type: ignore[assignment]

try:  # Pillow is OPTIONAL - standalone image derivatives use it when present.
    from PIL import Image, __version__ as _PIL_VERSION
    _PIL_AVAILABLE = True
except ModuleNotFoundError:  # pragma: no cover - environment-dependent
    Image = None  # type: ignore[assignment]
    _PIL_VERSION = ''
    _PIL_AVAILABLE = False


_REQUIRED_TABLES = (
    'persons', 'sources', 'claims', 'claim_persons', 'source_files',
    'source_people', 'relationships', 'places', 'person_files',
    'place_names', 'place_history',
)

_IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.heic', '.bmp', '.gif'}

# A family recording plays in the browser when it is one of these (SPEC §19).
# The type goes on the <source> tag so the browser need not guess.
_AUDIO_TYPES = {'.mp3': 'audio/mpeg', '.m4a': 'audio/mp4', '.aac': 'audio/aac',
                '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.oga': 'audio/ogg',
                '.opus': 'audio/ogg; codecs=opus', '.flac': 'audio/flac'}
# Every audio or video file is a recording under SPEC §19, whatever role its
# `files:` entry gives it, so a voice the rule holds back is never named on
# the shared site. The list is `_lib.RECORDING_SUFFIXES`, shared with `fha
# packet` (tests/test_site_recordings.py checks it against `fha media`'s).
_RECORDING_SUFFIXES = RECORDING_SUFFIXES
# What the shared site shows for a recording it may not play (TOOLING §12):
# no file name, since the name often names the person interviewed.
_RECORDING_KEPT_LABEL = 'a recording, kept in the archive'

# `fha photoindex reconcile` keeps a vanished photo's catalog row under the
# synthetic key 'MISSING:' + its last known path, so the caption, keywords and
# person tags it carried outlive the file. photoindex.py owns the rule; it is
# restated here because tools never import tools (TOOLING §15). The site is a
# page of pictures: anything that ends in an <img> must ask _is_missing_key
# first, while anything that asks WHERE a photo lived (or WHO is in it) reads
# through _live_alias instead.
_MISSING_PREFIX = 'MISSING:'


def _live_alias(path: str) -> str:
    """The alias a cached photo key names, with any 'MISSING:' prefix off."""
    return path[len(_MISSING_PREFIX):] if path.startswith(_MISSING_PREFIX) else path


def _is_missing_key(path: str) -> bool:
    """True when a cached photo path is reconcile's synthetic missing-file key.

    Such a row can never produce an image: there is no file to copy, resize, or
    link to. Filtering on it early also keeps a vanished variant from being
    chosen as its group's representative and taking a still-present sibling
    down with it.
    """
    return path.startswith(_MISSING_PREFIX)


def _under_ignored_path(rel: str, is_ignored) -> bool:
    """True when `rel` (posix, relative to the photos root) is itself excluded
    by `photos_ignore:`, or sits inside a folder that is.

    The scan walks with `os.walk` and prunes a matching directory before
    descending, so a pattern like 'Flickr Export' never has to match the files
    beneath it. A `rglob` finds those files directly, so each ancestor folder
    is tested here instead - otherwise the site would publish out of exactly
    the subtree the setting exists to keep out of the library.
    """
    parts = rel.split('/')
    return any(is_ignored('/'.join(parts[:i])) for i in range(1, len(parts) + 1))


def _under_ignored_dir(directory: Path, photos_root: Path, is_ignored) -> bool:
    """The same question as `_under_ignored_path`, asked of an absolute folder.

    Used to sift the folders a photos-root walk could not open before they are
    allowed to spoil a uniqueness count. A folder the setting excludes holds
    nothing this build would have used, so it can hide nothing from the count
    either, and refusing over it would be a refusal the guard has not earned.

    A path that is not under the photos root at all (or is the root itself) is
    reported as NOT ignored: the honest answer for a folder the patterns say
    nothing about is that it still counts.
    """
    try:
        rel = Path(directory).resolve().relative_to(Path(photos_root).resolve()).as_posix()
    except (ValueError, OSError):
        return False
    if rel in ('', '.'):
        return False
    return _under_ignored_path(rel, is_ignored)


# Why the photo catalog cannot answer, in the words `photoindex_status` returns,
# said the way the archive's owner would say it. The living-person photo gate
# reads that catalog, so when it is not usable the gate cannot fire and the build
# has to say so (see `_SiteBuilder._warn_living_photo_check_unavailable`).
_PHOTO_CATALOG_TROUBLE = {
    'absent': 'the photo catalog has not been built yet',
    'stale': 'the photo catalog is out of date',
    'unreadable': 'the photo catalog could not be read',
    'old-schema': 'the photo catalog was built by an older version of the tools',
}

# The largest edge (px) a standalone derivative is resized to (TOOLING §12).
_DERIVATIVE_MAX_PX = 1200
# Profile photos are shown small (a person-page plate, a tree square), so their
# derivative is kept light - crisp at portrait size, tiny for the tree thumbnail.
_PROFILE_MAX_PX = 512
_FACE_MAX_PX = 128   # a face crop is portrait-sized at most (calendar, trees)

# Saved web pictures (`_DerivativeCache`). Making a derivative means decoding the
# full-size original - a 100 MB TIFF scan takes seconds - and the result depends
# only on the original's bytes and the recipe below, so a rebuild reuses the copy
# the last build saved instead of decoding every scan again.
_DERIVATIVE_CACHE_DIR = Path('.cache') / 'site-derivatives'
# Bump this whenever `_make_derivative`, or anything else that decides a
# derivative's bytes, changes: every picture saved under the old number is then
# made again from its original (and pruned), never reused.
_DERIVATIVE_RECIPE_VERSION = 1
# An original modified this recently is not saved for reuse. Size and
# modified-time are the whole freshness test, and a second edit inside one
# timestamp tick (2 s on a FAT-formatted USB drive) can leave both unchanged.
# Waiting out the tick closes that hole; the next build saves it instead.
_DERIVATIVE_SETTLE_SECONDS = 5

# Making web pictures in parallel (#239, `_PicturePool`). A first build of a big
# archive decodes thousands of scans; worker processes do that side by side.
# What one worker may need at once: a 143-megapixel TIFF is ~430 MB decoded, and
# converting or shrinking it briefly holds a second copy.
_PICTURE_WORKER_MEMORY = 1 << 30
# The most workers the automatic choice picks. The originals are read from one
# disk, so more workers mostly add waiting and memory, not speed.
_AUTO_PICTURE_WORKERS_MAX = 8
# A larger `site.picture_workers` is lowered to this: Windows refuses more.
_PICTURE_WORKERS_LIMIT = 61
# The first pictures a build has to make are made in the build's own process,
# the way they always were. A rebuild after a few new scans then finishes
# without starting any workers, and a scan that can never be made (and so is
# made again on every build) stays off the pool's path (see `_derive`).
_PICTURES_BEFORE_POOL = 8
# How many pictures may wait on the workers at once, per worker. It keeps the
# workers busy while bounding the finished pictures held in memory.
_PICTURE_QUEUE_PER_WORKER = 4

# Ancestor generations drawn in the person page's fan chart (rings beyond the
# subject): 5 reaches great-great-great-grandparents. Inner rings, where an arc
# is long, carry each name curved along the ring (given names, then surname,
# then the years); outer rings, where a curved line would be too short to
# read, run the name outward along the radius, wrapped onto two lines (given
# names, then surname) when one line would not fit. The switch is chosen per ring by
# arc length (`_fan_rings`), not fixed by generation. The fan shrinks to the
# depth actually recorded, so a shallow tree still renders small. MAX is the
# deepest fan the renderer lays out (each ring doubles the cells).
_FAN_GENERATIONS = 5
_FAN_GENERATIONS_MAX = 6
# The angles a fan can span (`site.fan_degrees`): the half fan, a three-quarter
# fan and a full circle for a poster.
_FAN_DEGREES = (180, 270, 360)
_FAN_DEGREES_DEFAULT = 180

# Fan geometry, in SVG user units (`_render_fan_svg`). A ring's labels follow
# the arc while its mid-radius arc is at least _FAN_ARC_MIN long; arc rings are
# _FAN_T_ARC thick, radial rings _FAN_T_RADIAL (room for a name read outward).
# Label sizes run from the ring's cap down to the readable floor, and only
# below the floor is a line shortened. _FAN_CW is a glyph's width in em for the
# serif face, _FAN_LH the line height in em; the years line is drawn at
# _FAN_YEARS_SCALE of the name's size.
_FAN_R0 = 54
_FAN_T_ARC = 64
_FAN_T_RADIAL = 104
_FAN_ARC_MIN = 72
_FAN_PAD = 4
_FAN_FS_MAX = {1: 13.0, 2: 12.0, 3: 11.0, 4: 10.0, 5: 9.5, 6: 9.0}
_FAN_FS_MIN = 8.0
_FAN_CW = 0.66
_FAN_LH = 1.15
_FAN_YEARS_SCALE = 0.85

# Home pedigree ancestor depth (#115), overridable via
# `site.home_pedigree_generations`. DEFAULT is the decided answer to the
# issue's open question #1 - deep enough (great-great-great-grandparents) to
# read as a real pedigree chart; a deeper ancestor is one click away on their
# own re-centered page (#115's "click-through, not infinite canvas" design),
# not a config knob most owners need to touch. MAX guards the config knob
# itself: each extra generation DOUBLES the ancestor-slot count
# (2**(N+1) slots), so an unclamped typo could try to lay out an
# astronomically large chart - see `_SiteBuilder._home_pedigree_depth`.
_HOME_PEDIGREE_GENERATIONS_DEFAULT = 5
_HOME_PEDIGREE_GENERATIONS_MAX = 8

# Server-side hop SAFETY NET for each curated person's descendant-explorer
# BFS (#152 review fix, P2 - performance; raised + re-scoped by a second
# #152 follow-up review after the first cut of this fix - see below).
# `build_person_page` used to call `_make_tree_ctx` with `max_hops=None`
# (fully unbounded) for every curated person's opt-in descendant tree, even
# though the disclosure is collapsed by default and the client only ever
# PAINTS `initial_depth` generations at once. Because descendant subtrees
# overlap heavily along one lineage (a person's descendants include their
# children's descendants, and so on), an unbounded walk per page made a
# lineage of N curated people redo roughly O(N^2) worth of `relationships`
# queries across one site build - each ancestor's page re-issuing almost the
# same SELECTs the page below it already ran in full.
#
# The first cut of this fix used this constant as a hard TRUNCATION bound,
# which silently dropped any descendant more than 12 hops from the seed from
# BOTH the embedded tree and the reusable `data/tree_*.json` artifact -
# contradicting `tools/README.md`'s own promise that "only the initial paint
# is bounded while the data stays complete and the reader expands forward."
# The real O(N^2) cost was the repeated `relationships` SELECT per shared
# descendant, not the size of any one page's JSON, so `_tree_edges_cache`
# (memoized in `__init__`, read via `_tree_relationship_rows`) now caches
# those rows for the whole build: a person reached by many overlapping
# walks is queried once, however many pages' trees pass through them. That
# turns the real cost from O(N^2) queries into O(N) queries (plus O(N^2)
# cheap in-memory dict/edge construction, which is orders of magnitude
# cheaper than the SQL round trips it replaces, and trivial at any archive
# size a human genealogy actually reaches).
#
# With the query cost solved, this constant goes back to being what a hop
# bound like this should be: a generous safety net against a pathological
# or corrupt dataset, not a visible content limit - raised far past any
# depth a real family tree reaches, with `_build_tree_data` warning loudly
# (never silently) if a walk ever actually hits it. See `build_person_page`'s
# `descendants_tree` context and `_build_tree_data`'s `truncated` handling.
_DESCENDANT_TREE_MAX_HOPS = 500

# The family map's panel names this many people per pin, most placed there
# first, and counts the rest; the place page lists everyone.
_MAP_PEOPLE_PER_PIN = 12

# The `fha site` run names this many of the places the address rule held back
# (SPEC §15) and counts the rest.
_DERIVED_PLACES_NAMED = 10

# Redaction display strings (M8 UX bar: redacted content is named, never a blank).
_LIVING_LABEL = 'Living Person'
_RESTRICTED_LABEL = 'Restricted - not included in this publication'
# Registry key for the single shared "restricted source" footnote: every withheld
# source citation on a page collapses to one entry, so the count/identity of the
# restricted sources is never revealed and the label never repeats inline.
_RESTRICTED_FN = '\x00restricted'

# The claims a linked/workbench page shows: accepted ones, plus the ones a
# reviewer looked at and could not settle yet - still `suggested`, but carrying
# a `reviewed:` date (SPEC §8.1). Never-reviewed `suggested` never renders.
_ACCEPTED_OR_PARKED_SQL = f"(c.status = 'accepted' OR {PARKED_CLAIM_SQL})"

# The standalone filter that keeps a claim off every shared page when it is
# about a living or unknown person, or names a restricted one. A claim about
# deceased people that also names a living godparent or witness passes, and
# its page leaves that person and the claim's wording out (`_claim_unworded`).
# It asks the shared rule (`_lib.claim_people_verdict`) through the
# `fha_claim_withheld` SQL function `prepare()` registers, which reads people
# through `_person_is_redacted`, so a claim written by hand with a merged
# duplicate's old id is held to the living person it was merged into (#237),
# the same as a photo tag is (#236).
_NO_REDACTED_PERSON_SQL = "AND NOT fha_claim_withheld(c.id)"

# The source types whose page a kept claim may bring back when the source
# names a living person (`prepare`): records that print a name, such as a
# census. Not `photo` or `artifact`, which picture the people they name
# (SPEC §21 withholds the photos naming a living person), and not a type the
# archive does not know, which cannot say it is a document.
_REPUBLISHABLE_SOURCE_TYPES = SOURCE_TYPES - {'photo', 'artifact', 'dna'}

# Ownership stamp written into the output dir after every successful build.
# `_reset_output` clears generic-named subtrees (sources/, media/, ...), so a
# rebuild must first prove the target dir is ours - see _unowned_output_reason.
_SITE_MARKER_NAME = '.fha-site'

# A Polish or Czech feminine surname joins the masculine page (Kowalska with
# Kowalski), longest ending first, applied to the accent-folded lowercase name
# (`Nováková` folds to `novakova`). `_surname_groups` only joins them when the
# masculine form is also among the people listed.
_SURNAME_FEMININE_ENDINGS = (('dzka', 'dzki'), ('ska', 'ski'), ('cka', 'cki'), ('ova', ''))

# File names Windows keeps for devices: a page called `con.html` is never
# written there, so a family named Con would get a broken link.
_WINDOWS_DEVICE_NAMES = frozenset({'con', 'prn', 'aux', 'nul'}
                                  | {f'{d}{n}' for d in ('com', 'lpt') for n in range(10)})


def _surname_slug(display: str) -> str:
    """The file name (without `.html` or `.md`) of a family name's page and
    note: the name folded to plain lowercase letters, digits and hyphens, the
    way place notes are (`Kowalski` -> `kowalski`, `Müller` -> `muller`).

    A name written in another alphabet (Иванов, 李) has no letters left after
    folding. It gets `name-` and eight characters worked out from the name
    itself, accents folded first (Королёв and Королев share one), so its page and the note he writes for it keep one file name
    however many other such families are added. A name Windows keeps for a
    device (Con, Nul) gets `-family` after it, or its page would never be
    written there."""
    slug = re.sub(r'[^a-z0-9]+', '-', fold_accents(display).lower()).strip('-')
    if not slug:
        written = unicodedata.normalize('NFC', fold_accents(display)).casefold()
        return 'name-' + hashlib.sha1(written.encode('utf-8')).hexdigest()[:8]
    if slug in _WINDOWS_DEVICE_NAMES:
        return f'{slug}-family'
    return slug

# Month names for the family calendar, written out here rather than read from
# the locale so a site built on any machine reads the same.
_MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December')

# The workbench ring's "what would fill this" line: the kinds of record that
# answer each completeness check (TOOLING §7a), in the words a researcher
# searches for. A gloss on the check, not a reading of this person's gap,
# so it is true whatever the check's own detail says.
_COMPLETENESS_FILL_RECORDS = {
    'birth': 'a birth certificate, a baptism or christening entry, or a birth register entry',
    'census': 'the census pages for the years still missing',
    'parents': ('a record that names the parents: a birth or baptism record, a marriage '
                'record, or a death certificate'),
    'marriage': 'a marriage licence, certificate or church register entry',
    'end-of-life': 'a death certificate, a burial or cemetery record, a gravestone or an obituary',
}
# Found beats partly found beats not found yet; "does not apply" never
# raises a check.
_COMPLETENESS_STATE_RANK = {'missing': 0, 'partial': 1, 'met': 2}

# Summary-block label per vital claim type (TOOLING §12 "summary block (accepted vitals)").
_VITAL_LABELS = {
    'birth': 'Born', 'death': 'Died', 'marriage': 'Married',
    'baptism': 'Baptized', 'burial': 'Buried',
}
_VITAL_ORDER = ['birth', 'baptism', 'marriage', 'death', 'burial']

# Friends & Family grouping, in display order (TOOLING §12). These mirror the
# relationship edge types the index actually derives (TOOLING §2): parent/child/spouse
# from vital+relationship claims, and friend/associate/neighbor from social
# subtypes. No 'sibling' edge is derived, so it is intentionally absent.
_FAMILY_GROUPS = [
    ('parent', 'Parents'),
    ('spouse', 'Spouses'),
    ('child', 'Children'),
    ('friend', 'Friends'),
    ('associate', 'Associates'),
    ('neighbor', 'Neighbors'),
]


# ── Undecodable records (#68 follow-through; see `_lib.read_record`'s docstring) ──
# Left at its default, `read_record` raises `UnicodeDecodeError` on a file
# saved in another codepage (cp1252, a Windows editor's default). Every site
# below opts in to the reporting shape instead, in one of two ways depending
# on what it already does with the failure:

def _raise_friendly_decode_error(path: Path) -> None:
    """`on_decode_error` for a site that already catches its read in
    `except Exception as e:` and shows `str(e)` to the human inside a
    WARNING naming the file. Left unset, that `e` would be the raw
    `UnicodeDecodeError` - accurate, but stated in byte offsets and codec
    names that mean nothing to a non-technical reader. Raising a friendlier
    exception here lands in that same `except` block (Python allows a new
    exception to be raised from inside a callback an `except` calls), so it
    swaps only what `str(e)` says - no call site's control flow changes.
    Wording echoes `fha lint`'s W128 (and `fha index`'s undecodable-files
    note) - same cause, same fix, said in one line rather than W128's full
    paragraph, because this one arrives inside a build report."""
    raise ValueError(
        "this file isn't saved as UTF-8 text - a Windows editor's default "
        "encoding, often cp1252, is the usual cause; open it and save it "
        "again choosing UTF-8"
    )


def _ignore_decode_error(path: Path) -> None:
    """`on_decode_error` for a site that branches on `rec['undecodable']`
    itself rather than showing `str(e)` anywhere. Supplying ANY callable
    (even one that does nothing) is what turns a bad decode from a raise
    into the empty record `read_record` returns for a caller who asked to
    be told - see its docstring. A bare `except Exception` could not have
    told a decode failure apart from a real parse error; this makes the two
    paths explicit even at a site where they happen to share one fallback."""
    return None


def _plain_record_read_trouble(rec: dict | None, trouble: str) -> str:
    """Translate a record-read failure's raw text into one short, plain
    clause a family historian who has never heard of YAML can act on (PR
    #193 post-merge review, round 4, finding 3).

    `trouble` is whatever `_origin_id_from_frontmatter_is_by_request` read
    off `rec['parse_errors'][0][1]` (when `read_record` itself succeeded in
    opening the file but could not parse it) or off a bare `except Exception
    as e: str(e)` (when even opening it failed) - either way it used to be
    interpolated straight into the WARNING line shown to the archive owner.
    That is not always a short sentence: a YAML frontmatter failure carries
    `format_record_yaml_error`'s full multi-line "Original parser note:"
    tail (PyYAML's own scanner/parser diagnostic, location trace and all),
    and an OS-level failure carries `read_record`'s raw `Cannot read file:
    [Errno ...]` text. Dumping either verbatim answered a genuine complaint
    from an EARLIER round (the message used to say only "could not read ...
    - withheld", naming no cause at all) by over-correcting into the
    opposite problem - so this still NAMES the kind of trouble (a
    formatting problem inside the file vs. the file itself being
    unreachable vs. something unexpected), it just never repeats PyYAML's
    or the OS's own words to do it.

    `rec is None` means even `read_record` itself raised (the outer
    `except Exception` in the caller) - a state with no further structure to
    read a cause out of, so it gets the one honestly generic phrasing left."""
    if rec is None:
        return 'something unexpected went wrong trying to read the file'
    if trouble.startswith('Cannot read file:'):
        return (
            'the file itself could not be opened from disk - it may have '
            'been moved, renamed, or deleted since this build started, or '
            'you may not have permission to read it'
        )
    return (
        "its YAML frontmatter has a formatting problem (a stray tab, a "
        "missing colon, or similar)"
    )


def _today() -> str:
    return datetime.date.today().isoformat()


# ── The `restricted` marker (SPEC §19, §21) ────────────────────────────────────
# A standalone snapshot is public output, so anything `restricted` - a source, a
# claim, a person, or a name - is excluded wherever it appears, with no opt-in.
# The index carries no claim/person/name-level `restricted`, so those are read
# from the record files in `_load_restriction_markers`. One truthiness test:

def _is_restricted_value(value) -> bool:
    """True when a `restricted:` value withholds a record from public output.

    The marker is open (SPEC §19): the plain boolean `true` or any free-text
    type all mean restricted; only absent/false is not. (`read_record` coerces
    booleans to `'true'`/`'false'`.) Public output has no opt-in - even
    `restricted: by-request` is honored - so a single truthiness test suffices."""
    return value not in (None, False, '', 'false')


def _restricted_type(value) -> str | None:
    """Normalize a raw `restricted:` value to its type, or None when unrestricted.

    Duplicated from `packet.py`'s own `_restricted_type` (tools never import
    tools, TOOLING §15) - the two must agree exactly on the contract. Every
    OTHER restriction check in this module only needs the open yes/no
    `_is_restricted_value` test above, because every other check is gated on
    `not self.linked` (a plain `--linked` preview has no privacy contract to
    keep, `UnreadableRecordPrivacyTests.test_linked_mode_is_unchanged`). The
    one exception is the `by-request` no-override tier (SPEC §19: "honored by
    every export path with no opt-in") consulted by `_person_is_by_request`,
    which runs precisely when `self.linked` and so needs to tell `by-request`
    apart from a plain or other-typed restriction, not just detect one."""
    if value in (None, False, '', 'false'):
        return None
    if value in (True, 'true'):
        return 'plain'
    return str(value).strip().lower() or 'plain'


def _research_public_name(meta: dict, field: str) -> str:
    """The first public name in one other-name field (`married_name`,
    `name_at_birth`), read the one way every exporter reads them
    (`person_other_name_entries`: plain text, a `{value, restricted}`
    mapping, or a list of either); '' when there is none. A restricted name
    never goes into a search link."""
    for f, value, marker in person_other_name_entries(meta):
        if f == field and not _is_restricted_value(marker):
            return value
    return ''


# A name word that only says the archive does not know the name. A search for
# "Unknown Reed" finds almost nothing, so the word is left out of the link.
_RESEARCH_UNKNOWN_NAME = frozenset({
    'unknown', 'unk', 'unnamed', 'baby', 'infant', 'fnu', 'lnu', 'none',
    'null', 'nn', 'n.n', '?'})


def _research_known(word: str) -> str:
    """`word`, or '' when it is only a stand-in for a name nobody knows."""
    core = word.strip('[]().').casefold()
    return '' if not core or core in _RESEARCH_UNKNOWN_NAME else word


# ── Prose / HTML ────────────────────────────────────────────────────────────

def _escape(text: str) -> str:
    """html.escape, never quoting - we only emit text into element bodies here."""
    return html.escape(text, quote=False)


# The AI-DRAFT prose exclusion (strip_unaccepted_drafts) lives in _lib - one
# implementation shared with fha wikitree, fail-closed on damaged markers.
# Consumed in _person_prose below.


# Schemes a markdown link in prose may carry. Anything else scheme-bearing
# (javascript:, data:, vbscript:, file:, ...) renders as plain text.
_ALLOWED_LINK_SCHEMES = ('http', 'https', 'mailto')


def _safe_link_href(raw_url: str) -> str | None:
    """Escaped href for a markdown link, or None when its scheme is not allowed.

    Why: `[x](javascript:alert%281%29)` or a `data:` URI in a biography would
    otherwise emit a live href - stored XSS in a site that gets handed to
    relatives. Per the URL grammar (RFC 3986) a URL carries a scheme exactly
    when its first `:` comes before the first `/`, `?`, or `#`; such URLs may
    link only with an http/https/mailto scheme (case-insensitive). Scheme-less
    relative URLs (`sub/page.html`, `#top`, `./a:b`) keep linking.
    """
    head = re.split(r'[/?#]', raw_url, maxsplit=1)[0]
    if ':' in head:
        scheme = head.split(':', 1)[0].lower()
        if scheme not in _ALLOWED_LINK_SCHEMES:
            return None
    return html.escape(raw_url, quote=True)


# Inline constructs, tried left to right. The `[[ ]]` wikilink is matched
# before the markdown link `[text](url)` (see the paragraph below - #167
# finding 3), which in turn is matched before the legacy single-bracket
# `[ID]` token so a token never half-matches a link; bold is last. Anything
# not matched is literal text and gets escaped.
#
# Wikilink-before-markdown-link is NOT the original order - it was flipped
# for #167 finding 3 (regression from the `ltext` bracket-nesting widening
# below): once `ltext` tolerates one balanced `[...]` unit inside a
# markdown-link label, a `[[S-id|display]]` wikilink immediately followed by
# `(text)` - e.g. `[[S-1111111111|source]](note)` - looks, from `ltext`'s
# perspective, exactly like a label consisting of one bracketed unit
# (`[S-1111111111|source]`) followed by a link URL (`note`): the wikilink's
# own OUTER `[` becomes `ltext`'s opening bracket, the nested unit swallows
# `[S-1111111111|source]` as a single balanced-bracket repetition, and the
# wikilink's own second closing `]` becomes `ltext`'s closing bracket - a
# complete, well-formed (but WRONG) markdown-link match. Since alternation
# tries alternatives in listed order at each starting position, having the
# markdown-link alternative listed first let it win here even though the
# text is unambiguously a wikilink, silently losing the citation (Codex
# review of #167).
#
# A negative lookahead on `ltext`'s opening bracket (reject a `[` directly
# followed by another `[`) was considered first and rejected: it also
# blocks the legitimate widened case `[see [..1900] record](url)`, whose
# very first content IS a single bracketed unit starting with `[` - that
# shape and the wikilink-stealing shape both start with two consecutive
# `[` characters, so a lookahead that only peeks one character ahead cannot
# tell them apart, and correctly telling them apart requires re-deriving
# the wikilink grammar (target/`#anchor`/`|display`, ending `]]`) inside the
# lookahead - fragile, easy to drift from the real `wtarget`/`wdisp` pattern
# next time either changes. Reordering instead relies on the wikilink
# alternative's OWN stricter shape to self-select correctly: it only
# matches when an immediate `]]` genuinely closes the construct, which is
# true for `[[S-1111111111|source]](note)` (wins the wikilink alternative,
# leaving `(note)` as literal text - restoring the pre-widening behaviour
# Codex's report describes) but false for `[see [..1900] record](url)`
# (only one `]` follows the nested date unit, not two, so the wikilink
# alternative fails outright and falls through to the markdown-link
# alternative exactly as before). No other alternative overlaps with the
# wikilink's own `[[` prefix (the legacy token's `[` is immediately
# followed by an id character, never another `[`), so this reordering
# changes nothing else about what matches where.
# `lurl` allows one level of BALANCED parens inside the URL (P2, PR #158
# follow-up) - a plain `[^)\s]+` stops at a URL's own first `)`, which is
# wrong the moment the URL legitimately contains one, e.g. a claim-id
# parenthetical pasted into a query string
# (`https://example.test/search?ref=(C-4kx9m2p7qr)`) or a Wikipedia-style
# disambiguation path. Without balancing, the group stops at the inner `)`,
# producing a TRUNCATED href plus a stray `)` leaking as literal text right
# after the closing `</a>` - the link still "matches" but points at the
# wrong, cut-off target. `(?:[^()\s]|\([^()\s]*\))+` matches runs of
# non-paren/non-space characters OR one complete `(...)` unit at a time, so
# a `(...)` pair inside the URL is consumed whole and only the link's OWN
# closing paren (matched separately, right after this group) ends the URL.
# `wdisp` (a wikilink's `|display` label) needs the SAME one-level-of-
# balancing trick, for square brackets instead of parens (#167 finding 2,
# privacy-adjacent): a plain `[^\[\]]*` cannot match ANY `[` or `]`, so a
# label that legitimately contains SPEC §11 before-date notation, e.g.
# `[[S-1111111111|record filed [..1905]]]`, made the WHOLE wikilink
# alternative fail to match at that position - `_INLINE_RE` then had no
# alternative left that matched, so the entire construct fell through as
# ordinary literal text. Literal text only gets HTML-escaped and scrubbed
# of claim-id-parens/date-brackets (`_scrub_internal_encoding`); it is NOT
# scanned for bare `S-xxxx`/etc. id tokens (that is `render_token`'s job,
# reached only through a MATCHED `[[...]]`/`[ID]` construct) - so the raw
# `S-1111111111` id leaked onto the page verbatim, unlinked and unscrubbed.
# `(?:[^\[\]]|\[[^\[\]]*\])*` mirrors `lurl`'s technique: a non-bracket
# char, OR one complete `[...]` unit with no brackets of its own inside it,
# repeated. A lone `]` (including the first `]` of the wikilink's own
# terminating `]]`) matches neither alternative, so the group always stops
# there - it cannot swallow the construct's own closing `]]`.
#
# `ltext` (a markdown link's `[text](url)` label) gets the identical
# treatment for the identical reason (adversarial review of PR #158's own
# `wdisp` fix, #167 finding 2 continued): it was left as the original
# `[^\]]+` - a single unmatched `]` inside the label, e.g.
# `[see S-1111111111 [..1905]](url)`, broke the WHOLE markdown-link
# alternative the same way `wdisp`'s did, and the raw id leaked the same
# way, still unlinked. `+` (not `*`) keeps the pre-existing "label is
# non-empty" requirement.
#
# Neither widening is a complete fix by itself - no FIXED-DEPTH regex can
# balance brackets nested arbitrarily deep (two-plus levels, e.g.
# `[[S-id|a[b[c]d]e]]`), or genuinely unbalanced ones (a stray `[` or `]`
# with no partner at all) - the construct still falls through as ordinary
# literal text for those shapes, exactly as before either widening existed.
# `_BARE_ID_RE` (see `_scrub_internal_encoding`) is the DEFENSE-IN-DEPTH
# backstop for that residual case: literal text - unlike a link/wikilink
# TARGET, which is never scrubbed - is always scanned for a bare id shape
# before it reaches the page, so even a construct `_INLINE_RE` never
# recognizes as a link can no longer leak its raw citation id verbatim.
_INLINE_RE = re.compile(
    r'\[\[(?P<wtarget>[^\[\]|#]+)(?:#[^\[\]|]*)?'
    r'(?:\|(?P<wdisp>(?:[^\[\]]|\[[^\[\]]*\])*))?\]\]'            # [[target|disp]]
    r'|\[(?P<ltext>(?:[^\[\]]|\[[^\[\]]*\])+)\]\((?P<lurl>(?:[^()\s]|\([^()\s]*\))+)\)'  # [text](url)
    r'|\[(?P<token>[PSCLHE]-[0-9a-hjkmnp-tv-z]{10})\]'           # legacy [ID] token
    r'|\*\*(?P<bold>.+?)\*\*',                                    # **bold**
    re.I,
)


def _inline_html(text: str, render_token) -> str:
    """Render one block of inline prose to HTML.

    Handles markdown links (scheme-checked by `_safe_link_href`; a disallowed
    scheme renders the label as plain text), archive citation tokens
    (`[[ID|display]]` / `[[name]]` / legacy `[ID]`, delegated to `render_token`,
    which already returns safe HTML), and `**bold**`. Every run of literal text
    between constructs is HTML-escaped, so a stray `<` in a biography can never
    inject markup. `render_token` is the only source of un-escaped HTML and it
    is fully under our control (it emits anchors and spans we build).

    `render_token(target, display=None)` accepts an ID *or* a human name/stem
    (resolved through the alias map) plus the optional in-token display text.

    Internal-only encoding (`_scrub_internal_encoding` - #140, #144 finding
    3) is scrubbed HERE, per literal-text run and per construct's own visible
    label, AFTER `_INLINE_RE` has already matched links/tokens/bold against
    the UNSCRUBBED text - never as a pre-pass over the whole raw block.
    Scrubbing first (the old order, in `_prose_to_html`) could rewrite a
    `[..1905]`-shaped or `(C-xxxxxxxxxx)`-shaped substring sitting INSIDE a
    markdown link's URL before `_INLINE_RE` ever got a chance to recognize
    `[text](url)` as a link at all - corrupting the target and breaking the
    link syntax outright (issue reproduces with e.g.
    `[record](https://example.test/search/[..1905])`). A link/wikilink
    TARGET (`lurl`/`wtarget`) is therefore never scrubbed - it is a URL or a
    record id, not prose a reader reads as English - only literal text and a
    visible label (`ltext`, `wdisp`, `bold`) are. `wdisp` (a wikilink's
    `|display` text, e.g. `[[S-id|the record (C-xxxx)]]`) was originally
    missed here (P2, PR #158 follow-up) - it reaches `render_token`, whose
    source/person/place renderers only HTML-escape it, so an internal claim
    id left unscrubbed in a wikilink's label leaked straight onto the
    reader-facing page even though the equivalent markdown-link label
    (`ltext`) was already covered.

    Each literal-text run is scrubbed independently (#167 finding 1): when a
    claim-id parenthetical (or, since the adversarial-review follow-up, a
    bare citation-id token - see `_BARE_ID_RE`) sits at the very END of a
    run - e.g. "The record (C-4kx9m2p7qr)" immediately followed by a matched
    `**bold**` or `[link](url)` with no space of its own -
    `_strip_claim_id_paren` (see its docstring) has no way to see what comes
    next in the FULL original text; the substring it is handed simply ends
    at the match. Left alone, it drops the separating space it would
    otherwise reinsert, welding the two surrounding words together
    ("record**confirms**" -> no space before "confirms"). A boundary
    character - "what does a reader see right after this run?" - is passed
    for every run EXCEPT the last (nothing follows the block's final
    literal-text run).

    That boundary character is the ACTUAL next rendered character, read back
    from `rendered` itself AFTER it's been produced - not guessed from any
    pre-render label (adversarial review, round 3: even a SCRUBBED label can
    still disagree with what actually renders). `render_token` does not
    always honor the display text it's handed: a wikilink naming a redacted
    living person, or a withheld/restricted source, ignores `in_display`
    entirely and substitutes fixed replacement markup instead - "Living
    Person", "Restricted - not included in this publication", or a bare
    footnote digit - regardless of what the label said or how it scrubbed.
    `"The record(C-xxx)[[P-id|S-2222222222]]"`, where `S-2222222222` is a
    bare id that itself gets scrubbed to `[record]` and `P-id` resolves to a
    redacted living person, used to compute its boundary from the scrubbed
    LABEL's first character (`[`, not a word character) and correctly-but-
    coincidentally skip a space - the same shape with an ordinary label
    (`[[P-id|Margaret]]`) computed boundary from `M` (a word character) and
    inserted one - even though BOTH actually render as "Living Person" (a
    word character): one of the two was always going to disagree with the
    real output, because neither ever looked at it. `_rendered_boundary_char`
    strips markup off whatever `rendered` turned out to be for every one of
    `_INLINE_RE`'s four branches and reads the first VISIBLE character from
    THAT, so it can never disagree with the page a reader actually sees,
    regardless of whether `render_token` honored, ignored, or overrode the
    label it was given. The one case this can't help is a construct whose
    own render comes back empty (a dangling source citation drops out to
    `''`) - `_INLINE_BOUNDARY_CHAR`, the same conservative "assume a word
    character follows" sentinel as before, is the fallback there.
    """
    out: list[str] = []
    pos = 0
    for m in _INLINE_RE.finditer(text):
        # Compute this match's own rendered output first - the boundary
        # character its literal-text predecessor should see is read back
        # from THAT (see this function's docstring for why: the rendered
        # HTML is the only thing that can't disagree with itself).
        if m.group('wtarget') is not None:
            # A file-stem target reads as its ID, and `[[source_stem|c-…]]`
            # as the claim, before the label is scrubbed (`link_parts`).
            target, wdisp = link_parts(m.group('wtarget'), m.group('wdisp'))
            scrubbed_wdisp = _scrub_internal_encoding(wdisp) if wdisp is not None else None
            rendered = render_token(target, scrubbed_wdisp)
            if not rendered and target.lower().startswith('c-'):
                # A claim the index does not know: cite the source the link
                # was written against, as before the claim rule read it.
                named = link_parts(m.group('wtarget'))[0]
                if named.lower().startswith('s-'):
                    rendered = render_token(named, None)
        elif m.group('token'):
            rendered = render_token(m.group('token'))
        elif m.group('ltext') is not None:
            scrubbed_ltext = _scrub_internal_encoding(m.group('ltext'))
            href = _safe_link_href(m.group('lurl'))
            label = _escape(scrubbed_ltext)
            rendered = f'<a href="{href}">{label}</a>' if href is not None else label
        else:  # bold
            scrubbed_bold = _scrub_internal_encoding(m.group('bold'))
            rendered = f'<strong>{_escape(scrubbed_bold)}</strong>'
        boundary = _rendered_boundary_char(rendered)
        out.append(_escape(_scrub_internal_encoding(text[pos:m.start()], boundary)))
        pos = m.end()
        out.append(rendered)
    out.append(_escape(_scrub_internal_encoding(text[pos:])))
    return ''.join(out)


_HTML_TAG_RE = re.compile(r'<[^>]*>')


def _rendered_boundary_char(rendered: str) -> str:
    """The first VISIBLE (non-markup) character of `rendered`, for
    `_inline_html`'s boundary-spacing decision (adversarial review, round 3
    - see `_inline_html`'s docstring for the bug this replaced: a boundary
    character guessed from a label instead of read back from the render
    itself). Strips HTML tags rather than parsing them - every `rendered`
    value here is markup this module built a line above, never third-party
    HTML, so a plain tag-strip is exact, not an approximation. Falls back to
    `_INLINE_BOUNDARY_CHAR` when nothing visible remains (a dangling source
    citation renders as `''`)."""
    visible = _HTML_TAG_RE.sub('', rendered)
    return visible[0] if visible else _INLINE_BOUNDARY_CHAR


_HEADING_RE = re.compile(r'^(#{1,6})\s+(.*)$')
_LIST_RE = re.compile(r'^\s*[-*]\s+(.*)$')
# A photo embed on its own line: `![[S-id|Caption]]` (Obsidian embed syntax).
# Renders as a figure; the id resolves to a photo through the index. Caption optional.
_EMBED_RE = re.compile(r'^!\[\[\s*([^\]|]+?)\s*(?:\|\s*([^\]]*?)\s*)?\]\]\s*$')

# A bare `(C-xxxxxxxxxx)` claim-id parenthetical (#140) - an internal cross-
# reference, not the sanctioned `[[C-xxxx]]` citation form, and meaningless
# to a reader. Parentheses never collide with the wikilink (`[[ ]]`) or
# legacy-token (`[ID]`) forms `_INLINE_RE` resolves into links, so this is
# safe to drop unconditionally rather than routed through render_token. Same
# id-char class `_INLINE_RE`'s legacy token uses (Crockford Base32, SPEC §10).
_CLAIM_ID_PAREN_RE = re.compile(r'\s?\(C-[0-9a-hjkmnp-tv-z]{10}\)', re.I)

# A bare `[PSCLHE]-xxxxxxxxxx`-shaped citation id sitting in literal prose
# text, NOT wrapped in a construct `_INLINE_RE` actually matched (#167
# finding 2 continued, adversarial review of PR #158's fix - privacy-
# critical). `_INLINE_RE`'s `wdisp`/`ltext` label groups now tolerate one
# level of bracket nesting (see `_INLINE_RE`'s own comment), but no FIXED-
# DEPTH regex can balance brackets nested arbitrarily deep, or genuinely
# unbalanced ones - `[[S-1111111111|text [oops]]` (missing a `]`),
# `[[S-1111111111|text ][ stuff]]`, `[[S-1111111111|text [a[b]c]]]` (nested
# two deep), and the markdown-link equivalent
# `[see S-1111111111 [..1905]](url)` all still make the WHOLE construct fail
# to match, falling through as ordinary literal text. Literal text is
# HTML-escaped and scrubbed of claim-id-parens/date-brackets, but - before
# this fix - never inspected for a bare id shape, so the raw id leaked onto
# the reader-facing page verbatim: exactly the class of leak the `wdisp`
# widening (this same file, same review round) was meant to close, just not
# fully. This is a DEFENSE-IN-DEPTH backstop, not a replacement for
# `_INLINE_RE` matching real constructs correctly: `_scrub_internal_encoding`
# is never called on a link/wikilink/token's own TARGET (`lurl`/`wtarget`/
# `token` - see `_inline_html`, which never routes those through it), only
# on literal text and a matched construct's own visible LABEL, so this can
# never re-touch or corrupt an id `_INLINE_RE` already correctly turned into
# a real citation link. Same id-char class as `_INLINE_RE`'s legacy `[ID]`
# token (Crockford Base32, SPEC §10); the lookarounds keep it from matching
# a hyphenated id-shaped substring embedded inside a longer alphanumeric run
# (rather than matching only bracket-delimited ids, since the whole point is
# these tokens are NOT reliably bracket-delimited once they've leaked here).
#
# Zero-separator adjacency (adversarial review of this same backstop): a
# plain `(?<![0-9A-Za-z])`/`(?![0-9A-Za-z])` boundary treats a SECOND id
# butted directly against the first one, with no separator of any kind, as
# "embedded inside a longer alphanumeric run" - the same shape the guard
# above is deliberately protecting against for an ordinary word. That is
# wrong here: `S-1111111111S-2222222222` is two id-shaped tokens back to
# back, not one word, but the first id's trailing lookahead sees the
# second id's leading `S` (alphanumeric) and refuses to close, while the
# second id's leading lookbehind sees the first id's trailing `1`
# (alphanumeric) and refuses to open - each id fails to match because of
# the OTHER, and BOTH raw ids leak onto the page verbatim, unredacted, with
# no warning. Each boundary is therefore widened to accept not just "not
# alphanumeric" but also "immediately preceded/followed by another
# complete id-shaped token" (a second, fixed-width 12-character lookaround
# alternative - `[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}` is always exactly 12
# characters, so this stays a legal fixed-width Python lookbehind) - so two
# (or more) glued-together ids now redact individually in one left-to-right
# sweep, while a bare id embedded inside an ordinary longer word (this
# guard's original, still-intact purpose) is still correctly left alone.
_BARE_ID_RE = re.compile(
    r'(?:(?<![0-9A-Za-z])|(?<=[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}))'
    r'[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}'
    r'(?:(?![0-9A-Za-z])|(?=[PSCLHE]-[0-9a-hjkmnp-tv-z]{10}))', re.I)

# Replacement text for a `_BARE_ID_RE` match (M8 UX bar, `_LIVING_LABEL`/
# `_RESTRICTED_LABEL`'s own rule: redacted content is NAMED, never silently
# dropped to a blank). `render_token`'s own "unresolved token" convention
# (`<mark>[X-xxxx]</mark>`, `render_token`'s final fallback) is NOT reused
# here on purpose - it still shows the raw id text, which is exactly what
# this backstop exists to stop leaking; a generic, non-identifying
# placeholder is used instead. Deliberately plain text, not markup:
# `_scrub_internal_encoding` returns plain text that its caller HTML-escapes
# afterward (`_inline_html`), so - unlike `render_token`'s HTML, built and
# returned directly, never re-escaped - anything but plain text here would
# come out as visible, broken `&lt;span&gt;`-style tags. The bracket
# punctuation mirrors `render_token`'s bracketed look without needing markup.
_BARE_ID_LABEL = '[record]'

# Sentinel passed as `_scrub_internal_encoding`'s `next_char` for the
# literal-text run immediately preceding a matched inline construct whose
# own first rendered character is NOT knowable without calling
# `render_token` (`_inline_html`, #167 finding 1; see its docstring for the
# full boundary-character picture) - any alphanumeric character works,
# `_strip_claim_id_paren`/`_redact_bare_id` only ever call `.isalnum()` on
# it. Its actual value never reaches rendered output; it exists purely to
# say "yes, a word character follows here with no gap" for a run whose OWN
# text happens to end exactly where the match begins.
_INLINE_BOUNDARY_CHAR = 'x'

# A raw `[..YYYY[-MM[-DD]]]` "before" date (SPEC §11's bracket form) embedded
# mid-sentence in prose (#140) - the same notation base.html's shared footer
# legend explains (#131) when it appears as a standalone structured date, but
# a reader meeting the literal brackets/dots inside a sentence gets no such
# context and the sentence reads as broken. Translated in place instead.
_DATE_BEFORE_RE = re.compile(r'\[\.\.(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?\]')

# Its mirror, the after-form `[YYYY[-MM[-DD]]..]` (SPEC §11, #206), read as
# "after <date>" by `_translate_date_after`. Standalone only: unlike the
# before-form there is no two-sided-interval translator for it, so a bracket
# against a `/` is left as written rather than half-translated.
_DATE_AFTER_RE = re.compile(r'\[(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?\.\.\]')

# The two-sided-interval shape `_translate_date_before` deliberately leaves
# alone (see its docstring): one bound written as a `[..YYYY[-MM[-DD]]]`
# bracket, the OTHER a plain `YYYY[-MM[-DD]]` (or `\d{3}X` decade, or either
# shape carrying a `?`/`~` uncertainty marker) with no bracket, joined by `/`
# (#167 finding 3). Two full alternatives (rather than one pattern with the
# bracket "on either side") because Python `re` cannot reuse the same group
# name twice in one pattern; `by`/`bm`/`bd` name the bracketed year/month/
# day, suffixed `1` for "bracket comes first" and `2` for "plain comes
# first".
#
# Round 4 redesign (#167/#174/#190/#197, this round's Codex finding):
# rounds 1-3 each taught the plain side's boundary lookahead/lookbehind one
# more forbidden character - reject a following digit, then a following
# letter too, then a following `?`/`~`/underscore/non-ASCII-letter too - and
# each round's fix left another gap the next round found: `[..1900]/191X-05`
# still slipped a dangling `-05` past the old `(?![\w?~])` (a hyphen is
# neither `\w` nor `?`/`~`), and `A191X/[..1900]` still slipped past the old
# `(?<!\d)` (a leading LETTER was never checked at all, only a leading
# digit). That pattern - three rounds of "add one more character to the
# blacklist," each missing another - means the blacklist shape of the fix
# was the actual problem, not any one round's specific list.
#
# So the plain side is no longer matched by a hand-built shape (decade vs.
# year/month/day, with its own qualifier sub-groups and boundary
# lookarounds) at all. Instead `plain1`/`plain2` greedily capture ANY run of
# `[\w?~-]` - every character that legitimately appears inside a real plain
# EDTF bound (digits, the decade's `X`, `?`/`~` qualifiers, and the `-`
# that separates year/month/day) PLUS every character a malformed or
# glued-on neighbor could plausibly contribute (ordinary letters, `_`,
# non-ASCII letters, a stray trailing `-05`). A run stops only at a
# character that could never be part of any real EDTF token (whitespace,
# `/`, `,`, `.`, `[`, `]`, ...), so ordinary prose immediately after a valid
# date - "[..1900]/1910 to Fairview" - is never swept in (the space stops
# the run), while a glued-on malformed continuation - "191X-05", "A191X" -
# IS swept in, because there is no such boundary character between the
# malformed text and the real date shape for a blacklist to have anchored
# on in the first place.
#
# `_translate_date_before_slash` then hands the WHOLE captured span to
# `is_valid_edtf` - the same authoritative validator `process.py`/`claim.py`
# use for `--date`, and the one this whole humanizing pass already exists to
# respect (`_translate_date_before`'s own guard does the same for its single
# bracket). A captured span that is exactly a real plain EDTF bound passes
# and gets formatted; anything else - a real bound with extra junk swept in
# on either side, or no real bound there at all - fails validation and the
# ENTIRE match (bracket, slash, and whatever was captured) is returned
# unchanged. There is no boundary character list left to be incomplete:
# validity is decided by parsing the value, not by guessing which neighbor
# characters are suspicious.
#
# `/` joins that same permissive class (post-merge Codex review, round 5):
# `[..1900]/191X/192X` (a genuinely malformed THREE-part value - EDTF
# intervals are two-sided, never three) used to have `plain1` stop dead at
# the SECOND slash, capturing only "191X" - a real, validly-shaped decade
# on its own, so it translated clean and left "/192X" dangling untouched
# next to it ("before 1900 to 1910s/192X"). The same class of gap the
# round-4 redesign closed for glued-on letters/hyphens/qualifiers applies
# identically here: `/` was still an unexamined stopping character a
# malformed continuation could hide behind. Including it in the run means
# `plain1` now captures "191X/192X" whole, `is_valid_edtf` correctly
# rejects that (not a valid single bound), and the entire match is left
# alone - exactly the outcome every other malformed-neighbor shape already
# gets. This does not reopen a way to swallow ordinary prose: prose never
# glues a `/`-joined, space-free run of word/hyphen/qualifier characters
# onto a date with nothing between them, so a genuine "... to Fairview"
# continuation (with its own leading space) still stops the run exactly as
# before.
#
# Round 6 (post-merge Codex review, two findings on this same pattern):
#
# Finding 1 - round 5's fix above only closed the gap for the BRACKET-first
# alternative, because `plain1` is unanchored on the right: it swallows the
# ENTIRE remaining eligible run, extra slash-joined parts included, into one
# span that then fails validation as a whole. The mirror-image malformed
# value - `1910/[..1900]/1920` (PLAIN-first, with a trailing `/1920` after
# the bracket) - has no equivalent right-side anchor: the old `plain2`
# alternative only had to find SOME prefix immediately followed by
# `/\[\.\.YYYY...\]`, and stopped looking the moment it found one, leaving
# `/1920` dangling next to a real-looking translation ("1910 to before
# 1900/1920"). Adding a "no continuation" check to the right of `plain2`'s
# bracket (a `(?![\w?~/-])` lookahead after the closing `]`) closes that gap
# - but on its own is NOT sufficient: with only that lookahead added, this
# same string still partially translates, just via the OTHER alternative -
# `[..1900]/1920` (ignoring the leading `1910/` entirely) is a well-formed
# bracket-first match in its own right, and nothing stopped the
# bracket-first alternative from starting mid-string, oblivious to the
# `1910/` sitting immediately before it. So the fix is two lookarounds, not
# one: the bracket-first alternative also gains a `(?<![\w?~/-])` lookbehind
# immediately before its own `\[\.\.`, refusing to start a match when
# directly glued (no separating space) to more of this same permissive
# class on its left. With both lookarounds in place, `1910/[..1900]/1920`
# has no position left where either alternative can match at all, and the
# whole malformed value is left exactly as written - the same outcome
# round 5 already established for its own mirror shape.
#
# Finding 2 - the OLD `plain2` alternative
# (`(?P<plain2>[\w?~/-]+)/\[\.\.`) made the plain-first orientation
# quadratic on a long run of eligible characters with no real bracket
# anywhere in reach (a garbled OCR line, a pasted URL-like string): at
# EVERY one of the run's ~n start positions, the engine greedily consumed
# the rest of the run and then backtracked it one character at a time
# looking for a `/\[\.\.` that was never going to appear - an O(n) failure
# repeated at O(n) positions, O(n^2) overall (measured at ~3.5s for a
# 20,000-character run, versus ~1ms for the bracket-first alternative on
# the same input, which fails FAST at almost every position because it is
# anchored on a 4-character literal prefix instead of an open-ended
# backtrack). The fix removes the backtracking rather than tuning it: the
# plain-first alternative no longer captures its own leading plain text
# inside the regex at all - it matches only the small, structurally-bounded
# anchor `/\[\.\.YYYY...\]` (the same shape that already makes the
# bracket-first alternative cheap), which fails in O(1) at almost every
# position in a long non-matching run for the same reason the bracket-first
# alternative already did. `_translate_date_before_slash` recovers the
# plain prefix afterward with a plain Python backward walk from the match's
# own start (see its docstring) - work proportional to the length of a REAL
# prefix next to a REAL bracket, never to the length of an unrelated run
# that was never going to match anyway. `_apply_date_before_slash`
# (replacing a direct `.sub()` call - see its own docstring) exists because
# widening a match backward like this is something `re.sub` itself cannot
# do: it only ever replaces the literal span its regex matched.
_DATE_BEFORE_SLASH_RE = re.compile(
    r'(?<![\w?~/-])\[\.\.(?P<by1>\d{4})(?:-(?P<bm1>\d{2}))?(?:-(?P<bd1>\d{2}))?\]'
    r'/(?P<plain1>[\w?~/-]+)'
    r'|/\[\.\.(?P<by2>\d{4})(?:-(?P<bm2>\d{2}))?(?:-(?P<bd2>\d{2}))?\](?![\w?~/-])',
)

# Parses a plain bound already CONFIRMED valid (`is_valid_edtf`) by
# `_translate_date_before_slash` into the pieces `_format_edtf_decade`/
# `_format_edtf_ymd`/`_apply_edtf_qualifier` need for wording - never used to
# DECIDE validity (that is `is_valid_edtf`'s job alone; see
# `_DATE_BEFORE_SLASH_RE`'s comment). Structurally mirrors the non-bracket
# entries of `_lib._EDTF_PATTERNS` (decade, and year with optional
# component-level `~` before month/day plus an optional trailing `?`/`~`),
# so anything `is_valid_edtf` accepts as a plain bound is guaranteed to
# match one of this pattern's two alternatives - `_translate_date_before_
# slash` asserts that invariant rather than silently trusting it.
_PLAIN_BOUND_SHAPE_RE = re.compile(
    r'^(?P<decade>\d{3}X)$'
    r'|^(?P<year>\d{4})(?:-(?P<mq>~)?(?P<month>\d{2}))?'
    r'(?:-(?P<dq>~)?(?P<day>\d{2}))?(?P<tq>[?~])?$'
)

# Single-character membership test for the same permissive class
# `_DATE_BEFORE_SLASH_RE`'s `plain1` (and, before round 6, `plain2`)
# captures - used by `_translate_date_before_slash`'s backward walk (round 6
# finding 2) to recover the plain-first alternative's leading bound one
# character at a time, replicating exactly what the old `plain2` capture
# group would have matched, without that group's own quadratic
# backtracking (see `_DATE_BEFORE_SLASH_RE`'s comment).
_PLAIN_BOUND_CHAR_RE = re.compile(r'[\w?~/-]')

_MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June', 'July',
                'August', 'September', 'October', 'November', 'December')


def _strip_claim_id_paren(match: re.Match, boundary_next_char: str | None = None) -> str:
    """One `(C-xxxxxxxxxx)` match -> '' (dropped) or a single space (#144
    review finding 1; #167 finding 1 extends it to the block-level boundary).

    The regex eats an optional single LEADING space along with the
    parenthetical, so a trailing sentence like " (C-xxx)." collapses cleanly
    to "." with no orphan space. But that leading-space consumption has
    nothing to say about what follows the match: a hand-edited parenthetical
    sitting directly against the next word with no space of its own
    ("record(C-xxx)confirms") loses its ONLY separator and the two words run
    together ("recordconfirms"). Reinserting a single space whenever the
    character right after the match is an ordinary word character (not
    whitespace, not punctuation, not the end of the string) restores that
    separator without ever double-spacing the already-correct case where a
    space or punctuation mark already follows.

    `boundary_next_char` covers the one case this match's OWN string can't
    answer: `_scrub_internal_encoding` is called per literal-text SPAN
    inside `_inline_html`'s loop, so a claim-id-paren sitting at the very
    END of a span that is immediately followed - in the FULL original text -
    by a different matched inline construct (`**bold**`, a markdown link, a
    wikilink) has nothing after it within `match.string`; `end < len(text)`
    is false even though, in the real text, a word character effectively
    follows right away. `end == len(text)` is exactly the "this match is at
    the true end of whatever string it was given" case, so only then do we
    fall back to the caller-supplied boundary character - any match that
    has real trailing text within its own string (including an earlier
    claim-id-paren followed by more claim-id-parens) is unaffected and
    keeps deciding from its own `text[end]` as before."""
    end = match.end()
    text = match.string
    if end < len(text):
        next_char = text[end]
    else:
        next_char = boundary_next_char
    if next_char is not None and next_char.isalnum():
        return ' '
    return ''


def _redact_bare_id(match: re.Match, boundary_next_char: str | None = None) -> str:
    """One bare `[PSCLHE]-xxxxxxxxxx` match -> `_BARE_ID_LABEL` (#167 finding
    2 continued - see `_BARE_ID_RE`'s docstring for why this backstop
    exists).

    Unlike `_strip_claim_id_paren`'s match, this one is never dropped to
    nothing - but `_BARE_ID_LABEL` still ends in a non-word glyph (`]`), so
    the exact same welding risk `_strip_claim_id_paren` guards against
    applies here too: a bare id sitting at the very END of a literal-text
    run that is immediately followed - in the FULL original text - by a
    different matched inline construct with no gap of its own would
    otherwise leave `_BARE_ID_LABEL`'s closing `]` jammed directly against
    the next word with no separating space
    ("...S-1111111111**note**" -> "...[record]note"). Same boundary logic
    as `_strip_claim_id_paren`: consult the match's own trailing text first,
    falling back to the caller-supplied `boundary_next_char` only when this
    match sits at the true end of whatever string it was given."""
    end = match.end()
    text = match.string
    if end < len(text):
        next_char = text[end]
    else:
        next_char = boundary_next_char
    if next_char is not None and next_char.isalnum():
        return _BARE_ID_LABEL + ' '
    return _BARE_ID_LABEL


def _format_edtf_ymd(year: str, month: str | None, day: str | None) -> str:
    """Plain English reading of one already-validated YYYY[-MM[-DD]]
    component - '1900', 'May 1900', or 'May 3, 1900'. Shared by
    `_translate_date_before` (a single bracket-qualified "before" bound) and
    `_translate_date_before_slash` (#167 finding 3, a two-sided interval
    with one bracketed bound), so both phrase a month/day the same way. Not
    to be confused with `_lib._humanize_edtf_bound`, which reads a raw EDTF
    token and uses "3 May 1900" day-before-month ordering with no comma -
    this keeps site.py's own pre-existing "May 3, 1900" wording, established
    by `_translate_date_before` before this helper was split out, so no
    already-shipped rendering changes shape."""
    if month:
        month_name = _MONTH_NAMES[int(month) - 1]
        if day:
            return f'{month_name} {int(day)}, {year}'
        return f'{month_name} {year}'
    return year


def _format_edtf_decade(decade: str) -> str:
    """Plain English reading of one already-validated `\\d{3}X` decade bound
    - '191X' -> '1910s' (post-merge Codex review of PR #174, #167 finding 3
    continued: a decade-shaped plain bound in a `[..YYYY]/191X`-style
    interval, e.g. `[..1900]/191X`, is a valid EDTF value per
    `_lib._EDTF_PATTERNS`'s own `\\d{3}X` alternative - `is_valid_edtf`
    happily accepts it - but `_DATE_BEFORE_SLASH_RE`'s plain-side
    alternatives only ever matched a four-digit year, so this genuinely
    valid interval fell through untranslated and the raw bracket notation
    leaked into reader-facing prose, exactly the class of leak this whole
    humanizing pass exists to close).

    Same formula `_decade_header` (this file's timeline/draft-queue decade
    grouping) and `_lib._humanize_edtf_bound`'s own decade branch both use
    (`int(decade[:3]) * 10`, suffixed 's') - reused here by VALUE rather than
    by importing `_lib._humanize_edtf_bound` directly, for the same reason
    `_apply_edtf_qualifier` doesn't call it either (see that function's
    docstring): it is a private (`_`-prefixed) helper of another module, and
    a decade has no month/day ordering to reconcile anyway, so matching its
    wording exactly costs nothing. A decade bound never carries a trailing
    `?`/`~` qualifier in this dialect - `_EDTF_PATTERNS`'s `\\d{3}X` pattern
    allows no suffix at all - so, unlike `_format_edtf_ymd`, this has no
    `_apply_edtf_qualifier` wrapping to worry about."""
    return f'{int(decade[:3]) * 10}s'


def _apply_edtf_qualifier(label: str, qualifier: str | None) -> str:
    """Wrap an already-`_format_edtf_ymd`-formatted label with this
    archive's EDTF qualifier wording (adversarial review of #167 finding 3):
    `?` (uncertain) -> '<label> (unconfirmed)', `~` (approximate) ->
    'about <label>'. These are the only two qualifier characters this
    archive's EDTF dialect recognises (`_lib._EDTF_PATTERNS`); `None` (no
    qualifier) returns `label` unchanged.

    Reuses `_lib._humanize_edtf_bound`'s existing wording verbatim rather
    than inventing new phrasing, but does NOT call that function directly -
    it reads a raw EDTF token and renders day-before-month with no comma
    ("3 May 1900"), while `_format_edtf_ymd` deliberately keeps site.py's
    own pre-existing "May 3, 1900" ordering (see its own docstring). This
    helper applies just the qualifier VOCABULARY on top of a label already
    formatted the site.py way, so the two date orderings never mix within
    one rendered phrase."""
    if qualifier == '?':
        return f'{label} (unconfirmed)'
    if qualifier == '~':
        return f'about {label}'
    return label


def _translate_date_before(match: re.Match) -> str:
    """One `[..YYYY[-MM[-DD]]]` match -> the plain phrase base.html's date-
    notation legend already uses for this form ("before <date>"), so prose
    and the legend never teach the reader two different words for the same
    mark.

    Two guards keep this from ever emitting a wrong or broken reading (#144
    review findings 2 and 5):
      - The matched year/month/day is validated as a real calendar date
        (via `_lib.is_valid_edtf`, the same validator `process.py`/`claim.py`
        use for `--date`) before any translation happens. A syntactically-
        matching but impossible bound - `[..1900-02-31]` (no such day),
        `[..1900-13-01]` (no such month) - is left exactly as written rather
        than rendered as a nonsensical "before February 31, 1900" or
        silently reduced to "before 1900" by just dropping the bad groups.
      - A bracket sitting directly against a `/` (`[..1900]/1910` or
        `1900/[..1910]`) is one bound of a two-sided EDTF interval, not a
        standalone "before" date, and this function only ever renders a
        single "before X" phrase - it has no way to also speak the OTHER
        side of the interval. `_scrub_internal_encoding` runs
        `_DATE_BEFORE_SLASH_RE`/`_translate_date_before_slash` FIRST (#167
        finding 3), which recognizes and fully translates the specific
        two-sided shape "one bracketed bound, one plain bound" - so by the
        time this function's own regex (`_DATE_BEFORE_RE`, which cannot see
        across the `/` at all) runs, that shape is already gone from the
        text. This guard therefore now only ever fires for the shapes the
        slash translator does NOT handle - chiefly `[..YYYY]/[..YYYY]` (both
        sides bracketed), which stays deliberately out of scope (see
        `_translate_date_before_slash`'s docstring) - and this bracket is
        still left exactly as written rather than guessed at.
    """
    text = match.string
    start, end = match.start(), match.end()
    if (start > 0 and text[start - 1] == '/') or (end < len(text) and text[end] == '/'):
        return match.group(0)
    year, month, day = match.group(1), match.group(2), match.group(3)
    bare = year
    if month:
        bare += f'-{month}'
        if day:
            bare += f'-{day}'
    if not is_valid_edtf(bare):
        return match.group(0)
    return f'before {_format_edtf_ymd(year, month, day)}'


def _translate_date_after(match: re.Match) -> str:
    """One `[YYYY[-MM[-DD]]..]` match -> "after <date>", the word base.html's
    date-notation legend uses for the after-form (SPEC §11, #206).

    The same two guards as `_translate_date_before`, for the same reasons: an
    impossible bound (`[1900-02-31..]`) fails `is_valid_edtf` and is left as
    written, and a bracket sitting against a `/` is one bound of an interval
    this one-phrase translator cannot speak for, so it is left alone too.
    """
    text = match.string
    start, end = match.start(), match.end()
    if (start > 0 and text[start - 1] == '/') or (end < len(text) and text[end] == '/'):
        return match.group(0)
    year, month, day = match.group(1), match.group(2), match.group(3)
    bare = year
    if month:
        bare += f'-{month}'
        if day:
            bare += f'-{day}'
    if not is_valid_edtf(bare):
        return match.group(0)
    return f'after {_format_edtf_ymd(year, month, day)}'


def _translate_date_before_slash(match: re.Match) -> tuple[str, int, int]:
    """One two-sided EDTF interval, exactly one side a `[..YYYY[-MM[-DD]]]`
    bracket and the other a plain `YYYY[-MM[-DD]]`, joined by `/` -> a
    `(replacement, start, end)` triple: both bounds in plain English (#167
    finding 3), e.g. `[..1900]/1910` -> "before 1900 to 1910" and
    `1900/[..1910]` -> "1900 to before 1910", plus the span of `match.string`
    that replacement covers. `_apply_date_before_slash` is the caller that
    actually performs the substitution using that span (see its docstring
    for why `start`/`end` are returned rather than always trusting
    `match.span()`).

    Before this, `_translate_date_before`'s own adjacency guard (see its
    docstring) deliberately left the WHOLE interval untouched rather than
    translate only the bracketed half and leave the other half raw - safe,
    but incomplete: it never came back to finish the one shape it CAN render
    completely and correctly. That left raw `[..YYYY]/YYYY`-style notation
    on the reader-facing page for exactly the sentence the humanizer exists
    to fix. This function is `_scrub_internal_encoding`'s FIRST date-bracket
    pass (before `_DATE_BEFORE_RE`/`_translate_date_before`), so it sees -
    and consumes - the bracket together with its `/` and the other bound
    before the single-bracket translator or its "leave the whole interval
    alone" guard ever gets a chance to fire on the now-already-handled
    bracket.

    `[..YYYY]/[..YYYY]` (BOTH sides bracketed) is NOT matched here and
    stays out of scope, left untouched by `_translate_date_before`'s
    existing guard exactly as before this fix: `_lib.humanize_edtf` - the
    established model for this project's interval wording (a slash splits
    on `/`, humanizes each side, joins as "X to Y") - has no existing
    phrasing for a bracket on BOTH sides of a slash either, so this would be
    inventing vocabulary with no precedent anywhere in the codebase rather
    than reusing established wording; left as a clearly-flagged narrowing of
    this fix's coverage rather than guessed at.

    Each side is validated with `is_valid_edtf` exactly as
    `_translate_date_before` validates its single bound - either side
    failing validation (e.g. `[..1900-13-01]/1910`, no such month) leaves
    the WHOLE match untouched rather than translate one real bound next to
    one bogus one. As of the round-4 redesign (see `_DATE_BEFORE_SLASH_RE`'s
    comment), the plain side's validation runs on the ENTIRE captured
    `plain1`/`plain2` span exactly as captured - not a hand-reconstructed
    "bare" string - so any malformed neighbor text the regex's permissive
    capture swept in (a dangling `-05`, a glued-on leading letter) makes
    that `is_valid_edtf` call fail and the whole match is left untouched,
    with no separate boundary check needed.

    The plain side may also carry a trailing `?`/`~` EDTF qualifier
    (adversarial review of #167 finding 3): `[..1900]/1910?` -> "before
    1900 to 1910 (unconfirmed)", `1900?/[..1910]` -> "1900 (unconfirmed) to
    before 1910" - `is_valid_edtf` itself accepts a trailing `?`/`~` on a
    year/month/day component (`_lib._EDTF_PATTERNS`), so the qualifier is
    part of what gets validated, not stripped first. `_apply_edtf_qualifier`
    supplies the wording. The bracket side never carries a qualifier in
    this dialect (`_EDTF_PATTERNS`'s bracket form allows no `?`/`~` inside
    `[..]` at all), so only the plain side's label is ever wrapped.

    The plain side may ALSO carry a component-level `~` sitting before the
    month or day instead of trailing the whole date (fresh Codex finding on
    this same pipeline): `[..1900]/1910-~06` -> "before 1900 to about June
    1910", `1910-~06/[..1900]` -> "about June 1910 to before 1900". This is
    folded into the same wrap `_apply_edtf_qualifier` already does for a
    trailing marker rather than given its own phrasing - `_lib.
    _humanize_edtf_bound` already treats a component-level `~` exactly like
    a trailing one (it only ever checks "is `~` present anywhere in this
    token", never WHERE), so there is no established wording to invent here.
    A trailing `?`/`~` and a component-level `~` are not mutually exclusive
    in the grammar (`1910-~06?` is valid too); when both are present the
    trailing `?` wins - the same "uncertain beats approximate" precedence
    `_humanize_edtf_bound` already applies for a component carrying both
    markers at once. `is_valid_edtf` calendar-validates the whole qualified
    string via `edtf_bounds`, so a component-level `~` next to a genuinely
    impossible month/day - e.g. `[..1900]/1910-~13` (no month 13) - still
    leaves the WHOLE match untouched, exactly like the trailing-qualifier
    case above.

    The plain side may ALSO be written in this archive's decade shape
    (post-merge Codex review of PR #174, #167 finding 3 continued):
    `[..1900]/191X` -> "before 1900 to 1910s", `191X/[..1900]` -> "1910s to
    before 1900". `is_valid_edtf` already accepted a decade bound here
    before this fix - `_lib._EDTF_PATTERNS`'s `\\d{3}X` alternative is a
    standalone valid EDTF shape. Formatted via `_format_edtf_decade` (see
    its own docstring for why this reuses `_decade_header`'s established
    "1910s" wording by value rather than importing `_lib._humanize_edtf_
    bound` directly). A decade bound never carries a `?`/`~` qualifier in
    this dialect, so it skips `_apply_edtf_qualifier` entirely rather than
    being wrapped with one.

    Round 6 (see `_DATE_BEFORE_SLASH_RE`'s comment): the plain-first
    alternative (`by2`/`bm2`/`bd2` matched, `by1` is `None`) no longer
    captures its own leading plain bound inside the regex - only the anchor
    `/[..YYYY...]` is matched, so `match.start()` lands on the separating
    `/` itself. The plain bound is recovered here by walking backward
    through `match.string` one character at a time while each character
    belongs to the same permissive class the old `plain2` group captured
    (`_PLAIN_BOUND_CHAR_RE`), stopping at the first character that doesn't -
    exactly the extent the old greedy-with-backtrack `plain2` capture would
    have found, computed without ever backtracking (that backtracking, at
    every start position across a long non-matching run, is what made the
    plain-first orientation quadratic - see `_DATE_BEFORE_SLASH_RE`'s
    comment). When the walk finds no eligible character immediately before
    the anchor's `/` (an empty recovered bound), that mirrors what the old
    `plain2` alternative - which required one or more characters (`+`) -
    would never have matched in the first place, so the anchor is left
    exactly as written rather than treated as a bound with an empty label.
    """
    text = match.string
    start, end = match.start(), match.end()
    g = match.groupdict()
    bracket_first = g['by1'] is not None
    if bracket_first:
        b_year, b_month, b_day = g['by1'], g['bm1'], g['bd1']
        plain_text = g['plain1']
    else:
        b_year, b_month, b_day = g['by2'], g['bm2'], g['bd2']
        # `start` is the separating `/` (see this function's docstring) -
        # walk backward from just before it to recover the plain bound the
        # old `plain2` capture group would have matched, without that
        # group's own quadratic backtracking.
        i = start
        while i > 0 and _PLAIN_BOUND_CHAR_RE.match(text[i - 1]):
            i -= 1
        plain_text = text[i:start]
        start = i
        if not plain_text:
            # No eligible character immediately precedes the anchor - the
            # old `plain2` alternative (one-or-more, `+`) would never have
            # matched here either. Leave the anchor exactly as written.
            return text[start:end], start, end

    def _bare(year: str, month: str | None, day: str | None) -> str:
        v = year
        if month:
            v += f'-{month}'
            if day:
                v += f'-{day}'
        return v

    # `plain_text` is exactly what the backward walk (or, for the
    # bracket-first alternative, `_DATE_BEFORE_SLASH_RE` itself) recovered -
    # qualifier markers, decade `X`, and any malformed neighbor text all
    # included, none of it pre-stripped - so this one `is_valid_edtf` call
    # both decides whether the plain side is a genuine bound AND rejects
    # anything the permissive capture swept in that isn't (see this
    # function's docstring).
    #
    # The plain side must be a single BOUND, never an interval of its own -
    # `is_valid_edtf` alone doesn't enforce that (post-merge Codex review,
    # round 5): capturing `/` widened the net to catch `[..1900]/191X/192X`
    # (three parts - never a valid EDTF shape at all), but `is_valid_edtf`
    # happily accepts "191X/192X" as a perfectly valid two-sided interval IN
    # ITS OWN RIGHT (decade to decade, no brackets needed) - a true fact
    # about that substring alone, just not the question being asked here.
    # Rejecting outright on any `/` still inside `plain_text` closes this
    # without weakening the check for every other malformed shape: a real
    # single bound (year, decade, with its own optional qualifier) never
    # legitimately contains a slash.
    if ('/' in plain_text or not is_valid_edtf(_bare(b_year, b_month, b_day))
            or not is_valid_edtf(plain_text)):
        return text[start:end], start, end

    before_label = f'before {_format_edtf_ymd(b_year, b_month, b_day)}'

    # `plain_text` just passed `is_valid_edtf`, which recognizes exactly the
    # shapes `_PLAIN_BOUND_SHAPE_RE` parses (see that pattern's comment) - so
    # `shape` matching is a guaranteed consequence of the check above, not a
    # fresh gate; the assert documents that invariant instead of quietly
    # trusting it.
    shape = _PLAIN_BOUND_SHAPE_RE.match(plain_text)
    assert shape is not None, f'is_valid_edtf accepted {plain_text!r} but _PLAIN_BOUND_SHAPE_RE did not'
    decade = shape.group('decade')
    if decade is not None:
        # A decade bound never carries a `?`/`~` qualifier in this dialect
        # (see this function's docstring), so it skips
        # `_apply_edtf_qualifier` entirely.
        plain_label = _format_edtf_decade(decade)
    else:
        # Reconcile a trailing `?`/`~` (`tq`) with a leading component-level
        # `~` (`mq`/`dq`) into the single qualifier `_apply_edtf_qualifier`
        # already knows how to wrap - the two are not mutually exclusive in
        # the grammar (`1910-~06?` is valid), so a bare "is either present"
        # check would lose whichever the wording actually needs. `_lib.
        # _humanize_edtf_bound` prefers "not sure at all" (`?`) over
        # "roughly right" (`~`) when one component carries both; this
        # mirrors that same precedence rather than inventing a new rule.
        p_qualifier = shape.group('tq')
        if p_qualifier != '?' and (shape.group('mq') or shape.group('dq')):
            p_qualifier = '~'
        plain_label = _apply_edtf_qualifier(
            _format_edtf_ymd(shape.group('year'), shape.group('month'), shape.group('day')),
            p_qualifier)
    if bracket_first:
        return f'{before_label} to {plain_label}', start, end
    return f'{plain_label} to {before_label}', start, end


def _apply_date_before_slash(text: str) -> str:
    """Runs `_DATE_BEFORE_SLASH_RE` over `text` and applies
    `_translate_date_before_slash` to each match, replacing a plain
    `_DATE_BEFORE_SLASH_RE.sub(_translate_date_before_slash, text)` call
    (round 6, see `_DATE_BEFORE_SLASH_RE`'s comment and
    `_translate_date_before_slash`'s docstring). `re.sub` can only ever
    replace the exact span its own regex matched; the plain-first
    alternative's match span no longer includes its leading plain bound
    (recovered separately by a backward walk, to avoid that capture group's
    own quadratic backtracking), so the replaced span for that alternative
    must be WIDENED beyond what the regex itself matched - something
    `re.sub` has no way to do. This function performs that widening by
    hand: it walks `_DATE_BEFORE_SLASH_RE`'s matches left to right and, for
    each one, uses the `(replacement, start, end)` triple
    `_translate_date_before_slash` returns - `start`/`end`, not
    `match.span()` - to decide how much of `text` the replacement covers.

    `start < pos` (the widened start reaching back before the end of the
    previous replacement) should never happen: whatever immediately
    follows any successful match here is guaranteed NOT to belong to the
    shared permissive character class - the bracket-first alternative's
    `plain1` is greedy and unbounded, so it would already have swallowed
    such a character itself, and the plain-first alternative's own
    trailing `(?![\\w?~/-])` lookahead (round 6) requires it directly. That
    in turn means a later match's backward walk can never reach back past
    an earlier match's end. The check is defensive - skip rather than
    corrupt output if that invariant is ever wrong - not a case this is
    known to hit."""
    pieces = []
    pos = 0
    for m in _DATE_BEFORE_SLASH_RE.finditer(text):
        replacement, start, end = _translate_date_before_slash(m)
        if start < pos:
            continue
        pieces.append(text[pos:start])
        pieces.append(replacement)
        pos = end
    pieces.append(text[pos:])
    return ''.join(pieces)


def _scrub_internal_encoding(text: str, next_char: str | None = None) -> str:
    """Remove/translate internal-only encoding that must never reach reader-
    facing prose (#140): a bare claim-id parenthetical is dropped outright
    (spacing preserved, #144 finding 1; boundary-aware, #167 finding 1), a
    bare `[PSCLHE]-xxxxxxxxxx`-shaped citation id that reached here unlinked
    is replaced with a generic placeholder (boundary-aware the same way -
    #167 finding 2 continued, see `_BARE_ID_RE`'s docstring), a raw
    `[..YYYY]`-shaped "before" date is translated to plain English when it
    validates as a real date and stands alone (not one bound of a `/`
    interval - #144 findings 2 and 5), and a two-sided interval with exactly
    one bracketed bound is translated in full - both bounds in plain
    English, including a decade-shaped plain bound (#167 finding 3;
    post-merge Codex review of PR #174 extended this to `\\d{3}X` decade
    bounds). Applied to raw value/notes/body text BEFORE
    any HTML escaping, so callers doing their own index-based substitutions
    afterward (e.g. the timeline's place-mention span) see only the
    already-scrubbed text.

    The claim-id-paren pass runs BEFORE the bare-id pass deliberately: a
    well-formed `(C-xxxxxxxxxx)` parenthetical must be fully consumed - and
    its own smart-spacing logic applied - as ONE unit first, or the bare-id
    pass would rewrite the id INSIDE the parens first (`(C-xxx)` ->
    `([record])`), and `_CLAIM_ID_PAREN_RE` would then no longer recognize
    the now-different text as its own pattern at all, silently losing the
    drop-the-whole-parenthetical behavior #144/#167 finding 1 established.

    `next_char`, when given, is the character that immediately follows
    `text` in the CALLER's full original string (not necessarily reflected
    anywhere inside `text` itself) - see `_strip_claim_id_paren`'s docstring
    for why `_inline_html` needs to pass this for a literal-text run that
    ends exactly where a different matched inline construct begins."""
    if not text:
        return text
    text = _CLAIM_ID_PAREN_RE.sub(lambda m: _strip_claim_id_paren(m, next_char), text)
    text = _BARE_ID_RE.sub(lambda m: _redact_bare_id(m, next_char), text)
    text = _apply_date_before_slash(text)
    text = _DATE_BEFORE_RE.sub(_translate_date_before, text)
    text = _DATE_AFTER_RE.sub(_translate_date_after, text)
    return text


def _prose_to_html(text: str, render_token, render_embed=None, *, drop_private: bool = False,
                   keep_event=None) -> str:
    """Convert a simple markdown block to HTML using only the stdlib.

    The profile prose format is deliberately simple (TOOLING §12: "headings,
    bold, lists, links"), so a full markdown library is unwarranted. We split
    on blank lines into blocks; a block is a heading, a bullet list, or a
    paragraph. Inline formatting (links, tokens, bold) is applied per line via
    `_inline_html`. Headings below the page H1 render as `<h3>` so they sit
    under the section's own `<h2>` ("Biography", "Stories") without competing
    with it.

    `drop_private=True` (a public/standalone build) strips `<!-- private -->…
    <!-- /private -->` fenced prose before rendering; the linked preview keeps
    the content and only removes the marker comments.

    Internal-only encoding (`_scrub_internal_encoding`, #140) is NOT applied
    here as a pre-pass over the raw block - it runs inside `_inline_html`
    instead, per literal-text span, after markdown links/tokens/bold are
    already identified (#144 finding 3; see that function's docstring for
    why a whole-block pre-pass corrupts a link target that happens to
    contain a claim-id- or date-bracket-shaped substring).

    `keep_event(e_id)` says which events this build links. A link to any
    other event becomes the words the owner typed for it, and a bare one is
    dropped with its gap (`_lib.unlink_event_links`, SPEC §21a): with no
    `keep_event`, no event is linked, so a caller that forgets fails closed.
    """
    if text:
        text = apply_private_fence(text, drop=drop_private)
    if text:
        text = (unlink_event_links(text, keep_event) if keep_event is not None
                else unlink_event_links(text))
    if not text or not text.strip():
        return ''
    lines = text.replace('\r\n', '\n').split('\n')
    blocks: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if render_embed is not None:
            emb = _EMBED_RE.match(line)
            if emb:
                fig = render_embed(link_parts(emb.group(1))[0], (emb.group(2) or '').strip())
                if fig:
                    blocks.append(fig)
                i += 1
                continue
        heading = _HEADING_RE.match(line)
        if heading:
            blocks.append(f'<h3>{_inline_html(heading.group(2).strip(), render_token)}</h3>')
            i += 1
            continue
        if _LIST_RE.match(line):
            items: list[str] = []
            while i < n and _LIST_RE.match(lines[i]):
                items.append(
                    f'<li>{_inline_html(_LIST_RE.match(lines[i]).group(1).strip(), render_token)}</li>'
                )
                i += 1
            blocks.append('<ul>' + ''.join(items) + '</ul>')
            continue
        # Paragraph: gather consecutive non-blank, non-heading, non-list lines.
        para: list[str] = []
        while i < n and lines[i].strip() and not _HEADING_RE.match(lines[i]) and not _LIST_RE.match(lines[i]):
            para.append(lines[i].strip())
            i += 1
        blocks.append(f'<p>{_inline_html(" ".join(para), render_token)}</p>')
    return '\n'.join(blocks)


def _extract_section(body: str, heading: str) -> str | None:
    """Return the body of a `## {heading}` section, or None.

    Used for the biography prose, which lives in the person `.md` body, not the
    index (TOOLING §12). The placeholder `*(none yet)*` reads as empty so a
    skeleton section never renders an empty card.
    """
    pat = re.compile(
        r'^##\s+' + re.escape(heading) + r'\s*\r?\n(.*?)(?=^## |\Z)',
        re.S | re.M,
    )
    m = pat.search(body)
    if not m:
        return None
    content = m.group(1).strip()
    if not content or content in ('*(none yet)*', '(none yet)'):
        return None
    return content


def _question_block_body(block: str) -> str:
    """A `## Q:` block's body: its own heading line dropped, cut before the
    next markdown heading of any level (issue #117).

    `_lib.parse_question_blocks` splits purely on `## Q:` boundaries (see its
    own docstring): fed a WHOLE research file, as `_lib.parse_questions` does
    for a person's own '## Open Questions' section, the LAST question block
    in that file keeps everything that follows it too - `## Research Log`,
    whatever the SPEC §16 scaffold puts next - because
    nothing in that split stops at a heading of any OTHER level. That reach
    never mattered before: the only existing reader of a block's raw text
    (report.py's answerable-questions section) only keyword-searches it. A
    person's page RENDERS it, so an untrimmed block would show someone's
    Research Log as if it were part of an unrelated open
    question. This stops at the same boundary `_extract_section` respects
    for every other person-page section - the next `## ` heading, of any
    kind - and drops the block's own heading line, since the template shows
    that heading text on its own.
    """
    _first_line, _sep, rest = block.partition('\n')
    m = re.search(r'^## ', rest, re.M)
    return rest[:m.start()] if m else rest


# ── Dates ───────────────────────────────────────────────────────────────────

def _decade_header(date_edtf: str | None) -> str | None:
    """EDTF date → '1880s' decade label, or None when undated.

    Mirrors views.py `_decade_from_edtf`: read the decade from the *display*
    EDTF, not from the widened date_min (an approximate '1840~' has date_min
    '1839-01-01' and would land in the wrong decade). Duplicated rather than
    imported - tools never import tools (TOOLING §15).
    """
    if not date_edtf:
        return None
    edtf = date_edtf.split('/')[0].strip().lstrip('[.').rstrip('~?]')
    if len(edtf) >= 4 and edtf[:3].isdigit() and edtf[3] in ('X', 'x'):
        return f'{int(edtf[:3]) * 10}s'
    try:
        return f'{(int(edtf[:4]) // 10) * 10}s'
    except (ValueError, IndexError):
        return None


# ── Places ──────────────────────────────────────────────────────────────────

# A place label's leading hierarchical component (#127 reopened) is bounded
# by its first top-level COMMA only - "Millbrook" out of "Millbrook, Dutchess
# County, New York". Any parenthetical is elaboration (a nested list of
# narrower places), never a new hierarchy level, so it is stripped before
# that comma search runs: "Rome, Milan, Paris, Lyon" inside "Italy and
# France (Rome, Milan, Paris, Lyon)" must never be mistaken for the label's
# OWN top-level comma. See `_place_leading_parts` for what happens to the
# word "and" inside that leading component.
_PLACE_PARENTHETICAL_RE = re.compile(r'\([^()]*\)')
_PLACE_AND_RE = re.compile(r'\band\b', re.IGNORECASE)


def _place_leading_component(place_label: str) -> str:
    """`place_label`'s leading hierarchical component - the text before its
    first top-level comma (parentheticals stripped first) - or the label
    unchanged when it has no top-level comma at all. See
    `_place_leading_parts` and `_place_mention_span`."""
    label = place_label or ''
    without_parens = _PLACE_PARENTHETICAL_RE.sub('', label)
    comma = without_parens.find(',')
    leading = without_parens[:comma] if comma != -1 else without_parens
    return leading.strip()


def _place_leading_parts(place_label: str) -> list[str]:
    """The name(s) that must ALL be found - as one coordinated expression,
    not merely anywhere independently (#127 reopened, finding 2 follow-up;
    see `_match_coordinated_place_parts`) - before the leading component
    counts as "already stated" (#127 reopened, adversarial-review
    follow-up).

    Comma marks a HIERARCHY in this codebase's free-text `place_text`
    convention (city, county, state - each broader than the last), so
    `_place_leading_component` already cuts there: dropping the broader
    units only loses precision, never identity, so a match on the leading
    piece alone is enough.

    "and" inside that leading component is different - it marks
    COORDINATION, not hierarchy: two peer entities forming one compound name
    ("Trinidad and Tobago", "Bosnia and Herzegovina") or a genuine list of
    two different places ("Italy and France"). Matching just the first of
    those and suppressing the whole tag does not lose precision, it changes
    what place is actually named - "born in Trinidad" is not the same fact
    as "born in Trinidad and Tobago" (there is also a Trinidad, Colorado and
    a Trinidad, Cuba). So every coordinate part returned here must appear
    together, in order, as the label's own "part1 ... and ... part2"
    expression (`_match_coordinated_place_parts`) before suppression is
    safe; two parts scattered across unrelated clauses of the sentence do
    not count, and neither does one part missing outright - the full
    trailing tag still has to print rather than silently drop (or
    misattribute) the part the sentence never actually named as one place.

    "Italy and France (Rome, Milan, Paris, Lyon)" still resolves to
    `["Italy", "France"]` - the parenthetical never reaches this function at
    all, having already been stripped out in `_place_leading_component`."""
    leading = _place_leading_component(place_label)
    if not leading:
        return []
    if not _PLACE_AND_RE.search(leading):
        return [leading]
    parts = [p.strip() for p in _PLACE_AND_RE.split(leading)]
    return [p for p in parts if p]


def _match_place_words(value: str, label: str) -> tuple[int, int] | None:
    """Whole-word, loose-punctuation search for `label`'s words in `value`
    (the matching rules `_place_mention_span` documents); span in `value`'s
    coordinates, or None."""
    words = re.findall(r'\w+', label or '')
    if not words or not value:
        return None
    pattern = r'\b' + r'\W+'.join(re.escape(w) for w in words) + r'\b'
    match = re.search(pattern, value, re.IGNORECASE)
    return match.span() if match else None


# A leading-component match (below) only ever tests a FRAGMENT of a place
# label's full text - "Washington" out of "Washington, D.C." - and a bare
# word that short can just as easily be something else entirely: a
# surname, a person's given name, an unrelated common noun. The WHOLE-label
# match `_place_mention_span` always tries first does not have this problem
# (matching several of a label's words together, in order, is specific
# enough on its own), so this gate applies only to the fallback path.
#
# Real, concrete failure (post-merge Codex review of #180, finding 1): claim
# value "Met George Washington while visiting" against place_text
# "Washington, D.C." - "Washington" the SURNAME satisfies a bare word search
# with nothing to tell it apart from Washington the place, so the old code
# suppressed the sentence's real (different, unstated) location and, when
# the place was linkable, wrapped a place-page link around a person's own
# name. Requiring the matched word(s) to sit right after a preposition this
# codebase's own prose actually uses for places ("born IN Millbrook",
# "moved TO Millbrook to farm", "resided AT the family home", "traveled
# THROUGH Italy") is a cheap, reliable enough signal that the match is
# functioning as a place in this sentence, not merely a name that happens to
# share the place's words - a person is never introduced as "the local
# grocer, in George Washington" the way a place is "born in Millbrook".
# List built from every leading-component/coordinated-parts case already
# proven out in tests/test_site.py, plus the handful of ordinary synonyms a
# genealogist would reach for next to them.
_PLACE_CONTEXT_PREP_RE = re.compile(
    r'\b(?:in|at|to|from|near|through|into|toward|towards|via|around|outside|across)\s*$',
    re.IGNORECASE,
)


def _has_place_context(value: str, start: int) -> bool:
    """Whether `value[:start]` ends with a place-indicating preposition
    (`_PLACE_CONTEXT_PREP_RE`) immediately before a leading-component match
    starting at `start` - the syntactic-context guard `_place_mention_span`
    requires before trusting that fallback match (#180 post-merge follow-up,
    finding 1). Not applied to the whole-label match, which needs no such
    guard (see that regex's own comment)."""
    return bool(_PLACE_CONTEXT_PREP_RE.search(value[:start]))


# A coordinated pair's connective, permissive enough to bridge the shapes
# already known to occur between two coordinate place names - an elaborating
# parenthetical sitting right against the "and" ("Italy (Rome, Milan) and
# France (Paris, Lyon)"), and an Oxford-style comma immediately before it
# ("Trinidad, and Tobago") - but nothing looser than that: no unrelated
# clause, no second sentence, may sit between the two names. This is what
# makes "part1 ... and ... part2" a genuinely bounded, coordinated mention
# rather than "part1 appears somewhere, part2 appears somewhere else" (#127
# reopened, finding 2 follow-up).
#
# The optional comma closes a real regression (adversarial review, round 4
# audit): `_match_place_words` - the WHOLE-label matcher `_place_mention_span`
# always tries first - joins a label's words with a loose `\W+`, so "Trinidad,
# and Tobago" already matched a bare "Trinidad and Tobago" label outright,
# never even reaching this function. But the identical sentence, matched
# against a label carrying a trailing qualifier ("Trinidad and Tobago,
# Caribbean" - the whole-label match fails on the un-stated ", Caribbean",
# falling through to THIS coordinated-parts path), used to be silently
# rejected: the ordinary, everyday comma-before-"and" phrasing that already
# worked for the simpler label shape stopped working the moment a qualifier
# was added, with no user-visible reason why - the sentence still repeated
# the compound name in full instead of suppressing it. The comma allowed
# here is exactly as narrow as the parenthetical already was: right against
# "and", nothing else permitted around it, so a real clause boundary
# (semicolon, "a witness later traveled to") still correctly fails to match.
_PLACE_AND_GAP_RE = r'(?:\s*\([^()]*\))?\s*,?\s*\band\b\s*(?:\([^()]*\))?\s*'


def _match_coordinated_place_parts(value: str, parts: list[str]) -> tuple[int, int] | None:
    """Whether `parts` (>= 2 coordinate names from `_place_leading_parts`,
    e.g. `["Trinidad", "Tobago"]`) appear in `value` as ONE coordinated
    mention - "part1 ... and ... part2 ..." in that order, each part's own
    words matched whole-word/loose-punctuation exactly as
    `_match_place_words` does - rather than each part merely appearing
    somewhere in the sentence with no relationship to the other (#127
    reopened, finding 2 follow-up).

    Two independent `_match_place_words` calls satisfied Codex's adversarial
    example - "Born in Trinidad; a witness later traveled to Tobago" finds
    both "Trinidad" and "Tobago", even though the sentence never once names
    the compound country "Trinidad and Tobago" as the event's place, only
    two unrelated islands in two unrelated clauses. Requiring the label's
    OWN connective word ("and") to actually sit between the two matched
    names - permitting only the parenthetical elaboration the WORKING
    compound-list case already relies on (`_PLACE_AND_GAP_RE`) - rules that
    out while still matching "Italy (Rome, Milan) and France (Paris, Lyon)".

    Returns the span of the COMPLETE coordinated expression - both parts and
    whatever connects them in the sentence, e.g. "Trinidad and Tobago" out of
    "Born in Trinidad and Tobago" - not just the first part's own words (#180
    post-merge follow-up, finding 4). A caller that hangs a place-page link
    on this span (`_timeline_value_html`) needs the link to cover the whole
    compound name a reader would expect to be clickable; returning only the
    first part used to leave "and Tobago" sitting outside the link, right
    next to it, for a place registered under the full compound name. Returns
    None when no such coordinated mention exists."""
    word_patterns = []
    for part in parts:
        words = re.findall(r'\w+', part or '')
        if not words:
            return None
        word_patterns.append(r'\b' + r'\W+'.join(re.escape(w) for w in words) + r'\b')
    pattern = _PLACE_AND_GAP_RE.join(f'({p})' for p in word_patterns)
    match = re.search(pattern, value, re.IGNORECASE)
    return match.span() if match else None


def _place_mention_span(value: str, place_label: str) -> tuple[int, int] | None:
    """Where `value` already names `place_label` in its own words, or None.

    The person timeline prints the claim's sentence and then the claim's
    place, so a sentence that already says where it happened ("moved to
    Millbrook to farm") used to read "... to farm @ Millbrook" (#127), then
    "... to farm at Millbrook, Dutchess County, New York" once that first fix
    shipped (#127 reopened) - only the connector word had changed; the reader
    still saw "Millbrook" twice, once in their own sentence and once tacked
    on after it. Deciding what counts as "already named" needs more than
    `label in value`:

      - Whole words only. "Hampton" is a substring of "Southampton", and a
        plain containment test would read "married at Southampton" as already
        naming the place Hampton and drop a real, different place from the
        page. Losing a fact is worse than repeating one.
      - Punctuation and spacing between the words are matched loosely,
        because one place gets written both ways in practice: the registry
        says "Millbrook, NY" and the sentence says "Millbrook NY".

    A match against the WHOLE label is tried first - unchanged from #127's
    original fix, and still the only test a single-component label (no
    comma, no "and") ever gets. When that fails, a second try uses only the
    label's LEADING component (`_place_leading_component`): "Millbrook" out
    of "Millbrook, Dutchess County, New York", or "Italy" and "France" out
    of "Italy and France (Rome, Milan, Paris, Lyon)" (see
    `_place_leading_parts`). This is what #127 reopened changes - a sentence
    naming just that leading, reader-recognizable name now counts as already
    naming the place, even when a trailing qualifier (a county, a state)
    never gets restated in the tag. Dropping that qualifier from the
    timeline SENTENCE is no longer a dropped FACT (finding 1 follow-up):
    the matched words carry the place-page link when the place is
    registered and linkable (below), and when it is not,
    `_place_trailing_remainder` prints the qualifier itself as a plain
    continuation of the sentence instead of a duplicate "at Placename" -
    see that function for why a free-text `place_text` label's own first
    comma is a reliable enough boundary to carve a "leading name" from a
    "droppable qualifier" after all, contrary to this fix's own earlier,
    now-superseded call that no such boundary could be trusted.

    That comma-hierarchy handling breaks down, though, when the leading
    component itself coordinates two peer names with "and" - "Trinidad and
    Tobago", "Bosnia and Herzegovina" - rather than naming one place with a
    trailing qualifier (adversarial-review follow-up to #127 reopened). A
    sentence that says only "born in Trinidad" does not already name
    "Trinidad and Tobago" - Trinidad and Tobago is one specific country, and
    "Trinidad" alone is a different, ambiguous place (there is also a
    Trinidad, Colorado and a Trinidad, Cuba). Suppressing the tag there
    would not trim a qualifier, it would silently rewrite the archive's own
    recorded country into a different one. So when the leading component
    contains "and", EVERY coordinate part it names (`_place_leading_parts`)
    must appear together as one coordinated "part1 ... and ... part2"
    mention (`_match_coordinated_place_parts`, finding 2 follow-up) before
    suppression is safe - "Italy and France (Rome, Milan, Paris, Lyon)"
    only suppresses when the sentence names both "Italy" and "France" as
    that one coordinated expression, not when the two names merely occur
    somewhere, anywhere, in the sentence's unrelated clauses (Codex's
    adversarial example: "Born in Trinidad; a witness later traveled to
    Tobago" - two independent mentions of two different, unrelated facts,
    not one mention of the compound country). If the coordinated mention
    is not found at all, the full trailing tag still prints; printing a
    qualifier the reader can already half-guess is a far smaller cost than
    silently dropping - or misattributing - half of a two-part place name.
    A coordinated compound also has no natural "remainder" the way a
    hierarchy does (there is no sensible "born in Trinidad, and Tobago" the
    way there is a "moved to Millbrook, Dutchess County, New York"), so
    this shape is always either fully suppressed or fully printed, never
    given a remainder - see `_place_trailing_remainder`.

    Returning the span rather than a bare yes/no is what lets the caller hang
    the place-page link on the words already in the sentence instead of
    losing that link along with the repeated place name. When the leading
    component coordinates several parts, the span covers the WHOLE
    coordinated expression ("Trinidad and Tobago", not just "Trinidad") -
    see `_match_coordinated_place_parts` (#180 post-merge follow-up, finding
    4: a link hung on only the first part left the rest of a compound name
    sitting outside its own place-page link).

    A leading-component or coordinated-parts match (the fallback path below,
    NOT the whole-label match above) also has to clear one more bar before
    it counts as a genuine place mention at all (#180 post-merge follow-up,
    finding 1): the matched word(s) must sit right after a place-indicating
    preposition (`_has_place_context`). A short fragment like "Washington"
    is common enough as something OTHER than a place - a surname, a given
    name - that a bare word search alone is not trustworthy the way matching
    several of a label's words together in order (the whole-label match) is.
    Concrete, real failure this closes: claim value "Met George Washington
    while visiting" against place_text "Washington, D.C." - "Washington" the
    surname satisfies the leading-component word search with nothing to
    tell it apart from the place, so the sentence's own (different, unstated)
    real location was silently suppressed, and - when the place was
    registered and linkable - the person's own name got wrapped in a link to
    the Washington, D.C. place page. Requiring a preposition like "in Millbrook"
    or "to Millbrook" or "at the family home" immediately before the match is
    a cheap, reliable enough signal the match is actually functioning as a
    place in this sentence; when that context is missing, the match is
    discarded and the full trailing tag prints instead, exactly as if no
    match had been found at all - losing a possible-redundancy optimization
    is a far smaller cost than a wrong link on a person's name.
    """
    match = _match_place_words(value, place_label)
    if match is not None:
        return match
    parts = _place_leading_parts(place_label or '')
    if not parts or parts == [(place_label or '').strip()]:
        return None
    if len(parts) == 1:
        candidate = _match_place_words(value, parts[0])
    else:
        candidate = _match_coordinated_place_parts(value, parts)
    if candidate is None or not _has_place_context(value, candidate[0]):
        return None
    return candidate


def _place_trailing_remainder(value: str, place_label: str,
                               mention: tuple[int, int] | None, linkable: bool) -> str:
    """The text to print as a sentence CONTINUATION in place of the
    fully-suppressed trailing place tag, when suppressing the whole tag
    would otherwise erase real information the reader has no other way to
    recover (#127 reopened, finding 1 follow-up).

    `_place_mention_span` suppresses the trailing tag once a sentence
    already names a place's leading component ("Millbrook" out of
    "Millbrook, Dutchess County, New York") - safe when the place is
    registered and `linkable`, because the fuller label is one click away
    on the place's own page (`_timeline_value_html` hangs that link on the
    matched words). But most one-off residence/travel claims never get a
    place formally registered (SPEC.md), so for an UNLINKABLE claim, full
    suppression does not trim a qualifier - it deletes "Dutchess County,
    New York" from the archive's own record with no link anywhere to get
    it back. Printing "..., Dutchess County, New York" is the smaller
    cost: the reader's own sentence still doesn't repeat "Millbrook", and
    the county/state the record actually contains stays on the page.

    This only ever fires for the comma-HIERARCHY shape. `place_label`'s
    "leading name + droppable qualifier" structure only exists once its
    first top-level comma has been found (`_place_leading_component`) - the
    complementary remainder is everything from that comma onward,
    parentheticals stripped the same way the leading component strips them
    (so a coordination's own elaboration list, e.g. "(Rome, Milan, Paris,
    Lyon)", is never mistaken for a hierarchy's trailing qualifier). A
    label whose leading component instead coordinates peer names with
    "and" ("Trinidad and Tobago") has no such natural remainder - you
    cannot sensibly continue a sentence with "born in Trinidad, and
    Tobago" the way you can continue one with "moved to Millbrook,
    Dutchess County, New York" - so that shape keeps the prior commit's
    all-or-nothing behavior unchanged: fully suppressed when the whole
    coordinated expression is found, fully printed otherwise.

    Returns:
      - '' when there is nothing to add: no mention at all (the caller
        prints the full tag), the place IS linkable (the old behavior:
        full suppression, fuller name one click away), the sentence
        already stated the WHOLE label verbatim (nothing left to add), or
        the leading component coordinates peer names with "and" (no clean
        remainder for that shape - see above).
      - the label's own remainder text, comma included (e.g. ", Dutchess
        County, New York"), for an unlinkable claim whose sentence names
        only the label's leading hierarchical component."""
    if mention is None or linkable:
        return ''
    if _match_place_words(value, place_label) is not None:
        return ''   # the whole label was already stated verbatim
    if len(_place_leading_parts(place_label or '')) != 1:
        return ''   # "and"-coordination: no clean remainder for this shape
    end = _place_leading_name_end(place_label)
    if end is None:
        return ''
    return (place_label or '')[end:].rstrip()


def _place_leading_name_end(place_label: str) -> int | None:
    """Index in the ORIGINAL, UNSTRIPPED `place_label` immediately after its
    leading hierarchical name - the same name `_place_leading_component`
    identifies - or None when there is no leading name to find.

    `_place_trailing_remainder` (#180 post-merge follow-up, finding 3) used
    to build its remainder from `_PLACE_PARENTHETICAL_RE.sub('', place_label)`
    - the SAME blanket parenthetical strip `_place_leading_component` uses to
    keep a coordination's own elaboration list ("(Rome, Milan, Paris, Lyon)")
    from being mistaken for a hierarchy's top-level comma. That strip is
    right for finding the BOUNDARY between the leading name and the
    remainder, but wrong for the remainder's own CONTENT: a parenthetical
    sitting right after the leading name - "Millbrook (formerly Oakville),
    Dutchess County, New York" - is genuine historical information about the
    place itself, not internal encoding to scrub (that is
    `_scrub_internal_encoding`'s job, already run on `place_label` before it
    ever reaches here), and not a coordination's elaboration list either
    (there is no "and" in this label at all). Blanket-stripping it lost
    "(formerly Oakville)" from the page with no link anywhere to recover it -
    the same shape of loss finding 1's own remainder fix exists to prevent.

    The fix: find where the (parenthetical-stripped, comma-bounded) leading
    name's own words occur at the very START of the REAL label text, and
    return the end of THAT match - so the remainder below is sliced from the
    label exactly as written, parentheticals and all, with only the matched
    leading name itself removed from its front."""
    leading = _place_leading_component(place_label)
    words = re.findall(r'\w+', leading)
    if not words:
        return None
    pattern = r'^\s*' + r'\W+'.join(re.escape(w) for w in words) + r'\b'
    m = re.match(pattern, place_label or '', re.IGNORECASE)
    return m.end() if m else None


# ── Image derivatives ─────────────────────────────────────────────────────────

# Exif Orientation value -> the turn that makes the stored pixels upright.
_EXIF_UPRIGHT = ({2: Image.FLIP_LEFT_RIGHT, 3: Image.ROTATE_180, 4: Image.FLIP_TOP_BOTTOM,
                  5: Image.TRANSPOSE, 6: Image.ROTATE_270, 7: Image.TRANSVERSE,
                  8: Image.ROTATE_90} if _PIL_AVAILABLE else {})
_FACE_WIDEN = 1.56  # a face crop shows hair and shoulders, not just the face (owner: 20% more room than the first 1.3)


def _face_box(area: tuple[float, float, float, float], size: tuple[int, int]) -> tuple[int, int, int, int]:
    """The square, in pixels, that a face region is cut to, so a relative sees
    the face with a margin rather than a tight box.

    `area` is a photo tool's face region as fractions of the picture: centre
    x, centre y, width, height (MWG `Area`, `unit: normalized`). The box is
    the region widened by 56% each way, made square on its longer side and
    slid back inside the picture when it overhangs an edge (shrunk only when
    the picture is smaller than the square)."""
    cx, cy, w, h = area
    width, height = size
    side = max(w * width, h * height) * _FACE_WIDEN
    side = max(1, min(round(side), width, height))
    left = min(max(round(cx * width - side / 2), 0), width - side)
    top = min(max(round(cy * height - side / 2), 0), height - side)
    return left, top, left + side, top + side


def _picture_bytes(src: Path, max_px: int, suffix: str,
                   crop: tuple[float, float, float, float] | None = None) -> bytes | None:
    """The web picture of `src`: resized, EXIF-stripped, encoded for a file
    ending in `suffix`. None when it cannot be made.

    With `crop` (a face region, see `_face_box`) the picture is that face cut
    out of the photo on its stored pixels (the MWG rule for regions), then
    turned upright.

    Standalone snapshots must carry their own image derivatives so no full-res
    original - and none of its EXIF (camera, GPS, timestamps that could leak a
    living person's location) - ever leaves the archive (TOOLING §12). PIL drops
    metadata on a plain save; we additionally cap the longest edge (`max_px`,
    1200px by default; smaller for profile thumbnails).

    This is the one recipe, whichever process runs it: `_make_derivative` (the
    build's own process) and `_picture_job` (a worker, #239) both call it, so a
    picture is the same bytes either way. It encodes in memory and touches no
    file but `src`. The format is the one Pillow picks for a file name ending in
    `suffix`, which is what saving straight to the `media/` file used to pick.

    Failure (a corrupt image, an unsupported format, a locked file) returns
    None so the caller can warn-and-continue per the M8 UX bar (c) rather than
    abort the whole build. Caller must ensure PIL is available before calling.
    """
    try:
        with Image.open(src) as im:
            if crop is not None:
                # MWG Guidelines 2.0 5.9: regions are relative to the stored
                # pixels, before Exif Orientation - cut first, then turn upright.
                turn = _EXIF_UPRIGHT.get(im.getexif().get(0x0112))
                im = im.crop(_face_box(crop, im.size))
                if turn is not None:
                    im = im.transpose(turn)
            im = im.convert('RGB') if im.mode not in ('RGB', 'L') else im
            im.thumbnail((max_px, max_px))
            buf = io.BytesIO()
            # Re-save without the original info dict, so no EXIF/GPS survives.
            im.save(buf, format=Image.registered_extensions()[suffix.lower()])
        return buf.getvalue()
    except Exception:
        return None


def _make_derivative(src: Path, dest: Path, max_px: int = _DERIVATIVE_MAX_PX,
                     crop: tuple[float, float, float, float] | None = None) -> bool:
    """Write the web picture of `src` (`_picture_bytes`) to `dest`, in this
    process. True on success; False, with nothing written, when it cannot be
    made or saved."""
    data = _picture_bytes(src, max_px, dest.suffix, crop)
    if data is None:
        return False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    except OSError:
        return False
    return True


def _picture_job(src: str, max_px: int, suffix: str) -> tuple[bytes | None, list[tuple]]:
    """A worker's whole job (#239, reached through `_lib.site_picture_job`):
    make one web picture and hand back its bytes.

    The worker writes nothing - not into `media/`, not into the saved-picture
    cache. The build's own process writes the picture where the page needs it
    and saves it for reuse, so stopping a build (Ctrl+C) can never leave a
    half-written file behind in a worker, and every privacy decision stays
    where it was made, in the build itself.

    Python warnings raised while decoding (Pillow's DecompressionBombWarning
    for a huge scan) are caught and returned as plain values, so the build can
    show them in the same order a one-at-a-time build would."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        data = _picture_bytes(Path(src), max_px, suffix)
    return data, [(str(w.message), w.category, w.filename, w.lineno) for w in caught]


def _available_memory() -> int | None:
    """Bytes of memory free for new work right now, or None when the system
    will not say. Read without any extra dependency: Windows'
    GlobalMemoryStatusEx, Linux's MemAvailable, else POSIX sysconf."""
    if sys.platform == 'win32':
        try:
            import ctypes

            class _MemoryStatus(ctypes.Structure):
                _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong) for name in (
                        'ullTotalPhys', 'ullAvailPhys', 'ullTotalPageFile', 'ullAvailPageFile',
                        'ullTotalVirtual', 'ullAvailVirtual', 'ullAvailExtendedVirtual')]

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPhys)
        except Exception:  # noqa: BLE001 - no answer is an answer: None
            pass
        return None
    try:
        with open('/proc/meminfo', encoding='ascii') as fh:
            for line in fh:
                if line.startswith('MemAvailable:'):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    except (AttributeError, ValueError, OSError):
        return None


def _auto_picture_workers() -> int:
    """How many pictures to make at once when fha.yaml does not say: one fewer
    than the processors this build may use (the build itself keeps writing
    pages on one), at most `_AUTO_PICTURE_WORKERS_MAX`, and no more than free
    memory allows at `_PICTURE_WORKER_MEMORY` each - two when the system will
    not say how much is free. 1 means one at a time, as before."""
    count = getattr(os, 'process_cpu_count', os.cpu_count)() or 1
    workers = min(count - 1, _AUTO_PICTURE_WORKERS_MAX)
    free = _available_memory()
    workers = min(workers, 2 if free is None else free // _PICTURE_WORKER_MEMORY)
    return max(1, workers)


def _picture_workers_setting(site_cfg: dict) -> tuple[int, str | None]:
    """`site.picture_workers` from fha.yaml: how many web pictures a build makes
    at once. Absent, empty or `auto` picks the number (`_auto_picture_workers`);
    a whole number of 1 or more is used as given (1 = one at a time, the way
    to turn the workers off). Anything else is chosen automatically, with a
    warning naming the setting - the site is worth finishing even when one
    setting is wrong (the `home_pedigree_generations` rule).

    Returns (workers, warning or None)."""
    raw = site_cfg.get('picture_workers')
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ('', 'auto')):
        return _auto_picture_workers(), None
    if isinstance(raw, float) and math.isfinite(raw) and raw == int(raw):
        raw = int(raw)   # 4.0 -> 4: a whole number, just spelled as a float
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1:
        return min(raw, _PICTURE_WORKERS_LIMIT), None
    return _auto_picture_workers(), (
        f'WARNING: fha.yaml site.picture_workers {raw!r} is not a whole number of 1 or '
        'more (or `auto`); choosing how many pictures to make at once automatically. '
        'Set it to 1 to make them one at a time.')


def _fan_settings(site_cfg: dict) -> tuple[int, int, list[str]]:
    """`site.fan_degrees` and `site.fan_generations`: how wide the person
    page's ancestor fan opens (180, 270 or 360) and how many generations it
    draws (1-6). A family printing a reunion poster sets 360 and 6. A value
    that is not allowed warns once, names the setting and the default used,
    and the build goes on (the `home_pedigree_generations` rule)."""
    warnings: list[str] = []

    def whole(key: str, default: int, allowed) -> int:
        raw = site_cfg.get(key)
        if raw is None:
            return default
        value = raw
        if isinstance(raw, str) and raw.strip().isascii() and raw.strip().isdigit():
            value = int(raw.strip())              # "360" in quotes is still 360
        elif isinstance(raw, float) and math.isfinite(raw) and raw == int(raw):
            value = int(raw)                      # 360.0 is the whole number 360
        if isinstance(value, bool) or not isinstance(value, int) or value not in allowed:
            shown = ' or '.join(str(a) for a in allowed) if len(allowed) <= 3 \
                else f'{allowed[0]} to {allowed[-1]}'
            warnings.append(f'WARNING: fha.yaml site.{key} {raw!r} is not {shown}; '
                            f'using the default of {default}.')
            return default
        return value

    degrees = whole('fan_degrees', _FAN_DEGREES_DEFAULT, _FAN_DEGREES)
    generations = whole('fan_generations', _FAN_GENERATIONS, range(1, _FAN_GENERATIONS_MAX + 1))
    return degrees, generations, warnings


def _site_switch(site_cfg: dict, key: str, default: bool = False) -> tuple[bool, str | None]:
    """An on/off setting under fha.yaml `site:` (`completeness_rings`,
    `calendar`, `search`): `default` when the setting is left out (off for
    the optional panels, on for search). YAML's own `true`/`false` and the
    words people type for them (`yes`, `on`, `no`, `off`) are read as meant;
    anything else leaves the feature off, with a warning naming the setting,
    because an optional panel is not worth failing a build over and a typo
    should not quietly switch one on.

    Returns (on, warning or None)."""
    raw = site_cfg.get(key)
    if raw is None:
        return default, None
    if raw is False:
        return False, None
    if raw is True:
        return True, None
    word = str(raw).strip().lower()
    if word in ('true', 'yes', 'on'):
        return True, None
    if word in ('', 'false', 'no', 'off'):
        return False, None
    return False, (f'WARNING: fha.yaml site.{key} {raw!r} is not true or false; '
                   f'leaving it off. Write `{key}: true` to turn it on.')


def _site_contact_email(site_cfg: dict) -> tuple[str | None, str | None]:
    """fha.yaml `site: contact_email`: the address a relative's "Tell me what
    you know" email goes to. Left out means no link and no warning. Something
    that does not look like an address leaves the link off with a warning,
    because a link that opens a mail to nowhere is worse than none.

    Returns (address or None, warning or None)."""
    raw = site_cfg.get('contact_email')
    if raw is None:
        return None, None
    value = str(raw).strip() if isinstance(raw, str) else ''
    if re.fullmatch(r'[^@\s<>"]+@[^@\s<>"]+\.[^@\s<>"]+', value):
        return value, None
    return None, (f'WARNING: fha.yaml site.contact_email {raw!r} does not look like an email '
                  f'address, so the "Tell me what you know" link is left off. '
                  f'Write it like  contact_email: name@example.com')


def _settled_and_unchanged(src: Path, st: os.stat_result) -> bool:
    """Was `src` last modified long enough ago to trust its size and time
    (`_DERIVATIVE_SETTLE_SECONDS`), and is it still the file `st` described?
    Raises OSError when it cannot be looked at."""
    settled = time.time_ns() - st.st_mtime_ns > _DERIVATIVE_SETTLE_SECONDS * 10**9
    after = os.stat(src)
    return settled and (after.st_size, after.st_mtime_ns) == (st.st_size, st.st_mtime_ns)


def _warn_as_raised_at(message: str, category: type, filename: str, lineno: int) -> None:
    """Show a warning a worker caught (`_picture_job`) as if this process had
    raised it where the worker did - Pillow's DecompressionBombWarning for a
    huge scan, say.

    It goes through the raising module's own registry and globals, the ones
    `warnings.warn` would have used here, so Python's show-each-warning-once
    rule treats it exactly as a one-at-a-time build would: the same text from
    two scans of the same size, one made here and one by a worker, prints
    once; so does a broken scan's warning when the one-at-a-time pass makes
    it again (PR #242 audit). A file no loaded module came from is shown
    with Python's own fallback registry."""
    module = _module_for_file(filename)
    if module is None:
        warnings.warn_explicit(message, category, filename, lineno)
        return
    namespace = vars(module)
    warnings.warn_explicit(message, category, filename, lineno,
                           module=namespace.get('__name__'),
                           registry=namespace.setdefault('__warningregistry__', {}),
                           module_globals=namespace)


def _module_for_file(filename: str):
    """The loaded module whose source is `filename`, or None."""
    want = os.path.normcase(os.path.abspath(filename))
    for module in list(sys.modules.values()):
        path = getattr(module, '__file__', None)
        if path and os.path.normcase(os.path.abspath(path)) == want:
            return module
    return None


class _PendingPicture(NamedTuple):
    """A picture handed to the workers: its Future plus everything
    `_SiteBuilder._land_picture` needs to write and save it."""
    future: object
    src: Path
    dest: Path
    max_px: int
    key: str
    fields: dict
    st: os.stat_result


class _PicturePool:
    """The worker processes that make a build's web pictures side by side (#239).

    Only the slow, pure step runs here: decode an original, shrink it, encode
    it (`_picture_job`). Everything that decides what is published stays in the
    build's own process and runs exactly as before - every privacy gate has
    already passed when `_SiteBuilder._derive` hands a picture over, and the
    build itself writes the result into `media/` and the saved-picture cache.

    The workers start on the first picture handed over, not before, and always
    as fresh processes ("spawn" on every system), so nothing the build holds in
    memory - an open index, a test's stand-in - leaks into them. Each ignores
    Ctrl+C: the build's own process takes the interrupt and stops them
    (`close`). If the workers cannot start or stop working (a packaged program,
    a locked-down system, a worker killed for memory), `broken` is set and
    every picture from then on is made in the build's own process, one at a
    time - the build finishes the same, just slower, and says nothing."""

    def __init__(self, workers: int) -> None:
        self.workers = workers
        # Pictures that may wait on the workers before the build pauses for them.
        self.queue_limit = workers * _PICTURE_QUEUE_PER_WORKER
        self.broken = False
        self._executor = None

    def submit(self, src: Path, max_px: int, suffix: str):
        """Hand one picture to the workers: its Future, or None when the
        workers are not available (the caller makes the picture itself)."""
        if self.broken:
            return None
        try:
            if self._executor is None:
                if getattr(sys, 'frozen', False):
                    # A packaged program would start another copy of itself.
                    raise RuntimeError('worker processes are not available here')
                import multiprocessing
                import signal
                from concurrent.futures import ProcessPoolExecutor
                self._executor = ProcessPoolExecutor(
                    max_workers=self.workers,
                    mp_context=multiprocessing.get_context('spawn'),
                    initializer=signal.signal, initargs=(signal.SIGINT, signal.SIG_IGN))
            return self._executor.submit(site_picture_job, os.fspath(src), max_px, suffix)
        except Exception:  # noqa: BLE001 - any failure to start means: do it here
            self.broken = True
            return None

    def close(self, *, abort: bool) -> None:
        """Stop the workers. After a finished build they are idle and simply
        exit. After an interrupted one (`abort`: Ctrl+C, or an error part-way)
        pictures still queued are dropped and the workers are terminated and
        waited for, so none outlives the build; a worker writes no files, so
        there is nothing half-written to clean up."""
        executor, self._executor = self._executor, None
        self.broken = True
        if executor is None:
            return
        if not abort:
            executor.shutdown(wait=True)
            return
        # `_processes` is read before shutdown, which empties it. (Python 3.14
        # has `terminate_workers()`; this works on every supported version.)
        processes = list((getattr(executor, '_processes', None) or {}).values())
        # The pool's own manager thread reaps the same workers once they die.
        # Two threads waiting on one process can leave this thread's view of it
        # "still running" after it has gone (#248), so the manager thread is
        # waited for too: when `close` returns, every worker is gone and known
        # to be gone.
        manager = getattr(executor, '_executor_manager_thread', None)
        executor.shutdown(wait=False, cancel_futures=True)
        for proc in processes:
            with contextlib.suppress(Exception):
                proc.terminate()
        for proc in processes:
            with contextlib.suppress(Exception):
                proc.join(10)
        if manager is not None:
            with contextlib.suppress(Exception):
                manager.join(10)


class _DerivativeCache:
    """The web pictures earlier builds made, saved in `.cache/site-derivatives/`
    so the next build can copy them instead of decoding every original again.

    Why a cache at all: decoding the full-size originals is most of a standalone
    build on a real archive (thousands of scans, many of them large TIFFs), and
    the derivative is a pure function of the original's bytes and the recipe -
    two builds make byte-identical files. Copying a saved one costs a
    millisecond; making it again can cost seconds.

    What it never does is decide what is published. `media/` is still cleared
    on every build (`_reset_output`), and a saved picture reaches it only when a
    page of THIS build asks for it through `_SiteBuilder._derive`, after every
    privacy gate has passed. Nothing is ever copied ahead of time, so a picture
    withheld since the last build stays in `.cache/` (the archive's private,
    gitignored, deletable machine cache - TOOLING §1) and out of the snapshot.

    The freshness test is where the original sits, its size and modified-time
    (to the nanosecond), plus the size limit, the output format, the Pillow
    version and `_DERIVATIVE_RECIPE_VERSION`. It is never a hash of the
    original: that would mean reading every original in full (tens of GB) to
    save decoding them. A file that changes changes its size or modified-time,
    and an original edited in the last few seconds is not saved at all
    (`_DERIVATIVE_SETTLE_SECONDS`).

    Where the original sits is written the way the records write it: the
    `fha.yaml` root it lives under and its path inside that root
    (`photos` + `1895/x.jpg`), never the drive letter (#240). So a photo drive
    that comes back as E: instead of D:, or an archive folder moved or copied
    to a new computer, still finds every saved picture once `roots:` points at
    the new place. `location` has the rules: the most specific root wins when
    roots nest, and the alphabet when two name one folder, so one file always
    gets one key; a file in no root but inside the
    archive is keyed by its path in the archive (`''` + `notes/hero.jpg`); one
    outside everything falls back to its full path (`'/'`), which is all there
    is to go on. On Windows the path is spelled the way the disk spells it, so
    `Photos/X.JPG` and `photos/x.jpg` are one entry, not two.

    The modified-time stays in the test on purpose. A re-scan saved over an
    uncompressed TIFF can have exactly the old size, so the time is the only
    sign it changed. The cost: copying originals to a new drive with a tool
    that resets modified times (or onto a FAT/exFAT drive, which keeps them
    less finely) makes each picture once more on the next build, after which
    it is fast again. Explorer, robocopy and `cp -p` keep the times.

    Notes from before #240 named the original by its full path. Those are
    carried over on first use (`fetch_legacy`), so the first build after an
    update is not the slow one, and pruned with everything else unreusable.

    Each entry is two files named by a hash of that test: the picture
    (`<key>.jpg`) and a small JSON note (`<key>.json`) recording the test it was
    made under plus the picture's own length and SHA-256. The note is written
    last, so an interrupted save is just a miss. A note that is not exactly the
    shape `save` writes (`_read_note`: unparseable, a missing, extra, null or
    wrong-typed key), or a picture that is missing or does not match its note,
    counts as damaged at lookup and is discarded by `prune`: the picture is
    made again from the original and the build says so once (`notes`). A cache
    folder that cannot be written turns saving off for the rest of the build,
    and one that cannot be read makes every lookup a miss - each said once.
    None of these ever fails the build or changes a page: every filesystem
    call here turns an OSError into a miss, a skip or a note.

    `prune` runs once at the end of a standalone build and removes entries
    whose original is gone or has changed, that were made under another
    recipe or Pillow version, or whose key a `roots:` change has replaced (an
    alias renamed or removed, a nested or same-folder alias added) - entries
    no future build could reuse. An entry whose original's whole folder is
    missing is kept: that is an unplugged photo drive far more often than a
    deleted folder, and pruning it would make the next build with the drive
    back decode everything again."""

    def __init__(self, archive_root: Path, fha_config: dict) -> None:
        self.dir = archive_root / _DERIVATIVE_CACHE_DIR
        self.damaged: set[str] = set()         # keys whose entry could not be read back
        self.write_error: str | None = None    # first failure to save; saving stops
        self.prune_error: str | None = None    # could not list the folder to prune
        self.read_error: str | None = None     # first failure to read a saved picture
        # alias -> its folder on this computer today ('' = the archive itself)
        self.roots: dict[str, Path] = {}
        configured = fha_config.get('roots')
        aliases = set(ASSET_ROOT_ALIASES)
        if isinstance(configured, dict):
            aliases |= {a for a, v in configured.items()
                        if type(a) is str and a and a not in ('.', '..')
                        and not any(c in a for c in '/\\\x00') and isinstance(v, str)}
        for alias in aliases:
            self.roots[alias] = _real_path(resolve_path(alias, fha_config, archive_root))
        self.roots[''] = _real_path(archive_root)
        # Most specific folder first; on a tie a named root beats the archive
        # itself, then the alphabet decides, so the answer never varies.
        self._search = sorted(self.roots.items(),
                              key=lambda ab: (-len(ab[1].parts), ab[0] == '', ab[0]))
        self._locations: dict[str, tuple[str, str]] = {}

    def location(self, src: Path) -> tuple[str, str]:
        """Where `src` sits, as (root alias, path inside it with forward
        slashes) - see the class docstring. The archive itself is `''`; a file
        under no root and outside the archive is ('/', its full path)."""
        known = self._locations.get(str(src))
        if known is not None:
            return known
        real = _real_path(src)
        found = ('/', real.as_posix())
        for alias, base in self._search:
            try:
                rel = real.relative_to(base)   # case-blind on Windows
            except ValueError:
                continue
            if rel.parts:
                found = (alias, rel.as_posix())
                break
        self._locations[str(src)] = found
        return found

    def entry_fields(self, src: Path, st: os.stat_result, max_px: int, suffix: str,
                     crop: tuple[float, float, float, float] | None = None) -> dict:
        """Everything a derivative's bytes depend on, as recorded in its note.
        A face crop adds `crop`, so two faces cut from one photo are two
        entries; a whole picture has no such field, so every note made before
        face crops still reads as it did."""
        root, path = self.location(src)
        fields = {
            'recipe': _DERIVATIVE_RECIPE_VERSION,
            'pillow': _PIL_VERSION,
            'root': root,
            'path': path,
            'size': st.st_size,
            'mtime_ns': st.st_mtime_ns,
            'max_px': max_px,
            'format': suffix.lower(),
        }
        if crop is not None:
            # The margin is part of the crop: widening it must cut every
            # face again, not reuse a tight one made before (whole pictures keep
            # their notes, so only the few face crops are remade).
            fields['crop'] = ','.join(f'{v:.5f}' for v in crop) + f'x{_FACE_WIDEN}'
        return fields

    @staticmethod
    def entry_key(fields: dict) -> str:
        """The entry's file name: a hash of its fields, so any change to any of
        them is simply a different (absent) entry."""
        blob = json.dumps(fields, sort_keys=True).encode('utf-8')
        return hashlib.sha256(blob).hexdigest()[:32]

    def fetch(self, key: str, fields: dict) -> bytes | None:
        """The saved picture for `key`, or None for a miss. A note that exists
        but cannot be trusted - unreadable, not a well-formed note
        (`_read_note`), made for something else, or with a picture that is
        missing or does not match it - counts as damaged: a miss the build
        reports, never an exception.

        A note or picture the build is not allowed to read (a folder it cannot
        open, a file another program holds) is a miss of its own kind,
        `read_error`, said once. There is no existence check first: on Python
        3.10/3.11 `Path.exists` raises PermissionError where 3.12+ quietly
        answers False, so the read itself is the only probe."""
        return self._fetch(key, fields, _NOTE_FIELD_TYPES)

    def fetch_legacy(self, src: Path, st: os.stat_result, max_px: int, suffix: str) -> bytes | None:
        """The picture a build from before #240 saved for `src`, or None.
        Those notes named the original by its full path; when that path, size
        and time still match, the picture is as good as ever, and the caller
        saves it again under its new name. Without this the first build after
        an update would make every picture again. A legacy note that does not
        check out is just a miss, never reported: it is pruned as unreusable
        at the end of the build either way."""
        fields = {
            'recipe': _DERIVATIVE_RECIPE_VERSION,
            'pillow': _PIL_VERSION,
            'source': os.path.abspath(src),
            'size': st.st_size,
            'mtime_ns': st.st_mtime_ns,
            'max_px': max_px,
            'format': suffix.lower(),
        }
        return self._fetch(self.entry_key(fields), fields, _LEGACY_NOTE_FIELD_TYPES)

    def _fetch(self, key: str, fields: dict, shape: dict) -> bytes | None:
        """`fetch`, for a note of either shape; only a current-shape entry
        that fails its checks counts as damaged."""
        report = shape is _NOTE_FIELD_TYPES
        note_path = self.dir / f'{key}.json'
        try:
            note = self._read_note(note_path, shape)
        except FileNotFoundError:
            return None
        except OSError as e:
            self._note_read_error(e)
            return None
        if note is None or note['fields'] != fields:
            if report:
                self.damaged.add(key)
            return None
        try:
            data = (self.dir / f'{key}{fields["format"]}').read_bytes()
        except FileNotFoundError:
            if report:
                self.damaged.add(key)
            return None
        except OSError as e:
            self._note_read_error(e)
            return None
        if note['bytes'] != len(data) or note['sha256'] != hashlib.sha256(data).hexdigest():
            if report:
                self.damaged.add(key)
            return None
        return data

    @staticmethod
    def _read_note(note_path: Path, shape: dict | None = None) -> dict | None:
        """A saved picture's note, or None when it is anything but a note this
        code wrote: unreadable, empty, not JSON (binary garbage, nesting deep
        enough to exhaust the parser), or JSON of the wrong shape - a missing,
        extra, null or wrong-typed key anywhere. Every reader goes through
        here, so a hand-edited or half-written note is a miss, never a crash.

        Types are checked with `type(...) is`, not `isinstance`: JSON `true`
        is a Python bool, and a bool is an int, so `"size": true` would
        otherwise pass as the number 1.

        A failure to READ the file is raised (OSError) rather than folded into
        None, so each caller can tell "malformed" from "could not look".
        `shape` is `_NOTE_FIELD_TYPES` unless a caller asks for the pre-#240
        shape (`fetch_legacy`); a note of the other shape is malformed."""
        raw = note_path.read_bytes()
        try:
            note = json.loads(raw)
        except Exception:   # noqa: BLE001 - ValueError, RecursionError, ...
            return None
        if type(note) is not dict or set(note) != _NOTE_KEYS:
            return None
        if not _DerivativeCache._fields_ok(note['fields'], shape):
            return None
        if (type(note['bytes']) is not int or note['bytes'] < 0
                or type(note['sha256']) is not str
                or not _SHA256_RE.fullmatch(note['sha256'])):
            return None
        return note

    @staticmethod
    def _fields_ok(fields, shape: dict | None = None) -> bool:
        """Is `fields` exactly the shape `entry_fields` makes (see `_read_note`)?
        Or, given `_LEGACY_NOTE_FIELD_TYPES`, the shape a pre-#240 build made."""
        shape = _NOTE_FIELD_TYPES if shape is None else shape
        if type(fields) is dict and shape is _NOTE_FIELD_TYPES and 'crop' in fields:
            # A face crop's note: the usual fields plus the region it was cut to.
            if type(fields['crop']) is not str or not fields['crop']:
                return False
            fields = {k: v for k, v in fields.items() if k != 'crop'}
        if type(fields) is not dict or set(fields) != shape.keys():
            return False
        if any(type(fields[k]) is not t for k, t in shape.items()):
            return False
        if fields['size'] < 0 or fields['max_px'] <= 0 or not _FORMAT_RE.fullmatch(fields['format']):
            return False
        if shape is _LEGACY_NOTE_FIELD_TYPES:
            return '\x00' not in fields['source'] and os.path.isabs(fields['source'])
        return fields['path'] != '' and '\x00' not in fields['root'] + fields['path']

    # - pictures that could not be made -
    #
    # A scan Pillow cannot make (a corrupt or truncated file) is a miss on
    # every build, because only made pictures are saved. On a build with
    # workers, such a miss handed to a worker fails after its pages were
    # written, and the build is redone one picture at a time - on every
    # rebuild, once more than `_PICTURES_BEFORE_POOL` of them are published
    # (PR #242 audit). So a failure leaves a small `<key>.failed` note, under
    # the same key a saved picture would have, and the next build makes that
    # scan in its own process: it fails there at once, with the same warning,
    # and no second pass. The note only routes the work. `fetch` never reads
    # it, so it can never make a failed picture look made; and a fixed or
    # replaced scan has a new size or modified-time, so a new key with no note.

    def failed_before(self, key: str, fields: dict) -> bool:
        """Did an earlier build fail to make exactly this picture?"""
        try:
            seen = self._read_failure(self.dir / f'{key}.failed')
        except OSError:
            return False
        return seen == fields

    def save_failure(self, key: str, fields: dict) -> None:
        """Note that this picture could not be made (see above)."""
        if self.write_error is not None:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_atomic(self.dir / f'{key}.failed',
                               json.dumps({'fields': fields}, sort_keys=True).encode('utf-8'))
        except OSError as e:
            self.write_error = e.strerror or str(e)

    @classmethod
    def _read_failure(cls, path: Path) -> dict | None:
        """A failure note's fields, or None when it is not exactly the shape
        `save_failure` writes. A failure to read is raised (OSError)."""
        raw = path.read_bytes()
        try:
            note = json.loads(raw)
        except Exception:   # noqa: BLE001 - ValueError, RecursionError, ...
            return None
        if type(note) is not dict or set(note) != {'fields'} or not cls._fields_ok(note['fields']):
            return None
        return note['fields']

    def save(self, key: str, fields: dict, data: bytes) -> None:
        """Save a freshly made picture for the next build. Each file goes in
        through a temporary name and an atomic replace, the picture before its
        note, so a crash or a second build running at once never leaves a note
        pointing at half a picture."""
        if self.write_error is not None:
            return
        note = {'fields': fields, 'bytes': len(data),
                'sha256': hashlib.sha256(data).hexdigest()}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._write_atomic(self.dir / f'{key}{fields["format"]}', data)
            self._write_atomic(self.dir / f'{key}.json',
                               json.dumps(note, sort_keys=True).encode('utf-8'))
        except OSError as e:
            self.write_error = e.strerror or str(e)
            return
        with contextlib.suppress(OSError):
            (self.dir / f'{key}.failed').unlink()   # it was made after all

    def _write_atomic(self, path: Path, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix='.tmp-')
        try:
            with os.fdopen(fd, 'wb') as fh:
                fh.write(data)
            replace_with_retry(tmp, path)   # waits out a Windows scanner on the fresh file
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def prune(self) -> None:
        """Remove entries no future build could reuse (see the class docstring).
        Only files this cache names (`<32 hex>.json` notes, their pictures,
        `<32 hex>.failed` notes, `.tmp-` leftovers) are ever touched; anything
        else in the folder stays. A failure note is kept on the same terms as a
        picture: while its original is unchanged (or its folder is missing)."""
        try:
            names = os.listdir(self.dir)
        except FileNotFoundError:
            return
        except OSError as e:
            self.prune_error = e.strerror or str(e)
            return
        keep: set[str] = set()
        for name in names:
            key, ext = os.path.splitext(name)
            if not _CACHE_KEY_RE.fullmatch(key):
                continue
            if ext == '.json' and self._still_reusable(self.dir / name):
                keep.add(key)
            elif ext == '.failed' and self._failure_still_relevant(self.dir / name):
                keep.add(key)
        stale_tmp = time.time() - 24 * 3600
        for name in names:
            path = self.dir / name
            key = os.path.splitext(name)[0]
            try:
                if name.startswith('.tmp-'):
                    # A save interrupted by a crash; a live one is seconds old.
                    if path.stat().st_mtime < stale_tmp:
                        path.unlink()
                elif _CACHE_KEY_RE.fullmatch(key) and key not in keep:
                    path.unlink()
            except OSError:
                pass   # removed already, or locked: try again next build

    def _still_reusable(self, note_path: Path) -> bool:
        """Could a future build still hit this entry? A malformed note never
        can (`_read_note`), so it is discarded with its picture - and so is a
        note from before #240: the build that just ran carried over every one
        it could use (`fetch_legacy`), and the rest name a full path that
        cannot tell an unplugged drive from a moved one. Whenever the
        answer depends on a file this build cannot look at, the entry is kept:
        deleting what might be good is worse than keeping what might be stale.
        (`is_file`/`is_dir` raise on some errors on Python 3.10/3.11, so each
        probe is guarded.)"""
        try:
            note = self._read_note(note_path)
        except FileNotFoundError:
            return False                         # removed since the listing
        except OSError:
            return True                          # cannot read it now; keep it
        if note is None:
            return False
        fields = note['fields']
        if fields['recipe'] != _DERIVATIVE_RECIPE_VERSION or fields['pillow'] != _PIL_VERSION:
            return False
        try:
            if not note_path.with_suffix(fields['format']).is_file():
                return False                     # its picture is gone
        except OSError:
            return True
        return self._source_unchanged(fields)

    def _failure_still_relevant(self, path: Path) -> bool:
        """Could a future build still ask for this failed picture? The same
        rules as `_still_reusable`, without a picture to look for."""
        try:
            fields = self._read_failure(path)
        except FileNotFoundError:
            return False
        except OSError:
            return True
        if fields is None:
            return False
        if fields['recipe'] != _DERIVATIVE_RECIPE_VERSION or fields['pillow'] != _PIL_VERSION:
            return False
        return self._source_unchanged(fields)

    def _source_unchanged(self, fields: dict) -> bool:
        """Is the entry's original still the file it was made from, and would
        a build still look it up under this entry's name? Its root is looked
        up where `fha.yaml` puts it today, so a root that moved is checked at
        its new place.

        Dropped (False) when `roots:` changed under it: its alias is gone from
        `fha.yaml` (renamed or removed - one remake if it ever comes back), or
        the file is there but now has another key (`location`: a nested root
        or a same-folder alias was added). No build could hit such an entry
        again, and keeping it is how the cache grew for good before #240.
        Kept (True) when the original's whole folder is missing - an
        unplugged drive, far more often than a deletion - or when it cannot
        be looked at."""
        root, rel = fields['root'], fields['path']
        if root == '/':
            source = Path(rel)
        elif root in self.roots:
            source = self.roots[root] / rel
        else:
            return False                         # that alias is no longer in fha.yaml
        try:
            st = source.stat()
        except FileNotFoundError:
            try:
                return not source.parent.is_dir()   # whole folder missing: unplugged drive
            except OSError:
                return True
        except (OSError, ValueError):
            return True                          # cannot tell; keep it
        if st.st_size != fields['size'] or st.st_mtime_ns != fields['mtime_ns']:
            return False
        return self.location(source) == (root, rel)

    def _note_read_error(self, e: OSError) -> None:
        if self.read_error is None:
            self.read_error = e.strerror or str(e)

    def notes(self) -> list[str]:
        """The build's one-line reports about the cache itself, if any."""
        where = _DERIVATIVE_CACHE_DIR.as_posix() + '/'
        out: list[str] = []
        n = len(self.damaged)
        if n:
            what = '1 saved web picture' if n == 1 else f'{n} saved web pictures'
            out.append(
                f'Note: {what} in {where} could not be read back, so '
                f'{"it was" if n == 1 else "they were"} made again from '
                'the originals. The site is complete; nothing for you to do.')
        if self.read_error is not None:
            out.append(
                f'Note: could not open the saved web pictures in {where} '
                f'({self.read_error}), so pictures were made again from the '
                'originals. The site is complete. To make the next `fha site` '
                f'fast again, check that {where} can be opened (deleting it is '
                'safe).')
        if self.write_error is not None:
            out.append(
                f'Note: could not save web pictures in {where} for reuse '
                f'({self.write_error}). The site is complete, but the next '
                '`fha site` will make every picture again and take as long as '
                f'this one. Check that {where} is not read-only (deleting it is '
                'safe), then run `fha site` again.')
        if self.prune_error is not None and self.write_error is None:
            out.append(
                f'Note: could not tidy {where} ({self.prune_error}); old saved '
                'web pictures were left in place. The site is complete; '
                f'deleting {where} is safe if it grows large.')
        return out


# A saved-picture entry's name: the first 32 hex digits of its key hash.
_CACHE_KEY_RE = re.compile(r'[0-9a-f]{32}')
_SHA256_RE = re.compile(r'[0-9a-f]{64}')
_FORMAT_RE = re.compile(r'\.[a-z0-9]+')
# The exact shape of a saved picture's note (`_DerivativeCache.save` writes it,
# `_DerivativeCache._read_note` refuses anything else).
_NOTE_KEYS = {'fields', 'bytes', 'sha256'}
_NOTE_FIELD_TYPES = {'recipe': int, 'pillow': str, 'root': str, 'path': str, 'size': int,
                     'mtime_ns': int, 'max_px': int, 'format': str}
# The shape before #240, which named the original by its full path
# (`_DerivativeCache.fetch_legacy` carries such entries over).
_LEGACY_NOTE_FIELD_TYPES = {'recipe': int, 'pillow': str, 'source': str, 'size': int,
                            'mtime_ns': int, 'max_px': int, 'format': str}


def _real_path(path: str | Path) -> Path:
    """`path` made absolute with links and drive mappings followed and, on
    Windows, spelled the way the disk spells it - so one file always reads the
    same, however a record or `fha.yaml` typed it. A path that cannot be
    resolved (a vanished network share, a link loop) is just made absolute."""
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return Path(os.path.abspath(path))


# ── Ancestor fan chart (static SVG) ─────────────────────────────────────────

def _pedigree_years(dates: dict | None) -> str:
    """The years under a family-chart name: 'b–d', 'b. b', 'd. d' or ''."""
    return _chart_lifespan(dates, '–')


def _fan_years(dates: dict | None) -> str:
    """The years line under a fan name: '1840-1941', 'b. 1840', 'd. 1941' or '',
    each year in `_chart_year`'s short form ('abt. 1850-bef. 1920'). Birth and
    death are joined by a hyphen; with a range on either side they are
    spelled out instead ('b. 1838–1841, d. 1920')."""
    return _chart_lifespan(dates, '-')


def _invite_name(name: str) -> str:
    """The name the thin-page invitation uses: the given name with any
    quote marks around a nickname taken off, or the whole name when the given
    name is a placeholder ("Unknown", "Infant") or missing."""
    given = (bracket_given_name(name) or '').strip().strip('\'"“”‘’').strip()
    if not given or given.casefold() in ('unknown', 'infant', 'baby', 'child', 'stillborn'):
        return name
    return given


def _age_at_death_text(dates: dict | None) -> str:
    """'aged 100', 'aged 100 or 101' or 'under a year old' for a person's
    header (#606), or '' when the dates cannot say closely enough. The same
    reading the timeline's ages use (`_lib.age_between`): the month and day
    count when the records give them, so a death the day before a birthday
    is not a year older, and two year-only dates give both ages."""
    dates = dates or {}
    age = age_between(dates.get('birth'), dates.get('death'))
    if age is None:
        return ''
    phrase = age_phrase(age)
    return phrase if phrase.startswith('under') else f'aged {phrase}'


def _chart_lifespan(dates: dict | None, join: str) -> str:
    """'b<join>d', 'b. b', 'd. d' or '' from a {'birth', 'death'} map. When
    either date is a range ('1918–1920'), the two are spelled out as
    'b. 1918–1920, d. 1990', so a range never reads as a birth and a death."""
    dates = dates or {}
    b, d = _chart_year(dates.get('birth')), _chart_year(dates.get('death'))
    if b and d:
        if '–' in b or '–' in d:
            return f'b. {b}, d. {d}'
        return f'{b}{join}{d}'
    return f'b. {b}' if b else (f'd. {d}' if d else '')


def _fan_rings(n: int, span: float, r0: float = _FAN_R0) -> list[tuple[str, float, float]]:
    """[(mode, r_in, r_out)] for generations 1..n, decided once per chart and
    outward. A ring keeps curved labels ('arc') while the arc through its middle
    is at least _FAN_ARC_MIN long; past that a curved line holds too few letters,
    so the ring turns 'radial' and grows thicker to give the name its length.
    The mode depends only on n and the fan's span, so it is deterministic, and a
    wider fan (08-4's poster angles) moves the switch outward on its own."""
    rings: list[tuple[str, float, float]] = []
    r = r0
    for g in range(1, n + 1):
        seg = span / (1 << g)
        # A cell that is a whole half circle (the parents of a full-circle fan)
        # cannot carry curved text upright from end to end, so it is read level.
        half_circle = seg >= math.pi - 1e-9
        mode = ('arc' if (r + _FAN_T_ARC / 2) * seg >= _FAN_ARC_MIN and not half_circle
                else 'radial')
        t = _FAN_T_ARC if mode == 'arc' else _FAN_T_RADIAL
        rings.append((mode, r, r + t))
        r += t
    return rings


def _fan_name_lines(name: str, surname: str | None) -> list[str]:
    """A name as two lines for a curved ring: given names, then surname.

    The surname is the index's own `surname` when the name ends with it (so
    "Anna van der Berg" keeps "van der Berg" whole), else the last word. A
    one-word name stays one line."""
    name = name.strip()
    sur = (surname or '').strip()
    if sur and len(name) > len(sur) and name.lower().endswith(sur.lower()):
        given = name[:-len(sur)]
        if given[-1:].isspace() and given.strip():
            return [given.strip(), name[-len(sur):]]
    words = name.split()
    if len(words) < 2:
        return [name]
    return [' '.join(words[:-1]), words[-1]]


def _fan_shorten(text: str, room: float) -> str:
    """`text` cut to fit `room` at the floor size, ending in an ellipsis."""
    budget = max(3, int(room / (_FAN_FS_MIN * _FAN_CW)))
    return text if len(text) <= budget else text[:budget - 1].rstrip() + '…'


def _fan_years_size(fs: float, years: str, room: float) -> float:
    """The years line's size: _FAN_YEARS_SCALE of the name's, made smaller
    (never below the floor) when a long one such as 'bef. 1840-aft. 1941'
    would not fit its room, so it shrinks before it is dropped. Rounded down,
    like every fan size (#116)."""
    fy = fs * _FAN_YEARS_SCALE
    if years:
        fy = min(fy, room / (len(years) * _FAN_CW))
    return max(_FAN_FS_MIN, math.floor(fy * 10) / 10)


def _fan_fit_arc(name: str, surname: str | None, years: str, g: int, rm: float,
                 seg: float, lower: bool = False) -> dict:
    """Lay out one curved-ring label: which lines, at what size, at what radii.

    Lines stack across the ring, the first at the larger radius so it reads
    first on the upper half. On the lower half of a poster fan (`lower`) the
    hub side is the top as read, so the first line takes the smaller radius,
    and it is measured there: a long name along the bottom of a poster still
    fits its cell. The whole name stays on one line when it fits at
    the ring's cap; otherwise given names and surname take a line each. Then
    the size is the largest that fits every line along its own arc and the
    stack across the ring, capped per ring and rounded DOWN to the one decimal
    it is written with, so the drawn size is never larger than the measured one
    (#116). A line's radius moves with the size (the line spacing is in em), so
    each line is measured at the shorter of its radius at the cap and at the
    floor: whatever size is chosen, the line then fits. Below the floor the
    size stays at the floor and each line too long is shortened. The years
    line, smaller, shrinks toward the floor to fit (`_fan_years_size`) and is
    dropped only when it still does not; the name is then laid out again
    without it.

    Returns {'fs', 'lines', 'fy', 'years', 'radii'}: radii has one entry per
    line, name lines first, then the years line when it is kept."""
    cap = _FAN_FS_MAX[g]

    def layout(lines: list[str], with_years: bool) -> dict:
        count = len(lines) + (1 if with_years else 0)

        def radius(i: int, size: float) -> float:
            step = ((count - 1) / 2 - i) * _FAN_LH * size
            return rm - step if lower else rm + step

        def room(i: int) -> float:
            return min(radius(i, cap), radius(i, _FAN_FS_MIN)) * seg - 2 * _FAN_PAD

        fs = min([cap, (_FAN_T_ARC - 2 * _FAN_PAD) / (count * _FAN_LH)]
                 + [room(i) / (max(1, len(t)) * _FAN_CW) for i, t in enumerate(lines)])
        fs = math.floor(fs * 10) / 10
        shown = list(lines)
        if fs < _FAN_FS_MIN:
            fs = _FAN_FS_MIN
            shown = [_fan_shorten(t, room(i)) for i, t in enumerate(lines)]
        fy = _fan_years_size(fs, years, room(count - 1))
        fits = with_years and len(years) * _FAN_CW * fy <= room(count - 1)
        return {'fs': fs, 'lines': shown, 'fy': fy, 'years': years if fits else '',
                'radii': [radius(i, fs) for i in range(count)], 'fits': fits}

    lines = [name]
    split = _fan_name_lines(name, surname)
    if len(split) == 2 and layout(lines, bool(years))['fs'] < cap:
        lines = split
    out = layout(lines, bool(years))
    if years and not out['fits']:
        out = layout(lines, False)
    return out


def _fan_fit_radial(name: str, surname: str | None, years: str, g: int, r_in: float,
                    t: float, seg: float) -> dict | None:
    """Lay out one radial-ring label, read outward along the radius.

    A long name on an outer ring is wrapped onto two lines (given names, then
    surname) instead of being shrunk and cut off. Lines run from `r_in + PAD`
    to `r_in + t - PAD`. Across the cell the room is narrowest at the inner
    edge (`w = r_in * seg - 2`), and that decides how many lines fit. The
    years line is kept when some layout with it still reads at the floor; the
    layout (one line or two) that reads largest wins, and one line wins a tie.
    The size is the largest that fits the longest line and the stack's width,
    capped per ring and rounded down; only below the floor is a line
    shortened. A cell too narrow for even one line at the floor gets no text
    (None); its <title> still names the person.

    Returns {'fs', 'lines', 'fy', 'years'} or None."""
    avail = t - 2 * _FAN_PAD
    w = r_in * seg - 2
    if w < _FAN_LH * _FAN_FS_MIN:
        return None
    options = [[name]]
    split = _fan_name_lines(name, surname)
    if len(split) == 2:
        options.append(split)

    def size(lines: list[str], with_years: bool) -> float:
        count = len(lines) + (1 if with_years else 0)
        fs = min([_FAN_FS_MAX[g], w / (count * _FAN_LH)]
                 + [avail / (max(1, len(x)) * _FAN_CW) for x in lines])
        return math.floor(fs * 10) / 10

    with_years = bool(years) and any(size(o, True) >= _FAN_FS_MIN for o in options)
    lines = max(options, key=lambda o: size(o, with_years))      # first wins a tie
    fs = size(lines, with_years)
    if fs < _FAN_FS_MIN:
        fs = _FAN_FS_MIN
        lines = [_fan_shorten(x, avail) for x in lines]
    fy = _fan_years_size(fs, years, avail)
    kept = with_years and len(years) * _FAN_CW * fy <= avail
    return {'fs': fs, 'lines': lines, 'fy': fy, 'years': years if kept else ''}


def _fan_repeats(labels: dict, n: int) -> dict:
    """Which fan cells hold the same ancestor twice (cousins married), so a
    relative sees where the two lines meet. {slot: {'k', 'letter', 'others',
    'first', 'later'}}: `k` numbers the repeated people by their lowest slot
    (colour and badge letter follow it), `others` are the person's other
    slots, `later` is true for every slot but the lowest (the walk shows the
    ancestors once, at the lowest). Only a label carrying a `pid` counts, and
    the walk gives none to a Private card or to anyone reached through one, so
    a repeat that only a hidden person explains never shows."""
    slots: dict[str, list[int]] = {}
    for num in sorted(labels):
        info = labels[num]
        g = num.bit_length() - 1
        if g < 1 or g > n or info.get('private') or info.get('redacted') or info.get('behind_private') or not info.get('pid'):
            continue
        slots.setdefault(info['pid'], []).append(num)
    out: dict[int, dict] = {}
    groups = sorted((v for v in slots.values() if len(v) > 1), key=lambda v: v[0])
    for k, group in enumerate(groups, 1):
        letter = chr(ord('A') + k - 1) if k <= 26 else ''
        for num in group:
            out[num] = {'k': k, 'letter': letter, 'first': group[0], 'later': num != group[0],
                        'others': [m for m in group if m != num]}
    return out


def _fan_line_class(num: int, info: dict) -> str:
    """`fan-line-paternal` for the father's-father line (slots 2, 4, 8, ...) or
    `fan-line-maternal` for the mother's-mother line (3, 7, 15, ...), only when
    every step back to the subject was placed by a recorded sex. A slot placed
    by guesswork never claims a side. A Private card gets no class: the switch
    never colours it."""
    if num < 2 or info.get('private') or info.get('redacted') or not info.get('line_ok', False):
        return ''
    if num & (num - 1) == 0:
        return 'fan-line-paternal'
    if (num + 1) & num == 0:
        return 'fan-line-maternal'
    return ''


# Heritage chart (`_render_heritage_svg`): the two buckets that are not a
# country. "Birthplace unknown" is a person the tree shows whose birthplace is
# not recorded or not registered; "Not traced" is a place in the tree nobody
# fills (no parents recorded, or a person the page may not show).
_HERITAGE_UNKNOWN = 'Birthplace unknown'
_HERITAGE_UNTRACED = 'Not traced'
_HERITAGE_BAR_X = 150.0
_HERITAGE_BAR_W = 470.0
_HERITAGE_BAR_H = 24.0
_HERITAGE_ROW_STEP = 36.0


def _heritage_generation_label(gen: int) -> str:
    """"Parents", "Grandparents", "Great-grandparents", "2x great-grandparents"."""
    if gen <= 1:
        return 'Parents'
    if gen == 2:
        return 'Grandparents'
    if gen == 3:
        return 'Great-grandparents'
    return f'{gen - 2}x great-grandparents'


def _heritage_country_order(rows: list[dict]) -> list[str]:
    """Every country in the rows, the biggest share of all the family first,
    ties by name, so the same family always draws in the same order."""
    total: dict[str, float] = {}
    for row in rows:
        for name, n in row['counts'].items():
            if name not in (_HERITAGE_UNKNOWN, _HERITAGE_UNTRACED):
                total[name] = total.get(name, 0.0) + n / row['slots']
    return sorted(total, key=lambda name: (-total[name], name))


def _render_heritage_svg(rows: list[dict]) -> str:
    """"Where the family came from": one bar per generation back, each
    country's share of that generation's places drawn as a segment, so he
    sees at a glance that most of his mother's side was born in Ireland and a
    third of the great-grandparents are not traced at all. Returns the chart
    plus a plain-text legend (the colours are never the only clue: every wide
    segment carries its own name, every segment a tooltip, and the legend
    lists each country with its count).

    `rows` is [{'label', 'slots', 'counts': {bucket: n}}], one per generation,
    `slots` the 2^g places in that generation and `counts` summing to it. A
    person who is two of the places (cousins who married) is counted in both.
    Countries take `--branch-1..7`, cycling; "Birthplace unknown" is a plain
    outline and "Not traced" a dotted one. The idea is WikiTree's heritage
    page (https://www.wikitree.com); nothing is copied."""
    countries = _heritage_country_order(rows)
    order = countries + [_HERITAGE_UNKNOWN, _HERITAGE_UNTRACED]
    colour = {name: f'var(--branch-{i % 7 + 1})' for i, name in enumerate(countries)}
    width = _HERITAGE_BAR_X + _HERITAGE_BAR_W + 10
    height = len(rows) * _HERITAGE_ROW_STEP + 6
    summary = '; '.join(
        f"{r['label']}: " + ', '.join(
            f"{r['counts'][name]} {name}" for name in order if r['counts'].get(name))
        for r in rows)
    aria = html.escape('Where the family came from. ' + summary, quote=True)
    out = [f'<svg class="heritage-chart" viewBox="0 0 {width:.1f} {height:.1f}" role="img" '
           f'aria-label="{aria}" xmlns="http://www.w3.org/2000/svg">']
    for i, row in enumerate(rows):
        y = 3.0 + i * _HERITAGE_ROW_STEP
        out.append(f'<text class="heritage-row-label" x="{_HERITAGE_BAR_X - 8:.1f}" '
                   f'y="{y + _HERITAGE_BAR_H / 2:.1f}">{html.escape(row["label"])}</text>')
        x = _HERITAGE_BAR_X
        unit = _HERITAGE_BAR_W / row['slots']
        for name in order:
            n = row['counts'].get(name, 0)
            if not n:
                continue
            w = n * unit
            kind = ('heritage-seg-untraced' if name == _HERITAGE_UNTRACED
                    else 'heritage-seg-unknown' if name == _HERITAGE_UNKNOWN else '')
            style = f' style="--seg-color:{colour[name]}"' if name in colour else ''
            tip = f'{name}: {n} of {row["slots"]} {row["label"].lower()}'
            cls = f'heritage-seg {kind}'.strip()
            out.append(f'<g class="heritage-seg-group"><rect class="{cls}"{style} '
                       f'x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{_HERITAGE_BAR_H:.1f}">'
                       f'<title>{html.escape(tip)}</title></rect>')
            text = name if w >= len(name) * 6.4 + 10 else (str(n) if w >= 22 else '')
            if text:
                out.append(f'<text class="heritage-seg-label" x="{x + w / 2:.1f}" '
                           f'y="{y + _HERITAGE_BAR_H / 2:.1f}">{html.escape(text)}</text>')
            out.append('</g>')
            x += w
    out.append('</svg>')
    places = sum(r['slots'] for r in rows)
    items = []
    for name in order:
        n = sum(r['counts'].get(name, 0) for r in rows)
        if not n:
            continue
        cls = ('heritage-seg-untraced' if name == _HERITAGE_UNTRACED
               else 'heritage-seg-unknown' if name == _HERITAGE_UNKNOWN else '')
        style = f' style="--seg-color:{colour[name]}"' if name in colour else ''
        items.append(f'<li><span class="heritage-swatch {cls}"{style} aria-hidden="true"></span>'
                     f'{html.escape(name)} ({n} of {places})</li>')
    return ''.join(out) + '<ul class="heritage-legend">' + ''.join(items) + '</ul>'


# A person is drawn faded when the only parent ties linking them to the chart's
# subject are rated "low" (SPEC §8.5, chart plan 08-7). The same plain sentence
# sits under every chart that fades someone, so a reader is never left guessing.
_WEAK_LINE_TITLE = 'Linked to the subject only through a low-confidence record.'
_WEAK_LINE_KEY = ('Faded names and dashed outlines are people linked to the subject '
                  'only through a low-confidence record, often a family story; '
                  'open a person to see the sources.')


def _weak_slot(info: dict | None) -> bool:
    """Whether a chart cell is drawn faded: its line to the subject is low.
    A Private or redacted card is never faded, so a faded card could not
    tell a visitor anything about a living person's records."""
    return (bool(info) and not info.get('private') and not info.get('redacted')
            and info.get('line_confidence') == 'low')


def _any_weak_slot(labels: dict, generations: int) -> bool:
    """Whether any cell within `generations` of the subject is drawn faded."""
    return any(_weak_slot(info) for num, info in labels.items()
               if 1 <= num.bit_length() - 1 <= generations)


def _render_fan_svg(labels: dict, max_gen: int, r0: float = _FAN_R0, *,
                    span_deg: int = 180) -> str:
    """Render an ancestor fan as a self-contained, print-friendly SVG string.

    He sees up to five generations of ancestors around the person, every name
    readable at its ring, with their years. `labels` is an Ahnentafel map
    {number: {'name', 'surname', 'url', 'redacted', 'private', 'dates'}}:
    number 1 is the subject, 2/3 the parents, 4-7 the grandparents, and so on.
    The fan spans `span_deg` (180, 270 or 360; a family poster uses 270 or
    360), centred on straight up, with the subject at the hub. Each cell's fill is a branch colour lightened
    by generation, set inline as CSS vars and composed by the stylesheet, so
    custom.css can retint the whole chart.

    Rings and labels (`_fan_rings`): on a curved ring the name follows the arc,
    on two lines (given names, surname) when one is too long, with the years
    under it (`_fan_fit_arc`); on a radial ring the name and years run outward
    (`_fan_fit_radial`), upright on both halves. Every line rides its own
    invisible <textPath>. Each size is written as a font-size presentation
    attribute, so styles.css must not size `.fan-label` or `.fan-years`: a
    rule matching the text beats a presentation attribute and flattens every
    label back to one size (#116). The full name and years ride a <title>, so a
    shortened label is never lossy.

    A private card (`private`: a living adult in a shared site, chart plan
    13-2) is a neutral cell reading "Private", with no title, link or line
    colour. Any other withheld slot (`redacted`, or no name) gets its cell and
    nothing else."""
    if span_deg not in _FAN_DEGREES:
        raise ValueError(f'fan span {span_deg}° is not one of {_FAN_DEGREES}')
    span = math.radians(span_deg)
    a_start = math.pi / 2 + span / 2
    # Size to the depth actually present, not the configured maximum, so a
    # shallow tree renders as a small tidy fan rather than a mostly empty one.
    n = min(max_gen, _FAN_GENERATIONS_MAX,
            max((num.bit_length() - 1 for num in labels), default=1)) or 1
    rings = _fan_rings(n, span, r0)
    r_max = rings[-1][2]
    pad = 14
    cx = r_max + pad
    cy = r_max + pad
    w = 2 * r_max + 2 * pad
    bottom = cy + r_max * max(0.0, -math.cos(span / 2))
    h = bottom + pad + (40 if span_deg == 180 else 0)

    def xy(r: float, a: float) -> tuple[float, float]:
        return cx + r * math.cos(a), cy - r * math.sin(a)

    def polar(r: float, a: float) -> str:
        x, y = xy(r, a)
        return f"{x:.1f},{y:.1f}"

    defs: list[str] = []      # one <path> per label line; text rides it via <textPath>
    body: list[str] = []
    lid = 0
    repeats = _fan_repeats(labels, n)

    for num in sorted(labels):
        g = num.bit_length() - 1
        if g < 1 or g > n:
            continue
        info = labels[num]
        mode, r_in, r_out = rings[g - 1]
        seg = span / (1 << g)
        a_hi = a_start - (num - (1 << g)) * seg
        a_lo = a_hi - seg
        mid = (a_hi + a_lo) / 2
        large = 1 if seg > math.pi else 0
        # y is flipped, so increasing angle runs counter-clockwise on screen:
        # the outer arc (a_lo to a_hi) sweeps 0 and the inner arc back sweeps
        # 1, and neighbouring cells tile with no gaps.
        d = (f"M{polar(r_out, a_lo)} A{r_out:.1f},{r_out:.1f} 0 {large} 0 {polar(r_out, a_hi)} "
             f"L{polar(r_in, a_hi)} A{r_in:.1f},{r_in:.1f} 0 {large} 1 {polar(r_in, a_lo)} Z")
        private = bool(info.get('private'))
        if private:
            style = '--seg-color:var(--surface-sunken); --gen-fade:0%'
            body.append(f'<path class="fan-seg fan-seg-private" style="{style}" d="{d}"/>')
        else:
            if g >= 2:
                gp = num >> (g - 2)                   # generation-2 ancestor: grandparent line
                style = (f'--seg-color:var(--branch-{(gp - 4) % 7 + 1}); '
                         f'--gen-fade:{min((g - 2) * 15, 55)}%')
            else:
                style = '--seg-color:var(--surface-sunken); --gen-fade:0%'
            classes = 'fan-seg fan-seg-weak' if _weak_slot(info) else 'fan-seg'
            rep = repeats.get(num)
            if rep:
                # The same ancestor in two places: one colour for both, a
                # dashed edge and a lettered badge, so a reader who cannot
                # tell the colours apart still sees it (and a black-and-white
                # print keeps it).
                classes += ' fan-seg-repeat'
                style = f'--seg-color:var(--branch-{(rep["k"] - 1) % 7 + 1}); --gen-fade:45%'
            line = _fan_line_class(num, info)
            if line:
                classes += f' {line}'
            body.append(f'<path class="{classes}" style="{style}" d="{d}"/>')
            if rep and rep['letter']:
                bx, by = xy(r_out - 7.5, mid)
                body.append(f'<g class="fan-repeat-mark"><circle cx="{bx:.1f}" cy="{by:.1f}" r="6"/>'
                            f'<text x="{bx:.1f}" y="{by:.1f}">{rep["letter"]}</text></g>')

        if private:
            name, surname, years = 'Private', None, ''
        elif info.get('redacted') or not info.get('name'):
            continue
        else:
            name, surname = info['name'], info.get('surname')
            years = _fan_years(info.get('dates'))

        if mode == 'arc':
            # On a 270-degree poster a cell can run from the upper half down
            # past the horizontal (a parent's cell spans 135 degrees). Its
            # name keeps to the larger side of the horizontal, so no letters
            # tip past sideways; the cell itself is drawn whole.
            t_hi, t_lo = a_hi, a_lo
            for flat in (math.pi, 0.0):
                if t_lo + 1e-9 < flat < t_hi - 1e-9:
                    if t_hi - flat >= flat - t_lo:
                        t_lo = flat
                    else:
                        t_hi = flat
            t_seg = t_hi - t_lo
            t_large = 1 if t_seg > math.pi else 0
            lower = math.sin((t_hi + t_lo) / 2) < -1e-9
            fit = _fan_fit_arc(name, surname, years, g, (r_in + r_out) / 2, t_seg, lower)
            # Upper half: each line runs from a_hi to a_lo (left to right
            # over the top), which keeps the text upright.
            if lower:
                # Lower half of a poster fan: the first line already sits at
                # the smaller radius (the hub side, the top as read), and the
                # text runs counter-clockwise (left to right along the bottom).
                paths = [f"M{polar(r, t_lo)} A{r:.1f},{r:.1f} 0 {t_large} 0 {polar(r, t_hi)}"
                         for r in fit['radii']]
            else:
                paths = [f"M{polar(r, t_hi)} A{r:.1f},{r:.1f} 0 {t_large} 1 {polar(r, t_lo)}"
                         for r in fit['radii']]
        else:
            fit = _fan_fit_radial(name, surname, years, g, r_in, r_out - r_in, seg)
            paths = []
            if fit is not None:
                count = len(fit['lines']) + (1 if fit['years'] else 0)
                # Lines run parallel to the cell's middle radius, offset across
                # it. Inner to outer on the right half, outer to inner on the
                # left, so the text stays upright; `up` is the reader's up.
                right = math.cos(mid) >= 0
                nx, ny = -math.sin(mid), -math.cos(mid)
                ux, uy = (nx, ny) if right else (-nx, -ny)
                ends = (r_in + _FAN_PAD, r_out - _FAN_PAD)
                if not right:
                    ends = ends[::-1]
                for i in range(count):
                    off = ((count - 1) / 2 - i) * _FAN_LH * fit['fs']
                    (x1, y1), (x2, y2) = (xy(r, mid) for r in ends)
                    paths.append(f"M{x1 + off * ux:.1f},{y1 + off * uy:.1f} "
                                 f"L{x2 + off * ux:.1f},{y2 + off * uy:.1f}")

        text = ''
        if fit is not None:
            lid += 1
            ids = [f'fan{lid}{chr(ord("a") + i)}' for i in range(len(paths))]
            defs.extend(f'<path id="{pid}" d="{pd}"/>' for pid, pd in zip(ids, paths))
            spans = ''.join(f'<textPath href="#{pid}" startOffset="50%">{html.escape(t)}</textPath>'
                            for pid, t in zip(ids, fit['lines']))
            cls = 'fan-label fan-label-private' if private else 'fan-label'
            text = f'<text class="{cls}" font-size="{fit["fs"]:.1f}">{spans}</text>'
            if fit['years']:
                text += (f'<text class="fan-years" font-size="{fit["fy"]:.1f}">'
                         f'<textPath href="#{ids[-1]}" startOffset="50%">'
                         f'{html.escape(fit["years"])}</textPath></text>')
        if private:
            # Nothing that could name or reach the person: no title, no link.
            if text:
                body.append(f'<g class="fan-private">{text}</g>')
            continue
        full = name + (f', {years}' if years else '')
        rep = repeats.get(num)
        if rep:
            mark = f'badge {rep["letter"]}' if rep['letter'] else 'the same colour and dashed edge'
            full += f'. Also appears elsewhere on this chart ({mark})'
            if rep['later']:
                full += '; their ancestors are drawn at the first place'
        if _weak_slot(info):
            full += f'. {_WEAK_LINE_TITLE}'
        title = f'<title>{html.escape(full)}</title>'
        url = info.get('url')
        body.append(f'<a class="fan-link" href="{html.escape(url, quote=True)}">{title}{text}</a>'
                    if url else f'<g>{title}{text}</g>')

    # The subject at the hub: a half disk under a half fan, a sector with the
    # same opening as the fan, or a whole disk under a full circle. A path from
    # the left end over the top (sweep 1) fills the half disk.
    if span_deg == 180:
        body.append(f'<path class="fan-seg fan-seg-subject" d="M{polar(r0, math.pi)} '
                    f'A{r0:.1f},{r0:.1f} 0 0 1 {polar(r0, 0.0)} Z"/>')
    elif span_deg == 270:
        body.append(f'<path class="fan-seg fan-seg-subject" d="M{cx:.1f},{cy:.1f} '
                    f'L{polar(r0, a_start)} A{r0:.1f},{r0:.1f} 0 1 1 {polar(r0, a_start - span)} Z"/>')
    else:
        body.append(f'<circle class="fan-seg fan-seg-subject" cx="{cx:.1f}" cy="{cy:.1f}" '
                    f'r="{r0:g}"/>')
    subj_full = labels.get(1, {}).get('name', '')
    if subj_full:
        # The hub is small and the page is already titled with the full name, so
        # the centre shows just the given name (full name in the tooltip). On a
        # poster the hub is a whole disk and holds given name over surname when
        # both fit at 15px.
        parts = subj_full.split()
        given = parts[0] if parts else subj_full
        if len(given) > 12:
            given = given[:11] + '…'
        # The 270 hub is open at the bottom, so its name sits a little high.
        label_y = cy - r0 * {180: 0.42, 270: 0.3}.get(span_deg, 0.0)
        shown = html.escape(given)
        if span_deg != 180:
            two = _fan_name_lines(subj_full, labels[1].get('surname'))
            if len(two) == 2 and all(len(t) * _FAN_CW * 15 <= 2 * r0 * 0.8 for t in two):
                shown = (f'<tspan x="{cx:.1f}" dy="-0.6em">{html.escape(two[0])}</tspan>'
                         f'<tspan x="{cx:.1f}" dy="1.2em">{html.escape(two[1])}</tspan>')
        body.append(f'<g><title>{html.escape(subj_full)}</title>'
                    f'<text class="fan-label-subject" x="{cx:.1f}" y="{label_y:.1f}">'
                    f'{shown}</text></g>')

    out = [f'<svg class="fan-chart" viewBox="0 0 {w:.0f} {h:.0f}" '
           f'preserveAspectRatio="xMidYMid meet" role="img" aria-label="Ancestor fan chart">']
    if defs:
        out.append('<defs>' + ''.join(defs) + '</defs>')
    out += body
    out.append('</svg>')
    return '\n'.join(out)


def _branch_root(num: int) -> int:
    """The generation-1 slot (2 or 3) that Ahnentafel slot `num` reduces to -
    repeatedly halve (integer floor division, the same operation that walks a
    slot to its own parent) until it lands on 2 or 3. Split out of
    `_ancestor_branch` (#152 review fix, P2) so a caller can also ask "was
    THIS slot's own root actually sex-derived" before trusting the branch it
    implies - see `_ancestor_branch`'s docstring."""
    while num > 3:
        num //= 2
    return num


def _ancestor_branch(num: int) -> int:
    """1 (paternal, through slot 2) or 2 (maternal, through slot 3) for an
    Ahnentafel ancestor slot (#115 branch coloring, home pedigree only).

    An ancestor's ultimate line is recoverable from its OWN slot number alone,
    with no extra data or lookup: repeatedly halve the slot until it lands on
    2 or 3 - father's or mother's line (`_branch_root`). Only ever called for
    slot >= 2 (the subject, slot 1, has no line of its own to belong to).

    This is a pure function of the slot number - it does NOT know whether
    slot 2 vs 3 was actually DERIVED from a recorded `sex:` or merely
    DEFAULTED by elimination among unknown-sex parents (`_build_ahnentafel`'s
    `sex_derived` flag). `_render_pedigree_svg`'s card loop checks that flag
    itself (via `_branch_root` + the labels dict) before calling this
    function at all, and skips the branch color entirely for a defaulted
    root - see its own comment. A caller that wants a color with no evidence
    behind it can still call this directly; the render loop is the one place
    that must not."""
    return 1 if _branch_root(num) == 2 else 2


def _render_pedigree_svg(labels: dict, spouses: list[dict] | None = None,
                          children: list[dict] | None = None,
                          missing_parent_of: dict[int, str] | None = None,
                          workbench: bool = False,
                          siblings: list[dict] | None = None,
                          ancestor_generations: int = 2,
                          branch_color: bool = False,
                          axis_label: str | None = None,
                          home: bool = False) -> str:
    """Render a horizontal (left→right) family pedigree as a self-contained SVG.

    `labels` is an Ahnentafel map {number: {'name','url','redacted','dates'}} covering
    `ancestor_generations` generations up - slot 1 the subject, 2/3 the parents,
    4-7 the grandparents, and so on for as many generations as the caller asks
    for (see `_build_ahnentafel`, called with max_gen >= ancestor_generations).
    The person-page caller keeps the original default of 2 (parents +
    grandparents); the home pedigree (#115) calls with a deeper value (5 by
    default - `site.home_pedigree_generations`). `spouses`/`children` are the
    win-1 family-chart extension: plain lists of the same {'name','url','dates'}
    shape (from `_build_family_wings`), never containing a redacted person - that
    filtering happens upstream, so unlike an ancestor slot a redacted spouse/child
    has no faint 'Unknown' placeholder to fall back on and is simply absent.
    `siblings` (#115: the lost-aunts/uncles/cousins mitigation, home pedigree
    only - see `_build_family_wings`'s `include_siblings` flag) is the same
    shape again, drawn stacked above the subject in its own column with a
    single grouping bracket; empty/omitted for the person page, which does not
    ask for it.

    Layout, left to right: children (if any) - subject + spouse(s), stacked in one
    column - parents - grandparents. This is the ancestors-only chart's original
    shape with two columns bolted on either side of the subject; when spouses and
    children are both empty the geometry (column x, row y, viewBox) is bit-for-bit
    what the ancestors-only renderer produced before this win, so an existing
    person's pedigree does not visually change. Family lines route couples-first
    (owner request, review 2026-07-17): the subject's and a spouse's lines join at
    that couple's junction before one line splits to that couple's own children -
    the ancestor elbow, mirrored - and children are grouped by which drawn spouse
    is their other parent (each spouse entry carries `id`, each child entry
    `co_parents`, from `_build_family_wings`). Spouses arrive marriage-date-first
    (`_build_family_wings` orders them), and only the FIRST marriage draws the
    solid join-then-split bracket; later marriages render dotted
    (`ped-link-later`) with their children branching at that spouse's own row -
    see the routing loop's comment for the two geometry collisions that rule
    also fixes. Kids with no drawn co-parent hang
    off the subject alone, which is also the privacy-safe fallback for a
    redacted co-parent. The subject sits at the left of
    its own group and each ancestor generation steps rightward - the genealogical
    convention, and the fix for the descendant renderer drawing ancestors
    *downward* (upside-down). Node cards are HTML in <foreignObject> so names wrap
    and links work; a drawn ancestor's un-researched parent shows as a faint
    'Unknown' slot so the bracket reads as a pedigree - children get no such
    placeholder (you cannot enumerate someone's unknown children).

    ANCESTOR-GENERATION COUPLES (#115, reopened; evidence-gated after a
    post-merge Codex review of #187, issue #115 reopened again) also get an
    explicit shared-vertex bracket, the mirror image of the spouse routing
    above: whenever a slot's own two parent slots (Ahnentafel 2N/2N+1 -
    always co-parents of the same child by the numbering itself) are BOTH
    drawn as real people AND `_build_ahnentafel` found actual marriage
    evidence between them (`labels[N]['parents_married']`, set from the
    SAME `relationships` table query - `rel='spouse'` - `_build_family_wings`
    already uses for the hub's own bracket, so a negated marriage claim or a
    `no_known_marriages` flag never reaches this table and reads back here
    as no evidence, no code needed), one path touches their shared column at
    both ends (bracket) and a second stub leaves its midpoint toward the
    child, landing exactly on the bracket's own vertical segment
    (`row_index` centers the child at the average of its two parents' rows).
    This is drawn with the `ped-link-couple` class; when either half of the
    pair is a workbench-only hypothesis-PLACED parent, or the marriage
    evidence itself is only a workbench-only hypothesis tie
    (`parents_married == 'hypothesis'`), it reuses `ped-link-later`'s dashed
    vocabulary instead of a plain solid line. TWO known co-parents with NO
    marriage evidence at all - the common real-world case: an unmarried
    couple, a co-parent who was never a spouse, or simply never researched -
    fall back to the exact old two-elbow rendering with no bracket; a pair
    with only ONE known parent (the other still an 'Unknown' slot) keeps
    that same plain single-parent elbow unchanged too - there is no marriage
    to assert until both halves of a couple are on the chart AND the archive
    actually says they married. See the render loop's own comment for the
    exact bracket geometry and why, evidence permitting, it is pixel-
    identical to the two independent elbows it replaces (`.ped-link-couple`
    also carries its own distinguishing stroke in design/styles.css, so a
    reader can actually tell the two shapes apart - see that rule's comment).

    A 4th column (children) needs more on-screen width than the 620px the
    ancestors-only chart is capped at, so that case gets the `pedigree-family`
    modifier class (a wider max-width in styles.css) plus tighter card/row
    spacing - the size-reduced variant, matching the wireframe's `wb-famchart`
    sizing without pulling in any of its workbench affordances.

    `missing_parent_of` (workbench only, per the plan-17 wireframe's
    `ped-empty[data-wb-open]` cards) maps an empty ancestor slot number to the
    P-id of its known child, so that slot's 'Unknown' becomes a clickable
    'Unknown - add' that opens 'add family' scoped to the right person -
    never shown when `workbench` is false, matching every other workbench-only
    affordance already gated the same way on this page.

    `branch_color` (#115, home pedigree only) tints each drawn ancestor card's
    left edge by paternal/maternal line: an Ahnentafel slot's line is recoverable
    from its own number alone (halve it repeatedly until it lands on 2 or 3 -
    see `_ancestor_branch`), so this costs no extra data, just a slot-number
    check per card - EXCEPT when the slot's own root (2 or 3) was placed by
    elimination among unknown-sex parents rather than matched by a recorded
    `sex:` (`labels[root]['sex_derived']` is False, from `_build_ahnentafel`):
    that root's whole subtree renders with no branch class at all (#152
    review fix, P2) rather than asserting a paternal/maternal fact nobody
    actually recorded. `axis_label` (#115) draws one small caption above the
    ancestor columns ('ancestors of {name} ->'-style orientation text) - omitted
    when there is no ancestor column to sit above (ancestor_generations == 0,
    the redaction-safe hub-only fallback). `home` (#115) is purely a sizing
    flag - the `pedigree-home` CSS modifier class, wider than the person-page
    cap - kept independent of the other new parameters so each stays
    individually testable rather than one flag silently implying another.

    GEOMETRY NOTE (`row_index`, generalized for #115): every rendered slot's row
    is `offset * span + (span - 1) / 2`, where `offset = num - 2**g` is the
    slot's position within its own generation g and `span = 2**(D - g)`. D is
    `max_gen` - the deepest generation actually PLACED in `render` (a real
    ancestor or its still-unresearched 'Unknown' child slot) - NOT the full
    CONFIGURED `ancestor_generations`/`max_ancestor_gen`, which only bounds how
    far the walk below is allowed to look. This is the closed form of "a slot's
    row is the average of its two children's rows, and a leaf slot (g == D)
    occupies row `offset`" - i.e. plain binary-tree centering, unrolled
    algebraically instead of recursed. It reduces to the pre-#115 hardcoded
    constants exactly when a tree happens to reach 2 full generations (subject
    1.5, parents 0.5/2.5, grandparents 0-3 - pinned by a regression test); a
    shallower known tree centres against its OWN shallower depth instead of the
    configured maximum, which is what keeps a sparsely-researched line's chart
    compact even when `ancestor_generations` (`site.home_pedigree_generations`,
    default 5) is configured much deeper - see the `ancestor_band` comment
    below for why keying this off the configured depth instead was a real bug,
    not just a theoretical waste."""
    spouses = spouses or []
    children = children or []
    siblings = siblings or []
    has_children_col = bool(children)
    # A caller passes 0 for the redaction-safe hub-only fallback (#115: no
    # eligible ancestor was found at all) - negative is defensive only, no
    # caller sends it. Never trust a raw negative into the row-centering math
    # below (2**negative is a fraction, not "no ancestors").
    max_ancestor_gen = max(0, ancestor_generations)

    # Group children by which drawn spouse is their other parent (the
    # `co_parents` ids `_build_family_wings` attaches): group 0 is the
    # subject-alone lane (no recorded/drawn co-parent), group i+1 is spouse
    # i's couple. Each group draws its own couple bracket + children trunk,
    # so kids by different spouses hang off different junctions (owner
    # request, review 2026-07-17). Entries without ids (older callers,
    # tests) all land in the subject lane - same as before grouping existed.
    spouse_lane = {normalize_id(str(s['id'])): i + 1
                   for i, s in enumerate(spouses) if s.get('id')}
    child_groups: list[list[int]] = [[] for _ in range(len(spouses) + 1)]
    for idx, ch in enumerate(children):
        co = [normalize_id(str(c)) for c in (ch.get('co_parents') or [])]
        lane = next((spouse_lane[c] for c in co if c in spouse_lane), 0)
        child_groups[lane].append(idx)
    # Lanes that need their own x-stations in the children gap: every couple
    # (bracket, plus a trunk when it has children) and the subject lane only
    # when it actually has children.
    n_lanes = len(spouses) + (1 if child_groups[0] else 0)

    CW = 176
    if has_children_col:
        # The children gap holds two x-stations per lane (couple junction +
        # children trunk), spaced ~8 units apart - one couple keeps the chart
        # compact, extra spouses widen it as they need room.
        CH, ROW, PAD = 48, 60, 8
        COL_GAP = max(24, 8 * (2 * max(n_lanes, 1) + 2))
    else:
        CH, COL_GAP, ROW, PAD = 62, 40, 72, 8

    # Generation index 0 is the subject/spouse column; ancestors step positive
    # (1 = parents, 2 = grandparents); children, when present, take -1 so they
    # sit to the left of the subject as the wireframe lays out.
    min_gen = -1 if has_children_col else 0

    def col_x(gen: int) -> float:
        return PAD + (gen - min_gen) * (CW + COL_GAP)

    # Draw the subject always; an ancestor slot only when its child is a drawn person -
    # real ancestors as name cards, a known person's missing parent as a faint 'Unknown'.
    # Slots visit in increasing numeric order (2, 3, 4, 5, ... up to the deepest
    # generation asked for) - slot//2 (a slot's parent) is always a smaller
    # number than the slot itself, so by the time any slot is checked its
    # parent's render state is already decided. This is the #115
    # generalization of the old literal `for slot in (2, 3, 4, 5, 6, 7)` (D=2)
    # to any configured depth D, with no change to the walk order or the rule
    # itself - see `_build_ahnentafel`, which already supported arbitrary
    # depth (the fan chart has called it with max_gen=3 since win 1).
    render: dict[int, tuple] = {1: ('person', labels.get(1) or {'name': ''})}
    for slot in range(2, 1 << (max_ancestor_gen + 1)):
        if render.get(slot // 2, ('', None))[0] != 'person':
            continue
        lab = labels.get(slot)
        # A private card (shared home tree, D16/D20) is a real person whose
        # parents still draw, though it carries no name.
        render[slot] = (('person', lab) if (lab and (lab.get('name') or lab.get('private')))
                        else ('empty', None))
    # Deepest generation actually PLACED in `render` - the depth research (or
    # its still-unresearched 'Unknown' placeholders) actually reached, which
    # may be far shallower than `max_ancestor_gen` (the full CONFIGURED depth
    # a caller asked for) when every ancestor beyond some point is
    # unresearched (an 'Unknown' slot's own kind is 'empty', so the loop above
    # never places ITS children). Used below for BOTH the overall width (as
    # before #115) and - critically - as the basis for `row_index`'s row
    # spacing and the reserved `ancestor_band` height: a chart must centre and
    # reserve space against the depth it actually drew, not the depth a
    # caller was willing to look. Getting this wrong (keying height off
    # `max_ancestor_gen` instead) is exactly the home-pedigree geometry bug
    # fixed here - see the GEOMETRY NOTE and `ancestor_band` comments.
    max_gen = max((k.bit_length() - 1 for k in render), default=0)

    def row_index(num: int) -> float:
        """Row position (in ROW units) for an Ahnentafel slot, centred against
        `max_gen` - the depth actually reached by `render` above, NOT the full
        configured `ancestor_generations`/`max_ancestor_gen` - generations of
        leaf rows; see the GEOMETRY NOTE above for the derivation. Pure
        function of `num` and the closed-over `max_gen`, so spouse/children/
        sibling rows can be placed relative to the same scale (`subject_row =
        row_index(1)` below, not a separate constant - the two must never
        drift apart, or the subject card drawn by the ancestor loop and the
        subject row every other column is measured against would land on two
        different y's). `render`/`max_gen` are computed just above, before
        this closure's first call, precisely so this centres on data that was
        actually drawn rather than on how deep the caller was willing to
        look."""
        g = num.bit_length() - 1
        offset = num - (1 << g)
        span = 1 << (max_gen - g)
        return offset * span + (span - 1) / 2

    subject_row = row_index(1)
    spouse_rows = [subject_row + 1 + i for i in range(len(spouses))]     # stack below the subject
    # Siblings (#115 lost-relatives mitigation, home pedigree hub only - see
    # `_build_family_wings`'s `include_siblings` flag) stack ABOVE the
    # subject's own row, in the SAME column (col_x(0)) - the mirror of how
    # spouses stack below - so they read as "beside the subject" rather than
    # as another ancestor generation. A single bracket groups them (drawn
    # below, alongside the spouse/children links) instead of each getting its
    # own connector into an ancestor slot the sibling does not own on this
    # chart (their shared parents are already drawn once, for the subject).
    sib_rows = [subject_row - 1 - i for i in range(len(siblings))]
    # Children stack top-to-bottom in lane order - subject-only children
    # first (nearest the subject's row), then each couple's in spouse order -
    # so a lane's kids sit near its junction and trunks stay short. The
    # column is centred on the whole family band (subject through last
    # spouse), not the subject alone, so a two-spouse chart reads balanced.
    ordered_children = [i for lane in child_groups for i in lane]
    n_children = len(children)
    family_mid = (subject_row + spouse_rows[-1]) / 2 if spouse_rows else subject_row
    # #120 (reopened twice after the original stagger fix): whenever 2+
    # co-parent lanes share the children gap - a subject-alone lane plus a
    # drawn spouse, or 2+ drawn spouses - the combined children band's own
    # row grid can land EXACTLY on a row a DIFFERENT lane already uses for
    # something else: the subject's own row, a spouse's own row, or the
    # first marriage's branch-to-children point (always subject_row + 0.5,
    # since spouse_rows[0] is always subject_row + 1 - see `branch_y`
    # below). That happens because `family_mid` sits at subject_row +
    # len(spouses)/2, which is always a whole or half ROW step - the SAME
    # grid every one of those reserved rows lives on. A foreign child
    # landing on a reserved row makes that row's OTHER line (a couple
    # bracket's final leg into the spouse's card, or a branch stub) run
    # collinear with that child's own spoke line into the children column -
    # three real, reported overlaps, found one at a time on real charts
    # (subject-alone-vs-spouse-0 bracket departure, fixed separately above
    # via `stagger`; the first marriage's branch point vs a subject-alone
    # child; a spouse's own card row vs a subject-alone child).
    #
    # Nudging the WHOLE children band off that grid by a small constant -
    # not tied to the spouse count's parity, so it can never re-align by
    # coincidence the way a per-case patch would - removes every row a
    # FOREIGN lane could ever land on. A lane's OWN branch/trunk vertical
    # already spans from its branch point to its own children's extremes
    # regardless of whether any one child sits exactly on that point (see
    # `span` below), so shifting a same-lane child a few px off its own
    # lane's branch row is still correct, ordinary geometry - not a
    # collision fix undone. A single lane (no drawn spouse, or one spouse
    # with no subject-alone kids) has no other lane to land on top of, so
    # the nudge only applies once there are 2+ lanes drawn - every chart
    # this bug never touched keeps its exact pre-existing row numbers.
    if n_lanes >= 2:
        family_mid += 0.25
    children_rows = [family_mid + (i - (n_children - 1) / 2) for i in range(n_children)]
    # Row of each child by its ORIGINAL index (cards and ticks look rows up here).
    child_row_of = {orig: children_rows[pos] for pos, orig in enumerate(ordered_children)}

    # The ancestor band is always the full grandparent grid for the depth
    # ACTUALLY reached (`max_gen`, computed above): slot 1 (the subject) is
    # unconditionally `('person', ...)`, so the render loop unconditionally
    # places slots 2 and 3 too - as a known name or a faint 'Unknown' - the
    # moment the subject draws (i.e. always), and the walk keeps placing real-
    # or-'Unknown' slots one generation deeper for as long as the previous
    # generation actually resolved to a real person. There is no input for
    # which the deepest PLACED slots (generation `max_gen`) are empty of a
    # card, so a band shallower than `max_gen`'s own leaf-row range always
    # undercounts the cards about to draw there.
    #
    # This used to be sized off `len(labels)` (the count of KNOWN ancestors)
    # on the theory that a chart with no ancestors "has no reason to reserve
    # that band" - but an unresolved parent never shows up in `labels` at all
    # (it lives only in `missing_parent_of`), so a person with zero known
    # parents still got two 'Unknown' cards at their normal offset rows while
    # the old check collapsed the band down to the subject's own row -
    # clipping both cards outside the computed viewBox (#119). Spouse/
    # children rows then extend the band only when they reach beyond it
    # (extra spouses stacking past row 3, a wide brood of children reaching
    # above row 0).
    #
    # Generalized for #115 as [0, 2**D - 1] with D = `max_ancestor_gen` (the
    # full CONFIGURED depth, `ancestor_generations` /
    # `site.home_pedigree_generations`, default 5) - then corrected here to
    # key D off `max_gen` (the depth ACTUALLY reached) instead. Reserving the
    # full configured depth's leaf-row band regardless of how far research
    # actually got was harmless at the pre-#115 hardcoded D=2 (worst case 4
    # reserved rows, ~294px), but a real bug once D defaults to 5 for the home
    # pedigree: an archive that is not researched 5 generations deep on every
    # line got a chart reserved for up to 32 leaf rows it never used, spacing
    # the few real cards hundreds of px apart and - via the JS pan/zoom
    # viewport's fit-to-height calculation - shrinking the WHOLE chart's
    # initial render scale (name text included) well below legible size. The
    # band is now [0.0, 3.0] when a tree happens to reach 2 full generations
    # (the pre-#115 shape, unchanged), [0.0, 0.0] (just the subject's own row)
    # when `max_gen` is 0 - the redaction-safe hub-only fallback with no
    # ancestor columns at all - and scales with whatever depth the walk
    # actually placed cards at in between, no matter how deep it was
    # CONFIGURED to look.
    ancestor_band = [0.0, float((1 << max_gen) - 1)]
    all_rows = ancestor_band + spouse_rows + children_rows + sib_rows
    min_row, max_row = min(all_rows), max(all_rows)
    # A small extra top margin reserves room for the axis-label caption
    # (#115) - only when there is an ancestor column for it to sit above; the
    # hub-only fallback (max_gen == 0, no ancestor columns drawn) never asks
    # for one, but a caller-supplied label with nothing to caption is still
    # dropped defensively rather than floating unlabeled space at the top.
    axis_pad = 22.0 if (axis_label and max_gen >= 1) else 0.0
    base = PAD + axis_pad + CH / 2 - min_row * ROW

    def y_center(row: float) -> float:
        return base + row * ROW

    W = 2 * PAD + (max_gen - min_gen + 1) * CW + (max_gen - min_gen) * COL_GAP
    H = 2 * PAD + axis_pad + CH + (max_row - min_row) * ROW

    def card(x: float, yc: float, cls_extra: str, lab: dict | None, slot: int | None = None,
             branch: int | None = None) -> str:
        div_attrs = ''
        if lab is None:
            child_pid = missing_parent_of.get(slot) if (workbench and missing_parent_of and slot is not None) else None
            cls, inner = 'ped-node ped-empty', '<span class="ped-name">Unknown</span>'
            if child_pid:
                # Same 'click the empty ancestor slot' affordance the plan-17
                # wireframe mocked (person.html's ped-empty[data-wb-open]
                # cards): opens 'add family' scoped to the known child one
                # generation closer, relation parent - existing modal, no new
                # capability, matching the "+ add" links elsewhere on this page.
                # data-wb-fill presets the VISIBLE relation select to parent -
                # without it, collect() lets the select's non-blank default
                # ('sibling') silently override the fixed arg, so clicking an
                # ancestor slot recorded a sibling (owner-reported bug,
                # live review 2026-07-16).
                args = html.escape(json.dumps(
                    {'person_id': fmt_id_display(child_pid), 'relation_type': 'parent'}), quote=True)
                # The "add" words sit in their own span, so a printed page says just "Unknown".
                inner = '<span class="ped-name">Unknown<span class="wb-add-hint"> &mdash; add</span></span>'
                div_attrs = (f' data-wb-open="tpl-add-family" data-wb-args=\'{args}\' '
                            'data-wb-fill="relation_type=parent" '
                            'title="Create a stub for this ancestor" role="button" tabindex="0"')
        elif lab.get('private'):
            # The shared home tree's private card (owner decisions D16/D20):
            # a living adult relative is shown only as being there. The word
            # "Private" and nothing else - no name, dates, link, tooltip,
            # data attribute or branch tint - same size as any other card.
            cls = 'ped-node' + cls_extra + ' tree-card-private'
            inner = '<span class="ped-name">Private</span>'
        else:
            cls = 'ped-node' + cls_extra
            if branch:
                # #115: paternal/maternal tint (only for a real ancestor card -
                # the subject's own '.ped-self' styling already carries a fixed
                # accent, and an 'Unknown' placeholder has no line to name).
                cls += f' ped-branch-{branch}'
            if _weak_slot(lab):
                cls += ' ped-weak'
                div_attrs = f' title="{html.escape(_WEAK_LINE_TITLE)}"'
            if lab.get('hypothesis'):
                # Workbench-only (the builder only sets the flag there): an
                # unsourced frontmatter tie fills the slot but is visibly not
                # a claim-backed edge - dashed like the strip's (hypothesis)
                # tag, with the lifecycle spelled out on hover.
                cls += ' ped-hypothesis'
                div_attrs = ' title="unsourced hypothesis - source it in review"'
            name = html.escape(lab.get('name') or '')
            url = lab.get('url')
            name_el = (f'<a class="ped-name" href="{html.escape(url, quote=True)}">{name}</a>'
                       if url else f'<span class="ped-name">{name}</span>')
            d = lab.get('dates') or {}
            span = _pedigree_years(d)
            inner = name_el + (f'<span class="ped-dates">{span}</span>' if span else '')
        return (f'<foreignObject x="{x:.0f}" y="{yc - CH / 2:.0f}" width="{CW}" height="{CH}">'
                f'<div xmlns="http://www.w3.org/1999/xhtml" class="{cls}"{div_attrs}>{inner}</div>'
                f'</foreignObject>')

    links: list[str] = []
    cards: list[str] = []
    for slot, (kind, lab) in render.items():
        x = col_x(slot.bit_length() - 1)
        yc = y_center(row_index(slot))
        pl, pr = 2 * slot, 2 * slot + 1
        l_kind = render.get(pl, ('', None))[0]
        r_kind = render.get(pr, ('', None))[0]
        # #115 REOPENED: an ancestor-generation "couple" (a slot's own two
        # parent slots, 2N/2N+1) pairs for free from Ahnentafel numbering
        # alone - every rendered non-leaf slot's two children ARE its
        # parents, by definition of the numbering - but simply drawing two
        # independent elbows from the child to each parent (the `else`
        # branch below, byte-identical to the pre-reopen code) never
        # actually connected the parents to EACH OTHER: a hub with no spouse
        # of their own showed zero visual marriage indicators anywhere, even
        # for a well-sourced ancestor marriage (the reopening review's own
        # finding - the "falls out for free" design note in the original
        # issue described the RIGHT shape but it was never actually wired
        # up). When BOTH parent slots are a real, drawn person AND the
        # archive actually has marriage evidence for them - `lab`'s own
        # `parents_married`, set by `_build_ahnentafel` from the same
        # `relationships` (`rel='spouse'`) query `_build_family_wings` uses
        # for the hub's own bracket, never from "both are co-parents of a
        # child" alone (co-parentage is evidence of parentage, not of
        # marriage - a P1 post-merge Codex review finding on #187: the
        # bracket used to draw for ANY known pair, which could visually
        # assert a marriage a `no_known_marriages` flag or a negated
        # marriage claim explicitly denies, or that was simply never
        # researched) - route the same four points through the mirror image
        # of the spouse bracket `_build_family_wings` already draws below
        # (`M{subj_x} H{junction} V{spouse_y} H{subj_x}`): one continuous
        # path touches the couple's own shared column (`x2` - both parents
        # are always the same generation, hence the same column) at BOTH
        # ends, with its vertical spine at the same midpoint column (`midx`)
        # the old two-elbow version already used - then a single stub leaves
        # that spine toward the child. The stub attaches at `yc`, the
        # child's own row, which `row_index` guarantees is exactly the
        # average of the two parents' rows (the centering invariant
        # `PedigreeGeometryGuardTests` already pins), so it lands precisely
        # on the bracket's own vertical segment - a real shared-vertex
        # T-junction, not a coincidence. Pixel-for-pixel this covers the
        # exact same area the two old elbows drew (their shared "child to
        # midpoint" leg used to be drawn twice, once per elbow, harmlessly
        # overlapping) - the only visible change is the bracket now reads as
        # one connected shape and carries its own `ped-link-couple` class
        # (styled distinctly in design/styles.css, so that shape change is
        # actually visible - a plain `.ped-link` alone would have made this
        # whole fix pixel-identical to no fix at all). Never drawn when
        # either slot is an 'Unknown' placeholder (or unplaced), nor when
        # both are known people with no recorded marriage between them - a
        # bracket asserting a pairing this chart has no evidence for.
        # `lab` is None for an 'empty' (unresearched/redacted) slot - guard
        # before `.get()`, since the `and married` short-circuit below only
        # skips evaluating it once l_kind/r_kind have ALREADY proven the
        # current slot's own kind is 'person' (see the render-population
        # loop above: a slot can only appear as pl/pr's own KEY in `render`
        # at all once ITS parent slot - this one - already rendered
        # 'person'), so this guard is defensive, not load-bearing.
        married = lab.get('parents_married') if lab else None
        if l_kind == 'person' and r_kind == 'person' and married:
            x2 = col_x(pl.bit_length() - 1)
            lab_l, lab_r = render[pl][1], render[pr][1]
            y_l, y_r = y_center(row_index(pl)), y_center(row_index(pr))
            midx = (x + CW + x2) / 2
            # Workbench-only: either half of the PAIR PLACEMENT being an
            # unsourced frontmatter hypothesis (`_build_ahnentafel` - never
            # true outside workbench), or the MARRIAGE evidence itself being
            # only a workbench-only hypothesis tie rather than an accepted
            # spouse relationship (`married == 'hypothesis'`), makes the
            # WHOLE pairing exactly as unconfirmed as its weakest part, so it
            # reuses ped-link-later's own "lower confidence reads as dashed"
            # vocabulary across BOTH the bracket and its stub - mirroring how
            # a later marriage's own dashed class already covers its bracket
            # AND its children stubs below, not just the bracket alone.
            hyp = bool(lab_l.get('hypothesis') or lab_r.get('hypothesis') or married == 'hypothesis')
            cls = 'ped-link ped-link-hypothesis' if hyp else 'ped-link'
            links.append(f'<path class="{cls} ped-link-couple" d="M{x2:.0f},{y_l:.0f} '
                         f'H{midx:.0f} V{y_r:.0f} H{x2:.0f}"/>')
            links.append(f'<path class="{cls}" d="M{midx:.0f},{yc:.0f} H{x + CW:.0f}"/>')
        else:
            for pslot in (pl, pr):       # elbow to each drawn ancestor's parent
                if pslot in render:
                    x2, y2 = col_x(pslot.bit_length() - 1), y_center(row_index(pslot))
                    midx = (x + CW + x2) / 2
                    links.append(f'<path class="ped-link" d="M{x + CW:.0f},{yc:.0f} '
                                 f'H{midx:.0f} V{y2:.0f} H{x2:.0f}"/>')
        branch = None
        if branch_color and slot != 1 and kind == 'person':
            # #152 review fix (P2): a slot's branch color is only as good as
            # the evidence behind whichever slot (2 or 3) it ultimately
            # reduces to (`_branch_root`) - when THAT root was placed by
            # elimination among unknown-sex parents rather than matched by a
            # recorded `sex:` (`sex_derived` is False, from
            # `_build_ahnentafel`), the slot-2-vs-3 split itself is
            # order-dependent, not evidence, so tinting it paternal/maternal
            # would assert a fact nobody actually recorded - and could even
            # swap which color an unknown-sex parent's line gets between
            # builds. Default True (undecided root, e.g. no ancestors drawn
            # at all) preserves the pre-fix look for every ordinary chart.
            root_label = labels.get(_branch_root(slot)) or {}
            if root_label.get('sex_derived', True):
                branch = _ancestor_branch(slot)
        cards.append(card(x, yc, ' ped-self' if slot == 1 else '', None if kind == 'empty' else lab,
                          slot, branch))

    subj_x = col_x(0)
    subj_y = y_center(subject_row)
    for i, lab in enumerate(spouses):
        cards.append(card(subj_x, y_center(spouse_rows[i]), '', lab))
    for i, lab in enumerate(children):
        cards.append(card(col_x(-1), y_center(child_row_of[i]), '', lab))
    for i, lab in enumerate(siblings):
        cards.append(card(subj_x, y_center(sib_rows[i]), ' ped-sibling', lab))
    if siblings:
        # One grouping bracket for the whole sibling stack - a straight line
        # from the subject's own row up through the topmost sibling, drawn
        # BEHIND the cards (links are emitted before cards below), the same
        # "line passes through the column, cards sit on top" idiom the
        # spouses-with-no-children bracket already uses just below.
        sib_ys = [subj_y] + [y_center(r) for r in sib_rows]
        if len(set(sib_ys)) > 1:
            links.append(f'<path class="ped-link ped-link-sibling" d="M{subj_x:.0f},{min(sib_ys):.0f} '
                         f'V{max(sib_ys):.0f}"/>')

    if children:
        # Couples-first routing (owner request, review 2026-07-17): the
        # subject's and each spouse's lines COME TOGETHER at that couple's
        # junction before splitting to that couple's own children - the
        # mirror image of the ancestor elbows on the right. Each lane gets
        # two x-stations in the children gap: an outer one (nearer the
        # family column) where the couple bracket joins, and an inner one
        # (nearer the children) where the trunk splits to the kids. Lanes
        # step leftward in order, so a second marriage's lines never overlap
        # the first's - horizontals may cross other lanes' verticals at
        # right angles (readable as crossing wires), but no two lanes share
        # a collinear segment.
        gap_right = subj_x
        step = (subj_x - (col_x(-1) + CW)) / (2 * max(n_lanes, 1) + 2)

        def lane_stations(k: int) -> tuple[float, float]:
            """(junction_x, trunk_x) for draw-lane k (0 nearest the family)."""
            return gap_right - (2 * k + 1) * step, gap_right - (2 * k + 2) * step

        draw_lane = 0
        # Subject-only children first: their line leaves the subject's own
        # card - there is no couple to join - then splits at its trunk.
        if child_groups[0]:
            _, trunk_x = lane_stations(draw_lane)
            draw_lane += 1
            child_ys = [y_center(child_row_of[i]) for i in child_groups[0]]
            span = child_ys + [subj_y]
            links.append(f'<path class="ped-link" d="M{subj_x:.0f},{subj_y:.0f} H{trunk_x:.0f}"/>')
            if len(set(span)) > 1:
                links.append(f'<path class="ped-link" d="M{trunk_x:.0f},{min(span):.0f} '
                             f'V{max(span):.0f}"/>')
            for cy in child_ys:
                links.append(f'<path class="ped-link" d="M{col_x(-1) + CW:.0f},{cy:.0f} H{trunk_x:.0f}"/>')
        for i in range(len(spouses)):
            junction_x, trunk_x = lane_stations(draw_lane)
            draw_lane += 1
            spouse_y = y_center(spouse_rows[i])
            # First marriage vs later marriages (owner decision, review
            # 2026-07-17): the FIRST couple keeps the solid join-then-split
            # bracket; every LATER couple renders dotted (`ped-link-later`)
            # and its children branch at that spouse's OWN row. Two reasons
            # beyond taste: (a) the midpoint of the subject and spouse k
            # always lands exactly on spouse k-1's row (spouse rows are one
            # ROW apart), so a midpoint split for a later couple looked like
            # it emanated from the previous spouse; (b) a later bracket
            # retracing the first one's horizontal out of the subject card
            # read as one line that forks, so later brackets attach a few px
            # lower (clamped inside the card edge). That same stagger used to
            # be indexed on `i` alone, which never accounts for a
            # subject-alone lane (drawn just above, when `child_groups[0]` is
            # non-empty) already sitting AT the subject's raw row: spouse 0's
            # stagger evaluates to zero, so its bracket left the subject card
            # on the exact row the subject-alone lane's own horizontal
            # segment already occupies - a true collinear overlap between two
            # lanes (#120). Bumping every spouse's stagger index by one
            # notch whenever a subject-alone lane was drawn keeps spouse 0
            # off that row without moving anything when there is no
            # subject-alone lane to collide with.
            later = i > 0
            cls = 'ped-link ped-link-later' if later else 'ped-link'
            stagger = i + (1 if child_groups[0] else 0)
            attach_y = min(subj_y + 6 * stagger, subj_y + CH / 2 - 4)
            # The couple bracket: subject and spouse join at the junction...
            links.append(f'<path class="{cls}" d="M{subj_x:.0f},{attach_y:.0f} '
                         f'H{junction_x:.0f} V{spouse_y:.0f} H{subj_x:.0f}"/>')
            kids = child_groups[i + 1]
            if not kids:
                continue
            # ...and only then does one line leave toward the children - from
            # the couple's midpoint for the first marriage (the ancestor
            # elbow, mirrored), from the spouse's own row for later ones.
            branch_y = spouse_y if later else (subj_y + spouse_y) / 2
            child_ys = [y_center(child_row_of[c]) for c in kids]
            span = child_ys + [branch_y]
            links.append(f'<path class="{cls}" d="M{junction_x:.0f},{branch_y:.0f} H{trunk_x:.0f}"/>')
            if len(set(span)) > 1:
                links.append(f'<path class="{cls}" d="M{trunk_x:.0f},{min(span):.0f} '
                             f'V{max(span):.0f}"/>')
            for cy in child_ys:
                links.append(f'<path class="{cls}" d="M{col_x(-1) + CW:.0f},{cy:.0f} H{trunk_x:.0f}"/>')
    elif spouses:
        # No children to route to - a direct bracket at the column's left
        # edge is enough to show the subject and spouse(s) as one family
        # unit (there is no children gap to hold a junction station here).
        family_ys = [subj_y] + [y_center(r) for r in spouse_rows]
        if len(set(family_ys)) > 1:
            links.append(f'<path class="ped-link" d="M{subj_x:.0f},{min(family_ys):.0f} '
                         f'V{max(family_ys):.0f}"/>')

    # Orientation cue (#115): a short caption naming the direction the chart
    # reads, set once above the ancestor columns - never drawn when there is
    # no ancestor column (axis_pad is 0 in that case too, so there is no
    # reserved space for it to sit in). Centered (text-anchor: middle,
    # design/styles.css) across the FULL span of ancestor columns actually
    # drawn - col_x(1)'s left edge to col_x(max_gen)'s right edge - rather
    # than left-anchored at col_x(1) alone (#152 review fix): at the
    # person-page chart's fixed 2 generations that used to read as roughly
    # centered by coincidence, but a deep home-page chart (5+ generations by
    # default) left the caption labeling only the nearest column instead of
    # the whole ancestor block beneath it.
    extra: list[str] = []
    if axis_label and axis_pad:
        axis_center_x = (col_x(1) + col_x(max_gen) + CW) / 2
        extra.append(f'<text class="ped-axis-label" x="{axis_center_x:.0f}" '
                     f'y="{PAD + axis_pad - 6:.0f}">{html.escape(axis_label)}</text>')

    svg_cls = 'pedigree pedigree-family' if has_children_col else 'pedigree'
    if home:
        # The home pedigree (#115) is deliberately wider than the person-page
        # cap (design/styles.css) - the deeper default depth needs more room
        # than a compact per-person chart, and it is always wrapped by the
        # pan/zoom viewport (fha-tree.js's `wrapStatic`) rather than read at
        # full natural size.
        svg_cls += ' pedigree-home'
    label = 'Family chart' if (spouses or children or siblings) else 'Ancestor pedigree'
    return (f'<svg class="{svg_cls}" viewBox="0 0 {W} {H}" preserveAspectRatio="xMidYMid meet" '
            f'role="img" aria-label="{label}">' + ''.join(links) + ''.join(cards) + ''.join(extra) + '</svg>')


# ── Lifespan chart (static SVG) ─────────────────────────────────────────────
# A relative opens "Who overlapped" and sees that a grandmother lived to meet
# her great-grandson, or that a father died before his daughter was born: one
# bar per person on a shared year axis. (The idea follows WikiTree's timeline
# tree view; nothing is copied.)

_LIFESPAN_LABEL_W = 210.0       # name column, left of the axis
_LIFESPAN_PLOT_W = 480.0
_LIFESPAN_NOTE_W = 130.0        # room to the right for "death not recorded"
_LIFESPAN_ROW_H = 34.0
_LIFESPAN_BAR_H = 12.0
_LIFESPAN_TOP = 6.0
_LIFESPAN_TAIL = 10             # faded years past the last dated record, or before the first
_LIFESPAN_OPEN = 30             # faded years for a "before 1900" or "after 1900" date
_LIFESPAN_NAME_MAX = 26
_LIFESPAN_ROLE_MAX = 36


def _lifespan_years(edtf) -> tuple[int, int] | None:
    """The earliest and latest year a date could mean, for a bar's faded end.

    A relative reads "about 1840" as a bar that fades in over 1839 to 1841,
    never as a sharp line at 1840. Works from `_lib.edtf_bounds`; a date with
    no start ("before 1900") or no end ("after 1900") gets a faded stretch of
    `_LIFESPAN_OPEN` years on the open side. A date that cannot be read is
    None, so its person is drawn from other records or left out."""
    if not edtf:
        return None
    try:
        lo_s, hi_s = edtf_bounds_strict(str(edtf))
        lo, hi = int(lo_s[:4]), int(hi_s[:4])
    except (ValueError, TypeError):
        return None
    if lo < 100 and hi >= 9999:
        return None
    if lo < 100:
        lo = hi - _LIFESPAN_OPEN
    elif hi >= 9999:
        hi = lo + _LIFESPAN_OPEN
    return (lo, hi)


def _lifespan_summary(spans: list) -> str:
    """The chart in words for a screen reader, who cannot reach the bars: each
    person's name, role, years and any "not recorded" note, in row order."""
    parts = []
    for r, _sl, _sh, s_open, _el, _eh, e_open in spans:
        bits = [r.get('name') or '', r.get('role') or '', r.get('years') or '']
        if s_open or e_open:
            bits.append('dates not recorded' if (s_open and e_open) else
                        'birth not recorded' if s_open else 'death not recorded')
        parts.append(', '.join(b for b in bits if b))
    return f'Lifespans of {len(spans)} people on one time line. ' + '; '.join(parts)


def _render_lifespan_svg(rows: list[dict]) -> str:
    """Render the "Who overlapped" chart as a static, print-friendly SVG.

    He sees every person on the page's family as a bar from birth to death on
    one year axis. `rows` run top to bottom as given; each is {'name', 'role',
    'birth': (earliest, latest year) or None, 'death': likewise, 'first': the
    year of the earliest dated record, 'last': the latest, 'living': bool,
    'years': the words printed under the name, such as 'abt. 1840-1920'}.

    The solid bar runs from the latest possible birth to the earliest
    possible death. Wherever a date is uncertain the bar ends in a hatched,
    dashed cap over the whole range it could be, so an approximate date never
    looks exact, and the hatching means the same in black and white. No death
    recorded draws a hatched tail past the last dated record, labelled; no
    birth recorded starts at the first dated record, hatched and labelled.
    Names are plain `<text>`, so the chart prints and saves cleanly."""
    spans = []
    for r in rows:
        birth, death = r.get('birth'), r.get('death')
        first, last = r.get('first'), r.get('last')
        if birth:
            s_lo, s_hi, s_open = birth[0], birth[1], False
        else:
            anchor = first if first is not None else (death[0] if death else last)
            if anchor is None:
                continue
            s_lo, s_hi, s_open = anchor - _LIFESPAN_TAIL, anchor, True
        if death:
            e_lo, e_hi, e_open = death[0], death[1], False
        elif r.get('living'):
            yr = last if last is not None else s_hi
            e_lo = e_hi = yr
            e_open = False
        else:
            yr = last if last is not None else s_hi
            e_lo, e_hi, e_open = yr, yr + _LIFESPAN_TAIL, True
        e_lo = max(e_lo, s_hi)
        e_hi = max(e_hi, e_lo)
        spans.append((r, s_lo, s_hi, s_open, e_lo, e_hi, e_open))
    if not spans:
        return ''
    ymin = math.floor(min(s[1] for s in spans) / 10) * 10
    ymax = math.ceil(max(s[5] for s in spans) / 10) * 10
    if ymax <= ymin:
        ymax = ymin + 10
    step = 20 if ymax - ymin > 150 else 10
    lw, pw = _LIFESPAN_LABEL_W, _LIFESPAN_PLOT_W
    width = lw + pw + _LIFESPAN_NOTE_W
    rh, bh, top = _LIFESPAN_ROW_H, _LIFESPAN_BAR_H, _LIFESPAN_TOP
    y_axis = top + rh * len(spans)
    height = y_axis + 26

    def x_of(year: float) -> float:
        return lw + (year - ymin) / (ymax - ymin) * pw

    def short(text: str, limit: int) -> str:
        return text if len(text) <= limit else text[:limit - 1] + '…'

    esc = html.escape
    out = [f'<svg class="lifespan-chart" viewBox="0 0 {width:.1f} {height:.1f}" '
           f'preserveAspectRatio="xMidYMid meet" role="img" '
           f'aria-label="{esc(_lifespan_summary(spans))}">',
           '<defs><pattern id="fha-lifespan-hatch" width="4" height="4" '
           'patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
           '<line class="lifespan-hatch" x1="0" y1="0" x2="0" y2="4"/></pattern></defs>']
    for year in range(ymin, ymax + 1, step):
        x = x_of(year)
        out.append(f'<line class="lifespan-grid" x1="{x:.1f}" y1="{top:.1f}" '
                   f'x2="{x:.1f}" y2="{y_axis:.1f}"/>')
        out.append(f'<text class="lifespan-tick" x="{x:.1f}" y="{y_axis + 16:.1f}" '
                   f'text-anchor="middle">{year}</text>')
    out.append(f'<line class="lifespan-axis" x1="{lw:.1f}" y1="{y_axis:.1f}" '
               f'x2="{lw + pw:.1f}" y2="{y_axis:.1f}"/>')
    for i, (r, s_lo, s_hi, s_open, e_lo, e_hi, e_open) in enumerate(spans):
        y0 = top + i * rh
        by = y0 + (rh - bh) / 2
        name, role = r.get('name') or '', r.get('role') or ''
        notes = []
        if s_open:
            notes.append('birth not recorded')
        if e_open:
            notes.append('death not recorded')
        note = ('dates not recorded' if len(notes) == 2 else notes[0]) if notes else ''
        years = r.get('years') or ''
        title = f'{name}, {role}' + (f': {years}' if years else '')
        if note:
            title += f' ({note})'
        out.append(f'<g class="lifespan-row" data-role="{esc(role)}">')
        out.append(f'<title>{esc(title)}</title>')
        out.append(f'<text class="lifespan-name" x="{lw - 10:.1f}" y="{y0 + 15:.1f}" '
                   f'text-anchor="end">{esc(short(name, _LIFESPAN_NAME_MAX))}</text>')
        detail = ', '.join(p for p in (role, years) if p)
        out.append(f'<text class="lifespan-role" x="{lw - 10:.1f}" y="{y0 + 28:.1f}" '
                   f'text-anchor="end">{esc(short(detail, _LIFESPAN_ROLE_MAX))}</text>')
        xs, xe = x_of(s_hi), x_of(e_lo)
        out.append(f'<rect class="lifespan-bar" x="{xs:.1f}" y="{by:.1f}" '
                   f'width="{max(xe - xs, 2.0):.1f}" height="{bh:.1f}" rx="2"/>')
        if s_hi > s_lo:
            out.append(f'<rect class="lifespan-cap" x="{x_of(s_lo):.1f}" y="{by:.1f}" '
                       f'width="{x_of(s_hi) - x_of(s_lo):.1f}" height="{bh:.1f}" '
                       f'fill="url(#fha-lifespan-hatch)"/>')
        if e_hi > e_lo:
            out.append(f'<rect class="lifespan-cap" x="{x_of(e_lo):.1f}" y="{by:.1f}" '
                       f'width="{x_of(e_hi) - x_of(e_lo):.1f}" height="{bh:.1f}" '
                       f'fill="url(#fha-lifespan-hatch)"/>')
        if note:
            out.append(f'<text class="lifespan-note" x="{x_of(e_hi) + 5:.1f}" '
                       f'y="{by + bh - 2:.1f}">{note}</text>')
        out.append('</g>')
        if role == 'subject':
            # A guide line is a sharp year, so it is drawn only for a date
            # known to the year; a range would read as a confident point.
            for part, spot in (('born', s_lo if not s_open and s_hi == s_lo else None),
                               ('died', e_lo if not e_open and r.get('death')
                                and e_hi == e_lo else None)):
                if spot is not None:
                    x = x_of(spot)
                    out.append(f'<line class="lifespan-mark" x1="{x:.1f}" y1="{top:.1f}" '
                               f'x2="{x:.1f}" y2="{y_axis:.1f}"><title>{esc(name)} '
                               f'{part}</title></line>')
    out.append('</svg>')
    return ''.join(out)


# ── Paths / hrefs ───────────────────────────────────────────────────────────

def _rehome_href(href: str, from_dir: Path, to_dir: Path) -> str:
    """The same file linked from another page: a relative href written for
    a page in `from_dir`, rewritten for a page in `to_dir`. An absolute URL
    (`/root/…`, `file://…`) is returned as it is."""
    if href.startswith(('/', '#')) or ':' in href.split('/', 1)[0]:
        return href
    return _rel_href(Path(os.path.normpath(from_dir / href)), to_dir)


def _rel_href(target: Path, page_dir: Path) -> str:
    """Relative href (forward-slash) from a page's directory to a target file.

    Used in `--linked` mode to point at real archive assets, and for media
    derivatives in `--standalone`. `os.path.relpath` raises ValueError when the
    two paths are on different Windows drives (an external asset root on D:\\,
    site on C:\\) - fall back to a `file://` absolute URI so the link still
    resolves rather than emitting a broken relative path.
    """
    try:
        rel = os.path.relpath(target, page_dir)
        return Path(rel).as_posix()
    except ValueError:
        return target.resolve().as_uri()


def _role_note(role: str | None, copy: str | None, date_edtf: str | None = None) -> str | None:
    """Plain-language annotation for one source-page file entry: its `files:`
    entry's optional per-file `date:` (SPEC §14, #123) first, then its
    `role:`, then - when set - its `copy:` letter (SPEC §14's `copy: b`/`c`/`d`
    same-day/same-item variant marker - #123 also fixed the indexer landing
    that value as NULL instead of reading it). Renders '26 February 1916 ·
    role: entry · copy: b', or just 'role: entry' when there is
    neither, so a source with a single, undated file per role keeps today's
    shorter label and only a run of look-alike variants (front/back copy
    A, front/back copy B, several same-role entries of one household ledger
    or pages of a multi-sitting letter, …) gains the extra clauses that tell
    its files apart.

    `date_edtf` is rendered through `_lib.humanize_edtf` - the shared EDTF ->
    plain-English helper (decades, month/day, and `~`/`?` hedges rendered as
    the two different things they record - "about" for approximate, "
    (unconfirmed)" for uncertain - all handled there already) - rather than a
    second hand-rolled version of the same formatting living in this module.
    Moved into `_lib.py` (#123 follow-up, Codex review on PR #149) so this
    module no longer has to import the whole `photoindex` tool just to reach
    one date formatter."""
    parts: list[str] = []
    if date_edtf:
        parts.append(_humanize_edtf(date_edtf))
    if role:
        parts.append(f'role: {role}')
    if copy:
        parts.append(f'copy: {copy}')
    return ' · '.join(parts) if parts else None


def _with_role_note(message: str, role_note: str | None) -> str:
    """Compose a fixed availability/status message with the file's own
    `_role_note` output (date/role/copy), so a degraded display path (an
    asset that cannot be resolved or is missing on disk, a standalone build
    without Pillow, a failed image-derivative creation, a file omitted for
    naming a living person, …) still surfaces the per-file facts the index
    already has instead of discarding them outright. Only the FILE's
    presentability is degraded on these paths - not the indexed facts about
    it - so the message adds to `role_note` rather than replacing it (#123
    follow-up, Codex review on PR #149: `_file_entry`/`_standalone_image_entry`
    used to drop date/role/copy entirely on every one of these branches; a
    later proactive audit found the same bug shape a third time in the
    living-tagged-photo gate inside `_source_file_entries`). `role_note`
    first, message last, matching the join order the 'original kept in the
    archive' branch already used before this fix generalized the pattern to
    every fallback branch across the module."""
    return f'{role_note} · {message}' if role_note else message


def _page_filename(record_id: str) -> str:
    """Normalized id → page filename, e.g. 'P-de957bcda1' → 'p-de957bcda1.html'."""
    return f'{normalize_id(record_id)}.html'


def _chart_name(who: str, kind: str) -> str:
    """The name a saved chart file gets, e.g. `margaret-cole-ancestor-fan`.

    A relative who saves a chart finds a file named for the person and the
    chart. It is built only from the name the page already shows, as a plain
    ASCII slug (never an id), so the file name tells nobody more than the
    page does. `who` empty gives just `kind`."""
    folded = unicodedata.normalize('NFKD', who or '').encode('ascii', 'ignore').decode('ascii')   # Józef -> Jozef
    slug = re.sub(r'[^a-z0-9]+', '-', folded.lower()).strip('-')
    return f'{slug}-{kind}' if slug else kind


def _tag_chart(svg: str, name: str) -> str:
    """Mark a chart's root <svg> as one a reader can save (fha-save-chart.js).

    Only the attribute is added; the chart's drawing is not touched, so a
    change to a chart's shape (the fan's angle, say) is saved as it is shown."""
    if not name or not svg.startswith('<svg'):
        return svg
    end = svg.index('>')   # the opening tag only; the chart's own attributes keep their order
    return svg[:end] + f' data-fha-chart="{html.escape(name, quote=True)}"' + svg[end:]


def _json_for_script(obj) -> str:
    """Serialize `obj` for safe embedding inside an inline <script> element.

    A bare `</script>` (or a `<!--`) inside JSON would close the script tag and
    let the rest be parsed as HTML - an injection vector. Escaping `<`, `>`, and
    `&` as JSON unicode escapes keeps the value valid JSON while making a
    `</script>` sequence impossible. The result is read back via
    `JSON.parse(scriptEl.textContent)`, never fetched (file:// has no network)."""
    return (json.dumps(obj, ensure_ascii=False)
            .replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026'))


def _journey_when(date_edtf, date_min, date_max) -> tuple[int, int] | None:
    """When a record puts someone at a stop on the family map's journey
    line: (the year the stop is labelled with, a finer sort key), or None
    when the record gives no usable date.

    A stop sits at the middle of its date. "About 1840" (`1840~`) is indexed
    as 1839 to 1841 (`edtf_bounds` widens it both ways), so reading its first
    day would label it 1839 and could put a burial "about 1901" ahead of a
    death on 30 December 1900. The year is the middle of the two bounds'
    years, rounding up (`186X` reads 1865, `1870/1880` 1875), and the sort
    key is the middle day, so labels never run backwards along a line. An
    open-ended date reads its one known bound (`[..1895]` 1895, `[1883..]`
    1883). Bounds are today's (Gregorian) calendar, which `date:` always is
    (SPEC §11). No date, an unreadable one (the index's 0001 to 9999 for both
    bounds), or a range written backwards gives None: counted, not drawn."""
    if not date_edtf or not date_min or not date_max:
        return None
    try:
        lo = None if date_min == '0001-01-01' else datetime.date.fromisoformat(date_min)
        hi = None if date_max == '9999-12-31' else datetime.date.fromisoformat(date_max)
    except ValueError:
        return None
    if lo is None and hi is None:
        return None
    if lo is None:
        return hi.year, 2 * hi.toordinal()
    if hi is None:
        return lo.year, 2 * lo.toordinal()
    if lo > hi:
        return None
    return (lo.year + hi.year + 1) // 2, lo.toordinal() + hi.toordinal()


def _journey_years(journeys: list[dict]) -> list[int] | None:
    """The family map's year slider runs from the first year on any line to
    the last, so a cousin can step through where the family had got to by
    each year. [first, last] from the journeys' stops (a stop over several
    records counts to its last year), or None when no line is drawn and
    there is no slider. Only journeys feed it, and a shared build's journeys
    already leave out every living, unknown, restricted and by-request
    person, so nobody hidden moves either end."""
    starts = [s['year_from'] for j in journeys for s in j['stops']]
    ends = [s['year_to'] for j in journeys for s in j['stops']]
    if not starts:
        return None
    return [min(starts), max(ends)]


def _journey_note(undated: int, unplaced: int) -> str:
    """The family map's plain line for the records its journey lines leave
    out, or '' when there are none: "Not on the lines: 2 events with no date
    and 1 at a place with no map position yet." """
    parts = []
    if undated:
        parts.append(f'{undated} event{"" if undated == 1 else "s"} with no date')
    if unplaced:
        noun = '' if undated else f' event{"" if unplaced == 1 else "s"}'
        parts.append(f'{unplaced}{noun} at a place with no map position yet')
    return f'Not on the lines: {" and ".join(parts)}.' if parts else ''


# ── Site search: the spelling rule ──────────────────────────────────────────
# A cousin types "Kowalsky" and finds Kowalski: old records spell one name
# many ways, so the search folds both the names it ships and the words typed
# into the box to one plain spelling. The browser half (vendor/fha-search.js)
# does the same steps from the table `_search_fold_table` writes into the
# search file, so there is one rule, stated here.

# Spellings that meet, replaced in this order after accents fold: German
# tsch/sch, Polish sz/cz, ph for f, w for v, y for i. Owner's call to grow it.
_SEARCH_FOLD_PAIRS = (('tsch', 'ch'), ('sch', 'sh'), ('sz', 'sh'), ('cz', 'ch'),
                      ('ph', 'f'), ('w', 'v'), ('y', 'i'))
_SEARCH_DOUBLE_RE = re.compile(r'([a-z])\1+')
_SEARCH_SPLIT_RE = re.compile(r'[^a-z0-9]+')


def _search_fold(text) -> list[str]:
    """The search words in `text`: "Szymański" -> ['shimanski'],
    "1880 census, Elm Creek" -> ['1880', 'census', 'elm', 'creek'].

    Accents fold the way filenames do (`_lib.fold_accents`: ł, ø, ß and every
    combining accent), then every remaining mark is dropped too, because the
    browser can only drop marks by category (`\\p{M}`) and the two halves must
    agree. Then lower case, the `_SEARCH_FOLD_PAIRS` in order, doubled letters
    once ("Schmitt" and "Schmit" meet), and a split on anything that is not a
    plain letter or digit. Folding is applied to both sides of a search, so it
    can only add matches, never lose one."""
    s = ''.join(c for c in fold_accents(str(text or ''))
                if not unicodedata.category(c).startswith('M')).lower()
    for a, b in _SEARCH_FOLD_PAIRS:
        s = s.replace(a, b)
    s = _SEARCH_DOUBLE_RE.sub(r'\1', s)
    return [t for t in _SEARCH_SPLIT_RE.split(s) if t]


def _search_fold_table() -> dict:
    """The fold rule as data for the browser: `chars` is `_lib.ACCENT_FOLD`
    (the letters NFKD leaves whole), `pairs` is `_SEARCH_FOLD_PAIRS`."""
    return {'chars': {chr(k): v for k, v in sorted(ACCENT_FOLD.items())},
            'pairs': [list(p) for p in _SEARCH_FOLD_PAIRS]}


# Apostrophes old records write, leave out, or space: O'Brien, OBrien, O Brien.
_SEARCH_APOSTROPHES = ("'", '’', 'ʼ', '`')


def _search_tokens(*texts) -> str:
    """The folded words of `texts`, each once, in first-seen order, joined
    by spaces: the `t` field of one search entry.

    A name with an apostrophe also gives its joined word, so a cousin who
    types "OBrien" finds Mary O'Brien as surely as one who types "O'Brien"
    ("o brien" already finds her through the two split words)."""
    out: list[str] = []
    for text in texts:
        text = str(text or '')
        joined = text
        for mark in _SEARCH_APOSTROPHES:
            joined = joined.replace(mark, '')
        for tok in _search_fold(text) + (_search_fold(joined) if joined != text else []):
            if tok not in out:
                out.append(tok)
    return ' '.join(out)


# How a person was tied to a place, for "Who was here" on its page; any
# other claim type is named by its own word ("census 1880").
_PLACE_TIE_WORDS = {'residence': 'lived', 'birth': 'born', 'marriage': 'married',
                    'death': 'died', 'burial': 'buried'}
# Ties that last (a stay, a job, a schooling), shown as one span of years;
# every other tie is a day's event, shown by its own dates.
_PLACE_STAY_TIES = frozenset({'lived', 'census', 'occupation', 'education', 'military'})


def _place_tie_when(word: str, spans: list) -> str:
    """When one tie held: a stay ("lived") is one span from its first year to
    its last ("1880\u20131885"); a one-day event keeps each date, so two
    weddings read "married 1898, 1903", never as five years of marrying."""
    if word in _PLACE_STAY_TIES:
        los = [lo for lo, _hi in spans if lo is not None]
        his = [hi for _lo, hi in spans if hi is not None]
        if los and his:
            # "Before 1900" and "from 1905" together read 1900-1905, never
            # backwards: the span runs from the earliest known year to the latest.
            years = los + his
            return _place_span_text(min(years), max(years))
        return _place_span_text(min(los) if los else None, max(his) if his else None)
    texts = []
    for lo, hi in sorted(spans, key=lambda s: (s[0] is None and s[1] is None,
                                               s[0] if s[0] is not None else (s[1] or 0))):
        text = _place_span_text(lo, hi)
        if text and text not in texts:
            texts.append(text)
    return ', '.join(texts)


def _place_span_text(lo: int | None, hi: int | None) -> str:
    """'1900', '1900\u20131910', 'from 1900', 'by 1910' or ''."""
    if lo is not None and hi is not None:
        return str(lo) if lo == hi else f'{lo}\u2013{hi}'
    if lo is not None:
        return f'from {lo}'
    if hi is not None:
        return f'by {hi}'
    return ''


def _search_year(value) -> str:
    """The year at the front of a date ("1845-03-02" -> "1845"), or '' when
    it does not start with four digits ("184X", an empty date)."""
    m = re.match(r'(\d{4})', str(value or ''))
    return m.group(1) if m else ''


# - the optional statistics page (`site: statistics: true`, TOOLING §12) -

# Fewer people than this and a figure is not worth printing: one long life
# should not pass for "how long the family lived".
_STATS_MIN_PEOPLE = 3


def _stat_year(edtf) -> int | None:
    """The year a date says, for the statistics page: its middle year, but only
    when the date is known to within a couple of years (`1840`, `1840~` and
    `1840-06-14` count; `184X`, "before 1840" and an unreadable date do not).
    A decade guessed as a year would pull every median toward it."""
    if not edtf:
        return None
    try:
        lo, hi = edtf_bounds_strict(str(edtf))
        lo_y, hi_y = int(lo[:4]), int(hi[:4])
    except (ValueError, TypeError):
        return None
    if lo_y <= 1 or hi_y >= 9999 or hi_y - lo_y > 2:
        return None
    return (lo_y + hi_y) // 2


def _stat_median(values: list[int]) -> int | None:
    """The middle value (halves round up), or None for too few people. A
    median, never a mean: one very long life should not move the line."""
    if len(values) < _STATS_MIN_PEOPLE:
        return None
    vals = sorted(values)
    mid = len(vals) // 2
    if len(vals) % 2:
        return vals[mid]
    return (vals[mid - 1] + vals[mid] + 1) // 2


def _stat_century(year: int) -> str:
    return f'{year // 100 * 100}s'


def _stats_bar_svg(rows: list[tuple[str, int]], max_value: int, title: str,
                   unit: str = '') -> str:
    """A small horizontal bar chart as inline SVG: no script, colours from
    `currentColor` and the `--accent` token only, so it follows the site's
    light and dark themes and prints in black and white. `rows` is
    (label, number); the same numbers also go in a table beside it, for screen
    readers and print. Deterministic: a rebuild writes the same bytes."""
    if not rows:
        return ''
    label_w, bar_w, row_h = 170, 300, 26
    width = label_w + bar_w + 70
    height = row_h * len(rows) + 4
    top = max(max_value, 1)
    parts = [f'<svg class="stats-chart" xmlns="http://www.w3.org/2000/svg" role="img" '
             f'aria-label="{_escape(title)}" viewBox="0 0 {width} {height}" '
             f'width="{width}" height="{height}" style="max-width:100%;height:auto">']
    for i, (label, value) in enumerate(rows):
        y = 2 + i * row_h
        w = max(2, round(bar_w * value / top)) if value > 0 else 0
        parts.append(
            f'<text x="{label_w - 8}" y="{y + 17}" text-anchor="end" fill="currentColor" '
            f'font-size="13">{_escape(label)}</text>'
            f'<rect x="{label_w}" y="{y + 3}" width="{w}" height="{row_h - 8}" '
            f'fill="var(--accent, currentColor)"/>'
            f'<text x="{label_w + w + 6}" y="{y + 17}" fill="currentColor" '
            f'font-size="13">{value}{_escape(unit)}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def _search_data_js(data: dict, name: str = 'FHA_SEARCH') -> str:
    """`window.FHA_SEARCH = {...};` for `data/search-data.js`, or the same
    under another global `name` (`FHA_SOURCES` for `data/sources-data.js`).

    A script that sets one global, not a JSON file: a page opened from a USB
    stick (`file://`) may not `fetch()` a file beside it, but it may load a
    script. Keys sorted and no spaces, so a rebuild of an unchanged archive
    writes the same bytes. `<`, `>` and `&` are escaped as `_json_for_script`
    does, so a record titled `</script>` cannot end the script, and so are
    U+2028/U+2029, which older browsers read as a line break inside a string."""
    text = (json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            .replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
            .replace('\u2028', '\\u2028').replace('\u2029', '\\u2029'))
    return f'window.{name} = {text};\n'


# - the index pages (TOOLING §12, "Indexes") -

# Rows an index page shows before "Show 50 more"; vendor/fha-index.js pages
# by the same number.
_INDEX_PAGE_SIZE = 50


def _href_id(href: str) -> str:
    """The record id a site link names: 'persons/p-abc.html' -> 'p-abc'."""
    return posixpath.basename(str(href)).rsplit('.', 1)[0]


def _index_plain(text) -> str:
    """Text as the index pages compare it for sorting: accents off, lower
    case. The same steps as `plain()` in vendor/fha-index.js, so a list
    sorted here does not jump when the browser sorts it again."""
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text or ''))
                   if not unicodedata.combining(c)).lower()


def _index_count_text(shown: int, total: int, noun: tuple[str, str]) -> str:
    """"Showing 50 of 9,812 records", or "12 records" when all are shown:
    the count line every index page carries, as vendor/fha-index.js
    writes it."""
    word = noun[0] if total == 1 else noun[1]
    if shown >= total:
        return f'{total:,} {word}'
    return f'Showing {shown:,} of {total:,} {word}'


def _source_card_line(entry: dict, people: list[dict]) -> str:
    """The line under a record's title in the Sources index: its type,
    where it is held or published, up to three of the people it names and
    how many facts its page gives ("Census. National Archives. Thomas
    Hartley, Margaret Cole. 4 facts"). The same words as `cardLine` in
    vendor/fha-index.js, so the first rows read the same with or without
    the script."""
    parts = [entry['type']]
    if entry.get('r'):
        parts.append(entry['r'])
    who = [people[i]['name'] for i in entry.get('p', ()) if i < len(people)]
    if who:
        parts.append(', '.join(who[:3]) + (f' and {len(who) - 3} more' if len(who) > 3 else ''))
    if entry.get('n'):
        parts.append(f'{entry["n"]} fact' + ('' if entry['n'] == 1 else 's'))
    return '. '.join(parts)


def _source_type_label(source_type) -> str:
    """A record's type as the Sources index names it: 'vital-record' ->
    'Vital record', no type -> 'Other'."""
    text = str(source_type or 'other').replace('-', ' ').replace('_', ' ').strip() or 'other'
    return text[:1].upper() + text[1:]


# ── Census answers (SPEC §14, `## Household`) ───────────────────────────────
#
# A census source's page shows every answer the owner typed from the form: a
# household table, then each person's answers grouped under Identity, Birth
# and residence, Education and so on. The columns differ by census year, so
# the page takes its columns from the block itself and never from a fixed
# list. What the codes mean ("H-1" is "High school, 1st year" in 1940) and
# which group a question belongs in are kept as data, one JSON file per
# census year in tools/census_fields/, matched to a column by its heading.
# A heading no file knows still shows, under "Other answers", with its code.

_CENSUS_FIELDS_DIR = Path(__file__).parent / 'census_fields'
# The groups an answer is shown under, in reading order.
_CENSUS_GROUPS = ('Identity', 'Birth and residence', 'Education', 'Work and income',
                  'Health', 'Home and farm')
_CENSUS_OTHER_GROUP = 'Other answers'
_census_fields_cache: dict[str, dict | None] = {}


def _census_heading_key(text) -> str:
    """A census column heading folded for matching: case, accents,
    punctuation and spacing aside, so "Father's birthplace" and "fathers
    birth place" do not both need listing (the space is kept, so they
    still differ; a data file lists each spelling it knows)."""
    words = re.sub(r"['’]", '', fold_accents(str(text or '')).casefold())
    return ' '.join(re.sub(r'[^\w]+', ' ', words).split())


def _census_fields(year: str | None) -> dict | None:
    """The data file for one census year, read once per process:
    `{'census': name, 'by_heading': {heading key: field}}`, or None when
    there is no file for that year (or the year is not known).

    Each field is `{'heading', 'group', 'codes': {code key: meaning},
    'supports': [claim types]}`. `supports` names the claim types an answer
    is evidence for (Age for a birth, Occupation for an occupation): the
    page shows, beside the answer, the accepted claims of that type this
    record gives for that person, so what the answer implies is always the
    owner's own reviewed conclusion and never a guess made by the page."""
    if not year or not re.fullmatch(r'\d{4}', str(year)):
        return None
    year = str(year)
    if year in _census_fields_cache:
        return _census_fields_cache[year]
    path = _CENSUS_FIELDS_DIR / f'{year}.json'
    out = None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and isinstance(data.get('fields'), list):
        by_heading: dict[str, dict] = {}
        for f in data['fields']:
            if not isinstance(f, dict) or not f.get('heading'):
                continue
            group = f.get('group') if f.get('group') in _CENSUS_GROUPS else _CENSUS_OTHER_GROUP
            field = {'heading': str(f['heading']), 'group': group,
                     'codes': {_census_code_key(k): str(v)
                               for k, v in (f.get('codes') or {}).items()},
                     'supports': [str(t) for t in (f.get('supports') or [])]}
            for h in [f['heading'], *(f.get('also') or [])]:
                by_heading.setdefault(_census_heading_key(h), field)
        out = {'census': str(data.get('census') or ''), 'by_heading': by_heading}
    _census_fields_cache[year] = out
    return out


def _census_code_key(code) -> str:
    """A code as written, folded for looking up its meaning: "h-1", "H-1"
    and " H-1 " are one code."""
    return ' '.join(str(code or '').split()).casefold()


def _census_name_column(columns: list[str]) -> int | None:
    """Which column holds the name as the enumerator wrote it ("Name",
    "Name of each person"), or None. The household table links each person
    in a column of its own, so this one is shown only in their answers."""
    for i, c in enumerate(columns):
        if _census_heading_key(c).startswith('name'):
            return i
    return None


def _reliability_words(source_class: str | None, information: set[str]) -> str:
    """How far to trust a record, in plain words for the page's Key facts:
    what kind of record it is (SPEC Appendix A.3's `source_class`) and
    whether the people who gave its facts saw them for themselves (the
    `information` of the claims the page shows). "Original record,
    firsthand information"; empty when neither is known."""
    kind = {'original': 'Original record', 'derivative': 'Copy or index of a record',
            'authored': 'Written conclusion'}.get(str(source_class or '').strip().lower(), '')
    known = {i for i in information if i in ('primary', 'secondary')}
    if known == {'primary'}:
        info = 'firsthand information'
    elif known == {'secondary'}:
        info = 'secondhand information'
    elif known:
        info = 'firsthand and secondhand information'
    else:
        info = ''
    if kind and info:
        return f'{kind}, {info}'
    return kind or (info[:1].upper() + info[1:])


# What a claim supports, as the "What this record says" table names it.
_CLAIM_SUPPORTS = {'relationship': 'Family tie', 'note': 'Note', 'event': 'Event'}

# How a claim compares with the conclusion on the person's page, as the
# claims table marks it: the mark, and the words a screen reader and the
# legend say for it. Worst first when a claim is about several people.
_CLAIM_MARKS = {
    'conflicts': ('⚠', 'conflicts with the person\'s page'),
    'less': ('~', 'agrees, but says less than the person\'s page'),
    'agrees': ('✓', 'agrees with the person\'s page'),
}
_CLAIM_MARK_RANK = {'': 0, 'agrees': 1, 'less': 2, 'conflicts': 3}

# A role on a record, as the "People named" list says it (SPEC §8.3). Any
# other word is shown as written, underscores read as spaces.
_ROLE_WORDS = {
    'head': 'head of household', 'household_member': 'household member',
    'subject': '', 'deceased': 'the person who died', 'child': 'child',
    'parent': 'parent', 'spouse': 'spouse', 'informant': 'informant',
    'witness': 'witness', 'named_for': 'named for',
}


def _role_words(roles) -> str:
    """A person's roles on a record in plain words, each once: "head of
    household", "witness". `subject` says nothing a reader needs."""
    out: list[str] = []
    for r in roles:
        word = _ROLE_WORDS.get(r, str(r).replace('_', ' ').strip())
        if word and word not in out:
            out.append(word)
    return ', '.join(out)


# ── Builder ─────────────────────────────────────────────────────────────────


def _tree_row_subtype(row) -> str | None:
    """A tree row's claim subtype, lower-cased (None when unset: genetic)."""
    return (row['subtype'] or '').strip().lower() or None


def media_file_name(alias_path: str) -> str:
    """The web copy's file name for a picture (`_SiteBuilder._media_dest`):
    a hash of the path or reference, and nothing a reader could recognise."""
    norm = str(alias_path).replace('\\', '/')
    return hashlib.sha1(norm.encode('utf-8')).hexdigest()[:16] + '.jpg'


# Why a hand-placed photo would otherwise be held back, when the hold is a
# face named for someone who may be living or private (never the person).
_FACE_NAME_REASON = 'it has a face whose name may be someone living or kept private'


def photo_page_name(group_key: str) -> str:
    """A photo page's file name (`photos/{name}`): a hash of the photo
    group's key, which holds a file name or a record code, so the address
    says nothing about who is in the picture."""
    norm = str(group_key).replace('\\', '/')
    return 'photo-' + hashlib.sha1(norm.encode('utf-8')).hexdigest()[:16] + '.html'


# What each version of a physical photo is, in a reader's words (SPEC §14,
# "Photo versions"; the catalog's `variant_role`, TOOLING §9).
_VERSION_PARTS = {
    'front': ('Front', 'The picture itself'),
    'back': ('Back', 'Reverse side, with any inscription'),
    'negative': ('Negative', 'The negative the print was made from'),
    'bw': ('Black and white', 'A black-and-white copy'),
    'cover': ('Cover', 'Kept with the photo'),
    'folder': ('Studio folder', 'Kept with the photo'),
    'mount': ('Card mount', 'Kept with the photo'),
    'envelope': ('Envelope', 'Kept with the photo'),
    'sleeve': ('Sleeve', 'Kept with the photo'),
    'note': ('Note', 'Kept with the photo'),
}
# The order a reader looks at them: the picture, its versions, its back,
# then what came with it.
_VERSION_ORDER = ('front', 'restored', 'crop', 'back', 'negative', 'bw', 'page')


def _version_parts(role: str | None) -> tuple[str, bool, bool]:
    """A `variant_role` taken apart: (the part, restored?, cropped?).
    'back-restored-crop' is ('back', True, True); no role is the front."""
    r = (role or '').strip().lower()
    crop = r == 'crop' or r.endswith('-crop')
    if crop:
        r = r[:-5] if r.endswith('-crop') else ''
    restored = r == 'restored' or r.endswith('-restored')
    if restored:
        r = r[:-9] if r.endswith('-restored') else ''
    return r or 'front', restored, crop


def _version_rank(role: str | None) -> int:
    """Where a version sorts on its photo page (`_VERSION_ORDER`)."""
    part, restored, crop = _version_parts(role)
    if part == 'front':
        return 2 if crop else (1 if restored else 0)
    if part.startswith('page'):
        return 6
    base = part.split('-')[0]
    return _VERSION_ORDER.index(base) if base in _VERSION_ORDER else len(_VERSION_ORDER)


def _version_words(role: str | None, copy: str | None) -> tuple[str, str]:
    """(label, what it is) for one version of a photo: ('Back', 'Reverse
    side, with any inscription'), ('Cropped', 'A part of the front')."""
    part, restored, crop = _version_parts(role)
    if part.startswith('page-'):
        label, what = f'Page {part[5:]}', 'One page of it'
    else:
        head, _, side = part.partition('-')
        label, what = _VERSION_PARTS.get(head, (head.replace('-', ' ').capitalize(), ''))
        if side in ('back', 'front') and head not in ('back', 'front'):
            label = f'{label}, {side}'
    if restored:
        if part == 'front':
            label, what = 'Restored', 'A cleaned or repaired copy of the front'
        else:
            label, what = f'{label}, restored', f'A cleaned or repaired copy of the {label.lower()}'
    if crop:
        if part == 'front' and not restored:
            label, what = 'Cropped', 'A part of the front'
        else:
            label, what = f'{label}, cropped', f'A part of the {label.lower()}'
    if copy:
        label = f'{label} (copy {copy})'
    return label, what


def _upright_area(box: tuple[float, float, float, float], orientation: int | None):
    """A face region (centre x, y, width, height, as fractions of the stored
    pixels, MWG `Area`) on the picture turned by Exif `orientation`, the
    way a browser turns an original upright. 1 or None leaves it as it is."""
    x, y, w, h = box
    return {
        2: (1 - x, y, w, h), 3: (1 - x, 1 - y, w, h), 4: (x, 1 - y, w, h),
        5: (y, x, h, w), 6: (1 - y, x, h, w), 7: (1 - y, 1 - x, h, w), 8: (y, 1 - x, h, w),
    }.get(orientation or 1, (x, y, w, h))


def _photo_title_from_caption(caption: str) -> str:
    """A photo page's title from its caption when nothing better names it:
    the first line, shortened at a word to about 80 characters."""
    line = (caption or '').strip().splitlines()[0].strip() if (caption or '').strip() else ''
    if len(line) <= 80:
        return line
    cut = line[:80].rsplit(' ', 1)[0].rstrip(' ,;:')
    return cut + '...'


def _photo_title_from_people(people: list[dict]) -> str:
    """A photo page's title from who is in it, when it has no caption:
    "Photo of Caleb Hartley and Chastina Reed", three names at most."""
    names = [p['name'] for p in people]
    if not names:
        return ''
    if len(names) > 3:
        return f'Photo of {", ".join(names[:3])} and {len(names) - 3} more'
    if len(names) == 1:
        return f'Photo of {names[0]}'
    return f'Photo of {", ".join(names[:-1])} and {names[-1]}'


def _photo_mailto(email: str, title: str) -> str:
    """The "I know who this is" link under an unidentified face on a photo
    page: a ready-written email to the keeper, as "Tell me what you know"
    is on a person's page (no form, no server)."""
    subject = f'Who is in the photo "{title}"?'
    body = ('Photo: ' + title + '\r\n\r\n'
            'Who is the person not yet named, and where are they in the photo?\r\n\r\n\r\n'
            'How do you know?\r\n\r\n\r\n'
            'Your name and how you are related:\r\n')
    return (f"mailto:{_urlquote(email, safe='@')}"
            f"?subject={_urlquote(subject, safe='')}"
            f"&body={_urlquote(body, safe='')}")


def _picture_size(path: Path) -> tuple[int, int] | None:
    """The width and height in pixels of a picture file, read from its
    header, or None when Pillow is missing or cannot read it."""
    if not _PIL_AVAILABLE:
        return None
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 - a size is a detail; leave it out
        return None


class _SiteBuilder:
    """Holds the shared state for one site build and renders every page.

    Constructed once per `run_site`. `prepare()` loads the person/source
    metadata and decides - once, up front - which person and source pages will
    exist under the active mode. Every cross-link and every token-swap then
    consults that single decision (`self.person_pages` / `self.source_pages`),
    so the site can never link to a page it didn't generate (the standalone
    redaction-symmetry rule). `messages` accumulates plain-language warnings the
    CLI prints to stderr; a non-empty list means the build finished with
    warnings (exit 1), not failure.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        archive_root: Path,
        fha_config: dict,
        out_dir: Path,
        *,
        linked: bool,
        workbench: bool = False,
        workbench_context: dict | None = None,
        derivative_cache: _DerivativeCache | None = None,
        picture_pool: bool = True,
    ) -> None:
        """`derivative_cache` and `picture_pool` exist for one caller,
        `_site_payload`'s one-at-a-time rebuild after a picture the workers
        made failed: it hands over the first attempt's cache (so its notes
        about damaged entries survive) and turns the workers off."""
        self.conn = conn
        self.archive_root = archive_root
        self.fha_config = fha_config
        self.out_dir = out_dir
        self.linked = linked          # False = standalone (default, redacted)
        # Workbench mode is serve-only (never a CLI surface): it turns on the
        # editing chrome in the templates (`{% if workbench %}`) and rewrites
        # asset hrefs to serve's /root/<alias>/ URLs so photos/documents that
        # live outside the snapshot resolve over HTTP instead of escaping it
        # with ../../ relative links. It REQUIRES linked mode (unredacted) - the
        # combination workbench+standalone is refused in run_site. Nothing here
        # ever leaks into a standalone build: every branch is guarded on
        # self.workbench, which is False for both `fha site` modes.
        self.workbench = workbench
        self.workbench_context = workbench_context or {}
        self.messages: list[str] = []
        # Lines about the saved-picture cache itself (`_DerivativeCache.notes`).
        # Kept apart from `messages` on purpose: a damaged or unwritable cache
        # leaves the site complete and asks nothing of the human, so it must
        # not turn a clean build into "finished with warnings" (exit 1).
        self.cache_notes: list[str] = []
        # Lines about places a shared build held back by the address rule
        # (SPEC §15): told, never a warning, since nothing is wrong.
        self.place_notes: list[str] = []
        # Saved web pictures from earlier builds (standalone only - the linked
        # preview points at the originals and makes no derivatives at all).
        self.derivative_cache: _DerivativeCache | None = (
            None if linked or not _PIL_AVAILABLE
            else derivative_cache or _DerivativeCache(archive_root, fha_config))
        # media/ path -> the cache key of what this build already wrote there
        # (or has handed to the workers to write), so a photo shown on many
        # pages is made once, not once per page.
        self._derived_dests: dict[Path, str] = {}
        # Making pictures side by side (#239, `_PicturePool`). Only a build that
        # makes pictures has workers, and only when more than one is wanted.
        self._picture_pool: _PicturePool | None = None
        self._picture_setting_warning: str | None = None
        site_cfg = fha_config.get('site') if isinstance(fha_config.get('site'), dict) else {}
        # The two optional panels (TOOLING §12, "Optional panels"): both off
        # unless fha.yaml `site:` turns them on.
        self.show_rings, ring_warning = _site_switch(site_cfg, 'completeness_rings')
        self.show_calendar, calendar_warning = _site_switch(site_cfg, 'calendar')
        # The search box at the top of every page: on unless fha.yaml says
        # `search: false` (TOOLING §12, "Search").
        self.show_search, search_warning = _site_switch(site_cfg, 'search', default=True)
        # The "Tell me what you know" mailto at the foot of each person page of
        # the shared build; never the linked preview or the workbench.
        self.contact_email, contact_warning = _site_contact_email(site_cfg)
        # The "Questions for the family" page: off unless fha.yaml says
        # `questions_page: true`, and only in a shared (standalone) build -
        # the working views already show open questions on person pages.
        questions_on, questions_warning = _site_switch(site_cfg, 'questions_page')
        self.show_questions = questions_on and not linked
        # The "What's new" page: off unless fha.yaml says `whats_new: true`.
        self.show_whats_new, whats_new_warning = _site_switch(site_cfg, 'whats_new')
        self._whats_new_cache: tuple[list[dict], bool] | None = None
        # A page for each family name: on unless fha.yaml says
        # `surname_pages: false` (TOOLING §12, "Surname pages").
        self.show_surnames, surname_warning = _site_switch(site_cfg, 'surname_pages', default=True)
        # The statistics page: off unless asked for (TOOLING §12).
        self.show_statistics, statistics_warning = _site_switch(site_cfg, 'statistics')
        self._switch_warnings = [w for w in (ring_warning, calendar_warning, search_warning,
                                             surname_warning, statistics_warning, whats_new_warning,
                                             questions_warning, contact_warning) if w]
        # Which photos that are not sources reach a shared site (SPEC §21):
        # only those marked `PUBLISH: Family Site`, unless `site: photos: all`.
        self.site_photos_mode, _albums, photo_warnings = site_photo_settings(fha_config)
        self._switch_warnings += photo_warnings
        self._photo_marks_cache: dict[str, dict] | None = None
        # Photo groups found among the files source records list, and those
        # files' keys (`_group_is_filed`, `_source_file_keys`).
        self._filed_groups: dict[str, bool] = {}
        # Photo groups held back because a version belongs to a withheld
        # source (`_group_withheld`).
        self._withheld_groups: dict[str, bool] = {}
        self._source_files_rows: list[str] = []
        self._source_files_spelled: set[str] | None = None
        self._source_files_canon: set[str] | None = None
        # While a hand-picked image (an embed, a `profile_photo:`, the
        # `site.hero` banner) is being resolved: what it is for, in words.
        # A `RELATED:` tie to a living person does not withhold one of those
        # (owner decision on #622); the build says so instead.
        self._hand_pick: str | None = None
        self._hand_pick_warned: set[tuple[str, str]] = set()
        self._hand_pick_reasons: list[str] = []
        self._page_label = ''
        # Photo groups of people left off this shared build only because
        # nobody marked them for the family site; counted for one closing line.
        self._unmarked_left_out: set[str] = set()
        # Photo groups with a face named for someone who must stay private
        # (`_group_face_names_redacted`), read once per group.
        self._face_named_redacted: dict[str, bool] = {}
        # Photo group -> a path to name it by, for each photo held only
        # because a face's name is shared with a private person (a closing note).
        self._face_name_notes: dict[str, str] = {}
        self._face_name_placed: set[str] = set()   # of those, placed by hand
        # The photo pages (`_photo_page_groups`): group key -> the row its
        # tiles show; and, per group, the pages whose strips showed it.
        self._photo_pages: dict[str, sqlite3.Row] | None = None
        self._photo_seen_on: dict[str, list[str]] = {}
        # What a source page showed of its record, for the photo page of a
        # photo that is that source (`build_source_page` fills it).
        self._source_page_ctx: dict[str, dict] = {}
        self._surname_cache: list[dict] | None = None
        # The person page's ancestor fan: its angle and how many generations.
        self.fan_degrees, self.fan_generations, fan_warnings = _fan_settings(site_cfg)
        self._switch_warnings += fan_warnings
        # Search's memos (`_vitals_cached`, `_public_other_names`).
        self._vitals_cache: dict[str, dict] = {}
        self._other_names_cache: dict[str, list[tuple[str, str]]] = {}
        self._kin_words_cache: dict[str, tuple[str, str | None] | None] = {}
        # place id -> (people, records) its page lists, filled as place pages
        # are built and read by the Places and Sources indexes.
        self._place_tally: dict[str, tuple[set[str], set[str]]] = {}
        self._index_entries: dict | None = None   # `_search_entries`, once per build
        # How many claims each source page shows, for the Sources index's
        # record cards (filled as source pages are built, before the index).
        self._source_claim_counts: dict[str, int] = {}
        # How a shared build names a claim's place (`_shared_place`), set once
        # the restricted places are known (`_decide_places`).
        self.shared_place_names: SharedPlaceNames | None = None
        # The completeness engine's read of the index, made once on the first
        # person page that shows a ring (`_completeness_context`).
        self._completeness_ctx: dict | None = None
        # Built on first use by `_kinship_context` (relationship line + number).
        self._kinship: dict | None = None
        if self.derivative_cache is not None:
            workers, self._picture_setting_warning = _picture_workers_setting(site_cfg)
            if picture_pool and workers > 1:
                self._picture_pool = _PicturePool(workers)
        # Pictures handed to the workers, oldest first, and how many of them
        # write each media/ path (`_land_picture` takes them in this order).
        self._pending_pictures: deque[_PendingPicture] = deque()
        self._pending_dests: dict[Path, int] = {}
        # Pictures made in this process before the workers start
        # (`_PICTURES_BEFORE_POOL`).
        self._pictures_made_here = 0
        # Set when a picture the workers made failed: the pages were written
        # as if it had worked, so the build is redone one picture at a time
        # (`_site_payload`), exactly as a build without workers would run.
        self.needs_serial_rebuild = False
        # Set once every picture handed to the workers has landed. Until then,
        # stopping the workers means the build was interrupted (`_close_pictures`).
        self._pictures_finished = False

        self.persons_dir = out_dir / 'persons'
        self.sources_dir = out_dir / 'sources'
        self.places_dir = out_dir / 'places'
        self.surnames_dir = out_dir / 'surnames'
        # One page per event the shared reader shows (SPEC §21a), at
        # events/{e-id}.html: the id alone, since the file name carries the title.
        self.events_dir = out_dir / 'events'
        # One page per photo the site shows (TOOLING §12, "Photo pages"), at
        # photos/{hash}.html: never the file name, which often names people.
        self.photos_dir = out_dir / 'photos'
        self.media_dir = out_dir / 'media'
        self.data_dir = out_dir / 'data'       # neutral tree JSON artifacts
        self.vendor_dir = out_dir / 'vendor'    # vendored tree renderer + adapter
        self.assets_dir = out_dir / 'assets'    # design system: stylesheet, override, fonts

        self.person_meta: dict[str, sqlite3.Row] = {}
        self.source_meta: dict[str, sqlite3.Row] = {}
        self.place_meta: dict[str, sqlite3.Row] = {}
        self.place_names: dict[str, str] = {}   # id → display name (token rendering)
        # pid -> its open '## Q:' blocks (issue #117), built once in prepare()
        # by _load_open_questions - only when self.linked (see
        # build_person_page for why this never reaches a public/standalone
        # build).
        self.person_questions: dict[str, list[dict]] = {}
        # A research file's OWN pid -> whether that FILE's origin check
        # passes (person-level by-request OR a filename/frontmatter id
        # mismatch, `_origin_frontmatter_id_mismatches`) - memoized so a
        # person with several open questions in their research file has that
        # combined check run once, not once per question. Filled lazily by
        # `_question_origin_is_by_request` - see `_load_open_questions` for
        # why this check cannot reuse `self.restricted_persons`.
        self._by_request_origin_cache: dict[str, bool] = {}
        # One research companion's OWN relative path -> its origin verdict,
        # for the ID-LESS fallback specifically (`_origin_id_from_frontmatter_
        # is_by_request`, PR #193 post-merge review, finding 3, P2/perf). The
        # cache above is keyed by PID, which this fallback does not have
        # until AFTER it has already done the expensive part (read and parse
        # the companion to learn its frontmatter `id:`) - so a mid-graduation
        # companion (no trailing `_P-...` in its filename) with many open
        # questions used to re-read and re-parse that SAME file from scratch
        # once per question, and repeat the SAME malformed/missing-id warning
        # just as many times. Keying by the file's own path, the way the
        # filename-ID path above keys by pid, makes repeated questions from
        # one companion cost one read/parse/warning, not N.
        self._by_request_origin_file_cache: dict[str, bool] = {}
        # One pid -> whether ITS OWN profile carries `restricted: by-request`
        # (PR #179 review, finding 4). Distinct from the cache above: this one
        # holds only the plain per-PERSON verdict `_person_is_by_request`
        # computes, shared by both the origin check (above) and every
        # per-ref check in `_load_open_questions` - the two conceptually
        # different lookups end up reading the same profile record, so a
        # central ancestor named by hundreds of open questions has that
        # record read, and its "unreadable" warning (if any) appended, once
        # per build rather than once per reference.
        self._by_request_person_cache: dict[str, bool] = {}
        # PR #193 post-merge review, round 3, finding 1 (P2): the "no
        # profile at all" branch of `_person_is_by_request` phrases its
        # warning differently depending on `is_origin` - but the VERDICT
        # cache above is keyed only by pid, so whichever caller (an origin
        # check, or a per-ref check) reaches a given pid FIRST decides the
        # wording for every later caller too, via the cache hit. A pid that
        # is legitimately BOTH some question's `refs:` target AND a
        # DIFFERENT research file's own claimed owner needs both callers to
        # see their own correct advice ("fix refs:" vs. "restore the
        # profile"), not whichever one happened to run first. Tracked
        # separately, keyed by `(pid, is_origin)`, so the expensive part
        # (the profile lookup itself) still only happens once per pid, but
        # each DISTINCT calling context still gets its own warning once.
        self._by_request_no_profile_warned: set[tuple[str, bool]] = set()
        self.alias_map: dict[str, str] = {}     # lowercased name/stem → canonical id
        self.person_pages: set[str] = set()   # normalized pids that get a page
        self.source_pages: set[str] = set()   # normalized sids that get a page
        self.place_pages: set[str] = set()    # normalized lids that get a page
        # l-id -> why a shared build holds the place back (`_lib.restricted_places`,
        # SPEC §15), decided once in prepare(). A shared build gives these no
        # page; the linked preview and workbench mark them with the reason.
        self.place_restrictions: dict[str, PlaceRestriction] = {}
        # e-id -> what the shared reader lets this build show of the event
        # (`_lib.public_event_view`, SPEC §21a), decided once at the end of
        # prepare(). Every surface that shows an event reads it from here and
        # nowhere else: a withheld event is simply not in it.
        self.event_views: dict[str, PublicEvent] = {}
        self._event_dates: dict[str, tuple] = {}    # `_event_date`'s memo
        # The `restricted` marker at the claim/person/name level, read from the
        # record files once in prepare() (the index carries none of these). A
        # restricted source caught only by a free-text type also lands here.
        self.restricted_persons: set[str] = set()       # pids withheld from public output
        self.restricted_sources: set[str] = set()        # sids the index 0/1 missed
        # sids whose only reason to be withheld is that they name a person-level
        # restricted person (`restricted: by-request` on a deceased individual).
        # Kept alongside `restricted_sources` so `_source_hard_restricted` can
        # treat these as intentionally private too - otherwise the deceased
        # person's facts would publish through a redacted citation.
        self.restricted_person_sources: set[str] = set()
        # Sources that name a living person and get a page only because a
        # claim on them is kept (SPEC §21): never in the search file, so a
        # title naming the living person cannot be searched for.
        self._sources_naming_living: set[str] = set()
        self.restricted_claims: set[str] = set()         # claim ids withheld
        # A family recording plays on the shared site only when SPEC §19
        # allows it: sid -> {'speakers': [pid], 'recording_ok': bool,
        # 'public': bool}, for every source holding a recording
        # (`_load_recordings`). `recording_hrefs` remembers the page-relative
        # player href made for each (sid, file path), so a later page can
        # reuse the same copy.
        self.recordings: dict[str, dict] = {}
        self.recording_hrefs: dict[tuple[str, str], str] = {}
        # sid -> that source's recordings in `files:` order, each
        # {'path', 'original_filename', 'entry'} (its Files-list entry), for
        # matching a claim's anchor to the recording it was said on.
        self.recording_files: dict[str, list[dict]] = {}
        # Grandpa's own page lists the recordings he is heard on: person id ->
        # the sources whose `speakers:` name him (merges followed to the
        # person whose page it is), oldest source first.
        self.speaker_sources: dict[str, list[str]] = {}
        self._ffmpeg: str | None = None
        self._ffmpeg_looked = False
        self._recordings_without_ffmpeg = 0
        # What a shared build does with each claim, by who it names
        # (`_lib.claim_people_verdict`): only the claims it holds back or
        # shows without their wording are listed. Empty in a linked build.
        self._claim_verdicts: dict[str, str] = {}
        # Whose OWN vital each vital claim supplies (`_lib.vital_subjects`),
        # memoized per claim: the summary block and every chart node ask it,
        # so a person named on twenty records would otherwise re-read the same
        # claim_persons rows twenty times. None means the claim never said.
        self._vital_subjects: dict[str, list[str] | None] = {}
        # The family graph the timeline's family rows read (`_family_events`).
        self._family_kin = None
        self.restricted_names: dict[str, set[str]] = {}   # pid → restricted names, as same_name_key gives them
        self._living_carried: set[str] | None = None      # survivors a living tombstone holds back
        self._graves_cache: list[dict] | None = None      # graves.html groups, built once per build
        self._map_cache: dict | None = None               # map.html pins, built once per build
        self._map_done = False                            # (None is a real answer: no map)
        # Opened once in prepare() when the photo index is fresh, reused across
        # every person page, closed by run_site - so the photos-root freshness
        # walk happens once per build, not once per curated person.
        self.photos_conn: sqlite3.Connection | None = None
        # Why that catalog is not usable, if it is not: one of _PHOTO_CATALOG_
        # TROUBLE's keys, or 'fresh' once it has opened. Kept because the
        # living-person photo gate fails OPEN by design - the site is meant to
        # build without a catalog - so the one thing the build owes the
        # researcher is to say which check did not run, and why.
        self.photos_status: str = 'absent'
        # The same catalog opened for the living-person photo gate ONLY, when
        # it is out of date (#202 follow-up). An out-of-date catalog still
        # knows every tag it held at the last scan, and skipping the check
        # would publish all of those photos too. Every picture a standalone
        # page shows - source files, the hero, embeds, profile photos - is
        # held back by it (#235). It still never FINDS a photo for those
        # lookups, or fills a photo strip, which keep their fresh-only rule:
        # there a stale answer would change what a page shows, not just
        # what it withholds.
        self.photos_gate_conn: sqlite3.Connection | None = None
        # Which living-photo warnings this build has already given, by kind:
        # 'partial' (an out-of-date catalog checked the photo against its old
        # tags) and 'unchecked' (nothing could check it). One of each at most,
        # so a build that starts on the first and then publishes a photo the
        # catalog never saw still says so (#204 audit).
        self._living_photo_warnings_sent: set[str] = set()
        # Set by the gate for the photo it just answered: True when an
        # out-of-date catalog has no row for it at all (added, moved or
        # renamed since the last scan), so the "checked" was nothing.
        self._gate_last_unknown = False
        # The files of the sources this snapshot withholds, read once on first
        # use by `_file_has_withheld_source` (see `_withheld_source_files`).
        self._withheld_files_cache: tuple[set[str], set[str]] | None = None
        # File names of withheld sources' `files:` entries that are not on
        # disk, and the photos already warned about for sharing one.
        self._missing_withheld_names: set[str] = set()
        self._moved_sealed_warned: set[str] = set()
        # discoveries.md is read for both the discoveries page and the home
        # teaser; memoize so the file is parsed once per build.
        self._discoveries: tuple[str, list[str]] | None = None
        # Every entry of the same file (not just the last five), which the
        # "What's new" page files by month.
        self._discovery_entries: list[str] = []
        # A person's profile photo is resolved once (front-matter read + photo
        # lookup + derivative) and reused across their page and every tree node
        # they appear in. Value: the publishable image file, or None.
        self._profile_photo_cache: dict[str, Path | None] = {}
        # Who shows a face cut from a group photo, and which photo's source
        # to name under it (`_resolve_face_photo`).
        self._face_photo_source: dict[str, str | None] = {}
        self._face_name_maps: tuple[dict, dict] | None = None
        # `_provisional_vital` is asked up to four times per person page
        # (birth/death x date/place - PROVISIONAL_VITAL_FIELDS) and each ask
        # used to independently re-read and re-parse the same record file
        # from disk (audit finding: the same duplicate-expensive-call shape
        # already fixed once in report.py's places.run_candidates() case).
        # One parsed record per person, memoized here, serves all four asks.
        # None means "read failed or the file is undecodable" (cached too,
        # so a broken file is not retried four times either) - distinct from
        # "not yet asked" (pid absent from the dict).
        self._provisional_record_cache: dict[str, dict | None] = {}
        # Per source: the ids of its claims marked restricted, or None when the
        # source is private or unreadable (`_research_claim_ok`).
        self._research_private_claims_cache: dict[str, set | None] = {}
        # One person's `relationships` rows for a given direction ('parent' or
        # 'child'), memoized across every descendant/ancestor tree BFS in this
        # build (#152 review fix, P2, finding 1 - see `_DESCENDANT_TREE_MAX_
        # HOPS`'s comment). Curated people's descendant trees overlap heavily
        # along a shared lineage - a person's descendants include their
        # children's descendants, and so on - so without this cache a lineage
        # of N curated people re-issues roughly the same SELECT up to N times,
        # walking the same shrinking tail each page below re-walks in full.
        # Keyed (person_id, rel); value is the raw `sqlite3.Row` list.
        self._tree_edges_cache: dict[tuple[str, str], list] = {}
        # Per-person-page footnote registry: cited sources become numbered
        # footnotes (superscripts inline, names listed at the bottom) instead of
        # raw [S-id] chips. Also on for an event's story and a place page's
        # prose; None elsewhere (a place page's lists, say), where a source
        # renders as a plain named link. Reset per page.
        self._footnotes: dict[str, int] | None = None
        self._footnote_seq: list[str] = []
        # A shared build's anonymizer for place-page prose (made on first use,
        # after prepare(), from the same rules the event pages use).
        self._prose_anonymizer = None

        if jinja2 is not None:
            self.env = jinja2.Environment(
                loader=jinja2.FileSystemLoader(str(Path(__file__).parent / 'templates')),
                autoescape=jinja2.select_autoescape(['html']),
            )
        else:  # pragma: no cover - guarded earlier in run_site
            self.env = None

    # - preparation -

    def prepare(self) -> None:
        """Load metadata and decide which pages exist under the active mode."""
        self._load_meta()
        # Read the claim/person/name-level `restricted` markers from the record
        # files (the index carries none of them) before deciding which pages
        # exist, so the predicates below see a restricted person/source. Skipped
        # in --linked mode (the dev preview applies no redaction at all).
        if not self.linked:
            self._load_restriction_markers()

        # Alias resolve map (clash-aware): lets a prose `[[Ken Smith]]` / `[[stem]]`
        # name-link resolve to its canonical ID so a living person referenced only
        # by name is still redacted - the privacy hole the display-text form opens.
        self._alias_table_ok: bool = False
        idx: dict[str, set[str]] = {}
        try:
            for alias, cid in self.conn.execute('SELECT alias, canonical_id FROM aliases'):
                idx.setdefault(alias, set()).add(cid)
            self._alias_table_ok = True
        except sqlite3.OperationalError:
            pass   # pre-alias index: no name-link resolution, ID tokens still work
        self.alias_map: dict[str, str] = {
            a: next(iter(ids)) for a, ids in idx.items() if len(ids) == 1
        }
        # The full name→candidates multimap (before the single-id filter above).
        # A name that clashes across ≥2 records is dropped from alias_map, so a
        # `[[Ambiguous Name]]` link fails to resolve - and if any candidate is a
        # living/restricted person, rendering the literal name would leak it.
        # Kept so render_token can fail closed on that case (SPEC §21).
        self._alias_candidates: dict[str, set[str]] = idx
        # A restricted name variant (deadname) is stored mangled in the index
        # alias table (as the stringified mapping), so `[[prior name]]` would not
        # resolve there. Register its value here so the link still resolves to
        # the person internally (SPEC §18) - render_token then redacts the
        # display. Only add an unambiguous value (don't override an existing
        # alias / introduce a silent clash).
        for rid, values in self.restricted_names.items():
            for value in values:
                if value and value not in self.alias_map:
                    self.alias_map[value] = rid

        # The linked preview asks a public twin which places a shared build
        # would hold back, before registering its own SQL functions over the
        # twin's (`_decide_places`).
        if self.linked:
            self._decide_places()
        self._decide_privacy()
        if not self.linked:
            self._decide_places()
        for pid, row in self.person_meta.items():
            if (row['tier'] or '') != 'curated' and not self.workbench:
                continue          # stubs/connections get no standalone page (TOOLING §12);
                                  # the WORKBENCH gives every recorded person a page so a
                                  # stub is viewable and editable in the editing interface
                                  # (owner decision, live review 2026-07-16) - published
                                  # and plain --linked output stay curated-only.
            if row['merged_into'] and not self.workbench:
                continue          # a merged duplicate is a redirect, not a life: its
                                  # old id shows the survivor (#237, `_shown_row`)
            if self.linked or not self._person_is_redacted(row):
                self.person_pages.add(pid)

        self._load_recordings()

        # linked-or-workbench (build_person_page): parsing/indexing every
        # open question is skipped entirely on a standalone (public) build,
        # where the section never renders. A `## Q:` block still carries no
        # `restricted:` field of its own (issue #117 follow-up, unresolved as
        # of this fix), but `--linked` is this codebase's own established
        # boundary for "real content, not yet safe to publish" - the same
        # trust boundary `drop_private=not self.linked` and
        # `_person_is_redacted` already rely on - so a `## Q:` block gets the
        # same treatment rather than a narrower, workbench-only carve-out.
        if self.linked:
            self._load_open_questions()

        self._open_photos()
        self._load_events()

    def _load_meta(self) -> None:
        """Read the persons, sources and places rows every decision starts from."""
        for row in self.conn.execute(
            'SELECT id, name, surname, sex, living, tier, status, merged_into, path FROM persons'
        ):
            self.person_meta[row['id']] = row
        for row in self.conn.execute(
            'SELECT id, title, source_type, date_edtf, date_min, repository, source_class, '
            'restricted, publication_ok, status, path FROM sources'
        ):
            self.source_meta[row['id']] = row
        for row in self.conn.execute(
            'SELECT id, name, hierarchy, within, lat, lon, notes FROM places'
        ):
            self.place_meta[row['id']] = row
            self.place_names[row['id']] = row['name'] or ''

    def _decide_privacy(self) -> None:
        """Decide who and which sources a shared build withholds, and register
        the SQL functions (`fha_person_redacted`, `fha_claim_withheld`) the
        claim filters read. A linked build registers open ones."""
        # Every person the shared snapshot withholds, decided once by
        # `_person_is_redacted` (merges followed) and handed to SQL as
        # `fha_person_redacted(id)`, so the queries below and the claim
        # filters (`_NO_REDACTED_PERSON_SQL`) ask the same rule the names,
        # links and photos do (#237). An id the index does not hold is not
        # in the set, as it never matched the old `JOIN persons` either.
        redacted_ids: set[str] = set()
        if not self.linked:
            redacted_ids = {pid for pid, row in self.person_meta.items()
                            if self._person_is_redacted(row)}
            self._warn_broken_merge_chains()
            self._warn_carried_living()
        self.conn.create_function('fha_person_redacted', 1,
                                  lambda pid: pid in redacted_ids, deterministic=True)

        # Build the set of source ids that name a withheld person - checked via both the
        # explicit source_people table (frontmatter `people:`) and via claim_persons
        # (claims attached to the source that name a withheld participant).
        source_living: set[str] = set()
        if not self.linked:
            for row in self.conn.execute(
                "SELECT sp.source_id FROM source_people sp "
                "WHERE fha_person_redacted(sp.person_id)"
            ):
                source_living.add(row['source_id'])
            for row in self.conn.execute(
                "SELECT DISTINCT c.source_id FROM claims c "
                "JOIN claim_persons cp ON c.id = cp.claim_id "
                "WHERE fha_person_redacted(cp.person_id) AND c.source_id IS NOT NULL"
            ):
                source_living.add(row['source_id'])
            # Also mark sources naming a person-level restricted person
            # (deceased but carrying `restricted: by-request`) - or a merged
            # duplicate of one - as hard-restricted. The person's page is
            # suppressed by _person_is_redacted; the source's facts must
            # follow suit so they don't leak through a relative's timeline.
            restricted_ids = set(self.restricted_persons) | {
                pid for pid, row in self.person_meta.items()
                if any(r['id'] in self.restricted_persons for r in self._merge_chain(row))}
            if restricted_ids:
                placeholders = ','.join('?' * len(restricted_ids))
                rp = sorted(restricted_ids)
                for row in self.conn.execute(
                    f"SELECT sp.source_id FROM source_people sp WHERE sp.person_id IN ({placeholders})",
                    rp,
                ):
                    source_living.add(row['source_id'])
                    self.restricted_person_sources.add(row['source_id'])
                for row in self.conn.execute(
                    f"SELECT DISTINCT c.source_id FROM claims c "
                    f"JOIN claim_persons cp ON c.id = cp.claim_id "
                    f"WHERE cp.person_id IN ({placeholders}) AND c.source_id IS NOT NULL",
                    rp,
                ):
                    source_living.add(row['source_id'])
                    self.restricted_person_sources.add(row['source_id'])

            # A child's birth stays on the shared site when her godmother is
            # still alive, and a census stays on a dead father's page when
            # his son in it is alive; a living person's own birth or
            # marriage, or a record naming a restricted person, does not.
            # Judged once per claim by the shared rule
            # (`_lib.claim_people_verdict`, SPEC §21) and handed to SQL as
            # `fha_claim_withheld(id)` for the claim filters
            # (`_NO_REDACTED_PERSON_SQL`).
            people: dict[str, list] = {}
            for row in self.conn.execute(
                    'SELECT claim_id, person_id, role FROM claim_persons '
                    'ORDER BY claim_id, position'):
                people.setdefault(row['claim_id'], []).append((row['person_id'], row['role']))
            types = dict(self.conn.execute('SELECT id, type FROM claims').fetchall())
            negated = {r[0] for r in self.conn.execute(
                'SELECT id FROM claims WHERE COALESCE(negated, 0) = 1')}
            for cid, rows in people.items():
                verdict = claim_people_verdict(
                    types.get(cid), claim_role_pairs(rows),
                    withheld=redacted_ids.__contains__, restricted=restricted_ids.__contains__)
                if verdict == CLAIM_UNWORDED and cid in negated:
                    # "Thomas did not live in Riverside" is told only by its
                    # wording; shown without it, the page would say he did.
                    # A confirmed absence naming a living person stays home.
                    verdict = CLAIM_WITHHELD
                if verdict in (CLAIM_UNWORDED, CLAIM_WITHHELD):
                    self._claim_verdicts[cid] = verdict

            # The source of a record kept that way gets its page and its
            # citation, like any other (owner decision 2026-11-23): the
            # census is part of his story. The page may show the record's
            # own text and scan, which can print the living son's name, but
            # never lists, links or labels him (`build_source_page` names
            # only the people `_shown_claim_people` allows). A source with no
            # such accepted record, or naming a restricted person, keeps the
            # rule above: a living son's own birth certificate gets no page.
            # Nor does a photograph naming a living person: its picture is of
            # him, not a record that prints his name, and SPEC §21 withholds
            # the photos naming him (the photo catalog's living-tag check
            # fails open when there is no catalog, so it cannot stand guard).
            # An `artifact` (a framed print, an heirloom) is pictured the same
            # way, and a type the archive does not know (`photograph`, a typo
            # lint reports) cannot say it is a document, so neither comes back.
            restricted_claim_ids = self.restricted_claims
            for row in self.conn.execute(
                    "SELECT id, source_id FROM claims "
                    "WHERE status = 'accepted' AND source_id IS NOT NULL"):
                meta = self.source_meta.get(row['source_id'])
                stype = (meta['source_type'] or '').strip().lower() if meta is not None else ''
                if stype not in _REPUBLISHABLE_SOURCE_TYPES:
                    continue
                if (self._claim_verdicts.get(row['id']) == CLAIM_UNWORDED
                        and normalize_id(str(row['id'])) not in restricted_claim_ids
                        and row['source_id'] not in self.restricted_person_sources):
                    if row['source_id'] in source_living:
                        self._sources_naming_living.add(row['source_id'])
                    source_living.discard(row['source_id'])
        verdicts = self._claim_verdicts
        self.conn.create_function('fha_claim_withheld', 1,
                                  lambda cid: verdicts.get(cid) == CLAIM_WITHHELD,
                                  deterministic=True)

        for sid, row in self.source_meta.items():
            if self.linked or not self._source_is_redacted(row):
                # Standalone: also exclude sources naming a living person,
                # unless they carry a record kept above.
                if not self.linked and sid in source_living:
                    continue
                self.source_pages.add(sid)

    def _decide_places(self) -> None:
        """Ask the shared reader which places a shared build holds back
        (`_lib.restricted_places`, SPEC §15), and so which get a page.

        A shared build gives a restricted place no page, which unlinks its
        name everywhere that checks `place_pages`. The owner's linked preview
        and workbench keep every place's page and mark the restricted ones
        with the reason, so the address rule needs to know what a shared
        build would publish: a public twin of this builder answers, built
        only if some address could be caught (`_public_twin`)."""
        if self.linked:
            twin: list[_SiteBuilder] = []

            def judge() -> '_SiteBuilder':
                if not twin:
                    twin.append(self._public_twin())
                return twin[0]
            self.place_restrictions = restricted_places(
                self.conn,
                claim_publishes=lambda cid: judge()._claim_publishes(cid),
                source_publishes=lambda sid: sid in judge().source_pages)
            self.place_pages.update(self.place_meta)
            self.shared_place_names = SharedPlaceNames(self.conn, self.place_restrictions)
            return
        self.place_restrictions = restricted_places(
            self.conn, claim_publishes=self._claim_publishes,
            source_publishes=self.source_pages.__contains__)
        self.shared_place_names = SharedPlaceNames(self.conn, self.place_restrictions)
        self.place_pages.update(lid for lid in self.place_meta
                                if lid not in self.place_restrictions)
        # A town registered before any house inside it reads as an address,
        # so the run names every place the address rule held back: that is
        # where the owner notices a town gone from the shared site.
        derived = sorted((self.place_names.get(lid) or fmt_id_display(lid)
                          for lid, r in self.place_restrictions.items()
                          if r.reason == PLACE_DERIVED and lid in self.place_meta),
                         key=lambda n: fold_accents(n).lower())
        if derived:
            shown = ', '.join(derived[:_DERIVED_PLACES_NAMED])
            if len(derived) > _DERIVED_PLACES_NAMED:
                shown += f' and {len(derived) - _DERIVED_PLACES_NAMED} more'
            self.place_notes.append(
                f'{len(derived)} place(s) have no page on the shared site because nothing '
                f'recorded there would be published (only living or private people, or '
                f'nothing yet): {shown}. If one is a town, a church or another public place '
                'and not an address, add `restricted: false` to its entry in '
                'places/places.yaml and build again.')

    def _public_twin(self) -> '_SiteBuilder':
        """A shared-build twin of this linked builder, with only its privacy
        decided, so the linked preview can say which addresses a shared build
        would hold back. It registers its SQL functions on the same
        connection, so it must run before this builder registers its own."""
        twin = _SiteBuilder(self.conn, self.archive_root, self.fha_config, self.out_dir,
                            linked=False, picture_pool=False)
        twin._load_meta()
        twin._load_restriction_markers()
        twin._decide_privacy()
        return twin

    def _claim_publishes(self, cid: str) -> bool:
        """Would a shared build show this claim on its place's page? The place
        page's own filters: accepted, not a confirmed absence, not withheld for
        who it names, not marked restricted, its source not intentionally
        private. Asked by the address rule of `_lib.restricted_places`."""
        row = self.conn.execute(
            'SELECT status, COALESCE(negated, 0) AS negated, source_id FROM claims WHERE id = ?',
            (cid,)).fetchone()
        if row is None or row['status'] != 'accepted' or row['negated']:
            return False
        if self._claim_verdicts.get(cid) == CLAIM_WITHHELD:
            return False
        if normalize_id(str(cid)) in self.restricted_claims:
            return False
        return not self._source_hard_restricted(row['source_id'])

    def _public_place(self, lid: str | None) -> str | None:
        """The place a shared build may show for `lid`: itself, else the first
        place above it by `within:` that is not restricted, else None. Places
        inherit restriction downward, so everything above that one is public
        too. The linked preview shows every place as it is."""
        seen: set[str] = set()
        while lid and lid in self.place_meta and lid not in seen:
            if self.linked or lid not in self.place_restrictions:
                return lid
            seen.add(lid)
            lid = self.place_meta[lid]['within']
        return None

    def _shared_place(self, place_text, place_id) -> tuple:
        """A claim's (place_text, place_id) as this build names them (SPEC
        §15, §21). A shared build shows a claim at a restricted place as the
        nearest public place above it, by id alone so the words written for
        the private one go too, and as no place when there is none
        (`_lib.SharedPlaceNames`). The linked preview names every place."""
        if self.linked or self.shared_place_names is None:
            return place_text, place_id
        return self.shared_place_names.shown(place_text, place_id)

    def _load_events(self) -> None:
        """Ask the shared reader, once, which events this build may show and
        what of each (SPEC §21a invariant 3). Runs last in prepare(), since the
        rules it hands the reader read the page and photo decisions above.

        Every build asks it, the linked preview and workbench too, with that
        build's own rules: a shared build gets the public view, while the
        owner's linked preview opens what it opens everywhere else (restricted
        people, sources and photos), so its event pages are not a picture of
        what the family will see (SPEC §21 keeps `--linked` output home). An
        archive with no `events/` folder reads nothing."""
        events = read_events(self.archive_root)
        if not events:
            return
        self.event_views = public_events(events, self.event_privacy_rules())

    def _event_public(self, eid: str) -> bool:
        """Does this build show the event (and so have a page for it)?"""
        return normalize_id(str(eid or '')) in self.event_views

    def _load_restriction_markers(self) -> None:
        """Read the claim/person/name-level `restricted` markers from disk.

        The index records `restricted` only on sources, and only as 0/1, so the
        person-level marker, the per-claim marker, the per-name-variant marker,
        and a free-text source type (`restricted: by-request`) are all invisible
        to it. This one pass over the person and source records fills the four
        sets the redaction predicates consult.

        A RECORD THAT CANNOT BE READ IS TREATED AS RESTRICTED. This is an
        exclusion set built by reading files, which means the failure mode of a
        read is not "less content" but "no marker" - and no marker reads
        exactly like a person who never asked to be left out. "Cannot be read"
        covers both ways it happens, because both end in the same empty
        frontmatter: an exception, and the `parse_errors` list `read_record`
        returns INSTEAD of raising for the ordinary cases (a file that is gone,
        a permission error, malformed YAML - `_lib.read_record` hands those
        back as an E010 entry with `meta` empty, so an `except` arm alone would
        have caught almost none of them). It used to skip:
        a person carrying `living: false` and `restricted: by-request` whose
        file would not open got a page on the PUBLIC snapshot, with their name
        on it, while the only sign was a warning about missing prose. That is
        fail-open on the one axis this codebase cannot afford it.

        The docstring here used to answer that with "the standalone audit
        catches any leak". There is no such audit: what it named is the
        page-set design (module docstring, REDACTION IS COMPUTED ONCE), which
        guarantees that the site never LINKS to a page it did not build - it
        has nothing to say about whether a page should have been built. The
        missing marker corrupts the page set itself, so the thing offered as
        the backstop is the very thing that was wrong. A mitigation that does
        not hold is worse than none: it stops the next reader looking.

        Withholding, not failing the build: the page set stays internally
        consistent (the pid never enters `person_pages`, so every link site -
        `render_token`, the charts, the trees, the home index - renders the
        redaction label instead, exactly as for any restricted person), so
        there is no symmetry to break. Publishing less is always safe;
        publishing a name is not undoable. The warning names the file so the
        human can fix it and rebuild.

        An unreadable SOURCE record is handled the same way and covers its
        claims with it: the per-claim `restricted:` markers live in that file
        too, so there is no way to know which claims were withheld. Marking
        the whole source restricted (`restricted_sources`) makes it
        hard-restricted, which drops its claims from every person, place, and
        timeline view - the same reach `restricted_claims` would have had, and
        the only honest one when the claim list itself is unreadable.

        Know what an unreadable PERSON record costs, because it is more than
        one page: `prepare()` also withholds every source that names a
        restricted person (`restricted_person_sources`), so one file that will
        not open can take a visible slice of the site with it. That is the
        existing rule for `restricted: by-request`, applied consistently - and
        it is the right size of consequence for "I could not read this
        person's file", which is why the warning names the file rather than
        just counting.

        One leak this cannot close: a RESTRICTED name variant (a deadname) of
        an unreadable person. Those values live in the same file, and the
        index stores them mangled on purpose, so a `[[deadname]]` written in
        someone else's prose resolves to nothing and renders as the literal
        text. Withholding the person does not help - the name never reaches
        `restricted_names` to be recognised. Only repairing the file does, and
        the warning says so."""
        for pid, row in self.person_meta.items():
            if not row['path']:
                continue
            # The marker is read the one way every exporter reads it
            # (`_lib.read_restriction_marker`, #267 review): a missing
            # frontmatter block, or one that is a list rather than fields,
            # reports nothing through `read_record` and read as public.
            _marker, trouble = read_restriction_marker(self.archive_root / row['path'])
            rec = None
            if trouble is None:
                try:
                    rec = read_record(self.archive_root / row['path'],
                                      on_decode_error=_raise_friendly_decode_error)
                except Exception as e:   # noqa: BLE001 - any failure is the same failure here
                    trouble = str(e)
            if trouble is not None:
                self.restricted_persons.add(pid)
                self.messages.append(
                    f'WARNING: could not read {row["path"]} ({trouble}), so there '
                    f'is no way to tell whether that person asked to be left out '
                    f'of public output. They have been withheld from this site '
                    f'- no page, and their name shown as "{_LIVING_LABEL}" '
                    f'everywhere it would have appeared. Fix or restore that '
                    f'file and run `fha site` again.'
                )
                continue
            meta = rec['meta']
            if _is_restricted_value(meta.get('restricted')):
                self.restricted_persons.add(pid)
            # Every name field (`_lib.person_restricted_names`): a restricted
            # birth or married name is as private as a restricted variant.
            private = person_restricted_names(meta)
            if private:
                self.restricted_names.setdefault(pid, set()).update(private)
        # A restricted record merged into someone else still governs: the
        # index hands its claims to the survivor (SPEC §9), so the survivor
        # is withheld too, or those claims would publish under his name
        # (#304 review). Same map the index used (`index_merge_survivors`).
        survivors = index_merge_survivors(self.conn)
        self.restricted_persons = restricted_with_survivors(self.restricted_persons, survivors)
        # A restricted name variant on a tombstone (a deadname) is redacted
        # wherever it would show for the survivor too - its display only, never
        # the survivor's whole page: a private former name is not a request to
        # be left out.
        for tid, sid_ in survivors.items():
            if tid in self.restricted_names:
                self.restricted_names.setdefault(sid_, set()).update(self.restricted_names[tid])
        for sid, row in self.source_meta.items():
            if row['restricted'] or not row['path']:
                continue   # index-restricted sources are already handled
            _marker, trouble = read_restriction_marker(self.archive_root / row['path'])
            rec = None
            if trouble is None:
                try:
                    rec = read_record(self.archive_root / row['path'],
                                      on_decode_error=_raise_friendly_decode_error)
                except Exception as e:   # noqa: BLE001 - any failure is the same failure here
                    trouble = str(e)
            if trouble is None and rec['parse_errors']:
                # The source's own marker read fine; only its claims block did
                # not, so the per-claim `restricted:` markers are unknown.
                # Withhold the claims the index attributes to it, not the
                # source (#267 review): its frontmatter has already said it is
                # public, and the claims are the part nobody can vouch for.
                for crow in self.conn.execute(
                        'SELECT id FROM claims WHERE source_id = ?', (sid,)):
                    cid = normalize_id(str(crow[0]))
                    if cid:
                        self.restricted_claims.add(cid)
                self.messages.append(
                    f'WARNING: the claims in {row["path"]} could not be read, so '
                    'there is no way to tell which of them were marked private. '
                    'Every fact it is the evidence for has been withheld from this '
                    'site. Run `fha lint` to see what is wrong, fix it, run '
                    '`fha index`, then run `fha site` again.'
                )
                continue
            if trouble is not None:
                self.restricted_sources.add(sid)
                self.messages.append(
                    f'WARNING: could not read {row["path"]} ({trouble}), so there '
                    f'is no way to tell whether that source - or any fact in it - '
                    f'was marked private. It has been withheld from this site, '
                    f'and so has everything it is the evidence for. Fix or '
                    f'restore that file and run `fha site` again.'
                )
                continue
            if _is_restricted_value(rec['meta'].get('restricted')):
                self.restricted_sources.add(sid)
            for claim in rec['claims']:
                if not isinstance(claim, dict):
                    continue
                cid = normalize_id(str(claim.get('id', '')))
                if cid and _is_restricted_value(claim.get('restricted')):
                    self.restricted_claims.add(cid)

    def _load_recordings(self) -> None:
        """Decide, once per build, which family recordings may play on the
        shared site, so a voice that could name a living relative never
        leaves the archive (SPEC §19, Recordings).

        Reads every source holding an audio or video file. A recording is
        public only when all of these hold: the source has a page here;
        `rights: recording_ok` is YAML `true`; `speakers:` lists at least one
        person and every one is in the index and not withheld
        (`_person_is_redacted`: living, unknown or restricted, merges
        followed both ways); and nobody else the source names, on `people:`
        or on any of its claims (whatever their status), is withheld or
        unresolved. A name that resolves to nobody counts as living (SPEC
        A.10). A claim on the source marked `restricted` also holds the
        recording back: the recording is that fact's evidence, and playing
        it would publish what the marker keeps home. A record that cannot be
        read shares nothing. The linked preview and the workbench are the
        owner's own copies and play everything, so they need no verdict."""
        sids = sorted({
            row['source_id'] for row in self.conn.execute(
                'SELECT source_id, path FROM source_files WHERE path IS NOT NULL')
            if row['source_id'] in self.source_meta
            and Path(row['path']).suffix.lower() in _RECORDING_SUFFIXES})
        for sid in sids:
            info = {'speakers': [], 'recording_ok': False, 'public': False,
                    'quotes': [], 'quotes_public': False}
            self.recordings[sid] = info
            row = self.source_meta[sid]
            if not row['path']:
                continue
            try:
                rec = read_record(self.archive_root / row['path'],
                                  on_decode_error=_raise_friendly_decode_error)
            except Exception:   # noqa: BLE001 - unreadable means nothing is shared
                continue
            if rec['parse_errors']:
                continue
            meta = rec['meta']
            info['recording_ok'] = recording_ok_marked(meta)
            speakers, unknown_speakers = self._resolve_person_refs(meta.get('speakers'))
            info['speakers'] = speakers
            info['quotes'] = self._source_quotes(meta.get('quotes'), speakers)
            for pid in speakers:
                page_pid = self._merge_survivor(pid)
                if sid not in self.speaker_sources.setdefault(page_pid, []):
                    self.speaker_sources[page_pid].append(sid)
            if self.linked:
                info['quotes_public'] = True
                continue
            for ref in unknown_speakers:
                self.messages.append(
                    f'WARNING: {row["path"]} lists speaker {ref}, who is not in the index; '
                    f'its recording is not shared on this site. Check the ID with '
                    f'`fha find {ref}`.')
            # A quote is shared under the recording's rule less the owner's
            # yes (SPEC A.10): his words in print are ordinary cited text.
            # The rule itself is `_lib.recording_verdict`, shared with `fha
            # packet`, so a packet never carries a voice the site keeps home.
            verdict = recording_verdict(
                self.conn, sid, meta, rec['claims'],
                source_shareable=sid in self.source_pages,
                resolve_refs=self._resolve_person_refs,
                person_withheld=self._recording_person_withheld,
                restricted_claims=self.restricted_claims)
            info['quotes_public'] = verdict.quotes_public
            info['public'] = verdict.public
        for sids_of in self.speaker_sources.values():
            sids_of.sort(key=lambda s: (self.source_meta[s]['date_min'] or '9999', s))

    def _merge_survivor(self, pid: str) -> str:
        """The person whose page a merged-away ID now belongs to (its
        `merged_into` chain followed to the end); pid itself otherwise."""
        seen = {pid}
        while True:
            row = self.person_meta.get(pid)
            nxt = normalize_id(str(row['merged_into'])) if row is not None and row['merged_into'] else None
            if not nxt or nxt in seen or nxt not in self.person_meta:
                return pid
            seen.add(nxt)
            pid = nxt

    def _source_quotes(self, value, speakers: list[str]) -> list[dict]:
        """A source's `quotes:` (SPEC A.10) as {'speaker', 'text', 'anchor'},
        in the order written, keeping only quotes whose speaker is on the
        source's `speakers:` list. The words are shown as written; no tool
        reads them."""
        out: list[dict] = []
        if not isinstance(value, list):
            return out
        for q in value:
            if not isinstance(q, dict) or not isinstance(q.get('text'), str) or not q['text'].strip():
                continue
            found, _missing = self._resolve_person_refs(q.get('speaker'))
            if len(found) != 1 or found[0] not in speakers:
                continue
            anchor = q.get('anchor')
            out.append({'speaker': self._merge_survivor(found[0]), 'text': q['text'].strip(),
                        'anchor': anchor if isinstance(anchor, str) else None})
        return out

    def _resolve_person_refs(self, value) -> tuple[list[str], list[str]]:
        """(person ids found in the index, references that found nobody) for
        a people-valued field: bare ids, `[[p-…|Name]]` or `[[Name]]`."""
        found: list[str] = []
        missing: list[str] = []
        for ref in link_field_refs(value):
            pid = resolve_typed_ref(ref, self.alias_map, want='P')
            pid = normalize_id(pid) if pid else None
            if pid and pid in self.person_meta:
                if pid not in found:
                    found.append(pid)
            elif ref not in missing:
                missing.append(ref)
        return found, missing

    def _recording_person_withheld(self, pid: str) -> bool:
        """`recording_verdict`'s person test: an id the index does not hold,
        or one the shared site withholds (`_person_is_redacted`)."""
        row = self.person_meta.get(pid)
        return row is None or self._person_is_redacted(row)

    def _recording_is_public(self, sid: str) -> bool:
        """Whether this source's recordings may play on this build: always in
        the owner's linked preview and workbench, and on the shared site
        only under SPEC §19 (`_load_recordings`)."""
        return self.linked or bool(self.recordings.get(sid, {}).get('public'))

    def _ffmpeg_path(self) -> str | None:
        """ffmpeg, looked up once per build; None when it is not installed."""
        if not self._ffmpeg_looked:
            self._ffmpeg_looked = True
            self._ffmpeg = shutil.which('ffmpeg')
        return self._ffmpeg

    def _audio_dest(self, alias_path: str, sid: str) -> Path:
        """Where the shared copy of a recording goes: media/{sid}/, named like
        the web pictures (`_media_dest`, a hash and nothing a reader could
        recognise, since a recording's file name usually names who is on it)
        but keeping the recording's type."""
        norm = alias_path.replace('\\', '/')
        return self.media_dir / sid / (Path(media_file_name(norm)).stem + Path(norm).suffix.lower())

    def _remux_audio(self, src: Path, dest: Path) -> bool:
        """Make the copy of a recording the shared site plays, without the
        place and phone it was made with. The step is
        `_lib.copy_recording_without_tags`, the one `fha packet` copies
        recordings through, so the two cannot drift. False when ffmpeg
        fails; the caller then lists the file without a player."""
        return copy_recording_without_tags(src, dest, self._ffmpeg or 'ffmpeg')

    def _recording_entry(self, sid: str, f: sqlite3.Row, page_dir: Path) -> dict:
        """One recording's line in a source page's Files list.

        Shared site: a recording SPEC §19 holds back shows only
        `_RECORDING_KEPT_LABEL`, never its file name. One it allows gets a
        player on a stripped copy (`_remux_audio`) when the browser can play
        its type; without ffmpeg, or when the copy fails, it is listed as
        kept in the archive. A video is listed as before, with no player.
        Linked preview and workbench: a player on the real file."""
        # A video kept under the photos root can carry a person tag in the
        # photo catalog; one naming a living person stays home too.
        if not self._recording_is_public(sid) or (
                not self.linked and (self._is_living_tagged_photo(f['path'])
                                     or self._path_group_withheld(f['path']))):
            return {'label': _RECORDING_KEPT_LABEL, 'note': None,
                    'link_href': None, 'thumb_href': None}
        entry = self._file_entry(f['path'], f['role'], f['copy'], f['date_edtf'], page_dir)
        suffix = Path(f['path']).suffix.lower()
        if suffix not in _AUDIO_TYPES:
            return entry
        if self.linked:
            if entry.get('link_href'):
                entry.update(audio_href=entry['link_href'], audio_type=_AUDIO_TYPES[suffix])
            return entry
        try:
            resolved = resolve_path(f['path'], self.fha_config, self.archive_root)
        except Exception:   # noqa: BLE001 - _file_entry has already said why
            return entry
        if not resolved.is_file():
            return entry
        role_note = _role_note(f['role'], f['copy'], f['date_edtf'])
        if not self._ffmpeg_path():
            self._recordings_without_ffmpeg += 1
            entry['note'] = _with_role_note(
                'recording kept in the archive (install ffmpeg to share recordings on the site)',
                role_note)
            return entry
        dest = self._audio_dest(f['path'], normalize_id(sid))
        if not self._remux_audio(resolved, dest):
            self.messages.append(
                f'WARNING: could not make a shareable copy of the recording {f["path"]} '
                '(ffmpeg could not read it); the site lists it as kept in the archive.')
            entry['note'] = _with_role_note('recording kept in the archive', role_note)
            return entry
        entry.update(audio_href=_rel_href(dest, page_dir), audio_type=_AUDIO_TYPES[suffix],
                     note=role_note)
        return entry

    def _recording_for_anchor(self, label: str | None, recordings: list[dict]) -> dict | None:
        """Which of a source's recordings (all of them, in `files:` order) a
        claim's anchor time is in, or None when that cannot be told for sure.

        One recording on the source: that one. Otherwise the anchor's label
        ("cars-whisper") must name exactly one: its words `whisper`, `app`
        and `transcript` are dropped, and what is left must end the
        recording's file name (less its s-id and an `-audio`/`-recording`
        role) or the name it had before processing. Anything else gets no
        link, rather than a link to the wrong minute of the wrong tape."""
        if len(recordings) == 1:
            return recordings[0]
        if not label:
            return None
        noise = {'whisper', 'app', 'transcript', ''}
        words = re.split(r'[-_\s]+', label.lower())
        while words and words[0] in noise:
            words.pop(0)
        while words and words[-1] in noise:
            words.pop()
        key = '-'.join(words)
        if not key:
            return None

        def names(r: dict) -> list[str]:
            stem = Path(r['path']).stem.lower()
            stem = re.sub(r'_s-[0-9a-z]+$', '', stem)
            stem = re.sub(r'-(audio|recording)$', '', stem)
            out = [stem]
            if r.get('original_filename'):
                out.append(Path(str(r['original_filename'])).stem.lower())
            return out

        hits = [r for r in recordings
                if any(n == key or n.endswith('-' + key) for n in names(r))]
        return hits[0] if len(hits) == 1 else None

    def _play_link(self, anchor: str | None, recordings: list[dict]) -> dict | None:
        """A "play from 14:32" link for a claim whose anchor gives a time in a
        recording that plays on this page; None otherwise."""
        parsed = anchor_seconds(anchor)
        if parsed is None:
            return None
        label, seconds = parsed
        rec = self._recording_for_anchor(label, recordings)
        if rec is None or not rec['entry'].get('audio_id'):
            return None
        h, rest = divmod(seconds, 3600)
        m, s = divmod(rest, 60)
        shown = f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'
        return {'href': rec['entry']['audio_href'], 'audio_id': rec['entry']['audio_id'],
                'seconds': seconds, 'label': shown}

    def _load_open_questions(self) -> None:
        """Index every OPEN '## Q:' block by the person id(s) its `refs:`
        names, so build_person_page can look a person's questions up by pid
        instead of re-scanning the whole log per page (issue #117).

        `_lib.parse_questions` reads both notes/questions.md AND every
        person's own research-file `## Open Questions` section - the same
        parser `fha report` reads, so the two tools never disagree about
        what a person's open questions are. That scope answers a design
        question the issue leaves open: a question logged in Person B's
        research file that also `refs:` Person A DOES surface on Person A's
        page, not just on Person B's - inherited for free from the shared
        parser's existing reach, not a new decision made here.

        Only 'open' questions are indexed - an answered or closed '## Q:'
        is settled research, not a live pointer a page should keep raising.
        A widely-referenced question naming several people legitimately
        appears on several pages; that is not a duplication bug.

        Called only when self.linked (see build_person_page): a '## Q:'
        block carries no `restricted:` field of its own yet, and its
        `context:` can legitimately hold sensitive detail about a living
        third party that nothing here has vetted - but `--linked` is
        already this codebase's boundary for exactly that kind of
        real-but-unvetted content (the same one `drop_private=not
        self.linked` and `_person_is_redacted` rely on), so this stays off
        the standalone/public build only, not off every unredacted one.

        ONE exception to that "unredacted" bargain: a question block whose
        HOME file is a `restricted: by-request` person's own research
        companion is excluded here entirely - never filed under any pid,
        including that person's own. `by-request` is SPEC §19's one
        no-override restriction ("honored by every export path with no
        opt-in"), stronger than the plain `restricted`/`living` gates every
        other check in this class relaxes under `--linked` (that relaxation
        is a deliberate, tested design - `UnreadableRecordPrivacyTests.
        test_linked_mode_is_unchanged` pins it for a person's own
        name/vitals/bio - not something this fix reopens). What is new and
        NOT covered by that precedent: a `## Q:` block is not the
        by-request person's own record content, it is private research
        ABOUT them, and `refs:` can fan it out onto a DIFFERENT,
        unrestricted relative's page who never asked for any of
        `--linked`'s reduced redaction. See `_question_origin_is_by_request`.

        THE OTHER DIRECTION of that same exception (adversarial review of
        #117): the origin check above only ever asks about the HOME file's
        own owner - it says nothing about a question that is homed in an
        ordinary, unrestricted person's research file but also `refs:` a
        DIFFERENT person who herself asked to be left out. Every ref is
        therefore checked via `_person_is_by_request` right below, in
        addition to (not instead of) the origin check above - but the
        whole BLOCK is what gets withheld when any one of them fails that
        check, not just that one ref's own page (PR #179 post-merge review,
        finding 1, P1 - this was a real leak: a question `refs:`-ing BOTH a
        by-request person and an unrestricted one used to skip only the
        by-request person's OWN listing while still filing the identical,
        unredacted block under the unrestricted person's page - the by-
        request person's private research, named right there in the same
        block, published in full on a relative's page who never asked for
        any of it). A `## Q:` block is one indivisible unit of private
        research; `refs:` says who it is ABOUT, not how to split it apart,
        so one by-request name anywhere in that list makes the whole block
        unpublishable everywhere `--linked` would otherwise have shown it -
        including on the unrestricted ref's own page.

        Also guards the read itself: a research file (or notes/questions.md)
        saved in a non-UTF-8 encoding used to raise `UnicodeDecodeError`
        straight out of `_lib.parse_questions` and take the whole `fha site
        --linked` build down with it (that function only caught `OSError`).
        `on_decode_error` turns that into a per-file skip-and-warn instead -
        every other file's questions still index normally.
        """
        undecodable: list[Path] = []
        for _key, info in sorted(
                parse_questions(self.archive_root, on_decode_error=undecodable.append).items()):
            if question_state(info['status']) != 'open':
                continue
            if self._question_origin_is_by_request(info):
                continue
            # dict.fromkeys(): a `refs:` list naming the same person twice (a
            # plausible copy-paste slip, e.g. `refs: [P-x, P-x]`) must not
            # double-file the question onto that one person's own list,
            # which would render it twice on their page - a real
            # duplication bug, unlike the same question legitimately
            # appearing on SEVERAL people's pages. Order-preserving (unlike
            # the plain `set()` this used to be) so the per-ref check right
            # below runs in the SAME stable order on every process/Python
            # version - see that check's own comment (PR #193 post-merge
            # review, finding 4).
            refs = list(dict.fromkeys(r for r in info['refs'] if r.startswith('p-')))
            # Per-ref check (adversarial review of #117, see this method's
            # docstring): the origin check above only ever covers the HOME
            # file's own owner - a question homed in an unrestricted
            # person's file can still name a DIFFERENT, by-request person
            # here. PR #179 post-merge review, finding 1 (P1, privacy leak):
            # this must gate the WHOLE block, not just that one ref's own
            # listing - a mixed `refs:` list naming both a by-request person
            # and an unrestricted one used to still file the identical,
            # unredacted block under the unrestricted person's page. One
            # by-request name anywhere in the list withholds the block from
            # EVERY page it would otherwise have appeared on, including the
            # unrestricted refs' own pages - never filed under any pid.
            #
            # PR #193 post-merge review, finding 4 (P2): this used to be
            # `any(_person_is_by_request(...) for ref in refs)` over the
            # (formerly unordered) `refs` set - `any()` short-circuits on
            # the FIRST true verdict, so a question with TWO distinct
            # problem refs (say, one genuinely by-request and a separate one
            # that is simply missing/unreadable from the index) only ever
            # got the first one checked - and warned about - whichever the
            # set happened to yield first, which is not guaranteed stable
            # across processes. The other real problem went unchecked and
            # unwarned. Evaluating every ref up front, in the now-stable
            # `refs` order, means every distinct problem among a question's
            # refs is checked (and, via `_person_is_by_request`'s own
            # per-pid memoization, warned about) exactly once - not
            # whichever one iteration happened to reach first.
            blocked = [self._person_is_by_request(normalize_id(ref), question_origin=info.get('file'))
                       for ref in refs]
            if any(blocked):
                continue
            for ref in refs:
                self.person_questions.setdefault(ref, []).append(info)
        for path in undecodable:
            try:
                rel = path.relative_to(self.archive_root).as_posix()
            except ValueError:
                rel = path.as_posix()
            self.messages.append(
                f"WARNING: could not read {rel} (this file isn't saved as "
                "UTF-8 text - a Windows editor's default encoding, often "
                "cp1252, is the usual cause); its open questions are "
                'omitted from this build - every other page is unaffected. '
                'Open it and save it again choosing UTF-8, then run `fha '
                'site` again.'
            )

    def _question_origin_is_by_request(self, info: dict) -> bool:
        """True when `info`'s home file is a person's own research companion
        and that person's OWN profile carries `restricted: by-request`.

        `notes/questions.md` names no single person - it is never filtered
        here, only a research-file-homed question is. The origin pid is
        normally read straight off the companion's filename (SPEC §13:
        `{surname}__{given}[_research]_{P-id}.md` - the trailing id is
        unambiguous even when the kind slot itself is, `parse_filename`'s own
        `kind_ambiguous` case), not off `self.restricted_persons`: that set
        is filled by `_load_restriction_markers`, which `prepare()` never
        calls when `self.linked` - and `_load_open_questions` runs precisely
        when `self.linked` - so it is always empty here. Cross-checked
        against the file's own frontmatter `id:` by
        `_origin_frontmatter_id_mismatches` (adversarial review of #117) -
        see that method for why trusting the filename alone is not enough on
        its own when the two disagree.

        A filename with NO parseable P-id at all - `parse_filename` returns
        None, or a type other than 'P' - used to be read as "not a person
        research file, nothing to check" (PR #179 post-merge review, finding
        2, P1, privacy leak). That reasoning does not hold: `info` exists
        ONLY because `_lib.parse_questions` already decided, by CONTENT, that
        this file is a genuine person research companion (its own
        `is_person_file_kind(path, 'research', meta)` check, run before
        `info` was ever built) - and `is_person_file_kind`'s own docstring
        names exactly this shape as a real, legitimate state: a mid-
        graduation companion named before its id was minted
        (`smith__anne_research.md`, no trailing `_P-…` yet), whose real
        identity lives in its OWN frontmatter `id:` instead. Treating a
        missing filename id as proof of "no owner to check" let a by-request
        person's questions publish through this one specific filename shape.
        Falls back to `_origin_id_from_frontmatter_is_by_request`, which
        reads that frontmatter `id:` directly and fails CLOSED if even that
        cannot be resolved - the filename-mismatch case above already
        establishes that frontmatter-over-filename trust is this function's
        own model for exactly this kind of disagreement.

        This only ever gates the ORIGIN (home) file - the by-request check
        that matters for a specific `refs:` target is a separate, per-pid
        check `_load_open_questions` applies to each ref individually (see
        its own comment): a question homed in an unrestricted person's file
        can still `refs:` a DIFFERENT, by-request person, and this method
        alone would never catch that - it only ever asks about the file's
        own owner.
        """
        file_rel = info.get('file') or ''
        if file_rel == 'notes/questions.md':
            return False
        parsed = parse_filename(Path(file_rel))
        if parsed is None or parsed.get('id_type') != 'P':
            # No parseable P-id in the filename - NOT proof this file has no
            # owner to check (see docstring above): fall back to its own
            # frontmatter `id:` rather than waving the file through.
            return self._origin_id_from_frontmatter_is_by_request(file_rel)
        pid = normalize_id(parsed['id_str'])
        if pid not in self._by_request_origin_cache:
            self._by_request_origin_cache[pid] = (
                self._person_is_by_request(pid, question_origin=file_rel, is_origin=True)
                or self._origin_frontmatter_id_mismatches(file_rel, pid)
            )
        return self._by_request_origin_cache[pid]

    def _origin_id_from_frontmatter_is_by_request(self, file_rel: str) -> bool:
        """Fallback for `_question_origin_is_by_request` when `file_rel`'s
        FILENAME carries no parseable P-id (PR #179 post-merge review,
        finding 2, P1) - a mid-graduation research companion named before
        its id was minted (`smith__anne_research.md`), which `_lib.
        parse_questions` already verified is a genuine person research file
        by its CONTENT before this was ever called, so a missing filename id
        is not license to skip the check - only a reason to read the owner
        somewhere else.

        Reads `file_rel`'s own frontmatter `id:` directly, the same field
        `_origin_frontmatter_id_mismatches` already trusts over a
        disagreeing filename for the mismatch case - this is that same
        frontmatter-over-filename trust with no filename id to disagree
        with in the first place. Fails CLOSED (withheld) the same way every
        other "can't verify" case in this class does: an unreadable file, or
        one whose frontmatter carries no usable person id either, is treated
        as though it belonged to someone who asked to be left out, rather
        than published on a guess.

        Memoized by `file_rel` in `self._by_request_origin_file_cache` (PR
        #193 post-merge review, finding 3, P2/perf): unlike the filename-ID
        path in `_question_origin_is_by_request` right above, which can key
        its cache by pid straight from the filename, this fallback has no
        pid to key anything by UNTIL AFTER it has already paid the cost the
        cache exists to avoid - reading and parsing `file_rel` to learn its
        frontmatter `id:`. Without this, a mid-graduation companion with
        many open questions re-read and re-parsed that same file, and
        repeated the same malformed/missing-id warning, once per question
        rather than once per build.
        """
        if file_rel in self._by_request_origin_file_cache:
            return self._by_request_origin_file_cache[file_rel]
        try:
            rec = read_record(self.archive_root / file_rel, on_decode_error=_ignore_decode_error)
            trouble = rec['parse_errors'][0][1] if rec['parse_errors'] else None
        except Exception as e:   # noqa: BLE001 - any failure is the same failure here
            rec, trouble = None, str(e)
        if trouble is not None or (rec is not None and rec.get('undecodable')):
            # PR #193 post-merge review, finding 1 (P2): this used to say
            # only "could not read ... - withheld", discarding the actual
            # parse-error text and leaving no concrete next step - correct
            # to fail closed, useless for telling the owner what to fix. Name
            # the real cause and a repair path that fits it: `fha lint`
            # already knows how to point at a YAML problem; an encoding
            # problem (`_ignore_decode_error` reports those as `undecodable`
            # with no `trouble` text of their own) needs a plain re-save
            # instead.
            #
            # Round 4 followup, finding 3 (P2): naming the real cause used to
            # mean interpolating `trouble` VERBATIM - PyYAML's own multi-line
            # scanner/parser diagnostic, or a raw OS `[Errno ...]` string,
            # dropped straight into this one WARNING line. `_plain_record_
            # read_trouble` keeps naming WHICH kind of problem this is (a
            # formatting problem inside the file vs. the file being
            # unreachable) without repeating either's raw words - see its
            # own docstring.
            detail = (
                _plain_record_read_trouble(rec, trouble) if trouble is not None
                else "the file isn't saved as UTF-8 text - a Windows editor's "
                     "default encoding, often cp1252, is the usual cause"
            )
            self.messages.append(
                f'WARNING: could not read {file_rel} to identify whose research '
                "companion it is (its filename carries no parseable person id): "
                f'{detail}. Its open questions are withheld rather than shown '
                "without being able to check. Run `fha lint` to see the exact "
                "problem, or open the file, check its YAML frontmatter (or "
                "re-save it as UTF-8), and run `fha site` again."
            )
            self._by_request_origin_file_cache[file_rel] = True
            return True
        id_raw = rec['meta'].get('id')
        pid = normalize_id(str(id_raw or ''))
        if not pid:
            # PR #193 post-merge review, round 3, finding 2 (P2): this is a
            # supported, real state (a hand-authored research file whose
            # filename never carried an id and whose frontmatter never got
            # one minted either) with an existing repair - the message used
            # to stop at naming the problem, leaving the owner with no way
            # to make her withheld questions reappear.
            #
            # Round 4 followup, finding 1 (P2): that repair used to be `fha
            # lint --fix-ids`, which is the WRONG command for this state -
            # it MINTS A BRAND-NEW P-id and renames only THIS file, which
            # does not reconnect the companion to its actual owner (no
            # profile exists under the new id either, so the very next `fha
            # site` build shows this same missing-profile warning again,
            # just under a fresh, still-orphaned id). `_lib.parse_questions`
            # already established this file is a genuine companion by its
            # CONTENT (see this method's own docstring) - its owner already
            # has a profile somewhere else in the archive; the fix is to
            # give this file THAT PERSON'S EXISTING id, not to mint a new
            # one. No tool performs that association automatically today,
            # so the advice is the manual SPEC §13/§16 steps that do it.
            self.messages.append(
                f'WARNING: {file_rel} carries no parseable person id in its '
                "filename OR its own frontmatter `id:` - there is no way to "
                'tell whether it belongs to a person who asked to be left out '
                '(restricted: by-request); its open questions are withheld '
                'rather than shown without being able to check. This is a '
                "research companion for someone who already has a profile "
                "elsewhere in the archive (SPEC §16) - find that person's "
                "EXISTING P-id (`fha find` or their profile file), put it in "
                "this file's `id:` line, and rename the file to match SPEC "
                '§13\'s {surname}__{given}_research_{P-id}.md grammar. `fha '
                'lint --fix-ids` would MINT A NEW id instead and leave this '
                'file still disconnected from its real owner - it does not '
                'complete this repair. Then run `fha site` again.'
            )
            self._by_request_origin_file_cache[file_rel] = True
            return True
        if not (is_valid_id(pid) and id_type_of(pid) == 'P'):
            # Round 4 followup, finding 2 (P2): a MALFORMED id value (`id:
            # P-abc` - fails the archive's real id grammar) used to pass
            # this check on a bare `pid.startswith('p-')` prefix test, then
            # get read as though it were a genuine, resolvable person id -
            # routing straight to `_person_is_by_request`, which (finding no
            # profile for a value that was never a real id) told the owner
            # to "restore or create a profile for P-abc". There is no
            # P-abc to restore; the real id: value itself is what needs
            # fixing, so this now validates with the archive's authoritative
            # id checker (`is_valid_id`/`id_type_of`, AGENTS.md's "IDs"
            # format entry) instead of a prefix guess, and routes to the
            # correction `fha lint` already knows how to make (E002).
            self.messages.append(
                f"WARNING: {file_rel}'s own frontmatter `id:` "
                f'({id_raw!r}) is not a valid person id - there is no way '
                'to tell whether it belongs to a person who asked to be '
                'left out (restricted: by-request); its open questions are '
                'withheld rather than shown without being able to check. '
                'Run `fha lint` (E002: malformed id) to see the problem, '
                "fix the id: value (or remove it so the file reads as "
                "id-less), and run `fha site` again."
            )
            self._by_request_origin_file_cache[file_rel] = True
            return True
        verdict = self._person_is_by_request(pid, question_origin=file_rel, is_origin=True)
        self._by_request_origin_file_cache[file_rel] = verdict
        return verdict

    def _origin_frontmatter_id_mismatches(self, file_rel: str, filename_pid: str) -> bool:
        """True when `file_rel`'s own frontmatter `id:` disagrees with (or
        cannot be read against) the P-id its FILENAME claims - defense in
        depth for `_question_origin_is_by_request` (adversarial review of
        #117).

        A research companion's filename and its own `id:` field are SUPPOSED
        to always agree (`archive-template/people/_TEMPLATE.research.md`:
        "the person's code, same as on their profile") - SPEC §13's self-
        identifying-filename invariant, and `fha lint`'s E003 already flags
        a mismatch as an archive-level error the owner is expected to fix.
        But while that inconsistency sits unresolved (a hand-rename or a
        copied file, `id:` and filename edited independently), trusting the
        filename alone to answer "does this by-request check apply to the
        right person" means a mismatched file can no longer be told apart
        from an ordinary one by name alone - the wrong person's by-request
        status governs the real one's private research. Fails CLOSED the
        same way `_person_is_by_request` already does for its own other
        "can't verify" cases (unreadable, undecodable, no profile), rather
        than trusting either signal on its own when they disagree.
        """
        try:
            rec = read_record(self.archive_root / file_rel, on_decode_error=_ignore_decode_error)
            trouble = rec['parse_errors'][0][1] if rec['parse_errors'] else None
        except Exception as e:   # noqa: BLE001 - any failure is the same failure here
            rec, trouble = None, str(e)
        if trouble is not None or (rec is not None and rec.get('undecodable')):
            self.messages.append(
                f'WARNING: could not read {file_rel} to confirm it really belongs to '
                f"{fmt_id_display(filename_pid)} (its filename) before publishing its "
                'open questions - withheld rather than shown without being able to check.'
            )
            return True
        frontmatter_id = normalize_id(str(rec['meta'].get('id') or ''))
        if frontmatter_id != filename_pid:
            self.messages.append(
                f"WARNING: {file_rel}'s filename names {fmt_id_display(filename_pid)} but "
                f"its own `id:` says "
                f"{fmt_id_display(frontmatter_id) if frontmatter_id else '(none)'} - "
                "`fha lint`'s E003 flags this mismatch; its open questions are withheld "
                'rather than shown under whichever person turns out to be wrong. Fix the '
                'mismatch (see `fha lint`) and run `fha site` again.'
            )
            return True
        return False

    def _person_is_by_request(self, pid: str, *, question_origin: str | None = None,
                               is_origin: bool = False) -> bool:
        """Read one person's OWN profile record and say whether it carries
        `restricted: by-request` - independent of `self.linked` and of
        `self.restricted_persons` (see `_question_origin_is_by_request`).

        Fails CLOSED like `_load_restriction_markers` does for the exact same
        reason (see its docstring): a pid this build cannot resolve to a
        readable profile - no person row, no path, an unreadable or
        undecodable file - is treated as if it HAD asked to be left out
        rather than shown without being able to check, because a missing
        marker reads exactly like a person who never asked. Each failure is
        still reported by name, never silent.

        Memoized per pid in `self._by_request_person_cache` (PR #179 post-
        merge review, finding 4, P2/perf): this is called once per `refs:`
        entry on every open question, in addition to once per research
        companion at its own origin check - an archive with hundreds of
        questions all naming one central, heavily-connected ancestor used to
        re-read and re-parse that SAME profile record hundreds of times over
        one build, and re-append the SAME "unreadable" warning just as many
        times if that profile happened to be broken. Caching the verdict by
        pid - shared across both the origin check and every per-ref check,
        since both are ultimately asking the same "does this person's own
        profile say by-request" question - means the read happens once and
        any warning is appended once, no matter how many questions or refs
        name that person.

        `question_origin` is the relative path of the file that led to THIS
        call - a research companion's own filename (the origin check) or the
        file a `refs:` entry was found in (a per-ref check) - used to phrase
        both warnings below with the question's actual source.

        `is_origin` tells the two callers apart (PR #193 post-merge review,
        finding 2, P2): `_question_origin_is_by_request` and `_origin_id_
        from_frontmatter_is_by_request` both pass True because `pid` there
        IS `question_origin`'s own claimed owner - the file's identity, not
        something it merely mentions. `_load_open_questions`'s per-ref loop
        leaves it False because there `pid` is one name out of that file's
        `refs:` list, a claim ABOUT someone else. The "no readable profile at
        all" branch just below used to give every caller the SAME advice -
        "check `refs:` for a typo'd P-id, or run `fha index`" - which is
        right for the ref-list case but actively misleading for the origin
        case: `pid` there did not come from any `refs:` list, so editing one
        fixes nothing. The real problem for `is_origin=True` is "the profile
        this research file claims as its own owner does not exist (or is
        gone)" - a missing/broken PROFILE, and the fix is to restore or
        create that profile record, not to touch `refs:` at all. Because the
        verdict is memoized, only the FIRST caller for a given pid decides
        the warning's exact wording; every caller is reporting the same
        underlying problem (pid does not resolve to a readable profile), so
        that is an acceptable trade for not re-reading a broken file, and
        re-warning about it, over and over.
        """
        if pid in self._by_request_person_cache:
            no_profile, verdict = self._by_request_person_cache[pid]
            if no_profile:
                self._warn_by_request_no_profile(pid, question_origin, is_origin)
            return verdict
        row = self.person_meta.get(pid)
        if row is None or not row['path']:
            self._by_request_person_cache[pid] = (True, True)
            self._warn_by_request_no_profile(pid, question_origin, is_origin)
            return True
        marker, trouble = read_restriction_marker(self.archive_root / row['path'])
        if trouble is not None:
            # Unlike the "no profile at all" branch above, this message
            # never mentions refs:/origin - the profile DOES exist, it just
            # can't be read - so the same wording is correct for every
            # caller regardless of is_origin; one warning per pid (not per
            # (pid, is_origin)) is still the right amount, not a regression.
            name = row['name'] or fmt_id_display(pid)
            self.messages.append(
                f'WARNING: could not read {row["path"]} to check whether '
                f'{name} asked to be left out (restricted: by-request) before '
                "publishing their open questions - withheld rather than shown "
                'without being able to check. Fix or restore that file and '
                'run `fha site` again.'
            )
            self._by_request_person_cache[pid] = (False, True)
            return True
        # Raw (uncoerced) value: YAML `true` is True here, never 'by-request'.
        verdict = _restricted_type(marker) == 'by-request'
        self._by_request_person_cache[pid] = (False, verdict)
        return verdict

    def _warn_by_request_no_profile(
        self, pid: str, question_origin: str | None, is_origin: bool,
    ) -> None:
        """The "no readable profile record exists for this pid" warning,
        phrased for whichever of the two distinct calling contexts asked
        (PR #193 post-merge review, round 3, finding 1) - emitted at most
        once per `(pid, is_origin)` pair, never per pid alone: a pid can
        legitimately be BOTH some question's `refs:` target (needing "fix
        refs:" advice) AND a different research file's own claimed owner
        (needing "restore the profile" advice) in the same build, and each
        context deserves its own correct guidance, not whichever one
        happened to ask first."""
        warn_key = (pid, is_origin)
        if warn_key in self._by_request_no_profile_warned:
            return
        self._by_request_no_profile_warned.add(warn_key)
        origin_desc = question_origin or 'the open-questions log'
        if is_origin:
            self.messages.append(
                f'WARNING: {origin_desc} is a research companion for '
                f'{fmt_id_display(pid)}, but no readable profile record exists '
                f"for that id - it is being treated as though that person had "
                "asked to be left out (restricted: by-request), so its open "
                "questions are withheld rather than shown without being able "
                f"to check. Restore or create the profile record for "
                f"{fmt_id_display(pid)} that this research file belongs to, "
                "or run `fha index` in case the person's id changed and the "
                "index is just stale."
            )
        else:
            self.messages.append(
                f'WARNING: {fmt_id_display(pid)} is referenced by an open question in '
                f'{origin_desc}, but no readable profile record exists for that id - '
                "it is being treated as if that person had asked to be left out "
                "(restricted: by-request), so the question is withheld rather than "
                f"shown without being able to check. Check {origin_desc} for a "
                "typo'd P-id in its `refs:` list, or run `fha index` in case "
                f"{fmt_id_display(pid)} used to exist and the index is just stale."
            )

    def _open_photos(self) -> None:
        """Open the photo index once if it is fresh, for the person photo strips.

        The freshness check (`photoindex_status`) walks the whole photos root,
        so it must run once per build - never once per person. An absent, stale,
        or unreadable photo index simply leaves `self.photos_conn` None and the
        photo strip is omitted (it is enrichment, never a build blocker).

        The status is kept on `self.photos_status` because one thing reading
        this catalog is NOT enrichment: the living-person photo gate. It fails
        open, so the build warns once and names which of these states stopped it
        (`_warn_living_photo_check_unavailable`). A stale catalog is the one
        state that still answers that gate, through `self.photos_gate_conn`:
        it knows every tag it held at the last scan, so the gate uses it and the
        warning narrows to the tags added since.
        """
        status, _lag = photoindex_status(self.archive_root, self.fha_config)
        self.photos_status = status
        if status == 'stale':
            # Out of date is not unknown: the tags it holds were true at the
            # last scan, so the living-person gate still asks it. Only a tag
            # added since then goes unseen, and the build's warning says so.
            try:
                conn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
                conn.row_factory = sqlite3.Row
                self.photos_gate_conn = conn
            except sqlite3.DatabaseError:
                self.photos_gate_conn = None
            return
        if status != 'fresh':
            return
        try:
            conn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
            conn.row_factory = sqlite3.Row
            self.photos_conn = conn
        except sqlite3.DatabaseError:
            self.photos_conn = None
            self.photos_status = 'unreadable'

    def close(self) -> None:
        """Close any auxiliary connection this build opened (the index
        connection itself is owned and closed by run_site), and stop any
        picture workers it started (`_close_pictures`)."""
        self._close_pictures()
        if self.photos_conn is not None:
            self.photos_conn.close()
            self.photos_conn = None
        if self.photos_gate_conn is not None:
            self.photos_gate_conn.close()
            self.photos_gate_conn = None

    def _source_is_redacted(self, row: sqlite3.Row) -> bool:
        """A source is withheld from a standalone snapshot when restricted, DNA,
        or explicitly `rights.publication_ok: false` (TOOLING §12 / SPEC §21).
        `COALESCE(publication_ok, 1) = 0` is the codebase-wide predicate (gedcom,
        wikitree): absent → publishable, explicit false → withheld. A free-text
        restricted type (`restricted: by-request`) the index stored as 0 is
        caught via the `restricted_sources` set read from the record files."""
        if (row['restricted'] or 0):
            return True
        if row['id'] in self.restricted_sources:
            return True
        if (row['source_type'] or '') == 'dna':
            return True
        pub = row['publication_ok']
        return pub is not None and int(pub) == 0

    def _source_hard_restricted(self, sid: str | None) -> bool:
        """A source that is *intentionally* private - restricted / DNA / by-request
        / publication_ok:false - as opposed to one merely withheld from the
        snapshot because it names a living person. Hard-restricted material stays
        hidden; a merely-withheld source's facts about the deceased may still show,
        with the citation redacted (only living people are redacted outright)."""
        if not sid:
            return False
        # A source named as evidence for a `restricted: by-request` person is
        # also intentionally private - publishing its facts (even with the
        # citation redacted) would leak the deceased person's material.
        if sid in self.restricted_person_sources:
            return True
        row = self.source_meta.get(sid)
        return row is not None and self._source_is_redacted(row)

    def _person_is_redacted(self, row: sqlite3.Row) -> bool:
        """A person is redacted from standalone output when living/unknown
        (AGENTS.md; `unknown` is treated as living) or `restricted` (any value,
        SPEC §21 - a restricted person, like a living one, gets no page and is
        rendered as a redaction label).

        A merged duplicate is the person it was merged into. `fha confirm
        merge` leaves the old record behind as a tombstone that still says
        whatever it said before (often `living: false`, from a tree imported
        before anyone knew the two were one person), with `merged_into:`
        naming the survivor. A photo tagged with the old id - and every
        export reads old ids, since tags in photo files are never rewritten -
        must be held to the survivor's status, or a living person's photos
        publish under their duplicate's name (#236 audit). So the whole
        `merged_into` chain is checked, and the person is redacted if anyone
        on it is. Every redaction decision in this file comes through here,
        so the photo gates (`_is_living_tagged_photo`, `_photo_is_public`,
        the photo strips) and every name and link follow it the same way."""
        chain = self._merge_chain(row)
        if any(self._person_row_is_redacted(r) for r in chain):
            return True
        # And the other way (#304 review): the index hands every record
        # merged INTO the survivor its claims, so a tombstone that says
        # `living: true` keeps the survivor out too (`living_carried_to_survivors`).
        survivor = merge_survivor(chain)
        if survivor is None:
            return False
        if self._living_carried is None:
            self._living_carried = set(living_carried_to_survivors(self.conn))
        return survivor['id'] in self._living_carried

    def _person_row_is_redacted(self, row: sqlite3.Row) -> bool:
        """The redaction rule for one record on its own, merges not followed."""
        if row['id'] in self.restricted_persons:
            return True
        return (row['living'] or '') in ('true', 'unknown')

    def _merge_chain(self, row: sqlite3.Row) -> list:
        """`row`, then each record it was merged into in turn, to the survivor
        (`_lib.merge_chain`, the rule packet and wikitree share).

        A chain that loops back on itself, or names an id the index does not
        hold, ends in a stand-in that reads as `living: unknown`: there is no
        survivor anyone can read, and an unknown person is treated as living,
        so the snapshot keeps them out rather than guessing (#237)."""
        return merge_chain(row, self.person_meta.get)

    def _shown_row(self, row: sqlite3.Row) -> sqlite3.Row:
        """The record whose name, page and restricted names an id shows.

        For a merged duplicate's old id that is the survivor at the end of
        its chain (`_lib.merge_survivor`): the tombstone's own `name:` may be
        a former name the survivor marked restricted (SPEC §18), and its page,
        if it has one, is a redirect, not a life (#237). A broken chain has no
        survivor; the row itself is returned, and redaction has already kept
        that person out of a shared build."""
        return merge_survivor(self._merge_chain(row)) or row

    def _warn_carried_living(self) -> None:
        """Say which deceased people this build kept out because a record
        merged into them says `living: true`, and which line releases them.

        A dead ancestor shown as "Living Person" for no visible reason is a
        dead end (the same reasoning as `_warn_broken_merge_chains`); the
        tools refuse to edit a merged record, so the message names the file."""
        for sid_ in sorted(living_carried_to_survivors(self.conn)):
            row = self.person_meta.get(sid_)
            if row is None or self._person_row_is_redacted(row):
                continue   # withheld on his own account; nothing to explain
            self.messages.append('WARNING: ' + carried_living_message(
                self.conn, sid_, f'this site shows them as "{_LIVING_LABEL}" with no page'))

    def _warn_broken_merge_chains(self) -> None:
        """Say which people this build kept out because their merge record is
        broken, and how to fix it.

        A deceased ancestor shown as "Living Person" for no visible reason is
        a dead end for the owner. A `merged_into:` line that loops back or
        names a person who is not in the index is why; the warning names the
        record to fix: the last real record on the chain, whose own
        `merged_into:` is the broken one (not always the person's own file,
        when the break is further along)."""
        for pid, row in sorted(self.person_meta.items()):
            chain = self._merge_chain(row)
            end = chain[-1]
            broken = end.get('broken') if isinstance(end, dict) else None
            if not broken:
                continue
            culprit = chain[-2]
            why = ('its chain of merges loops back on itself' if broken == 'loop'
                   else f'no person {fmt_id_display(end["id"])} is in the index')
            self.messages.append(
                f'WARNING: {row["name"] or fmt_id_display(pid)} ({fmt_id_display(pid)}) '
                f'is recorded as merged into another person, but {why}, so there is '
                f'no way to tell who they really are. They are kept out of this site '
                f'the way a living person is. Fix the `merged_into:` line in '
                f'{culprit["path"] or "their record"}, then run `fha index` and '
                f'`fha site` again.'
            )

    def _name_is_sensitive(self, key: str) -> bool:
        """True when a lowercased, wrapper-stripped name-link key must not be
        rendered verbatim on the standalone site: it resolves (ambiguously) to a
        living/restricted person, or it is a restricted variant (deadname) of
        some person. The clash-aware alias_map drops such names, so without this
        check render_token would fall through and publish the literal name."""
        for cid in self._alias_candidates.get(key, ()):  # type: ignore[union-attr]
            meta = self.person_meta.get(cid)
            if meta is not None and self._person_is_redacted(meta):
                return True
        # A copy with two spaces or a separate accent mark is the same name.
        key = same_name_key(key)
        return any(key in values for values in self.restricted_names.values())

    # - token rendering -

    def render_token(self, token: str, page_dir: Path, in_display: str | None = None) -> str:
        """Render one citation token to HTML, relative to the page being built.

        `token` is an ID *or* a human name/stem; a name/stem is resolved through
        the alias map first. `in_display` is the text a human wrote inside the
        token (`[[P-id|Margaret Cole]]`) and is preferred over the resolved
        record name - EXCEPT for a redacted living person, where neither the name
        nor the in-token display is ever emitted.

        P-id → link to the person page when one exists; "Living Person" when the
        person is redacted under standalone; otherwise the plain (escaped) name.
        S-id → link to the source page, or "Restricted - not included…" when
        withheld. L-id → link to the place page; on a shared build a restricted
        place reads as its nearest public parent, or as nothing (SPEC §15).
        A dangling *ID* token renders highlighted - `<mark>[X-xxxx]</mark>` (TOOLING
        §12; already a lint error). An unresolved *name/stem* link is
        an ordinary Obsidian note-link, not a citation, and renders as plain text.
        """
        pid = normalize_id(token)
        kind = id_type_of(pid)
        if kind is None:
            # A name/stem wikilink target - resolve through the alias map.
            resolved = self.alias_map.get(strip_link_wrapper(token).lower())
            if not resolved:
                # [[Zoë  Quenby]] typed with two spaces, or with its accent as a
                # separate mark, still links to the person whose private name it
                # is (shown by their public name), not "Living Person". The
                # private names sit in alias_map as `same_name_key` gives them.
                key = same_name_key(strip_link_wrapper(token))
                if any(key in values for values in self.restricted_names.values()):
                    resolved = self.alias_map.get(key)
            if resolved:
                pid, kind = resolved, id_type_of(resolved)
            else:
                # Inert Obsidian link, not a broken citation → plain text.
                # Exception: in standalone mode fail closed rather than leak a
                # name when we can't be sure it's inert - the aliases table is
                # absent (stale index), OR the target/display is an ambiguous
                # name that clashes onto a living/restricted person or is a
                # restricted variant (deadname). Those are dropped from
                # alias_map, so they land here unresolved (SPEC §21).
                if not self.linked and (
                        not self._alias_table_ok
                        or self._name_is_sensitive(strip_link_wrapper(token).lower())
                        or (in_display
                            and self._name_is_sensitive(in_display.strip().lower()))):
                    return f'<span class="redacted">{_LIVING_LABEL}</span>'
                return _escape(in_display or token)

        display = fmt_id_display(pid)
        in_display = (in_display or '').strip() or None

        if kind == 'P' and pid in self.person_meta:
            row = self.person_meta[pid]
            if not self.linked and self._person_is_redacted(row):
                return f'<span class="redacted">{_LIVING_LABEL}</span>'
            # An old merged id shows the person it was merged into: their
            # name, their page, their restricted names (#237).
            shown = self._shown_row(row)
            shown_id = shown['id']
            # A restricted name (a deadname) resolves to the person internally
            # but must never be displayed: drop an in-token display that is one of
            # this person's restricted variants, so the unrestricted display name
            # is shown instead (SPEC §18).
            restricted = (self.restricted_names.get(pid, set())
                          | self.restricted_names.get(shown_id, set()))
            if (not self.linked and in_display
                    and same_name_key(in_display) in restricted):
                in_display = None
            name = _escape(in_display or shown['name'] or display)
            if shown_id in self.person_pages:
                href = html.escape(_rel_href(self.persons_dir / _page_filename(shown_id), page_dir), quote=True)
                return f'<a href="{href}">{name}</a>'
            # A person without a page (a stub): show the name but mark it a stub
            # with a dotted underline, mirroring the tree's stub-node convention.
            # (In the workbench stubs have pages, so this branch is only reached
            # outside it - no affordance to attach.)
            return f'<span class="stub-ref">{name}</span>'
        if kind == 'S' and pid in self.source_meta:
            return self._cite_source(pid, page_dir, in_display)
        if kind == 'C':
            # A claim reference cites its backing source (never a raw claim id in
            # the reading view). An unresolvable claim simply drops out.
            sid = self._claim_source(pid)
            return self._cite_source(sid, page_dir) if sid else ''
        if kind == 'E':
            # A link to an event record (SPEC §15a, §18: a cross-link, never a
            # citation). An event this build shows links to its page, named by
            # the words typed or else its public title. One it keeps home
            # reads as the words typed, as plain text, and a bare link as
            # nothing: never its stored title (it may name someone living) and
            # never its code. Prose has already been through
            # `unlink_event_links`, which also tidies the gap; this is the same
            # rule for text that reaches a token any other way.
            view = self.event_views.get(pid)
            if in_display and id_type_of(in_display):
                # `[[stem|e-…]]` (Obsidian mode's form): a code, not words.
                in_display = None
            if view is None:
                return _escape(in_display) if in_display else ''
            href = html.escape(_rel_href(self.events_dir / _page_filename(pid), page_dir),
                               quote=True)
            return f'<a href="{href}">{_escape(in_display or view.title)}</a>'
        if kind == 'L' and pid in self.place_meta:
            shown = self._shared_place(None, pid)[1]
            if shown != pid:
                # A link to a restricted place is the tools' reference, so a
                # shared build names its public parent, or nothing (SPEC §15).
                pid, in_display = shown, None
                if pid is None:
                    return ''
                display = fmt_id_display(pid)
            name = _escape(in_display or self.place_names.get(pid) or display)
            if pid in self.place_pages:
                href = html.escape(_rel_href(self.places_dir / _page_filename(pid), page_dir), quote=True)
                return f'<a href="{href}">{name}</a>'
            return name
        # A dangling source id is a citation with nothing to point at: hide it
        # rather than print a backend id into the reading view (lint flags it).
        if kind == 'S':
            return ''
        # Unresolved ID token - surfaced as the literal [X-xxxx] form, not hidden
        # (TOOLING §12; these are already lint errors). Workbench:
        # a claim-named person with no record yet gets the wireframe's mint '+'
        # right where their reference appears - person.new reuses the P-id
        # passed via data-wb-args, so every claim naming them keeps pointing
        # at the same person once the stub exists.
        if self.workbench and kind == 'P':
            args = html.escape(json.dumps({'person_id': display}), quote=True)
            return (f'<mark>[{_escape(display)}]</mark>'
                    f'<a class="wb-mint" href="#" data-wb-open="tpl-mint" '
                    f"data-wb-args='{args}' "
                    f'title="Create a record for {_escape(display)}">+</a>')
        return f'<mark>[{_escape(display)}]</mark>'

    def _person_link(self, pid: str, page_dir: Path) -> str:
        """A bare person reference (not from prose) → link / redaction / name."""
        return self.render_token(fmt_id_display(pid), page_dir)

    def _footnote_number(self, sid: str) -> int:
        """The stable footnote number for a source on the current person page,
        assigning the next one on first citation (repeated cites reuse it)."""
        sid = normalize_id(sid)
        assert self._footnotes is not None
        if sid not in self._footnotes:
            self._footnote_seq.append(sid)
            self._footnotes[sid] = len(self._footnote_seq)
        return self._footnotes[sid]

    def _claim_source(self, cid: str) -> str | None:
        """The source id backing a claim, or None (used to cite a `[C-id]` token
        by its source rather than printing the raw claim id)."""
        try:
            row = self.conn.execute(
                'SELECT source_id FROM claims WHERE id = ?', (normalize_id(cid),)).fetchone()
        except sqlite3.DatabaseError:
            return None
        return row['source_id'] if row and row['source_id'] else None

    def _cite_source(self, sid: str | None, page_dir: Path, in_display: str | None = None) -> str:
        """One source citation, used everywhere a source is referenced.

        On a person page (a footnote registry is active): a small superscript
        number into the numbered Sources list - so dense facts stay legible and
        repeated sources collapse to one number - or, for a withheld source, the
        single shared 'Restricted' footnote (its identity/count never leaks, and
        the label never repeats inline). A source the author *named* in prose
        (`[[S-id|text]]`) stays a plain link. Off a person page (place pages), a
        named link or the redacted label. Dangling → nothing."""
        if not sid:
            return ''
        sid = normalize_id(sid)
        row = self.source_meta.get(sid)
        if row is None:
            return ''
        restricted = not self.linked and sid not in self.source_pages
        if self._footnotes is not None:
            key = _RESTRICTED_FN if restricted else sid
            n = self._footnote_number(key)
            if restricted or not in_display:
                return f'<sup class="fn-ref"><a href="#fn-{n}">{n}</a></sup>'
            href = html.escape(_rel_href(self.sources_dir / _page_filename(sid), page_dir), quote=True)
            return f'<a href="{href}">{_escape(in_display)}</a>'   # author named it in prose
        if restricted:
            return f'<span class="redacted">{_RESTRICTED_LABEL}</span>'
        title = _escape(in_display or row['title'] or fmt_id_display(sid))
        if sid in self.source_pages:
            href = html.escape(_rel_href(self.sources_dir / _page_filename(sid), page_dir), quote=True)
            return f'<a href="{href}">{title}</a>'
        return title

    def _source_link(self, sid: str, page_dir: Path) -> str:
        """Compact source citation for summary/timeline rows (see `_cite_source`)."""
        return self._cite_source(sid, page_dir)

    def _place_label(self, place_text: str | None, place_id: str | None) -> str:
        """Place display string: the as-written text, else the registry name.
        A shared build names a restricted place's public parent instead
        (`_shared_place`)."""
        place_text, place_id = self._shared_place(place_text, place_id)
        if place_text:
            return place_text
        if place_id and place_id in self.place_names:
            return self.place_names[place_id]
        return ''

    def _place_html(self, place_text: str | None, place_id: str | None, page_dir: Path):
        """Place cell for claims tables / timelines: the display text linked to
        its place page when the claim carries a registered `place_id`, else plain
        text (free-text `place_text` with no registry id stays unlinked). Returns
        a Markup so the template renders the link; an empty Markup when there is
        no place at all (so `{% if %}` guards still treat it as absent). Mirrors
        the `[L-id]`-token link in prose - the symmetry the review flagged.

        `label` is scrubbed the same way every other reader-facing free-text
        field on this page already is (#140, adversarial review round 4
        audit): `place_text` is ordinary hand-typed prose - "Millbrook,
        Dutchess County, New York" - not exempt from the same accidental
        leak `_scrub_internal_encoding` exists to catch everywhere else (a
        pasted-in bare citation id, an unedited `[..YYYY]` bracket). This
        was the one reader-facing free-text field on this page that never
        ran through it - `value_raw`/`place_text_raw`'s WORKBENCH edit-form
        siblings deliberately stay unscrubbed (the human must see their real
        stored text to edit it), but this is the read-only render, not an
        edit form, so it gets no such exemption.

        A shared build names a restricted place's public parent, linked to
        that place's page (`_shared_place`)."""
        place_text, place_id = self._shared_place(place_text, place_id)
        label = _scrub_internal_encoding(self._place_label(place_text, place_id))
        if not label:
            return self._markup('')
        if place_id and place_id in self.place_pages:
            href = html.escape(_rel_href(self.places_dir / _page_filename(place_id), page_dir), quote=True)
            return self._markup(f'<a href="{href}">{_escape(label)}</a>')
        return self._markup(_escape(label))

    def _timeline_value_html(self, value: str, mention: tuple[int, int] | None,
                             place_id: str | None, page_dir: Path, remainder: str = ''):
        """A timeline sentence as HTML, with the place it already names linked
        - or, for an unlinkable claim, with its label's droppable qualifier
        spliced in right where the mention itself sits.

        #127 stops the timeline repeating a place the sentence has already
        stated, but that trailing place was also the only thing linking the
        place's page from a person page - the link symmetry `_place_html`
        exists for, and it would go missing for exactly the claims most
        likely to carry a registered place ("Thomas Hartley born ... in
        Fairview, Breton County, Kansas"). So when the sentence carries the
        mention, the mention carries the link: the place page stays one click
        away and its name is still printed only once.

        `remainder` (#180 post-merge follow-up, finding 2) is
        `_place_trailing_remainder`'s output for an UNLINKABLE claim whose
        sentence already states the place's leading name - the label's own
        qualifier ("Dutchess County, New York") that would otherwise be lost
        along with the suppressed trailing tag. The caller used to hand this
        text to the TEMPLATE, which appended it after the ENTIRE rendered
        sentence rather than after the matched mention within it. That is
        wrong whenever the mention is not the sentence's last word: value
        "She left Millbrook for Boston" with unlinked place_text "Millbrook,
        Dutchess County, New York" rendered "She left Millbrook for Boston,
        Dutchess County, New York" - read naturally, that says BOSTON is in
        Dutchess County, New York, misattributing a qualifier that was only
        ever about Millbrook. Splicing the remainder in HERE, immediately
        after `value[start:end]` and before the rest of the sentence, mirrors
        exactly how the place-page link above is already spliced onto the
        mention rather than tacked onto the end of `value` - the qualifier
        now reads as part of the place it actually qualifies no matter where
        in the sentence that place is mentioned.

        Escaping happens here at the leaves (the same rule as every other
        `_markup` caller in this file), since the returned Markup goes to the
        template with autoescape already satisfied."""
        if mention is None:
            return self._markup(_escape(value))
        start, end = mention
        if place_id and place_id in self.place_pages:
            href = html.escape(_rel_href(self.places_dir / _page_filename(place_id), page_dir), quote=True)
            return self._markup(f'{_escape(value[:start])}<a href="{href}">'
                                f'{_escape(value[start:end])}</a>{_escape(value[end:])}')
        if remainder:
            return self._markup(f'{_escape(value[:start])}{_escape(value[start:end])}'
                                f'{_escape(remainder)}{_escape(value[end:])}')
        return self._markup(_escape(value))

    # - assets -

    def _asset_href(self, resolved: Path, page_dir: Path) -> str:
        """Href for an on-disk ASSET file (a photo/document/inbox scan), honoring
        workbench mode.

        In plain linked mode this is exactly `_rel_href` - a `../../` relative
        path from the page directory to the real file, which works when the site
        is opened from a file browser. But serve delivers the snapshot over HTTP
        from `.cache/serve/site/`, and a `../../photos/...` link would climb out
        of the snapshot root and 404 (or worse, escape confinement). So in
        workbench mode any asset that lives under an allowed asset root
        (photos/documents/inbox) is rewritten to serve's read-only
        `/root/<alias>/<relpath>` URL; anything else (an asset root configured
        somewhere exotic) falls back to the relative href rather than emitting a
        broken link. The rewrite is applied ONLY in workbench mode, so `fha site
        --linked` keeps its file-browser-relative behavior untouched."""
        if self.workbench:
            alias_url = self._root_alias_url(resolved)
            if alias_url is not None:
                return alias_url
        return _rel_href(resolved, page_dir)

    def _root_alias_url(self, resolved: Path) -> str | None:
        """Map an absolute asset path to serve's `/root/<alias>/<relpath>` URL, or
        None when it is not under any allowed asset root.

        Mirrors serve's own `_resolve_root_request` confinement (photos,
        documents, inbox only) so a href serve emits is one serve will also
        serve: resolve each allowed root, and if `resolved` sits under it, build
        a forward-slash URL from the relative remainder.

        Each path segment is percent-encoded (`#`/`?`/space and friends) -
        serve's handler already `unquote()`s the whole `/root/...` path
        before splitting alias from relpath, but a literal `#`/`?` in an
        UNencoded href is stripped by the BROWSER before the request is even
        sent (a URL fragment/query, not part of the path), so the request
        that reaches serve is silently truncated and 404s even though the
        file exists. `safe='/'` keeps the path separators themselves
        unescaped."""
        try:
            target = resolved.resolve()
        except OSError:
            return None
        for alias in ASSET_ROOT_ALIASES:
            try:
                base = resolve_path(alias, self.fha_config, self.archive_root).resolve()
            except Exception:
                continue
            try:
                rel = target.relative_to(base)
            except ValueError:
                continue
            rel_posix = _urlquote(rel.as_posix(), safe='/')
            return f'/root/{alias}/{rel_posix}' if rel_posix != '.' else f'/root/{alias}'
        return None

    def _file_entry(self, asset_rel: str, role: str | None, copy: str | None, date_edtf: str | None, page_dir: Path) -> dict | None:
        """Build one source-page file entry (thumbnail + link) for an asset.

        Returns None for an asset that should not appear at all. The resolved
        on-disk path is found through `fha.yaml` roots (an asset root may live
        outside the archive). Behavior by mode:
          - missing on disk → a named note, no link (common with fixture stubs).
          - --linked → link straight at the real file (and, for an image, use it
            as its own thumbnail); nothing is copied.
          - --standalone, image, PIL present → write an EXIF-stripped derivative
            into media/{sid}; link + thumbnail that. PIL absent or derivative
            failed → omit the image with a note (never copy the original, which
            would leak EXIF).
          - --standalone, non-image → list the filename with a note that the
            original stays in the archive (originals never leave - TOOLING §12).

        `copy` (the `files:` entry's optional `copy: b`/`c`/`d` variant
        letter, SPEC §14 - now that #123 fixed the indexer landing it as
        NULL) rides along in the note so a bundle of same-day or same-source
        variants (front/back copy A, front/back copy B, …) reads as
        distinguishable entries instead of a wall of identical "role: front"
        labels. `date_edtf` (the entry's optional per-file `date:`, SPEC §14,
        #123) rides along the same way, rendered human-readable and first.

        Every branch below is a DEGRADED display, not a missing record: the
        index still knows the file's date/role/copy even when the asset
        itself cannot be shown (path unresolvable, missing on disk, Pillow
        absent). `role_note` is computed up front from the parameters alone -
        it needs nothing the resolve step below can fail to produce - and
        `_with_role_note` composes it onto every fallback message, so those
        facts never silently vanish just because the FILE became
        unpresentable (#123 follow-up, Codex review on PR #149: this used to
        replace the whole note with a fixed message on each of these paths)."""
        label = Path(asset_rel).name
        role_note = _role_note(role, copy, date_edtf)
        try:
            resolved = resolve_path(asset_rel, self.fha_config, self.archive_root)
        except Exception:
            return {'label': label, 'note': _with_role_note('asset path could not be resolved', role_note),
                    'link_href': None, 'thumb_href': None}
        is_image = resolved.suffix.lower() in _IMAGE_SUFFIXES

        if not resolved.exists():
            return {'label': label, 'note': _with_role_note('file not available in this build', role_note),
                    'link_href': None, 'thumb_href': None}

        if self.linked:
            href = self._asset_href(resolved, page_dir)
            return {
                'label': label, 'note': role_note,
                'link_href': href,
                'thumb_href': href if is_image else None,
            }

        # standalone
        if is_image:
            if not _PIL_AVAILABLE:
                return {'label': label, 'note': _with_role_note('image omitted (Pillow not installed)', role_note),
                        'link_href': None, 'thumb_href': None}
            return None  # signal: caller handles derivative creation (needs sid)
        return {'label': label, 'note': _with_role_note('original kept in the archive', role_note),
                'link_href': None, 'thumb_href': None}

    def _media_dest(self, alias_path: str, subdir: str) -> Path:
        """Collision-free derivative path under media/{subdir}.

        Two assets can share a filename stem across different folders (scan
        archives often reuse per-folder sequential names like `001.jpg`).
        Namespacing by stem alone would let the second overwrite the first and
        publish the wrong image. A short hash of the full alias path makes the
        name unique while staying deterministic - the same asset always maps to
        the same derivative, so it is built once and reused across pages rather
        than churning or colliding.

        The name is the hash alone. A file name often says who is in the
        picture (`jane-smith-wedding.jpg`), and a reference may be the code of
        a record the site withholds; neither belongs in a web address anyone
        with the site can read."""
        return self.media_dir / subdir / media_file_name(alias_path)

    def _derive(self, src: Path, dest: Path, max_px: int = _DERIVATIVE_MAX_PX,
                crop: tuple[float, float, float, float] | None = None) -> bool:
        """Put the web picture of `src` at `dest` (in media/), reusing a saved
        copy when the original has not changed. True on success, exactly as
        `_make_derivative` answers - callers keep their own warnings.

        Every caller has already decided this picture is published on this
        page; this method only decides how the picture gets made: copied from
        the saved result (see `_DerivativeCache`), decoded here, or - on a build
        with workers (#239, `_PicturePool`) - decoded by a worker while the
        build carries on writing pages. The bytes written are the same every
        way, so the pages and media/ match a build with no cache and no workers.
        A failed derivative is never saved, so it is retried - and warned
        about - on every build, as before.

        A picture handed to the workers is answered True at once, and the page
        is written as if it worked; `_land_picture` writes it into media/ when
        it is done. Should it fail, those pages are wrong, so the build is
        redone one picture at a time (`needs_serial_rebuild`), which gives
        exactly the pages, warnings and media/ of a build without workers. Only
        a cache miss ever reaches the workers, and only past the first few
        (`_PICTURES_BEFORE_POOL`), so a rebuild with a few new scans, or one
        scan that can never be made, never needs that second pass."""
        cache = self.derivative_cache
        if cache is None:
            return _make_derivative(src, dest, max_px, crop)
        self._collect_pictures()   # write out whatever the workers have finished
        try:
            st = os.stat(src)
        except OSError:
            self._collect_pictures(dest)
            return _make_derivative(src, dest, max_px, crop)
        fields = cache.entry_fields(src, st, max_px, dest.suffix, crop)
        key = cache.entry_key(fields)
        if self._derived_dests.get(dest) == key:
            return True
        data = cache.fetch(key, fields)
        if data is None:
            data = (cache.fetch_legacy(src, st, max_px, dest.suffix) if crop is None else None)
            if data is not None:
                cache.save(key, fields, data)   # under its new name, for next time
        if data is not None:
            self._collect_pictures(dest)   # an earlier picture for this file lands first
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
            except OSError:
                return _make_derivative(src, dest, max_px, crop)
            self._derived_dests[dest] = key
            return True
        # A face crop is small and few: it is made here, never sent to a worker.
        if crop is None and self._queue_picture(src, dest, max_px, key, fields, st):
            self._derived_dests[dest] = key
            return True
        self._collect_pictures(dest)
        if not _make_derivative(src, dest, max_px, crop):
            self._note_failure(src, st, key, fields)
            return False
        self._derived_dests[dest] = key
        self._save_for_reuse(src, st, key, fields, dest)
        return True

    def _save_for_reuse(self, src: Path, st: os.stat_result, key: str, fields: dict,
                        dest: Path, data: bytes | None = None) -> None:
        """Save the picture just written to `dest` (its bytes are `data`, or
        read back from `dest`) for the next build - unless the original was
        modified too recently to trust its size and time, or changed while it
        was being read (`_DERIVATIVE_SETTLE_SECONDS`)."""
        try:
            if _settled_and_unchanged(src, st):
                self.derivative_cache.save(key, fields, dest.read_bytes() if data is None else data)
        except OSError:
            pass   # the page has its picture; it just is not saved for next time

    def _note_failure(self, src: Path, st: os.stat_result, key: str, fields: dict) -> None:
        """Remember that this picture could not be made, so the next build
        makes it in this process rather than handing it to a worker
        (`_DerivativeCache.failed_before`). Only for an original that has
        settled and did not change while it was read, like a saved picture."""
        cache = self.derivative_cache
        try:
            if not cache.failed_before(key, fields) and _settled_and_unchanged(src, st):
                cache.save_failure(key, fields)
        except OSError:
            pass

    def _queue_picture(self, src: Path, dest: Path, max_px: int, key: str, fields: dict,
                       st: os.stat_result) -> bool:
        """Hand a picture this build must make to the workers. False when it
        is to be made here instead: no workers, one an earlier build could
        not make (`_DerivativeCache.failed_before`), still among the first
        `_PICTURES_BEFORE_POOL`, a file type this Pillow cannot read at all
        (it fails here in a moment, with no second pass), or workers that
        cannot run. Pauses for the oldest picture when enough are waiting."""
        pool = self._picture_pool
        if pool is None or pool.broken:
            return False
        if self.derivative_cache.failed_before(key, fields):
            return False   # it failed last time: fail here, at once, with no second pass
        if self._pictures_made_here < _PICTURES_BEFORE_POOL:
            self._pictures_made_here += 1
            return False
        if src.suffix.lower() not in Image.registered_extensions():
            return False
        future = pool.submit(src, max_px, dest.suffix)
        if future is None:
            return False
        self._pending_pictures.append(_PendingPicture(future, src, dest, max_px, key, fields, st))
        self._pending_dests[dest] = self._pending_dests.get(dest, 0) + 1
        while len(self._pending_pictures) > pool.queue_limit:
            self._land_picture()
        return True

    def _collect_pictures(self, dest: Path | None = None) -> None:
        """Write out the pictures the workers have finished, oldest first,
        without waiting - and, given `dest`, wait for every queued picture for
        that same media/ file, so a later write to it lands last, as it would
        one at a time."""
        queue = self._pending_pictures
        while queue and (queue[0].future.done()
                         or (dest is not None and dest in self._pending_dests)):
            self._land_picture()

    def _finish_pictures(self) -> None:
        """Wait for every picture still with the workers and write it out."""
        while self._pending_pictures:
            self._land_picture()
        self._pictures_finished = True

    def _land_picture(self) -> None:
        """Take the oldest picture handed to the workers (waiting for it if
        need be), write it into media/ and save it for reuse, exactly as
        `_derive` does for a picture made here.

        Pictures land in the order they were handed over, so a media/ file
        written twice ends with the later picture and Pillow's warnings appear
        in a one-at-a-time build's order (`_warn_as_raised_at`). A picture that could not be made sets
        `needs_serial_rebuild` (its pages were written as if it had worked). If
        the workers themselves failed - died, or never started - the picture is
        made here instead and the workers are not used again."""
        # The job stays queued while its answer is awaited, so a Ctrl+C during
        # that wait still finds it there (PR #242 review).
        job = self._pending_pictures[0]
        try:
            data, caught = job.future.result()
        except Exception:  # noqa: BLE001 - BrokenProcessPool, a worker that could not import, ...
            data = caught = None
            broken = True
        else:
            broken = False
        self._pending_pictures.popleft()
        left = self._pending_dests.pop(job.dest) - 1
        if left:
            self._pending_dests[job.dest] = left
        if broken:
            if self._picture_pool is not None:
                self._picture_pool.broken = True
            if not _make_derivative(job.src, job.dest, job.max_px):
                self._note_failure(job.src, job.st, job.key, job.fields)
                self.needs_serial_rebuild = True
                return
            self._save_for_reuse(job.src, job.st, job.key, job.fields, job.dest)
            return
        for message, category, filename, lineno in caught:
            _warn_as_raised_at(message, category, filename, lineno)
        if data is None:
            self._note_failure(job.src, job.st, job.key, job.fields)
            self.needs_serial_rebuild = True
            return
        try:
            job.dest.parent.mkdir(parents=True, exist_ok=True)
            job.dest.write_bytes(data)
        except OSError:
            self.needs_serial_rebuild = True
            return
        self._save_for_reuse(job.src, job.st, job.key, job.fields, job.dest, data)

    def _close_pictures(self) -> None:
        """Stop the workers, if any started. Unless every picture has landed
        (`_finish_pictures`), the build did not finish (Ctrl+C, an error):
        whatever is still queued or being made is dropped, and the workers are
        terminated rather than waited for. (Asking the queue instead missed
        a Ctrl+C during the wait for the last picture, which waited for that
        decode to end - the workers ignore Ctrl+C. PR #242 review.)"""
        pool, self._picture_pool = self._picture_pool, None
        if pool is not None:
            pool.close(abort=not self._pictures_finished)
        self._pending_pictures.clear()
        self._pending_dests.clear()

    def _standalone_image_entry(self, sid: str, asset_rel: str, role: str | None, copy: str | None, date_edtf: str | None, page_dir: Path) -> dict:
        """Create the media derivative for a standalone image asset and return
        its file entry. Split from `_file_entry` because it needs the source id
        for the media subfolder and may emit a warning into `self.messages`.
        `copy`/`date_edtf` mirror `_file_entry`'s parameters of the same name
        (SPEC §14). On a failed derivative (corrupt image, unsupported format,
        locked file) the date/role/copy note still carries through via
        `_with_role_note` rather than being replaced outright (#123 follow-up,
        Codex review on PR #149) - the FILE could not be rendered, but the
        indexed facts about it are still known and worth showing."""
        resolved = resolve_path(asset_rel, self.fha_config, self.archive_root)
        dest = self._media_dest(asset_rel, normalize_id(sid))
        role_note = _role_note(role, copy, date_edtf)
        if self._derive(resolved, dest):
            href = _rel_href(dest, page_dir)
            return {'label': Path(asset_rel).name, 'note': role_note,
                    'link_href': href, 'thumb_href': href}
        self.messages.append(f'WARNING: could not build a web image for {asset_rel} (skipped, build continues)')
        return {'label': Path(asset_rel).name, 'note': _with_role_note('image could not be processed', role_note),
                'link_href': None, 'thumb_href': None}

    # - source page -

    def build_source_page(self, sid: str) -> None:
        """Render one source page (TOOLING §12, "Source"): the scan first with
        its pages, the type line and title, Key facts (date, where it is held
        or published, reliability in plain words, places, events), the
        citation, a census household, the claims table, the transcription
        and translation, and the files. The record's `## Notes` show only in
        the workbench, under Research Notes: they stay off every shared copy.

        Wrapped so a single malformed source never aborts the build - its page
        falls back to the title-only citation and a plain warning, and the rest
        of the site still renders (M8 UX bar (a)+(c)).
        """
        self._page_label = f'sources/{sid}.html'
        row = self.source_meta[sid]
        page_dir = self.sources_dir

        citation = ''
        record_body = ''
        language = ''
        try:
            rec = read_record(self.archive_root / row['path'],
                               on_decode_error=_raise_friendly_decode_error)
            citation = ' '.join(str(rec['meta'].get('citation', '') or '').split())
            record_body = rec.get('body') or ''
            # The language the record itself is in (SPEC §14), which its
            # transcription is in too: a reader's browser and screen reader
            # use it.
            language = str(rec['meta'].get('original_language') or '').strip()
            if not re.fullmatch(r'[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*', language):
                language = ''
            if rec['parse_errors']:
                self.messages.append(
                    f'WARNING: {row["path"]} has a formatting problem '
                    f'({rec["parse_errors"][0][1]}); showing the title in place of its citation.'
                )
        except Exception as e:
            self.messages.append(f'WARNING: could not read {row["path"]} ({e}); showing the title only.')

        # Workbench: the record's ## Notes section, rendered under the page's
        # Research Notes heading - the wireframe shows the notes a source-note
        # apply writes; without this the just-written note is invisible on
        # reload and the apply reads as a silent failure. Rendered per entry
        # (same split as the person page's Stories/Research logs) so each
        # note carries its own edit button; notes_html stays as the joined
        # fallback for any template path that wants the section whole.
        notes_html = None
        notes_entries: list[dict] = []
        if self.workbench and record_body:
            m = re.search(r'^## Notes[ \t]*\r?$\n(.*?)(?=^## |\Z)', record_body,
                          re.M | re.S)
            notes_text = (m.group(1).strip() if m else '')
            if notes_text:
                render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
                embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
                notes_html = self._markup(_prose_to_html(
                    notes_text, render, embed, drop_private=not self.linked, keep_event=self._event_public))
                notes_entries = [
                    {'html': self._markup(_prose_to_html(
                        e, render, embed, drop_private=not self.linked, keep_event=self._event_public)), 'raw': e}
                    for e in split_log_entries(notes_text)]

        # A standalone snapshot publishes only settled facts - accepted claims
        # (any confidence; the badge carries a low-confidence indicator).
        # A reviewed-but-open `suggested` claim is research state ("looked at
        # it, can't settle it yet", SPEC §8.1), not publishable fact, so it is
        # withheld from public output along with unreviewed AI drafts and `rejected`/`superseded` (known not current) - owner
        # decision 2026-07-22. `--linked` (developer preview / workbench)
        # shows every status with its badge.
        status_filter = '' if self.linked else "AND status = 'accepted'"
        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        claims = []
        anchors: list[str | None] = []    # each claim's anchor, for its play-from link
        shown_rows: list[sqlite3.Row] = []   # the index rows of the claims the page shows
        for c in self.conn.execute(
            'SELECT id, type, value, date_edtf, place_id, place_text, status, confidence, '
            'reviewed, anchor, information, date_min, date_max, '
            'COALESCE(negated, 0) AS negated FROM claims c '
            f'WHERE source_id = ? {status_filter} {living_filter} ORDER BY '
            f"{claim_date_order_sql('c')}",
            (sid,),
        ):
            # A restricted claim (read from the record file) is withheld from
            # public output even when its source page is published (SPEC §8.4).
            if not self.linked and normalize_id(str(c['id'])) in self.restricted_claims:
                continue
            person_rows = self.conn.execute(
                'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position', (c['id'],)
            ).fetchall()
            # A census kept for the dead father whose living son is in it:
            # the son is not listed, linked or labelled, and the claim's
            # wording, which names him, gives way to the people it is about.
            shown_people = self._shown_claim_people(c['id'])
            persons_html = ', '.join(self._person_link(pid, page_dir) for pid in shown_people)
            # Whose fact it is, among the people the page may name: the
            # page it is used on, and the page its mark is read against.
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            about = [pid for pid in claim_subjects(c['type'], pairs) if pid in shown_people]
            # Reader-facing cell: scrubbed of internal-only encoding the
            # same way prose/timeline values already are (#144 finding
            # 4) - a source page is a reader-facing page like any other.
            value = _scrub_internal_encoding(c['value'] or '')
            if not self.linked and self._claim_unworded(c['id']):
                value = self._markup(self._unworded_claim_html(c['id'], c['type'], page_dir))
            claims.append({
                'type': c['type'],
                'supports': _CLAIM_SUPPORTS.get(c['type'], _source_type_label(c['type'])),
                'mark': self._claim_mark(c, pairs, about),
                'used_on_html': self._markup(', '.join(self._person_link(pid, page_dir)
                                                       for pid in about)),
                'value': value,
                'date': c['date_edtf'] or '',
                'place': self._place_html(c['place_text'], c['place_id'], page_dir),
                'persons_html': self._markup(persons_html), 'status': c['status'],
                'confidence': c['confidence'] or '',
                # Looked at, still open (SPEC §8.1): tinted in the workbench.
                'parked': (c['reviewed'] or '') if c['status'] == 'suggested' else '',
                # Workbench-only: the C-id drives the inline claim actions. Never
                # used in standalone output (the template gates on `workbench`).
                'claim_id': fmt_id_display(c['id']),
                # Workbench-only: raw (not pre-rendered-to-HTML) field values so
                # the "edit & accept" modal can prefill with the claim's current
                # data instead of opening blank (PR #30 gap - the biography
                # editor got this fix, this claim modal never did). place_text
                # is the DISPLAY label (registry name when the claim carries a
                # resolved place_id and no text) so a resolved place never
                # opens as a blank field the human could overwrite unknowingly.
                # value_raw stays UNscrubbed on purpose (#144 finding 4): the
                # edit modal must prefill with the claim's real stored text,
                # not the reader-facing scrub, or a human editing the claim
                # would silently lose the very encoding they might want to
                # correct or keep.
                'value_raw': c['value'] or '',
                'place_text': self._place_label(c['place_text'], c['place_id']),
                'place_id': fmt_id_display(c['place_id']) if c['place_id'] else '',
                'persons_ids': ','.join(fmt_id_display(p['person_id']) for p in person_rows),
            })
            anchors.append(c['anchor'])
            shown_rows.append(c)

        files, scans = self._source_file_entries(sid, page_dir)
        # "play from 14:32" beside a fact taken from a recording that plays
        # on this page (a withheld recording has no player, so no link).
        recordings = self.recording_files.get(sid, [])
        for claim, anchor in zip(claims, anchors):
            claim['play'] = self._play_link(anchor, recordings) if recordings else None

        # Key facts: the places the shown claims put people at, each once,
        # linked as everywhere else. A shared build names a restricted place
        # as its public parent (`_shared_place`), and counts it once with
        # that parent, so two private addresses in one town read "Fairview".
        places: list = []
        seen_places: set = set()
        for c in shown_rows:
            text, lid = self._shared_place(c['place_text'], c['place_id'])
            key = (lid or '', '' if lid else (text or '').strip())
            if key == ('', '') or key in seen_places:
                continue
            seen_places.add(key)
            places.append(self._place_html(text, lid, page_dir))
        source_type = row['source_type'] or ''
        transcript, translation = self._source_texts(sid)

        ctx = {
            'display_id': fmt_id_display(sid), 'title': row['title'] or fmt_id_display(sid),
            'source_type': source_type, 'citation': citation,
            'kind_line': f'Source, {_source_type_label(source_type)}' if source_type else 'Source',
            'date': row['date_edtf'] or '', 'repository': row['repository'] or '',
            # `repository:` is where the record is kept or was found
            # (an archive, a website, "family collection"), for a newspaper
            # as for anything else: never the paper it was printed in.
            'repository_label': 'Held at',
            'reliability': _reliability_words(row['source_class'],
                                              {str(c['information'] or '').strip().lower()
                                               for c in shown_rows}),
            'places': [self._markup(str(p)) for p in places],
            'source_class': row['source_class'] or '', 'claims': claims, 'files': files,
            # The scans, largest first on the page: the record's main image,
            # then its front, then the rest in the record's order. The same
            # web copies the Files list made, so nothing here is checked twice.
            'scans': scans,
            'household': self._source_household(sid, row, record_body, shown_rows, page_dir),
            # The marks in "What this record says", and the legend under it
            # only when one is used.
            'marks': {k: {'sign': v[0], 'words': v[1]} for k, v in _CLAIM_MARKS.items()},
            'marks_used': [k for k in _CLAIM_MARKS if any(c['mark'] == k for c in claims)],
            'people_named': self._source_people_named(sid, shown_rows, page_dir),
            'related': self._related_sources(sid, row, shown_rows, page_dir),
            'transcript': transcript, 'translation': translation, 'language': language,
            # The weddings and funerals this record tells of, each linking its
            # page: only events the shared reader shows (SPEC §21a).
            'events': [self._markup(self._event_link(eid, page_dir))
                       for eid in self._events_of_source(sid)],
            # Workbench-only (template gates on `workbench`): S-id + record path,
            # the record-bar suggested-claims pointer, and the ## Notes render.
            # as_posix: the index stores the path with the building OS's
            # separators; the rendered page (and the committed example
            # fixtures) must not vary by platform.
            'source_id': fmt_id_display(sid),
            'record_relpath': str(row['path']).replace('\\', '/'),
            # Never-reviewed drafts only - the same set the review queue lists.
            'suggested_count': sum(1 for c in claims
                                   if c['status'] == 'suggested' and not c['parked']),
            'notes_html': notes_html,
            'notes_entries': notes_entries,
            'has_play': any(c['play'] for c in claims),
            'has_recordings': any(f.get('audio_href') for f in files),
        }
        # A photo that is this record shows the same facts on its own page,
        # read from here so the two pages never disagree. Its folder is one
        # level down like sources/, so the claims' links work there as-is.
        subtype = ''
        try:
            subtype = str(rec['meta'].get('subtype') or '').strip()
        except Exception:  # noqa: BLE001 - an unreadable record has no subtype to show
            pass
        self._source_page_ctx[sid] = {
            'title': ctx['title'], 'date': ctx['date'], 'repository': ctx['repository'],
            'source_type': ctx['source_type'], 'subtype': subtype,
            'claims': [{k: c[k] for k in ('type', 'value', 'date', 'place', 'persons_html',
                                          'status', 'confidence')} for c in claims]}
        self._source_claim_counts[sid] = len(claims)
        self._write_page(self.sources_dir / _page_filename(sid), 'source.html',
                         {'source': ctx, 'root_prefix': '..', 'linked': self.linked})

    def _claim_mark(self, c, pairs, about: list[str]) -> str:
        """How one claim on a source page compares with the conclusion on
        the page of each person it is about: 'agrees', 'less' (consistent
        but less precise), 'conflicts', or '' when there is nothing to
        compare it with. The worst over the people it is about.

        The conclusion is what the person's page shows: for a birth, death,
        baptism, burial or marriage the one accepted claim its Key facts pick
        (`_person_picked_vitals`), compared by `fha compare`'s own rule
        (`_lib.same_fact_records_disagree`), so the page and the tool never
        disagree about a conflict. Any other accepted claim is itself a line
        on the person's timeline, so it agrees. Only accepted claims about
        a person with a page are marked; a confirmed absence never is."""
        if c['status'] != 'accepted' or c['negated']:
            return ''
        worst = ''
        for pid in about:
            if pid not in self.person_pages:
                continue
            mark = self._mark_against_page(c, pairs, pid)
            if _CLAIM_MARK_RANK[mark] > _CLAIM_MARK_RANK[worst]:
                worst = mark
        return worst

    def _mark_against_page(self, c, pairs, pid: str) -> str:
        """`_claim_mark` for one person (see there)."""
        if c['type'] not in ('birth', 'death', 'baptism', 'burial', 'marriage'):
            return 'agrees'
        cache = self.__dict__.setdefault('_picked_vitals_cache', {})
        if pid not in cache:
            cache[pid] = self._person_picked_vitals(pid)
        picked = cache[pid].get(c['type'])
        if picked is None:
            return ''
        if picked['id'] == c['id']:
            return 'agrees'
        picked_pairs = claim_role_pairs(
            (r['person_id'], r['role']) for r in self.conn.execute(
                'SELECT person_id, role FROM claim_persons WHERE claim_id = ? ORDER BY position',
                (picked['id'],)))
        mine = {'type': c['type'], 'date_min': c['date_min'], 'date_max': c['date_max'],
                'place_id': c['place_id'], 'place_text': c['place_text'],
                'couple': frozenset(spouse_parties(pairs))}
        page = {'type': picked['type'], 'date_min': picked['date_min'],
                'date_max': picked['date_max'], 'place_id': picked['place_id'],
                'place_text': picked['place_text'],
                'couple': frozenset(spouse_parties(picked_pairs))}
        if c['type'] == 'marriage' and mine['couple'] != page['couple']:
            return 'agrees'   # another of his marriages, not the one in Key facts
        if same_fact_records_disagree(self.conn, mine, page):
            return 'conflicts'
        return 'less' if self._says_less(mine, page) else 'agrees'

    def _says_less(self, mine: dict, page: dict) -> bool:
        """Does a record that agrees with the page's conclusion say less: a
        wider date ("about 1840" against 3 March 1840), no date or place
        where the page has one, or a larger place (Kansas against
        Fairview, Kansas)?"""
        lo, hi = mine['date_min'] or '0001-01-01', mine['date_max'] or '9999-12-31'
        plo, phi = page['date_min'] or '0001-01-01', page['date_max'] or '9999-12-31'
        if str(lo) < str(plo) or str(hi) > str(phi):
            return True
        has = bool(mine['place_id'] or (mine['place_text'] or '').strip())
        page_has = bool(page['place_id'] or (page['place_text'] or '').strip())
        if page_has and not has:
            return True
        if mine['place_id'] and page['place_id'] and mine['place_id'] != page['place_id']:
            return normalize_id(str(mine['place_id'])) in place_within_chain(self.conn, page['place_id'])
        if not mine['place_id'] and not page['place_id']:
            return len(claim_place_parts(mine['place_text'])) < len(claim_place_parts(page['place_text']))
        return False

    def _source_people_named(self, sid: str, shown_rows: list, page_dir: Path) -> list[dict]:
        """"People named" on a source page: everyone the shown claims name
        and everyone in the record's `people:` list, in that order, each
        once, with their part in the record in plain words (head of
        household, witness) and how they are related to the home person,
        else "Not in the tree yet" when they have no page.

        On a shared build only people the page may name are listed
        (`_shown_claim_people`, `_person_is_redacted`), and a name that
        resolves to no record is left out, so a living, unknown,
        restricted or by-request person leaves no line and no count."""
        order: list[str] = []
        roles: dict[str, list[str]] = {}

        def add(pid: str, rs) -> None:
            meta = self.person_meta.get(pid)
            if meta is None or (not self.linked and self._person_is_redacted(meta)):
                return
            person = self._shown_row(meta)['id']
            if person not in roles:
                order.append(person)
                roles[person] = []
            roles[person].extend(r for r in rs if r not in roles[person])

        for c in shown_rows:
            shown = set(self._shown_claim_people(c['id']))
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            for pid, rs in roles_by_person(pairs).items():
                if pid in shown:
                    add(pid, rs)
        for r in self.conn.execute(
                'SELECT person_id FROM source_people WHERE source_id = ? ORDER BY rowid', (sid,)):
            add(normalize_id(str(r['person_id'] or '')), ())
        out = []
        for pid in order:
            kin = self._kin_line(pid)
            out.append({'name_html': self._markup(self._person_link(pid, page_dir)),
                        'roles': _role_words(roles[pid]), 'kin': kin,
                        'not_in_tree': not kin and pid not in self.person_pages})
        return out

    def _related_sources(self, sid: str, row, shown_rows: list, page_dir: Path) -> list[dict]:
        """Other records a reader of this one will want, as record cards:
        records of the same event (SPEC §15a) and other records that name
        the same head of household as head. (`repository:` says where a
        record is kept or was found, not the paper it was printed in, so it
        links nothing: two clippings found on one website are not one
        paper's.) Only records with a page that
        the Sources index lists too: on a shared build a record kept for a
        deceased person that also names a living one is left out, since its
        title may name them. Oldest first, at most eight."""
        def listable(other: str) -> bool:
            return (other != sid and other in self.source_pages
                    and (self.linked or other not in self._sources_naming_living))

        found: dict[str, str] = {}
        for eid in self._events_of_source(sid):
            for other in self.event_views[eid].sources:
                other = normalize_id(str(other))
                if listable(other):
                    found.setdefault(other, 'Same event')
        heads: set[str] = set()
        for c in shown_rows:
            shown = set(self._shown_claim_people(c['id']))
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            heads.update(pid for pid, rs in roles_by_person(pairs).items()
                         if 'head' in rs and pid in shown)
        for pid in sorted(heads):
            for r in self.conn.execute(
                    "SELECT c.source_id, cp.role FROM claim_persons cp JOIN claims c "
                    "ON c.id = cp.claim_id WHERE cp.person_id = ? AND c.status = 'accepted' "
                    "AND c.source_id IS NOT NULL ORDER BY c.source_id", (pid,)):
                other = normalize_id(str(r['source_id']))
                if listable(other) and any(
                        role == 'head' for _p, rs in roles_by_person(
                            claim_role_pairs([(pid, r['role'])])).items() for role in rs):
                    found.setdefault(other, 'Same household')
        cards = []
        for other, why in found.items():
            meta = self.source_meta.get(other)
            if meta is None:
                continue
            year = _search_year(meta['date_edtf'])
            cards.append({
                'sort': (int(year) if year else 9999, _index_plain(meta['title'] or ''), other),
                'href': _rel_href(self.sources_dir / _page_filename(other), page_dir),
                'title': meta['title'] or fmt_id_display(other), 'year': year,
                'type': _source_type_label(meta['source_type']),
                'repository': meta['repository'] or '', 'why': why})
        cards.sort(key=lambda c: c['sort'])
        return cards[:8]

    def _source_household(self, sid: str, row, record_body: str, shown_rows: list,
                          page_dir: Path) -> dict | None:
        """A census source's household (SPEC §14 `## Household`), as the page
        shows it: a table with one row per person and one column per question
        answered, and every answer of each person grouped under Identity,
        Birth and residence, Education and so on. None when the record keeps
        no household, or none of its rows may be shown.

        The block is a transcription, never a fact, so beside an answer the
        page puts only the accepted claims this record gives for that person
        (`shown_rows`, already through every claim filter of this page) whose
        type the answer is evidence for, by the census year's data file
        (`_census_fields`). A claim is shown beside one answer only.

        Privacy on a shared build (SPEC §14, §21): a block still marked as an
        unchecked AI reading is not shown; a row whose person is living,
        unknown, restricted, by-request, merged into someone withheld, or does
        not resolve to a person shows nothing of them, with no placeholder,
        count, and the columns are worked out from the rows left, so an
        answer only a hidden row gave leaves no column behind. When any row
        was left out the Line column goes too, since its numbers would skip.
        The linked preview shows every row."""
        if not record_body:
            return None
        household, _problems = read_household(record_body)   # lint W192 names the problems
        if household is None:
            return None
        unchecked = 'AI-DRAFT' in (prose_section(record_body, 'Household') or '')
        if unchecked and not self.linked:
            return None
        fields = _census_fields(_search_year(row['date_edtf']))
        by_heading = fields['by_heading'] if fields else {}
        columns = household['columns']
        name_col = _census_name_column(columns)

        # What each shown claim says about each person it is about.
        implied: dict[str, list[tuple[str, str, str]]] = {}
        for c in shown_rows:
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            if not self.linked and self._claim_unworded(c['id']):
                words = _escape(' '.join(x for x in (c['type'], c['date_edtf'] or '') if x))
            else:
                words = _escape(_scrub_internal_encoding(c['value'] or ''))
            for pid in claim_subjects(c['type'], pairs):
                implied.setdefault(normalize_id(pid), []).append((c['id'], c['type'], words))

        shown: list[dict] = []
        withheld = False
        for r in household['rows']:
            pid = resolve_typed_ref(r['person'], self.alias_map, want='P') if r['person'] else None
            pid = normalize_id(pid) if pid else None
            meta = self.person_meta.get(pid) if pid else None
            if not self.linked and (meta is None or self._person_is_redacted(meta)):
                withheld = True
                continue
            if meta is not None:
                person = self._shown_row(meta)['id']
                name_html = self._person_link(person, page_dir)
                kin = self._kin_line(person)
                in_tree = bool(kin) or person in self.person_pages
                claims_for = implied.get(pid, []) + (implied.get(person, []) if person != pid else [])
            else:   # the owner's preview: a name with no record
                name_html, kin, in_tree, claims_for = _escape(r['person'] or ''), '', False, []
            shown.append({'row': r, 'name_html': name_html, 'kin': kin,
                          'in_tree': in_tree, 'claims': claims_for})
        if not shown:
            return None

        def answer(r: dict, i: int) -> str | None:
            """The answer as written, '' for a blank, None when it has not been typed in."""
            return r['answers'][i] if i < len(r['answers']) else None

        visible = [i for i in range(len(columns)) if i != name_col
                   and any((answer(s['row'], i) or '').strip() for s in shown)]
        out_rows = []
        for n, s in enumerate(shown, 1):
            r = s['row']
            used: set[str] = set()
            groups: dict[str, list[dict]] = {}
            for i, heading in enumerate(columns):
                field = by_heading.get(_census_heading_key(heading))
                code = answer(r, i)
                meaning = ''
                if field and code:
                    meaning = field['codes'].get(_census_code_key(code), '')
                    if _census_code_key(meaning) == _census_code_key(code):
                        meaning = ''
                implies = []
                if field and code and code.strip():
                    for cid, ctype, words in s['claims']:
                        if ctype in field['supports'] and cid not in used:
                            used.add(cid)
                            implies.append(self._markup(words))
                groups.setdefault(field['group'] if field else _CENSUS_OTHER_GROUP, []).append({
                    'heading': heading, 'code': code, 'meaning': meaning, 'implies': implies})
            order = [*_CENSUS_GROUPS, _CENSUS_OTHER_GROUP]
            out_rows.append({
                'id': f'answers-{n}', 'name_html': self._markup(s['name_html']), 'kin': s['kin'],
                'not_in_tree': not s['in_tree'], 'line': r['line'],
                'cells': [answer(r, i) for i in visible],
                'groups': [{'name': g, 'fields': groups[g]} for g in order if g in groups]})
        return {
            'census': fields['census'] if fields else '',
            'columns': [columns[i] for i in visible],
            'rows': out_rows,
            # The form's line numbers would show a gap where a row was left
            # out ("12, 13, 15"), so a page that left one out shows none.
            'has_line': not withheld and any(r['line'] is not None for r in out_rows),
            'has_missing': any(c is None for r in out_rows for c in r['cells'])
                           or any(f['code'] is None for r in out_rows
                                  for g in r['groups'] for f in g['fields']),
            'unchecked': unchecked,
        }

    def _source_texts(self, sid: str) -> tuple[dict | None, dict | None]:
        """(transcription, translation) of a source, as `{'text', 'unchecked'}`
        or None: the first file the record lists with `role: transcript`
        (else `extracted-text`, a PDF's own words) and the first with `role:
        translation` (SPEC §14), read as plain text.

        What the page may print is the record's own words (SPEC §21), cut the
        way any published prose is: an unchecked AI reading (`<!-- AI-DRAFT
        … -->`, the transcribe-source skill's marker) and, on a shared build,
        `<!-- private -->` fences are left out, and a damaged marker withholds
        the whole file with a warning. The words of a recording are held to
        the recording's rule (SPEC §19): a source whose recording may not play
        on this build shows no transcription either, since the words would say
        what the withheld recording does."""
        files = self.conn.execute(
            'SELECT path, role FROM source_files WHERE source_id = ? ORDER BY rowid',
            (sid,)).fetchall()
        has_recording = any(Path(f['path'] or '').suffix.lower() in _RECORDING_SUFFIXES
                            for f in files)
        if has_recording and not self._recording_is_public(sid):
            return None, None
        wanted = {'transcript': 0, 'extracted-text': 1, 'translation': 0}
        best: dict[str, tuple[int, str]] = {}
        for f in files:
            role = (f['role'] or '').strip().lower()
            if role not in wanted or Path(f['path'] or '').suffix.lower() not in ('.txt', '.md'):
                continue
            slot = 'translation' if role == 'translation' else 'transcript'
            if slot not in best or wanted[role] < best[slot][0]:
                best[slot] = (wanted[role], f['path'])
        out: dict[str, dict | None] = {'transcript': None, 'translation': None}
        for slot, (_rank, rel) in best.items():
            try:
                text = resolve_path(rel, self.fha_config, self.archive_root).read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError, ValueError):
                continue   # missing on disk or unreadable: the Files list says so
            kept, problem = withhold_private_and_drafts(text, drop_private=not self.linked)
            if problem is not None:
                self.messages.append(
                    f'WARNING: a draft marker in {rel} is damaged - fix the marker or remove the '
                    'draft, then rebuild. Until then its words are not shown on the record\'s page.')
                continue
            kept = re.sub(r'<!--.*?-->', '', kept, flags=re.S).strip()
            if kept:
                out[slot] = {'text': kept, 'unchecked': 'AI-DRAFT' in text}
        return out['transcript'], out['translation']

    def _source_file_entries(self, sid: str, page_dir: Path) -> tuple[list[dict], list[dict]]:
        """Build the file-list entries for a source page, creating standalone
        image derivatives as needed, and pick the pages of the scan viewer at
        the top of the page out of the same pass.

        Returns `(entries, scans)`. `scans` are the image entries that
        resolved to a viewable picture, in the order the viewer pages through
        them: the image the record names as its main one (`is_primary: true`,
        SPEC §14 - `fha index` flags it in `source_files.is_primary`), then
        `role: front`, then the rest in `source_files`' own row order (the
        order `fha index` wrote the rows, which follows the record's `files:`
        list - there is no separate sequence column, so the SELECT below asks
        for `rowid` order by name rather than trusting whatever order an
        index lookup hands back). It is empty whenever no image asset
        resolved to a picture at all - no image row, every image missing on
        disk, Pillow absent in standalone, or every image gated out for
        naming a living person - so the viewer can never show what the Files
        list itself would have hidden; it reuses that list's own entries
        rather than re-resolving the file, so a missing/omitted image
        degrades identically in both places."""
        entries: list[dict] = []
        candidates: list[tuple[int, dict]] = []   # (rank, entry) for resolvable images
        recordings: list[dict] = []
        for f in self.conn.execute(
            'SELECT path, role, copy, date_edtf, is_primary, original_filename '
            'FROM source_files WHERE source_id = ? ORDER BY rowid', (sid,)
        ):
            if not f['path']:
                continue
            # A recording first, before anything reads its name: on the
            # shared site one SPEC §19 holds back is never named.
            if Path(f['path']).suffix.lower() in _RECORDING_SUFFIXES:
                entry = self._recording_entry(sid, f, page_dir)
                if self.linked:
                    entry['path'] = f['path']
                entries.append(entry)
                recordings.append({'path': f['path'], 'original_filename': f['original_filename'],
                                   'entry': entry})
                continue
            # Standalone: skip images co-tagged to a living person in the photo catalog.
            # Same bug shape as _file_entry/_standalone_image_entry's fallback
            # branches (Codex review, PR #149 finding 4): only the FILE's
            # presentability is degraded here (it names a living person), not
            # the indexed date/role/copy facts about it, so the fixed message
            # is composed onto _role_note via _with_role_note rather than
            # replacing it outright.
            if not self.linked and (self._is_living_tagged_photo(f['path'])
                                    or self._path_group_withheld(f['path'])):
                entries.append({
                    'label': Path(f['path']).name,
                    # A neutral note: the reason may be a sealed version of
                    # the same photo, or a person who is not living (a
                    # by-request relative), and the page must not say who or
                    # why - only that the picture stays home.
                    'note': _with_role_note('image kept in the archive',
                                            _role_note(f['role'], f['copy'], f['date_edtf'])),
                    'link_href': None,
                    'thumb_href': None,
                    'path': f['path'],
                })
                continue
            entry = self._file_entry(f['path'], f['role'], f['copy'], f['date_edtf'], page_dir)
            if entry is None:   # standalone image needing a derivative
                entry = self._standalone_image_entry(
                    sid, f['path'], f['role'], f['copy'], f['date_edtf'], page_dir)
            # Workbench: the archive-relative path drives the per-file 'open'
            # (OS editor via /api/open) affordance the wireframe specifies.
            entry['path'] = f['path']
            entries.append(entry)
            is_image = Path(f['path']).suffix.lower() in _IMAGE_SUFFIXES
            if is_image and entry.get('thumb_href'):
                # The record's own main image first: without it, a record
                # repaired by `fha source set-primary` still showed its back
                # as the portrait, because the back was listed first (#210
                # review).
                role = (f['role'] or '').strip().lower()
                candidates.append((0 if f['is_primary'] else 1 if role == 'front' else 2, entry))
                # An image is going into a shareable snapshot, past the
                # living-person gate at the top of this loop.
                self._warn_if_published_photo_went_unchecked()
        scans = [entry for _rank, entry in sorted(candidates, key=lambda c: c[0])]
        # Players are numbered in file order, so a link from another page
        # (`#play-rec-1-872`) always finds the same recording.
        n = 0
        for rec in recordings:
            if rec['entry'].get('audio_href'):
                n += 1
                rec['entry']['audio_id'] = f'rec-{n}'
                self.recording_hrefs[(sid, rec['path'])] = rec['entry']['audio_href']
        self.recording_files[sid] = recordings
        return entries, scans

    # - event page (SPEC §15a, §21a) -

    def _event_place_html(self, view: PublicEvent, page_dir: Path) -> str:
        """The event's place as the owner wrote it: linked to its place page
        when it is a registered place, else the words written. A link that
        names no place shows nothing (lint W176 tells the owner). A shared
        build names a restricted place's public parent (`_shared_place`)."""
        if view.place:
            return str(self._place_html(None, view.place, page_dir))
        written = (view.place_written or '').strip()
        if written and not id_type_of(written):
            text, lid = self._shared_place(written, None)
            if text is None:
                return str(self._place_html(None, lid, page_dir))
            return _escape(written)
        return ''

    def _event_link(self, eid: str, page_dir: Path) -> str:
        """The event's public title, linked to its page."""
        view = self.event_views[eid]
        href = html.escape(_rel_href(self.events_dir / _page_filename(eid), page_dir), quote=True)
        return f'<a href="{href}">{_escape(view.title)}</a>'

    def _event_date(self, view: PublicEvent) -> tuple[str | None, str | None, str | None]:
        """(EDTF, date_min, date_max) for the event: its own date, else the
        earliest dated public member claim's (as `fha views timeline` does)."""
        if view.id not in self._event_dates:
            self._event_dates[view.id] = self._work_out_event_date(view)
        return self._event_dates[view.id]

    def _work_out_event_date(self, view: PublicEvent) -> tuple[str | None, str | None, str | None]:
        if view.date:
            try:
                lo, hi = edtf_bounds_strict(view.date)
            except (ValueError, TypeError):
                return view.date, None, None    # lint W175 names the bad date
            return view.date, lo, hi
        best = None
        for cid in view.claims:
            row = self.conn.execute('SELECT date_edtf, date_min, date_max FROM claims WHERE id = ?',
                                    (cid,)).fetchone()
            if row is not None and row['date_min'] and (best is None
                                                        or row['date_min'] < best['date_min']):
                best = row
        if best is None:
            return None, None, None
        return best['date_edtf'], best['date_min'], best['date_max']

    def build_event_page(self, eid: str) -> None:
        """Write events/{e-id}.html: a relative can read the wedding once, with
        who was there, its story, its photos and the records of it.

        Everything on it comes from the shared reader's public view
        (`self.event_views`, SPEC §21a): the people it may name, the story with
        living and restricted names already anonymized, and only the
        sources, claims and photos this site shows on their own. A living
        guest is not listed and no count says anyone was left off."""
        self._page_label = f'events/{eid}.html'
        view = self.event_views[eid]
        page_dir = self.events_dir
        self._footnotes = {}          # the story's citations become numbered footnotes
        self._footnote_seq = []

        story_html = None
        if view.story:
            render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
            embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
            # Drafts and private fences are already cut by the reader.
            story_html = _prose_to_html(view.story, render, embed, drop_private=True,
                                        keep_event=self._event_public) or None

        claims = []
        for cid in view.claims:
            c = self.conn.execute(
                'SELECT id, type, value, date_edtf, place_id, place_text, source_id, confidence '
                'FROM claims WHERE id = ?', (cid,)).fetchone()
            if c is None:
                continue
            value = _scrub_internal_encoding(c['value'] or '')
            if not self.linked and self._claim_unworded(c['id']):
                value = self._markup(self._unworded_claim_html(c['id'], c['type'], page_dir))
            claims.append({
                'type': c['type'], 'value': value, 'date': c['date_edtf'] or '',
                'place': self._place_html(c['place_text'], c['place_id'], page_dir),
                'source_html': (self._markup(self._source_link(c['source_id'], page_dir))
                                if c['source_id'] else ''),
                'confidence': c['confidence'] or '',
            })

        for sid in view.sources:      # every member record, cited or not, is listed
            if sid in self.source_meta and sid in self.source_pages:
                self._footnote_number(sid)
        sources = self._footnote_list(page_dir)

        photos = []
        for _sid, path in view.photos:
            if not self.linked and self._path_group_withheld(path):
                continue
            entry = self._photo_entry({'path': path, 'caption': ''}, page_dir)
            if entry:
                photos.append(entry)
        # Photos marked `RELATED: e-…` for this event and for the family site,
        # under the strips' rules (`_photo_strip`); one already shown as a
        # member record's picture is not repeated.
        shown = {p['href'] for p in photos}
        photos += [p for p in self._photo_strip(self._related_photo_rows([eid]), page_dir)
                   if p['href'] not in shown]

        date, _lo, _hi = self._event_date(view)
        subjects = set(view.subjects)
        ctx = {
            'display_id': fmt_id_display(eid), 'title': view.title, 'kind': view.kind,
            'date': date or '', 'group': view.group,
            'place_html': self._markup(self._event_place_html(view, page_dir)),
            'subjects': [self._markup(self._person_link(p, page_dir)) for p in view.subjects],
            'others': [self._markup(self._person_link(p, page_dir))
                       for p in view.people if p not in subjects],
            'story_html': self._markup(story_html) if story_html else None,
            'claims': claims, 'sources': sources, 'photos': photos,
        }
        self._write_page(self.events_dir / _page_filename(eid), 'event.html',
                         {'event': ctx, 'root_prefix': '..'})
        self._footnotes = None

    def _events_of_source(self, sid: str) -> list[str]:
        """The shown events this source is a member record of, by date."""
        return self._sorted_event_ids(e for e, v in self.event_views.items() if sid in v.sources)

    def _sorted_event_ids(self, eids) -> list[str]:
        def key(eid: str):
            _d, lo, _hi = self._event_date(self.event_views[eid])
            return (0 if lo else 1, lo or '', fold_accents(self.event_views[eid].title).lower(), eid)
        return sorted(eids, key=key)

    # - person page -

    def build_person_page(self, pid: str) -> None:
        """Render one person page (TOOLING §12) - curated persons, plus
        stub-tier persons in workbench mode (see the person_pages build)."""
        self._page_label = f'persons/{pid}.html'
        row = self.person_meta[pid]
        page_dir = self.persons_dir
        self._footnotes = {}          # start this page's source-footnote numbering
        self._footnote_seq = []

        # The quote sits at the top of the page, so it takes the first
        # footnote number.
        recordings = self._person_recordings(pid, page_dir)
        quote = self._person_quote(pid, page_dir, {r['audio_id'] for r in recordings})
        # The owner's summary line sits right under the name, so it is
        # rendered next, before anything else takes a footnote number: a
        # source cited only there still gets its entry in the Sources list.
        # It goes through the page's own link reader, so a linked living or
        # restricted relative is anonymized as in the biography (SPEC §21a).
        name = row['name'] or fmt_id_display(pid)
        alt_names, tags, summary_line = self._person_header_meta(pid, name)
        summary_line_html = (self._markup(_inline_html(
            summary_line, lambda tok, disp=None: self.render_token(tok, page_dir, disp)))
            if summary_line else None)
        summary = self._person_summary(pid, page_dir)
        (biography_html, stories_html, research_html, biography_raw,
         stories_entries, research_entries) = self._person_prose(row, page_dir)
        timeline = self._person_timeline(pid, page_dir, {r['audio_id'] for r in recordings})
        # #130: whether this page shows the "low confidence" and/or
        # "unconfirmed" badges at all - person.html's own legend paragraph
        # only earns its place on a page that actually carries one of them
        # (a reader who has never met this vocabulary should not be handed
        # an explanation for marks that are not even on the page). Checked
        # across BOTH surfaces a badge can appear on: the Born/Died/Married
        # summary block (low-confidence only - `_person_summary` is
        # accepted-only, so an unconfirmed claim never reaches it) and
        # the Timeline (both marks). `.get` on the summary row because a
        # missing/provisional row carries no 'confidence' key at all.
        has_qa_badges = (
            any(row_out.get('confidence') == 'low' for row_out in summary)
            or any(e['unconfirmed'] or e['confidence'] == 'low'
                   for group in timeline for e in group['entries'])
        )
        has_place_history = any(e.get('kind') == 'context'
                                for group in timeline for e in group['entries'])
        sources = self._person_sources(pid, page_dir)
        family = self._person_family(pid, page_dir)
        photos = self._person_photos(pid, page_dir)
        related_photos = self._person_related_photos(pid, page_dir, photos)
        vitals = self._vitals_cached(pid)
        # Show died or buried, never both (#606): a burial row stays only
        # when no death is known.
        # Only a sourced death replaces the burial: an unsourced estimate
        # (a workbench `provisional` row) never hides a proved burial.
        if any(r['label'] == _VITAL_LABELS['death'] and not r.get('missing')
               and not r.get('provisional') for r in summary):
            summary = [r for r in summary if r['label'] != _VITAL_LABELS['burial']]
        # One Ahnentafel walk feeds both charts: the horizontal pedigree (subject +
        # parents + grandparents, slots 1-7) and the deeper radial fan. The pedigree
        # is then widened into a family chart with the subject's spouse(s) and
        # children (win 1) - the fan stays ancestors-only (a fan has no natural
        # place to hang a descendant wing).
        ahnen, missing_parent_of = self._build_ahnentafel(
            pid, max(self.fan_generations, 2), page_dir, private_cards=True)
        ped_labels = {n: e for n, e in ahnen.items() if n < 8}
        ped_missing = {n: c for n, c in missing_parent_of.items() if n < 8}
        wings = self._build_family_wings(pid, page_dir)
        has_pedigree = len(ped_labels) > 1 or wings['spouses'] or wings['children']
        pedigree = (self._markup(_tag_chart(_render_pedigree_svg(
                        ped_labels, wings['spouses'], wings['children'],
                        missing_parent_of=ped_missing, workbench=self.workbench),
                        _chart_name(name, 'family-chart')))
                   if has_pedigree else None)
        # Same condition _render_pedigree_svg uses for its SVG aria-label (a
        # sighted reader on the page and a screen-reader user on the SVG must
        # be told the same truth about what the chart contains): a subject
        # with a recorded spouse or child gets the family-chart heading, an
        # ancestors-only chart gets the honest 'Ancestors' heading instead of
        # the old unconditional 'Family'.
        chart_title = 'Family' if (wings['spouses'] or wings['children']) else 'Ancestors'
        fan = (self._markup(_tag_chart(_render_fan_svg(ahnen, self.fan_generations, span_deg=self.fan_degrees),
                                       _chart_name(name, 'ancestor-fan')))
               if len(ahnen) > 1 else None)
        # "Where the family came from" (chart plan 08-12): only when at least
        # one ancestor's birth country is known.
        heritage_rows = self._heritage_rows(ahnen, max(self.fan_generations, 2)) if len(ahnen) > 1 else []
        has_heritage = any(name not in (_HERITAGE_UNKNOWN, _HERITAGE_UNTRACED)
                           for r in heritage_rows for name in r['counts'])
        heritage = self._markup(_tag_chart(_render_heritage_svg(heritage_rows), _chart_name(name, 'heritage'))) if has_heritage else None
        shown_pids = [e['pid'] for n, e in ahnen.items() if n > 1 and e.get('pid')]
        heritage_repeats = len(set(shown_pids)) < len(shown_pids)
        # "Who overlapped": a bar per relative on one time line, drawn only
        # when at least two people have dates to compare.
        lifespan_rows, lifespan_omitted = self._build_lifespan_rows(pid, wings, page_dir)
        lifespan = None
        if len(lifespan_rows) >= 2:
            lifespan = {'svg': self._markup(_tag_chart(_render_lifespan_svg(lifespan_rows),
                                                         _chart_name(name, 'who-overlapped'))),
                        'omitted': lifespan_omitted,
                        'chart': _chart_name(name, 'who-overlapped')}
        # The plain-words key goes under a chart only when that chart fades someone.
        chart_weak_key = (_WEAK_LINE_KEY if has_pedigree and _any_weak_slot(ped_labels, 2) else None)
        fan_weak_key = (_WEAK_LINE_KEY if fan and _any_weak_slot(ahnen, self.fan_generations)
                        else None)
        # Descendant explorer (#115): demoted from the home page (which now
        # carries the marriage-aware ancestor pedigree instead) to a
        # per-person opt-in link - the same `_build_tree_data`/fha-tree.js/
        # tree-adapter.js pipeline UNCHANGED, just re-seeded on THIS person
        # instead of the old apex-of-root_person. `_make_tree_ctx` already
        # returns None for a person with no descendant edges at all, so the
        # link/section simply does not render for a leaf of the tree - no
        # extra check needed here. `max_hops=_DESCENDANT_TREE_MAX_HOPS` is a
        # generous safety net, not a display bound (#152 review fix, P2): the
        # data stays complete (memoized `relationships` queries keep the walk
        # affordable - see that constant's own comment), and `initial_depth`
        # below is what actually bounds the client's initial paint.
        #
        # The family explorer (chart plan 08-10): a person with descendants
        # sees them below, and their own parents, grandparents and further
        # back above, in one picture. It is offered only to a person with
        # descendants, as before; their ancestors alone are already on the
        # family chart and the fan. `data/tree_{p}_descendants.json` is
        # still written, so anything that reads that file keeps working.
        family_tree = None
        if self._make_tree_ctx(pid, 'descendants', _DESCENDANT_TREE_MAX_HOPS, page_dir,
                               f'Descendants of {name}', initial_depth=4,
                               chart_name=_chart_name(name, 'descendants')):
            family_tree = self._make_tree_ctx(
                pid, 'hourglass', _DESCENDANT_TREE_MAX_HOPS, page_dir,
                f"{name}'s family: ancestors above, descendants below", initial_depth=4,
                chart_name=_chart_name(name, 'family'))

        ctx = {
            'display_id': fmt_id_display(pid), 'name': name,
            'alt_names': alt_names, 'tags': tags,
            'portrait': self._profile_photo_href(pid, page_dir),
            'portrait_note': self._portrait_note(pid, page_dir),
            'family_strip': self._person_family_strip(pid, page_dir),
            'kinship': self._person_kinship(pid),
            'pedigree': pedigree,
            'pedigree_chart': _chart_name(name, 'family-chart') if pedigree else None,
            'chart_title': chart_title,
            'chart_weak_key': chart_weak_key,
            'fan': fan,
            # The switch only earns its place once a side runs past the
            # parent, otherwise it would fade nothing but one other parent.
            'fan_modes': bool(fan and (fan.count('fan-line-paternal') > 1
                                       or fan.count('fan-line-maternal') > 1)),
            'heritage': heritage, 'heritage_repeats': heritage_repeats,
            'heritage_chart': _chart_name(name, 'heritage') if heritage else None,
            'lifespan': lifespan,
            'fan_weak_key': fan_weak_key,
            'fan_chart': _chart_name(name, 'ancestor-fan') if fan else None,
            'family_tree': family_tree,
            'summary': summary,
            # The page header (#606): one line of years and age, the
            # owner's summary, and a page with almost nothing on it says so.
            'years': _chart_lifespan(vitals, ' to '),
            'age_text': _age_at_death_text(vitals),
            'summary_line': summary_line_html,
            # A birth or later name keeps its word (née, later); the other
            # spellings read "also recorded as".
            'alt_labelled': [a for a in alt_names if a.split(' ', 1)[0] in ('né', 'née', 'later')],
            'alt_plain': [a for a in alt_names if a.split(' ', 1)[0] not in ('né', 'née', 'later')],
            'given': _invite_name(name),
            'thin': not (biography_html or stories_html
                         or any(g['entries'] for g in timeline)),
            'last_updated': self._person_last_reviewed(pid),
            'burial_visit': self._burial_visit(pid, page_dir),
            'biography_html': self._markup(biography_html) if biography_html else None,
            'stories_html': self._markup(stories_html) if stories_html else None,
            'research_html': self._markup(research_html) if research_html else None,
            # Workbench-only per-entry views of the same two append-logs:
            # one edit button per entry (empty lists in standalone builds).
            'stories_entries': [{'html': self._markup(e['html']), 'raw': e['raw']}
                                for e in stories_entries],
            'research_entries': [{'html': self._markup(e['html']), 'raw': e['raw']}
                                 for e in research_entries],
            # Linked-or-workbench (issue #117): open questions naming this
            # person, from notes/questions.md and every person's own research
            # file alike. Gated on `linked` (workbench always implies
            # linked - see the constructor), not narrowed to `workbench`
            # alone: a '## Q:' block still carries no `restricted:` field of
            # its own, and its `context:` can hold sensitive detail about a
            # living third party, but `--linked` is already this codebase's
            # trust boundary for real-but-unvetted content (same one
            # `drop_private=not self.linked` and `_person_is_redacted` rely
            # on) - an owner's own local `--linked` preview never leaves
            # their machine, so it is an acceptable home for this until a
            # privacy field lands. Narrower than that (`open_review_count`
            # below): that field is a workbench editing-queue affordance, not
            # unvetted research content, so it stays workbench-only.
            'open_questions': [{'heading': q['heading'], 'file': q['file'],
                                'html': self._markup(q['html'])}
                               for q in (self._person_open_questions(pid, page_dir)
                                         if self.linked else [])],
            'timeline': timeline, 'sources': sources, 'family': family, 'photos': photos, 'related_photos': related_photos,
            'recordings': recordings, 'quote': quote,
            'has_play': bool(recordings or (quote and quote['play'])
                             or any(e.get('listen') for g in timeline for e in g['entries'])),
            'has_qa_badges': has_qa_badges,
            'has_family_rows': any(e.get('kind') == 'family'
                                   for group in timeline for e in group['entries']),
            'has_place_history': has_place_history,
            # The workbench is the owner's private view, so its ring needs
            # no fha.yaml switch; the switch is for the shared site.
            'completeness': (self._person_completeness(pid)
                             if self.show_rings or self.workbench else None),
            # Workbench-only fields (harmless in standalone - the template gates
            # every use on `workbench`): the record's on-disk relpath for the
            # "open file" button and living value for the "change..." affordance.
            # replace: keep the emitted path platform-independent (the index
            # stores the building OS's separators; committed fixtures must not
            # churn between machines).
            'record_relpath': str(row['path']).replace('\\', '/'),
            'living': (row['living'] or 'unknown'),
            'milestone_sources': self._person_milestone_sources(pid) if self.workbench else [],
            'biography_raw': biography_raw if self.workbench else '',
            # Wireframe wb-pointer: how many suggested claims naming this person
            # wait in the review queue (0 renders nothing).
            'open_review_count': (self.conn.execute(
                "SELECT COUNT(DISTINCT c.id) FROM claims c "
                "JOIN claim_persons cp ON c.id = cp.claim_id "
                f"WHERE cp.person_id = ? AND c.status = 'suggested' AND NOT {PARKED_CLAIM_SQL}",
                (pid,)
            ).fetchone()[0] if self.workbench else 0),
            'is_stub': (row['tier'] or '') == 'stub',
            'contribute_href': (contribution_mailto(self.contact_email, name, pid)
                                if self.contact_email and not self.linked else None),
            **self._person_research_ctx(pid, name),
        }
        self._write_page(self.persons_dir / _page_filename(pid), 'person.html',
                         {'person': ctx, 'root_prefix': '..'})
        self._footnotes = None        # footnotes are strictly person-page-scoped

    def _person_recordings(self, pid: str, page_dir: Path) -> list[dict]:
        """So the family can hear Grandpa on his own page: a player for each
        recording he is listed as a speaker on that plays on this build
        (SPEC §19, the source page's own verdict and its stripped copy), oldest
        source first. Someone only talked about on a tape is on `people:`,
        not `speakers:`, and gets none."""
        out: list[dict] = []
        for sid in self.speaker_sources.get(pid, []):
            if not self._recording_is_public(sid):
                continue
            row = self.source_meta[sid]
            title = row['title'] or fmt_id_display(sid)
            for rec in self.recording_files.get(sid, []):
                entry = rec['entry']
                if not entry.get('audio_id'):
                    continue
                out.append({
                    'title_html': self._markup(self._cite_source(sid, page_dir, in_display=title)),
                    'audio_href': _rehome_href(entry['audio_href'], self.sources_dir, page_dir),
                    'audio_type': entry['audio_type'],
                    'audio_id': self._person_audio_id(sid, entry['audio_id']),
                    'date': _humanize_edtf(row['date_edtf']) if row['date_edtf'] else '',
                })
        return out

    @staticmethod
    def _person_audio_id(sid: str, source_audio_id: str) -> str:
        """The player id on a person page for the source page's `rec-1`:
        `rec-{sid}-1`, unique however many sources the page plays."""
        return f'rec-{sid}-{source_audio_id.removeprefix("rec-")}'

    def _listen_link(self, sid: str | None, anchor: str | None, page_dir: Path,
                     players: set[str]) -> dict | None:
        """A link to the minute a fact was said, on its source page
        (`#play-rec-1-872`), for an anchor that gives a time in a recording
        that plays on this build. `audio_id` names this page's own player for
        it when the page has one, so a click plays it here."""
        if not sid or not anchor:
            return None
        sid = normalize_id(sid)
        recordings = self.recording_files.get(sid)
        if not recordings:
            return None
        play = self._play_link(anchor, recordings)
        if play is None:
            return None
        audio_id = self._person_audio_id(sid, play['audio_id'])
        href = _rel_href(self.sources_dir / _page_filename(sid), page_dir)
        return {'href': f'{href}#play-{play["audio_id"]}-{play["seconds"]}',
                'audio_id': audio_id if audio_id in players else None,
                'seconds': play['seconds']}

    def _person_quote(self, pid: str, page_dir: Path, players: set[str]) -> dict | None:
        """A short quote in the person's own words under his name: the first
        `quotes:` entry (SPEC A.10) he speaks, in the order his recordings are
        listed. Shown under the recording's rule less the owner's yes to play
        it, since printed words are ordinary cited text; on the shared site a
        quote from a source that names anyone withheld is left out whole."""
        for sid in self.speaker_sources.get(pid, []):
            info = self.recordings.get(sid, {})
            if not info.get('quotes_public'):
                continue
            for q in info.get('quotes', []):
                if q['speaker'] != pid:
                    continue
                return {'text': q['text'],
                        'source_html': self._markup(self._source_link(sid, page_dir)),
                        'play': (self._listen_link(sid, q['anchor'], page_dir, players)
                                 if self._recording_is_public(sid) else None)}
        return None

    def _completeness_context(self) -> dict:
        """The completeness engine's read of the index (`_lib.completeness_
        context`), made once per build and shared by every ring.

        A shared build sets aside every claim a public page would not show
        (`_claim_is_private`) before any check reads it. Otherwise a ring
        could say "birth record found" for a person whose only birth record
        the owner marked private, or "marriage found" from a marriage record
        whose other spouse is living and so never reaches her timeline,
        telling every visitor that evidence exists which no page shows. A
        record her page does show, without its wording because it also names
        a living informant (`_claim_unworded`), counts. The claim is
        relabelled rather than dropped, so every structure that names it
        still resolves and no counting mode ever sees it.

        Only private claims are relabelled, never merely unreviewed ones: the
        engine reads suggested claims too when it decides what kind of
        record a source is (a death certificate is known by its death entry,
        reviewed or not), and its accepted-only counting already keeps them
        out of the score. The linked preview counts everything, as `fha
        metrics` does."""
        if self._completeness_ctx is None:
            ctx = completeness_context(self.conn)
            if not self.linked:
                claims = {}
                for cid, claim in ctx['claims'].items():
                    if (self._claim_is_private(cid, claim['source_id'])
                            or self._claim_verdicts.get(cid) == CLAIM_WITHHELD):
                        claim = {**claim, 'status': 'withheld'}
                    claims[cid] = claim
                ctx = {**ctx, 'claims': claims}
            self._completeness_ctx = ctx
        return self._completeness_ctx

    def _claim_is_private(self, claim_id, source_id) -> bool:
        """Is this claim kept off every shared page whatever its status: a
        claim marked `restricted`, or one on a restricted, DNA, by-request or
        not-for-publication source? The status-free half of
        `_claim_row_is_publishable`, for a caller that judges review status
        itself (the completeness context). A claim naming a withheld person
        is the caller's other check, as the timeline's SQL filter is."""
        if normalize_id(str(claim_id)) in self.restricted_claims:
            return True
        return self._source_hard_restricted(source_id)

    def _claim_unworded(self, claim_id) -> bool:
        """Is this a claim a shared page shows without its own wording: a
        record about deceased people that also names a living or unknown
        one, such as a godparent at a baptism (`_lib.claim_people_verdict`)?

        Its wording usually names everyone on the record ("Thomas Hartley
        born, godparent ..."), so the page writes the people it is about in
        its place (`_unworded_claim_html`) and keeps the date and place.
        Always False in a linked build, which shows everything."""
        return self._claim_verdicts.get(claim_id) == CLAIM_UNWORDED

    def _shown_claim_people(self, claim_id) -> list[str]:
        """The people on a claim a shared page may name, in the claim's own
        order: everyone `_person_is_redacted` does not withhold. A linked
        build names everyone."""
        out = []
        for row in self.conn.execute(
                'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position',
                (claim_id,)):
            pid = row['person_id']
            meta = self.person_meta.get(pid)
            if not self.linked and meta is not None and self._person_is_redacted(meta):
                continue
            out.append(pid)
        return out

    def _unworded_claim_html(self, claim_id, claim_type, page_dir: Path) -> str:
        """What a shared page writes in place of an unworded claim's wording:
        the people the record is about, linked ("Calvin Hartley and Ethel
        Moore" for their marriage). Only they are named, so the living
        witness or godparent never is (`_lib.claim_subjects`)."""
        rows = self.conn.execute(
            'SELECT person_id, role FROM claim_persons WHERE claim_id = ? ORDER BY position',
            (claim_id,)).fetchall()
        shown = set(self._shown_claim_people(claim_id))
        about = [pid for pid in claim_subjects(claim_type, claim_role_pairs(
            (r['person_id'], r['role']) for r in rows)) if pid in shown]
        return ' and '.join(self._person_link(pid, page_dir) for pid in about)

    def _person_completeness(self, pid: str) -> dict | None:
        """The completeness ring and its legend for one person page, or None.

        The five checks come from the shared engine (`_lib.person_
        completeness`, accepted claims only - the settled view, TOOLING §7a),
        so the ring and `fha metrics` agree. `_person_is_redacted` is asked
        first and nothing is computed for anyone it withholds: a living or
        unknown person (merges followed) in every build, and in a shared
        build a restricted one too (the linked preview reads no restriction
        markers, so there it is the living rule alone). In the linked
        preview a living person still has a page, and a ring there would
        invite exactly the "is she still alive?" reading the living rule
        exists to prevent. A stub (workbench pages)
        gets none either: rings are for the curated people the site is
        about. The ring reads the checks' own detail words, which name no
        one, so a ring never carries a name the page would redact. A shared
        build shows visitors a few plain words per check (`_lib.completeness_
        public_phrase`: "no marriage record"), never the owner's detail, which
        can name a command to run; the linked preview keeps the full detail,
        as `fha metrics` does.

        The workbench adds, under each check that is not found or only partly
        found, what would fill it: the kinds of record that answer that check
        (`_COMPLETENESS_FILL_RECORDS`), and, when the suggestions still on
        the Review page would raise the check, a pointer to that page, since
        the record is already in the archive and only the owner's review
        stands between it and the ring. That is the engine's `review-queue`
        mode: a parked claim has left the queue, so it does not count there,
        and a link to a queue without it would be a dead end. Both readings
        come from the one context, so a parked entry still tells the engine
        what kind of record its source is, as it does for the ring itself.
        The score stays accepted-only."""
        row = self.person_meta.get(pid)
        if row is None or (row['tier'] or '') != 'curated' or self._person_is_redacted(row):
            return None
        ctx = self._completeness_context()
        if pid not in ctx['persons']:
            return None   # a merged record: its claims count on the survivor's page
        result = person_completeness(ctx, pid)
        waiting: dict[str, bool] = {}
        if self.workbench:
            queue = person_completeness(ctx, pid, mode='review-queue')['checks']
            waiting = {a['check']: (_COMPLETENESS_STATE_RANK.get(q['state'], 0)
                                    > _COMPLETENESS_STATE_RANK.get(a['state'], 0))
                       for a, q in zip(result['checks'], queue)}
        checks = []
        for c in result['checks']:
            entry = {'label': COMPLETENESS_CHECK_LABELS[c['check']],
                     'state': c['state'],
                     'word': COMPLETENESS_STATE_WORDS.get(c['state'], c['state']),
                     'detail': (completeness_public_phrase(c) if not self.linked
                                else c.get('detail') or '')}
            if self.workbench and c['state'] in ('missing', 'partial'):
                entry['look_for'] = _COMPLETENESS_FILL_RECORDS.get(c['check'], '')
                entry['waiting_review'] = waiting.get(c['check'], False)
            checks.append(entry)
        return {'ring': self._markup(completeness_ring_svg(
                    result, size=64, public=not self.linked)),
                'checks': checks,
                'met': result['met'], 'applicable': result['applicable']}

    def _person_last_reviewed(self, pid: str) -> str | None:
        """The latest day an accepted claim about this person was reviewed,
        for the page's "last updated" line: read from the records, so two
        builds of one archive print the same date."""
        rows = self.conn.execute(
            'SELECT c.id, c.source_id, c.reviewed FROM claim_persons cp '
            'JOIN claims c ON cp.claim_id = c.id '
            "WHERE cp.person_id = ? AND c.status = 'accepted' AND c.reviewed IS NOT NULL",
            (pid,)).fetchall()
        dates = []
        for r in rows:
            # A shared build counts only claims a page may show, with the
            # filters the Key facts rows use, so the date never tells a reader
            # a hidden record exists or when it was handled.
            if not self.linked and (
                    normalize_id(str(r['id'])) in self.restricted_claims
                    or self._source_hard_restricted(r['source_id'])
                    or self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD):
                continue
            value = str(r['reviewed']).strip()
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}.*', value):
                dates.append(value[:10])
        return max(dates) if dates else None

    def _person_header_meta(self, pid: str, display_name: str) -> tuple[list[str], list[str], str | None]:
        """Alternate-name lines and editorial tag pills for the page header, read
        from the person `.md` front-matter (the index carries neither). Names come
        from `name_at_birth` (né/née), `married_name` (later), and the
        `also_known_as` / `name_variants` lists; tags from `tags`. Only non-redacted
        curated people get a page, so no living person's aliases surface; a
        `restricted` name variant (e.g. a deadname) is still dropped in standalone."""
        row = self.person_meta.get(pid)
        if not row:
            return [], [], None
        try:
            rec = read_record(self.archive_root / row['path'],
                               on_decode_error=_ignore_decode_error)
        except Exception as e:  # noqa: BLE001 - defensive; read_record does not
            # raise once on_decode_error is supplied, short of a genuine bug
            self.messages.append(
                f'WARNING: could not read {row["path"]} ({e}); this person\'s '
                f'alternate names and editorial tags are omitted from their page.')
            return [], [], None
        if rec.get('undecodable'):
            # This one speaks where its silent neighbours (`_provisional_vital`,
            # `_person_hypothesis_ties`, `_build_family_wings`) do not, and the
            # difference is what the message SAYS, not which file it names.
            # `_person_prose` reads this same file earlier in the same
            # `build_person_page` and warns about it - but its line ends
            # "skipping its prose", which a reader can fairly take as the whole
            # cost. The header is a second, visibly separate part of the page,
            # so a second line naming what else went missing is information,
            # not an echo. It costs one extra line per broken file per build
            # (this helper runs once per page), which is the noise the
            # per-vital and per-ancestor helpers had to avoid.
            self.messages.append(
                f'WARNING: could not read {row["path"]} (this file isn\'t saved '
                f'as UTF-8 text - a Windows editor\'s default encoding, often '
                f'cp1252, is the usual cause); this person\'s alternate names '
                f'and editorial tags are omitted from their page. Open it and '
                f'save it again choosing UTF-8, then run `fha site` again.')
            return [], [], None
        meta = rec['meta']
        restricted = set() if self.linked else self.restricted_names.get(pid, set())
        seen = {display_name.strip().lower()}
        alts: list[str] = []

        def norm(x) -> tuple[str, bool]:
            """(name, is_restricted). A variant may be a plain string or a
            `{value, restricted}` mapping - e.g. a deadname carrying `restricted`."""
            if isinstance(x, dict):
                v = x.get('value')
                r = str(x.get('restricted', '')).strip().lower() not in ('', 'false', 'none', '0')
                return (str(v).strip() if v else ''), r
            return (str(x).strip() if x else ''), False

        def add(label: str, value) -> None:
            v, item_restricted = norm(value)
            k = v.lower()
            if not v or k in seen:
                return
            if same_name_key(v) in restricted or (item_restricted and not self.linked):
                return          # a restricted variant (deadname) never leaves a standalone build
            seen.add(k)
            alts.append(f'{label} {v}'.strip())

        add('né' if (row['sex'] or '').strip().lower() == 'm' else 'née', meta.get('name_at_birth'))
        add('later', meta.get('married_name'))
        for key in ('also_known_as', 'name_variants'):
            val = meta.get(key)
            for a in (val if isinstance(val, list) else ([val] if val else [])):
                add('', a)
        raw = meta.get('tags')
        tags = ([str(t).strip() for t in raw if str(t).strip()] if isinstance(raw, list)
                else [raw.strip()] if isinstance(raw, str) and raw.strip() else [])
        # The owner's one-line summary (SPEC §9): his own words, shown as
        # written. A list or a multi-line value is lint's W193, not shown.
        # read_record turns a YAML `No` into the text 'false'; the strict
        # parse keeps it a boolean, which is no summary at all.
        try:
            strict = parse_frontmatter_strict(
                (self.archive_root / row['path']).read_text(encoding='utf-8-sig')) or {}
        except (OSError, UnicodeDecodeError):
            strict = {}
        summary = strict.get('summary', meta.get('summary'))
        summary = (str(summary).strip() if isinstance(summary, (str, int, float))
                   and not isinstance(summary, bool)
                   and '\n' not in str(summary).strip() else None) or None
        return alts, tags, summary

    def _claim_is_own_vital(self, pid: str, claim_id: str, claim_type: str) -> bool:
        """Is this vital claim a record of THIS person, or of somebody else it
        also names?

        A birth certificate names the baby, both parents and the informant; a
        death certificate names the deceased, the widow and the child who
        reported it; a marriage licence names the couple and both sets of
        parents. Listing all of them in `persons:` is correct - `persons:` is
        the index of who a claim is about (SPEC §8.3) - so "which claims name
        this person" is the wrong question to ask when filling in his own
        Born/Died/Married. Asking it put a son's birth date in his mother's
        summary box and printed it under her name on the family chart (#126).

        `_lib.claim_is_own_vital` is the shared rule - the same one the GEDCOM
        writer, the WikiTree infoboxes and `fha views tree` read, so a person's
        page and their export cannot disagree about whose birthday it is. It
        says yes for a claim whose `roles:` map says nothing at all: the legacy
        claim, where the honest answer is that the archive does not know, and
        the honest rendering is the one this build has always produced.
        """
        return claim_is_own_vital(
            self.conn, pid, claim_id, claim_type, self._vital_subjects)

    # - searches on other websites (workbench only) -

    def _research_meta(self, pid: str) -> dict | None:
        """The person's frontmatter, or None when it cannot be read.

        Reads through `_provisional_vital`'s record cache, so a person whose
        file is read for several things on one page is parsed once."""
        self._provisional_vital(pid, 'restricted')    # fills the cache
        rec = self._provisional_record_cache.get(pid)
        return rec['meta'] if rec else None

    def _research_person_ok(self, pid: str, *, deceased_only: bool) -> bool:
        """May this person's details go into a link to another website?

        Never for a restricted or by-request person, and a record that cannot
        be read counts as restricted (the same fail-closed rule the shared
        site uses). With `deceased_only`, never for a living or unknown person
        either: a relative's name goes into a search only when `living:` says
        false."""
        row = self.person_meta.get(pid)
        meta = self._research_meta(pid)
        if row is None or meta is None or row['merged_into']:
            return False
        if _is_restricted_value(meta.get('restricted')):
            return False
        return not deceased_only or (row['living'] or 'unknown') == 'false'

    def _research_name(self, pid: str, *, birth_name: bool = False) -> tuple[str, str]:
        """(first given name, surname) of a person for a search. For a woman
        the surname her records name her at birth (`name_at_birth`) when she
        has one, since that is what the records of her family use."""
        row = self.person_meta[pid]
        name = (row['name'] or '').strip()
        if is_placeholder_name(name):
            return '', ''
        meta = self._research_meta(pid) or {}
        surname = person_surname(name, row['surname']) or ''
        if birth_name and _research_public_name(meta, 'name_at_birth'):
            surname = person_surname(_research_public_name(meta, 'name_at_birth')) or surname
        given = bracket_given_name(name)
        if ' ' in given:          # "Mrs. Doe": a title and a surname, no given name
            given = ''
        return _research_known(given), _research_known(surname)

    @staticmethod
    def _research_year(date_min: str | None, date_max: str | None) -> int | None:
        """The middle year of a claim's date range ("about 1840" is 1840), or
        None when the range cannot honestly be one year give or take two: an
        open end ("before 1840" runs from year 1), "unknown", a whole century
        ("18XX"), or a span wider than ten years. A search with no year is
        better than one that looks in the wrong decade."""
        try:
            lo, hi = int(str(date_min)[:4]), int(str(date_max or date_min)[:4])
        except ValueError:
            return None
        if lo <= 1 or hi >= 9999 or hi - lo > 10:
            return None
        return (lo + hi) // 2

    @classmethod
    def _research_year_of(cls, edtf: str | None) -> int | None:
        """`_research_year` of a date as typed; None for a date that does not
        read (a typo such as `1902-13` must not stop the workbench building)."""
        if not edtf:
            return None
        try:
            return cls._research_year(*edtf_bounds_strict(str(edtf)))
        except (ValueError, TypeError):
            return None

    def _research_claim_ok(self, claim_id, source_id) -> bool:
        """May this claim's date and place go into a search link? Not when the
        claim, or its source, is marked restricted or by-request (the shared
        site withholds those too), and not when the source cannot be read,
        since then nobody can say which of its claims were marked private.

        The workbench is built as a linked site, which does not read the
        per-claim markers (`_load_restriction_markers`), so this reads each
        source a person's claims come from, once per build."""
        if not source_id:
            return True
        cache = self._research_private_claims_cache
        if source_id not in cache:
            cache[source_id] = None                  # unreadable or private
            row = self.source_meta.get(source_id)
            if row is not None and not row['restricted'] and row['path']:
                path = self.archive_root / row['path']
                _marker, trouble = read_restriction_marker(path)
                rec = None
                if trouble is None:
                    try:
                        rec = read_record(path, on_decode_error=_ignore_decode_error)
                    except Exception:   # noqa: BLE001 - any failure reads as private
                        rec = None
                if (rec is not None and not rec.get('undecodable')
                        and not rec['parse_errors']
                        and not _is_restricted_value(rec['meta'].get('restricted'))):
                    cache[source_id] = {
                        normalize_id(str(c.get('id', ''))) for c in rec['claims']
                        if isinstance(c, dict) and _is_restricted_value(c.get('restricted'))}
        private = cache[source_id]
        return private is not None and normalize_id(str(claim_id)) not in private

    def _person_research_ctx(self, pid: str, name: str) -> dict:
        """The page's "Look for ... on other websites" keys. Empty outside the
        workbench: the shared site never carries a link to another website's
        search, because a reader's page must not send a relative's name anywhere."""
        subject = self._person_research_subject(pid) if self.workbench else None
        if not subject:
            return {'research_links': [], 'research_living': False, 'research_given': ''}
        links = research_search_links(subject)
        last = self._research_last_searches(pid)
        for link in links:
            # What "Nothing found" files: the person, the site's own label and
            # what was typed in (workbench.js reads this off the link).
            link['args'] = {'person_id': pid, 'repository': link['label'],
                            'terms': research_search_terms(subject, link['key']),
                            'result': 'nil'}
            link['searched'] = last.get(link['label'].casefold(), '')
        return {
            'research_links': links,
            'research_living': (self.person_meta[pid]['living'] or 'unknown') != 'false',
            'research_given': subject.get('given') or name,
        }

    _SEARCH_OUTCOME = {'nil': 'searched {date}: nothing found',
                       'found': 'searched {date}: found a record',
                       'partial': 'searched {date}: partly searched',
                       'staged': 'searched {date}: saved a record to the inbox',
                       # SPEC §17c: these two are still to do, never "already searched".
                       'unavailable': 'tried {date}: could not be searched, still to do',
                       'requested': 'asked for the records {date}, still to do'}

    def _research_last_searches(self, pid: str) -> dict[str, str]:
        """For this person, the latest logged search at each website, as the
        words shown beside its link ("searched 2026-11-22: nothing found"),
        keyed by the website's name in lower case. So he sees what he already
        tried before he clicks."""
        try:
            rows = self.conn.execute(
                "SELECT date, repository, result FROM search_log WHERE person_id = ? "
                "ORDER BY date, rowid", (pid,)).fetchall()
        except sqlite3.Error:
            return {}
        out: dict[str, str] = {}
        for r in rows:                                # later rows overwrite earlier ones
            kind = str(r['result'] or '').split(' ', 1)[0].lower()
            out[str(r['repository'] or '').strip().casefold()] = self._SEARCH_OUTCOME.get(
                kind, 'logged {date}').format(date=r['date'])
        return out

    def _person_research_subject(self, pid: str) -> dict | None:
        """What a search on another website may say about this person, or None
        when no search should be offered at all.

        For the owner: the workbench page offers links to other genealogy
        websites, and a click sends what is in the link to that website. So a
        living or unknown person goes out as a name and nothing else (no years,
        places or relatives), a restricted or by-request person is never
        offered, and a parent or spouse is named only when `living:` says
        false. The caller passes the result to `_lib.research_search_links`."""
        row = self.person_meta.get(pid)
        if row is None or not self._research_person_ok(pid, deceased_only=False):
            return None
        given, surname = self._research_name(pid)
        if not (given or surname):
            return None
        subject: dict = {'given': given, 'surname': surname}
        if (row['living'] or 'unknown') != 'false':
            return subject                            # name only
        meta = self._research_meta(pid) or {}
        married = _research_known(person_surname(_research_public_name(meta, 'married_name')) or '')
        if married:
            subject['married_surname'] = married

        # Own vitals: the best accepted birth (else baptism) and death (else burial).
        rows = [r for r in self.conn.execute(
            "SELECT c.id, c.source_id, c.type, c.date_edtf, c.date_min, c.date_max, c.place_id, "
            "c.place_text, c.confidence FROM claims c JOIN claim_persons cp ON c.id = cp.claim_id "
            "WHERE cp.person_id = ? AND c.status = 'accepted' AND COALESCE(c.negated, 0) = 0 "
            "AND c.type IN ('birth','death','marriage','baptism','burial') ORDER BY c.id",
            (pid,)) if self._claim_is_own_vital(pid, r['id'], r['type'])
            and self._research_claim_ok(r['id'], r['source_id'])]
        best: dict[str, sqlite3.Row] = {}
        for r in sorted(rows, key=vital_pick_key):
            best.setdefault(r['type'], r)
        places: list[str] = []
        for kind, fallbacks in (('birth', ('birth', 'baptism')), ('death', ('death', 'burial'))):
            claim = next((best[t] for t in fallbacks if t in best), None)
            year = place = None
            if claim is not None:
                year = (self._research_year(claim['date_min'], claim['date_max'])
                        if claim['date_min'] else self._research_year_of(claim['date_edtf']))
                place = self._place_label(claim['place_text'], claim['place_id'])
            else:                                     # the unsourced estimate on the record
                est = self._provisional_vital(pid, kind)
                year = self._research_year_of(est)
                place = self._provisional_vital(pid, f'{kind}_place')
            if year:
                subject[f'{kind}_year'] = year
            if place:
                subject[f'{kind}_place'] = place
                places.append(place)

        # Parents (genetic first) and the first spouse, only when deceased.
        parents = self.conn.execute(
            "SELECT r.other_id, c.subtype FROM relationships r "
            "LEFT JOIN claims c ON c.id = r.claim_id "
            "WHERE r.person_id = ? AND r.rel = 'parent'", (pid,)).fetchall()
        for p in sorted(parents, key=lambda x: (not is_genetic_parent_subtype(x['subtype']),
                                                x['other_id'])):
            prow = self.person_meta.get(p['other_id'])
            if prow is None or not self._research_person_ok(p['other_id'], deceased_only=True):
                continue
            role = {'m': 'father', 'f': 'mother'}.get((prow['sex'] or '').strip().lower())
            if role is None or f'{role}_given' in subject or f'{role}_surname' in subject:
                continue
            g, sn = self._research_name(p['other_id'], birth_name=(role == 'mother'))
            if g:
                subject[f'{role}_given'] = g
            if sn:
                subject[f'{role}_surname'] = sn
        spouses = self.conn.execute(
            "SELECT r.other_id, r.claim_id, c.source_id, c.type, c.date_min, c.date_max, "
            "c.place_id, c.place_text FROM relationships r LEFT JOIN claims c ON c.id = r.claim_id "
            "WHERE r.person_id = ? AND r.rel = 'spouse' "
            "ORDER BY r.date_start IS NULL, r.date_start, r.other_id", (pid,)).fetchall()
        for sp in spouses:
            srow = self.person_meta.get(sp['other_id'])
            if srow is None or not self._research_person_ok(sp['other_id'], deceased_only=True):
                continue
            g, sn = self._research_name(
                sp['other_id'], birth_name=(srow['sex'] or '').strip().lower() == 'f')
            if g:
                subject['spouse_given'] = g
            if sn:
                subject['spouse_surname'] = sn
            if sp['type'] == 'marriage' and self._research_claim_ok(sp['claim_id'], sp['source_id']):
                year = self._research_year(sp['date_min'], sp['date_max'])
                place = self._place_label(sp['place_text'], sp['place_id'])
                if year:
                    subject['marriage_year'] = year
                if place:
                    subject['marriage_place'] = place
                    places.append(place)
            break
        # Every place the page's own accepted claims name, for Geneteka's province.
        for r in self.conn.execute(
                "SELECT DISTINCT c.id, c.source_id, c.place_id, c.place_text FROM claims c "
                "JOIN claim_persons cp ON c.id = cp.claim_id "
                "WHERE cp.person_id = ? AND c.status = 'accepted'", (pid,)):
            if not self._research_claim_ok(r['id'], r['source_id']):
                continue
            label = self._place_label(r['place_text'], r['place_id'])
            if label and label not in places:
                places.append(label)
        if places:
            subject['places'] = places
        return subject

    def _person_picked_vitals(self, pid: str) -> dict[str, sqlite3.Row]:
        """The one accepted claim that speaks for each of a person's vitals
        (birth, death, marriage, baptism, burial), after every filter the
        shared site applies. The summary box and the "Buried at" block both
        read this, so a page can never show one burial in its box and send a
        visitor to a different grave below it."""
        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        rows = self.conn.execute(
            "SELECT c.id, type, value, date_edtf, date_min, date_max, place_id, place_text, "
            "source_id, confidence "
            "FROM claims c "
            "JOIN claim_persons cp ON c.id = cp.claim_id "
            f"WHERE cp.person_id = ? AND c.status = 'accepted' "
            "AND COALESCE(c.negated, 0) = 0 "
            f"AND c.type IN ('birth','death','marriage','baptism','burial') {living_filter} "
            "ORDER BY c.id",
            (pid,),
        ).fetchall()
        rows = [r for r in rows if self._claim_is_own_vital(pid, r['id'], r['type'])]
        # Standalone: withold vitals whose only support is a withheld source; a fact
        # established exclusively by a restricted/DNA/publication_ok=false source must
        # not appear as a public datum with the citation silently redacted. A
        # restricted CLAIM is withheld too, regardless of its source.
        if not self.linked:
            # Show the vital even when its source is withheld (the citation is
            # redacted); withhold only a restricted claim or a hard-restricted
            # source (DNA / by-request / publication_ok:false). A vital about a
            # withheld person is already excluded by `living_filter` above.
            rows = [r for r in rows
                    if normalize_id(str(r['id'])) not in self.restricted_claims
                    and not self._source_hard_restricted(r['source_id'])]
        by_type: dict[str, sqlite3.Row] = {}
        for r in sorted(rows, key=vital_pick_key):
            by_type.setdefault(r['type'], r)   # the most exact accepted of each type
        return by_type

    def _person_summary(self, pid: str, page_dir: Path) -> list[dict]:
        """Accepted vital claims as the summary block (birth/death/marriage/…).

        Accepted-only in EVERY mode, deliberately - unlike the timeline, where
        the workbench also shows reviewed-but-open claims marked. The summary block is the
        person's settled headline facts; a parked vital belongs in the
        timeline (tagged) and the review surfaces, not the headline. When a
        type has several accepted claims, the most exact one wins
        (`_lib.vital_pick_key`, #201: narrowest date, then confidence, then
        claim id). The claim id keeps the pick deterministic, so the
        committed example fixtures do not churn between rebuilds.

        Negated claims are excluded (COALESCE(c.negated, 0) = 0): a confirmed
        absence - a `--negated` birth minted as "not born in 1900" - is not a
        settled headline fact, and rendering it as `Born 1900` would assert the
        very thing the claim denies. Same posture as wikitree's spacetime and
        template exclusions.

        Claims of somebody ELSE's vital are excluded too (`_claim_is_own_vital`,
        #126). The SQL still gathers every accepted vital NAMING the person -
        it has to, since only the claim's whole `roles:` map can answer the
        question - and the filter runs over the result, before the
        first-of-each-type pick, so a relative's record cannot win the slot and
        thereby suppress the person's own.
        """
        by_type = self._person_picked_vitals(pid)
        claim_persons: dict[str, str] = {}
        if self.workbench:
            # Raw person lists per claim, for the sourced-row edit affordance's
            # prefill (only the picked claims reach a row).
            for r in by_type.values():
                prs = self.conn.execute(
                    'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position',
                    (r['id'],)).fetchall()
                claim_persons[r['id']] = ','.join(fmt_id_display(p['person_id']) for p in prs)
        summary = []
        for t in _VITAL_ORDER:
            if t in by_type:
                r = by_type[t]
                row_out = {
                    'label': _VITAL_LABELS[t],
                    # #144 finding 4: a vital claim WITH a date_edtf shows that
                    # structured date as-is (base.html's own legend explains
                    # its bracket/tilde/question-mark notation - it is not
                    # prose and must not be translated to "before ..."
                    # phrasing). Only the free-text FALLBACK - a vital claim
                    # with no date_edtf at all - can carry the raw internal
                    # encoding a reader was never meant to see, so only that
                    # branch is scrubbed.
                    # A record that also names a living person keeps its
                    # wording home (`_claim_unworded`): the date, or nothing.
                    'value': self._vital_when(r),
                    'place': self._place_html(r['place_text'], r['place_id'], page_dir),
                    'source_html': self._markup(self._source_link(r['source_id'], page_dir)) if r['source_id'] else '',
                    'confidence': r['confidence'] or '',
                    'provisional': False,
                    'missing': False,
                }
                if self.workbench:
                    # The wireframe puts an edit affordance on EVERY summary
                    # row (owner complaint, live review 2026-07-16). A sourced
                    # vital's edit opens the claim editor prefilled with the
                    # claim's own data - editing the actual claim, not minting
                    # a duplicate (resolving the round-2 codex concern that
                    # removed the link: the modal now carries claim context).
                    row_out.update({
                        'claim_id': fmt_id_display(r['id']),
                        'claim_type': r['type'],
                        'value_raw': r['value'] or '',
                        'date_raw': r['date_edtf'] or '',
                        'place_text_raw': self._place_label(r['place_text'], r['place_id']),
                        'place_id_raw': fmt_id_display(r['place_id']) if r['place_id'] else '',
                        'persons_ids': claim_persons.get(r['id'], ''),
                    })
                summary.append(row_out)
        # Workbench only (owner decision 2026-07-10, plan 17 BUILD §2.2/§8.3): a
        # provisional birth/death - the unsourced `birth:`/`death:` frontmatter
        # estimate a human knows before the record exists - is surfaced marked
        # "estimate - unsourced", but ONLY for a vital that has no accepted claim
        # yet (a sourced claim supersedes the estimate everywhere). This never
        # runs in standalone or plain --linked: the published site stays
        # claims-only, so an unsourced estimate never leaves the machine.
        if self.workbench:
            # One source of truth (AGENTS_TOOLING.md symmetry rule): which vitals
            # get a provisional slot is `_lib.PROVISIONAL_VITAL_FIELDS`, not a
            # literal repeated here. Sorted for determinism - a frozenset's
            # iteration order is not guaranteed stable across runs.
            provisional_shown: set[str] = set()
            for t in sorted(PROVISIONAL_VITAL_FIELDS):
                if t in by_type:
                    continue   # a sourced claim wins - the estimate is superseded
                est = self._provisional_vital(pid, t)
                place = self._provisional_vital(pid, f'{t}_place') or ''
                # A place-only estimate (birth_place: with no birth:) is still
                # a row - the new set-estimate flags write either field alone.
                # Date and place stay SEPARATE fields all the way down: folding
                # them into one display string fed the edit modal an `mdate` of
                # "1923 - Kansas", which `person.estimate` rejects (codex round
                # 1). The template joins them for display and prefills
                # mdate/mplace independently.
                if est or place:
                    summary.append({
                        'label': _VITAL_LABELS[t],
                        'value': est or '',
                        'place': place,
                        'date_raw': est or '',
                        'place_raw': place,
                        'source_html': '',
                        'provisional': True,
                        'missing': False,
                    })
                    provisional_shown.add(t)
            # Wireframe (person.html "Died - not recorded / add"): a core vital
            # with neither a claim nor an estimate still gets a row, visibly
            # absent and one click from being filled. Only the big three - an
            # absent baptism/burial is normal, not a gap worth a row.
            for t in ('birth', 'marriage', 'death'):
                if t in by_type or t in provisional_shown:
                    continue
                summary.append({
                    'label': _VITAL_LABELS[t], 'value': '', 'place': '',
                    'source_html': '', 'provisional': False, 'missing': True,
                })
            # Keep the summary in the canonical vital order even after appending.
            order = {label: i for i, label in enumerate(
                _VITAL_LABELS[t] for t in _VITAL_ORDER)}
            summary.sort(key=lambda row: order.get(row['label'], 99))
        return summary

    def _vital_when(self, r: sqlite3.Row) -> str:
        """When a picked vital happened, as the summary box shows it: the
        structured date, else the record's own words ("Spring of the flood
        year"). The graves list uses the same, so the two never disagree."""
        return r['date_edtf'] or (
            '' if not self.linked and self._claim_unworded(r['id'])
            else _scrub_internal_encoding(r['value'] or ''))

    # - graves to visit -

    def _place_coords(self, lid: str | None) -> tuple[float, float, str] | None:
        """Where a place is on the map: its own coordinates, else those of the
        first place it sits `within:` that has some. A cemetery nobody has
        pinned still sends a visitor to its town. Returns (lat, lon, the
        l-id that gave them), or None.

        A shared build never uses a restricted place's coordinates (SPEC
        §15): the walk starts at the first place above it that is not
        restricted, so a pin for a private address lands on its town."""
        seen: set[str] = set()
        lid = self._public_place(lid)
        while lid and lid in self.place_meta and lid not in seen:
            seen.add(lid)
            row = self.place_meta[lid]
            if row['lat'] is not None and row['lon'] is not None:
                return row['lat'], row['lon'], lid
            lid = row['within']
        return None

    def _place_hierarchy(self, lid: str) -> str:
        """The place's own hierarchy, else that of the first place it sits
        `within:` that has one ("Fairview, Kansas" for its cemetery)."""
        seen: set[str] = set()
        while lid and lid in self.place_meta and lid not in seen:
            seen.add(lid)
            row = self.place_meta[lid]
            if row['hierarchy']:
                return row['hierarchy']
            lid = row['within']
        return ''

    @staticmethod
    def _map_links(lat: float, lon: float, zoom: int = 12) -> dict[str, str]:
        """OpenStreetMap links for one point. The place page uses zoom 12
        (a town), a grave zoom 16. Directions leave the visitor's own
        starting point blank for them to fill in. Both need the internet."""
        return {
            'map_url': f'https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map={zoom}/{lat}/{lon}',
            'directions_url': f'https://www.openstreetmap.org/directions?to={lat}%2C{lon}',
        }

    def _grave_place(self, burial: sqlite3.Row, page_dir: Path) -> dict | None:
        """Where one picked burial is, for the person page and the graves
        list: the registered place with its hierarchy and links, or the
        words the claim was written with. None when it names no place.

        A shared build shows a burial at a restricted place (SPEC §15) at the
        nearest public place above it, and with no place when there is none
        (`_shared_place`), so the graves list never names it."""
        text, lid = self._shared_place(burial['place_text'], burial['place_id'])
        if lid and lid in self.place_meta:
            coords = self._place_coords(lid)
            name = self.place_names.get(lid) or fmt_id_display(lid)
            hierarchy = self._place_hierarchy(lid)
            lead = name.lower() + ','
            if hierarchy.lower().startswith(lead):
                hierarchy = hierarchy[len(lead):].strip()   # do not say the name twice
            elif hierarchy.lower() == name.lower():
                hierarchy = ''
            out = {'key': lid, 'name': name, 'hierarchy': hierarchy, 'registered': True,
                   'coords': coords is not None, 'map_url': '', 'directions_url': ''}
            if lid in self.place_pages:
                href = _rel_href(self.places_dir / _page_filename(lid), page_dir)
                out['html'] = self._markup(
                    f'<a href="{html.escape(href, quote=True)}">{_escape(name)}</a>')
            else:
                out['html'] = self._markup(_escape(name))
            if coords:
                out.update(self._map_links(coords[0], coords[1], 16))
            return out
        text = _scrub_internal_encoding(text or '').strip()
        if not text:
            return None
        return {'key': None, 'name': text, 'hierarchy': '', 'registered': False,
                'coords': False, 'map_url': '', 'directions_url': '',
                'html': self._markup(_escape(text))}

    def _burial_visit(self, pid: str, page_dir: Path) -> dict | None:
        """The "Buried at ... Map, Directions" line for one person page: only
        when the picked accepted burial (the one the summary box shows) names
        a registered place that has a map position, its own or its town's."""
        burial = self._person_picked_vitals(pid).get('burial')
        if burial is None:
            return None
        place = self._grave_place(burial, page_dir)
        if place is None or not place['coords']:
            return None
        return place

    def _graves(self) -> list[dict]:
        """Every family grave, grouped by burial place, for graves.html;
        empty when there are none (then there is no page and no link).
        Worked out once per build. Same people and same picked burial as the
        person pages: nobody living, unknown, restricted, by-request or
        merged away, and only accepted claims the summary box would show."""
        if self._graves_cache is not None:
            return self._graves_cache
        page_dir = self.out_dir
        self._footnotes = None            # sources here are named links, not footnotes
        groups: dict[object, dict] = {}
        for pid in sorted(self.person_pages):
            meta = self.person_meta[pid]
            if meta['merged_into'] or (meta['living'] or '') in ('true', 'unknown'):
                continue
            if not self.linked and self._person_is_redacted(meta):
                continue
            picked = self._person_picked_vitals(pid)
            burial = picked.get('burial')
            if burial is None:
                continue
            place = self._grave_place(burial, page_dir)
            if place is None:
                continue
            death = picked.get('death')
            name = meta['name'] or fmt_id_display(pid)
            row = {
                'person_html': self._markup(self._person_link(pid, page_dir)),
                # A structured date reads "buried 1901"; with none, the
                # record's own words stand alone (they are a sentence, and
                # "buried Ada was buried ..." would read as nonsense).
                'burial_date': burial['date_edtf'] or '',
                'burial_words': '' if burial['date_edtf'] else self._vital_when(burial),
                'death_date': (death['date_edtf'] or '') if death is not None else '',
                'death_words': ('' if death is None or death['date_edtf']
                                else self._vital_when(death)),
                'source_html': (self._markup(self._source_link(burial['source_id'], page_dir))
                                if burial['source_id'] else ''),
                'sort': (burial['date_min'] or '9999', fold_accents(name).lower(), pid),
            }
            if place['registered']:
                group = groups.setdefault(place['key'], {**place, 'rows': []})
                # The plot as the record wrote it ("Fairview Cemetery,
                # Section B, Lot 47") is what a visitor needs at the gate,
                # unless it is the words for a private place.
                written = self._shared_place(burial['place_text'], burial['place_id'])[0]
                written = _scrub_internal_encoding(written or '').strip()
                if written and written.lower() != place['name'].lower():
                    row['place_text'] = written
            else:
                # Burials at a place nobody registered: one list at the end,
                # each row keeping the place as it was written.
                group = groups.setdefault(None, {
                    'key': None, 'name': 'Other burial places', 'registered': False, 'rows': []})
                row['place_text'] = place['name']
                row['sort'] = (place['name'].lower(),) + row['sort']
            group['rows'].append(row)
        ordered = sorted(
            (g for g in groups.values() if g['registered']),
            key=lambda g: (fold_accents(g['name']).lower(), g['key']))
        ordered += [g for g in groups.values() if not g['registered']]
        for g in ordered:
            g['rows'].sort(key=lambda r: r['sort'])
        self._graves_cache = ordered
        return ordered

    def build_graves_page(self) -> None:
        """Write graves.html when anyone has an accepted burial to list."""
        self._page_label = 'graves.html'
        groups = self._graves()
        if not groups:
            return
        self._write_page(self.out_dir / 'graves.html', 'graves.html',
                         {'root_prefix': '.', 'groups': groups})

    # - family map -

    def _map_data(self) -> dict | None:
        """The family map's pins: where the family's records put people,
        at the places that have a map position. None when no pin would
        show (then there is no page and no link). Worked out once per build.

        Returns {'places': [...], 'unmapped': [...], 'journeys': [...],
        'undated_total': n, 'unplaced_total': n}. A pin is a registered
        place with its own coordinates; a claim at a place without any (a
        cemetery nobody pinned) counts on the first place it sits `within:`
        that has some, the rule the graves list uses, so nothing is placed
        by a guess. Places with records but no position on their chain go in
        `unmapped`, listed under the map.

        A claim places only the people it is about (`_lib.claim_subjects`:
        its own person on a birth or burial, the people under `subject`,
        `head` or `household_member` on anything else), so a child named on
        his father's census line gets no pin from it. A claim counts when it
        places at least one person this build shows. Accepted claims only, in
        every build: a pin reads as settled fact. A shared build also applies
        the place page's filters (no claim withheld for who it names, no
        restricted claim, no hard-restricted source) and never places a
        hidden person, so a place whose records are all about hidden people
        has no pin, and a count is the same as if they were not on the
        records at all. People are listed only when they have a page.

        The same records, read per person, give each journey
        (`_map_journeys`); they come in the timeline's order, so records on
        one date keep it."""
        if self._map_done:
            return self._map_cache
        self._map_done = True
        hidden_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        rows = self.conn.execute(
            "SELECT c.id, c.type, c.place_id, c.source_id, c.date_edtf, c.date_min, "
            "c.date_max FROM claims c "
            "WHERE c.place_id IS NOT NULL AND c.place_id != '' "
            "AND COALESCE(c.negated, 0) = 0 AND c.status = 'accepted' "
            f"{hidden_filter} ORDER BY {claim_date_order_sql('c')}").fetchall()
        pins: dict[str, dict] = {}
        unmapped: dict[str, int] = {}
        # p-id -> [(claim row, the pin it lands on or None)], timeline order.
        lives: dict[str, list[tuple[sqlite3.Row, str | None]]] = {}
        for c in rows:
            if c['place_id'] not in self.place_meta:
                continue
            if not self.linked and (self._source_hard_restricted(c['source_id'])
                                    or normalize_id(str(c['id'])) in self.restricted_claims):
                continue
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            placed: list[str] = []
            for pid in claim_subjects(c['type'], pairs):
                meta = self.person_meta.get(pid)
                if meta is None or (not self.linked and self._person_is_redacted(meta)):
                    continue
                placed.append(self._shown_row(meta)['id'])
            if not placed:
                continue
            coords = self._place_coords(c['place_id'])
            for pid in dict.fromkeys(placed):
                if self._map_traveller(pid):
                    lives.setdefault(pid, []).append((c, coords[2] if coords else None))
            if coords is None:
                # Listed under the first place a shared build may show, so a
                # restricted address is never named in the list (SPEC §15).
                shown = self._public_place(c['place_id'])
                if shown is not None:
                    unmapped[shown] = unmapped.get(shown, 0) + 1
                continue
            pin = pins.setdefault(coords[2], {'events': 0, 'people': {}})
            pin['events'] += 1
            for pid in dict.fromkeys(placed):
                if pid in self.person_pages:
                    pin['people'][pid] = pin['people'].get(pid, 0) + 1
        if not pins:
            self._map_cache = None
            return None

        def place_name(lid: str) -> str:
            return self.place_names.get(lid) or fmt_id_display(lid)

        def by_name(lid: str):
            return (fold_accents(place_name(lid)).lower(), lid)

        def href(target: Path) -> str:
            return _rel_href(target, self.out_dir)

        places = []
        for lid in sorted(pins, key=by_name):
            meta = self.place_meta[lid]
            pin = pins[lid]
            people = sorted(
                pin['people'].items(),
                key=lambda kv: (-kv[1], fold_accents(self.person_meta[kv[0]]['name'] or '').lower(),
                                kv[0]))
            places.append({
                'id': lid, 'name': place_name(lid),
                'label': meta['hierarchy'] or place_name(lid),
                'lat': meta['lat'], 'lon': meta['lon'],
                'href': href(self.places_dir / _page_filename(lid)),
                'events': pin['events'],
                'people': [{'name': self.person_meta[pid]['name'] or fmt_id_display(pid),
                            'href': href(self.persons_dir / _page_filename(pid))}
                           for pid, _n in people[:_MAP_PEOPLE_PER_PIN]],
                'more_people': max(0, len(people) - _MAP_PEOPLE_PER_PIN),
            })
        self._map_cache = {
            'places': places,
            'unmapped': [{'id': lid, 'name': place_name(lid),
                          'href': href(self.places_dir / _page_filename(lid)),
                          'events': unmapped[lid]}
                         for lid in sorted(unmapped, key=by_name)],
        }
        self._map_cache.update(self._map_journeys(lives, href))
        return self._map_cache

    def _map_traveller(self, pid: str) -> bool:
        """Whether the family map draws a journey for this person: someone
        with a page whose record says `living: false`. A living or unknown
        person never gets one, not even in the private preview; a shared
        build has already left out the restricted and by-request (`placed`
        holds only people it shows), and a stub has no page."""
        meta = self.person_meta.get(pid)
        return (pid in self.person_pages and meta is not None
                and (meta['living'] or '') == 'false')

    def _map_journeys(self, lives: dict, href) -> dict:
        """Each journey on the family map: the places a person's own records
        put them, in date order, as a line from pin to pin.

        `lives` holds, for each person `_map_traveller` allows, the records
        `_map_data` let through (accepted, shown, about this person) in the
        timeline's order, each with the pin it lands on. A record at a place
        with no map position on its `within:` chain counts in `unplaced`, one
        with no usable date in `undated`; neither is drawn. The rest are
        stops, ordered by `_journey_when` (the middle of the date) with the
        timeline's order breaking ties, and records in a row at one pin are
        one stop from its first year to its last. Two stops or more make a
        journey; one stop draws no line.

        A record the shared build withholds never reached `lives`, so a line
        runs straight past it and no count includes it. The totals count
        each record once, however many people it places."""
        journeys = []
        undated_ids: set = set()
        unplaced_ids: set = set()
        for pid, entries in lives.items():
            dated = []
            undated = unplaced = 0
            for c, lid in entries:
                if lid is None:
                    unplaced += 1
                    unplaced_ids.add(c['id'])
                    continue
                when = _journey_when(c['date_edtf'], c['date_min'], c['date_max'])
                if when is None:
                    undated += 1
                    undated_ids.add(c['id'])
                    continue
                dated.append((when, lid, c['type']))
            dated.sort(key=lambda d: d[0])   # stable: equal dates keep the timeline's order
            stops: list[dict] = []
            for (year, _key), lid, ctype in dated:
                if stops and stops[-1]['place'] == lid:
                    stops[-1]['year_to'] = year
                    if ctype not in stops[-1]['what']:
                        stops[-1]['what'].append(ctype)
                    continue
                stops.append({'place': lid, 'year_from': year, 'year_to': year,
                              'what': [ctype]})
            if len(stops) < 2:
                continue
            name = self.person_meta[pid]['name'] or fmt_id_display(pid)
            journeys.append(((fold_accents(name).lower(), pid), {
                'name': name,
                'href': href(self.persons_dir / _page_filename(pid)),
                'life': self._map_life(pid),
                'stops': stops, 'undated': undated, 'unplaced': unplaced,
            }))
        journeys.sort(key=lambda kj: kj[0])
        return {'journeys': [j for _k, j in journeys], 'undated_total': len(undated_ids),
                'unplaced_total': len(unplaced_ids)}

    def _map_life(self, pid: str) -> str:
        """The years of a life for the map's journey picker, from the birth
        and death the person page's summary shows: "1840-1941", "born 1840",
        "died 1941", or ''."""
        vitals = self._person_picked_vitals(pid)

        def year(kind: str) -> int | None:
            row = vitals.get(kind)
            when = row and _journey_when(row['date_edtf'], row['date_min'], row['date_max'])
            return when[0] if when else None

        born, died = year('birth'), year('death')
        if born and died:
            return f'{born}-{died}'
        if born:
            return f'born {born}'
        return f'died {died}' if died else ''

    def build_map_page(self) -> None:
        """Write map.html when at least one place has a pin. The pins go into
        the page as inline JSON (`_json_for_script`), which vendor/fha-map.js
        draws over the vendored world outline; the same places are listed as
        plain links, grouped by country (the last part of the place's full
        name), for a reader without script and for printing."""
        self._page_label = 'map.html'
        data = self._map_data()
        if data is None:
            return
        groups: dict[str, list[dict]] = {}
        for p in data['places']:
            parts = [x.strip() for x in p['label'].split(',')]
            country = parts[-1] if len(parts) > 1 and parts[-1] else ''
            groups.setdefault(country, []).append(p)
        ordered = [{'country': k or 'Other places', 'places': groups[k]}
                   for k in sorted(groups, key=lambda k: (k == '', fold_accents(k).lower()))]
        payload = {'version': 1, 'places': data['places'], 'journeys': data['journeys'],
                   'undated_total': data['undated_total'],
                   'unplaced_total': data['unplaced_total']}
        years = _journey_years(data['journeys'])
        if years:
            payload['years'] = years
        note = (_journey_note(data['undated_total'], data['unplaced_total'])
                if data['journeys'] else '')
        self._write_page(self.out_dir / 'map.html', 'map.html', {
            'root_prefix': '.',
            'map': {'data_json': self._markup(_json_for_script(payload)),
                    'groups': ordered, 'unmapped': data['unmapped'],
                    'has_journeys': bool(data['journeys']), 'journey_note': note,
                    'years': years},
        })

    def _provisional_vital(self, pid: str, field: str) -> str | None:
        """Read one provisional (unsourced) `birth:`/`death:` estimate from a
        person's frontmatter, or None. Non-load-bearing family knowledge
        (SPEC §9, `PROVISIONAL_VITAL_FIELDS`); the index does not carry it, so it
        is read from the record file on demand and only in workbench mode.

        This is asked up to four times per person page (birth/death x
        date/place - `PROVISIONAL_VITAL_FIELDS`), all against the SAME
        record. The parsed record is memoized in `_provisional_record_cache`
        after the first ask so the other three reuse it rather than each
        re-reading and re-parsing the file from disk (audit finding: this
        function's own comment used to note the fourfold repetition as an
        accepted cost rather than caching it - the same duplicate-expensive-
        call shape already fixed once elsewhere in this suite, report.py's
        `places.run_candidates()` case)."""
        row = self.person_meta.get(pid)
        if not row:
            return None
        if pid not in self._provisional_record_cache:
            try:
                rec = read_record(self.archive_root / row['path'],
                                   on_decode_error=_ignore_decode_error)
            except Exception:  # noqa: BLE001 - defensive; see _ignore_decode_error
                rec = None
            if rec is not None and rec.get('undecodable'):
                # Same file `_person_prose` reads for this same page - its own
                # WARNING already names it. Staying quiet here (rather than
                # repeating that warning for each of up to four field asks)
                # is the deliberate choice, not an oversight.
                rec = None
            self._provisional_record_cache[pid] = rec
        rec = self._provisional_record_cache[pid]
        if rec is None:
            return None
        val = rec['meta'].get(field)
        return str(val).strip() if val not in (None, '') else None

    def _person_prose(self, row: sqlite3.Row, page_dir: Path) -> tuple:
        """Biography, Stories and Research Notes HTML, read from the person `.md` body.

        Unaccepted `<!-- AI-DRAFT ... -->` prose is excluded before rendering
        (in both modes - the marker would render as escaped visible junk even
        in the linked preview): a draft is not yet content until `fha confirm
        draft` accepts it. A section that empties after the exclusion renders
        exactly like a person with no such section (the template's
        `{% if %}` guard skips the heading).

        A DAMAGED marker (usually a missing `-->`) means draft can no longer
        be told from accepted prose, so BOTH prose sections are withheld -
        the page renders as if no biography was written - and one warning
        names the file and the fix. The old behavior published the whole
        draft plus the dangling marker; withholding is the only safe
        rendering on a publication path, and the prose returns the moment
        the marker is repaired (or the draft accepted) and the site rebuilt."""
        try:
            rec = read_record(self.archive_root / row['path'],
                               on_decode_error=_raise_friendly_decode_error)
        except Exception as e:
            self.messages.append(f'WARNING: could not read {row["path"]} ({e}); skipping its prose.')
            return '', '', '', '', [], []
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731 - tiny closure
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        # Apply the `<!-- private -->` fence to the whole body BEFORE section
        # extraction. Otherwise an opener that sits above a `## Research Notes`
        # heading is dropped with its parent section, and the extracted body
        # sees only the trailing `<!-- /private -->` - leaving the private
        # text unfenced and publishable on a standalone build.
        body = rec['body']
        stories = rec['stories']
        # The Biography section text exactly AS WRITTEN - private-fence
        # markers and any AI-DRAFT/AI-ACCEPTED markers intact - captured
        # from the UNTOUCHED body before ANY publish-time processing below,
        # for the workbench editor prefill (`person.edit --section
        # biography`'s whole-section REPLACE target). `apply_private_fence`
        # is safe to run AFTER this in workbench mode (`dp` is always False
        # here, since workbench requires linked=True) - it only strips the
        # marker COMMENTS in that mode, never any text - but capturing
        # BEFORE it anyway means the editor prefill still shows a real
        # `<!-- private -->` fence if one is present, not laundered-away
        # plain text a later small edit could re-publish on a standalone
        # build (P2 codex finding, round 7, PR #30 - the round-5 fix here
        # already protected a pending AI-DRAFT the same way).
        bio_as_written = (_extract_section(body, 'Biography') or '').strip()
        # Research Notes' pre-fence content, captured for the SAME reason and
        # at the SAME point as bio_as_written above, plus one more: the
        # unfilled-placeholder check just below (person_section_is_unfilled)
        # must run before apply_private_fence touches the body, because the
        # older Research Notes placeholder embeds a `<!-- private -->` example
        # block - checking post-fence text would never match it in either
        # build mode, once that block has been dropped (standalone) or
        # unwrapped (linked). The workbench per-entry edit rows further down
        # reuse this same capture rather than re-reading the section: two
        # reads of one string is two things to keep in step, and the later
        # one sat AFTER `apply_private_fence` had already run on `body`,
        # which is exactly the ordering hazard this capture exists to avoid.
        research_as_written = (_extract_section(body, 'Research Notes') or '').strip()
        dp = not self.linked
        # Private fences and unaccepted drafts are withheld in ONE pass over
        # the WHOLE body (`withhold_private_and_drafts`): both sets of ranges
        # come from the text as written and are cut once, so a fence can
        # neither hide a draft's end marker (publishing the draft's earlier
        # paragraphs) nor be cut open by a draft (publishing fenced text after
        # it) - and the person page shows exactly what `fha wikitree` and
        # `fha packet` ship (#305 rounds 1-2). Stories is then read back out
        # of the processed body, so a fence opened above its heading holds
        # too. A damaged marker anywhere in the body withholds all three
        # prose sections, as a damaged one in any of them always did.
        problem: str | None = None
        if body:
            body, problem = withhold_private_and_drafts(body, drop_private=dp)
        stories = _extract_section(body, 'Stories') if (body and problem is None) else None
        # A section that holds NOTHING but its own scaffold placeholder text
        # was never actually filled in by a human - render it exactly like an
        # empty section, not like real content (#125). Without this, a
        # freshly-scaffolded person's Biography/Research Notes published the
        # archive owner's own authoring instructions verbatim, as if they
        # were the person's real story - the "unfilled" case `_extract_section`
        # already treats an empty/`*(none yet)*` section as, extended to the
        # OTHER placeholder wording the scaffold writes (see
        # person_section_is_unfilled for why this cannot be a substring/fuzzy
        # test: it must exact-match so real content sharing a few of the
        # scaffold's words still publishes).
        bio = (None if person_section_is_unfilled('Biography', bio_as_written)
               else _extract_section(body, 'Biography'))
        research = (None if person_section_is_unfilled('Research Notes', research_as_written)
                    else _extract_section(body, 'Research Notes'))
        bio = bio.strip() if bio else bio
        stories = stories.strip() if stories else stories
        research = research.strip() if research else research
        if problem is not None:
            self.messages.append(
                f'WARNING: a draft marker in {row["path"]} is damaged ({problem}) - '
                'fix the marker or remove the draft, then rebuild. Until then this '
                "person's Biography, Stories and Research Notes are withheld from the site."
            )
            return '', '', '', '', [], []
        # Private fences were already applied to the whole body above, so
        # _prose_to_html need not re-apply them here.
        biography_html = _prose_to_html(bio, render, embed, drop_private=dp, keep_event=self._event_public) if bio else ''
        stories_html = _prose_to_html(stories, render, embed, drop_private=dp, keep_event=self._event_public) if stories else ''
        research_html = _prose_to_html(research, render, embed, drop_private=dp, keep_event=self._event_public) if research else ''
        # Workbench-only: the same Stories/Research text again, split into
        # its append-log entries so each can carry its own edit button
        # (owner request, review 2026-07-16). The DISPLAY list still comes
        # from the filtered text above (a button only ever names an entry the
        # page actually shows), but each entry's `raw` - the modal's
        # old_text/replacement seed - is matched back to the entry AS WRITTEN
        # on disk: `person.run_edit_note` compares exact paragraphs, so a
        # `<!-- private -->` fence or `<!-- AI-ACCEPTED -->` marker stripped
        # for display would make every edit refuse "entry not found" (and
        # seed a replacement with the markers laundered away - P2 codex
        # finding, round 2, PR #31).
        stories_entries: list[dict] = []
        research_entries: list[dict] = []
        if self.workbench:
            stories_as_written = (rec['stories'] or '')
            stories_entries = self._log_entries_with_raw(
                stories or '', stories_as_written, render, embed, dp)
            research_entries = self._log_entries_with_raw(
                research or '', research_as_written, render, embed, dp)
        # `bio_as_written` (NOT the fence-processed, draft-stripped `bio`
        # used for the render above) is returned alongside the rendered
        # HTML: it is the exact text `person.edit --section biography`
        # would overwrite, private-fence and AI-DRAFT/AI-ACCEPTED markers
        # intact, so the workbench's whole-section REPLACE editor can never
        # silently launder away any of them on a human's small edit.
        return (biography_html, stories_html, research_html, bio_as_written,
                stories_entries, research_entries)

    def _log_entries_with_raw(self, display_section: str, as_written_section: str,
                              render, embed, dp: bool) -> list[dict]:
        """Workbench per-entry edit rows for one Stories/Research append-log.

        Each as-written entry is put through the SAME display filters the
        whole section got (fence markers stripped in workbench mode,
        AI-ACCEPTED markers removed, unaccepted drafts dropped) and used as a
        lookup key, so every shown entry can carry its exact on-disk text as
        `raw`. An entry the filters would hide never becomes a key (it is not
        shown, so no button names it); a display entry with no match falls
        back to its display text, where the edit engine's exact-match rule
        still refuses plainly rather than mis-editing."""
        lookup: dict[str, str] = {}
        for w in split_log_entries(as_written_section or ''):
            filtered = apply_private_fence(w, drop=False)
            filtered, problem = strip_unaccepted_drafts(filtered)
            key = filtered.strip()
            if problem is None and key and key not in lookup:
                lookup[key] = w
        return [
            {'html': _prose_to_html(e, render, embed, drop_private=dp, keep_event=self._event_public),
             'raw': lookup.get(e.strip(), e)}
            for e in split_log_entries(display_section or '')]

    def _person_open_questions(self, pid: str, page_dir: Path) -> list[dict]:
        """This person's open questions (issue #117), rendered through the
        same prose-to-HTML pipeline Research Notes uses, so a `[[P-…]]`
        cross-link and any `<!-- private -->` fence in a question's
        `context:` behave exactly as they do everywhere else on the page.

        Reads `self.person_questions`, built once for the whole build by
        `_load_open_questions` - never called here, so a person with no
        indexed questions costs one dict lookup, not a re-scan of the log.
        Only called from build_person_page when self.linked (see there for
        why - workbench always implies linked, so this covers both); `dp`
        reads `not self.linked` for the same reason every other unredacted
        surface on this page does.
        """
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        dp = not self.linked
        out: list[dict] = []
        for info in self.person_questions.get(pid, []):
            body = _question_block_body(info['block'])
            html = _prose_to_html(body, render, embed, drop_private=dp, keep_event=self._event_public) if body.strip() else ''
            if html:
                out.append({'heading': info['heading'], 'file': info['file'], 'html': html})
        return out

    def _person_timeline(self, pid: str, page_dir: Path,
                         players: set[str] = frozenset()) -> list[dict]:
        """The person's claims grouped by decade (TOOLING §12; same shape as
        `fha views timeline`'s main chronology). Statuses diverge by audience
        (owner decision 2026-07-22): the published standalone timeline shows
        accepted claims only (with a low-confidence indicator - SPEC §8.5's
        "sometimes that's the best we ever get" facts publish, flagged);
        linked/workbench also shows reviewed-but-open claims (`suggested` with
        a `reviewed:` date, SPEC §8.1), clearly marked as unconfirmed.
        Never-reviewed suggested claims never render here in any mode. (`fha
        views timeline`, the private research artifact, tags them with the
        same wording - the divergence is public-vs-working surface,
        not two rules.)

        Three rendering fixes live here (#127, #128, #140; #129's fix is
        template-only, see person.html):
          - #127: each entry carries `place_redundant` - true when the claim's
            own value text already names the place naturally ("moved to
            Millbrook to farm"), decided by `_place_mention_span` (whole
            words, loose punctuation, and - #127 reopened - a match on just
            the place label's LEADING component counts too, so "resided at
            the family home" does not get a redundant trailing "at the
            family home, Cook County, Illinois"; see that function's
            docstring for the full reasoning). The template only appends a
            trailing place mention when this is false, so a place already
            stated in the sentence is never doubled up as a bare "@ Place"
            tag (or, post-#127-reopened, as a same-named "at Place" repeat
            either). When it IS stated in the sentence, `_timeline_value_html`
            moves the place-page link onto those words, so suppressing the
            repeat never costs the reader the link when the place is
            registered and linkable. Most one-off residence/travel claims
            never get a place registered at all (SPEC.md), so `place_id in
            self.place_pages` also gates a second value passed into
            `_timeline_value_html` itself: an unlinkable claim's remainder
            (#127 reopened, finding 1 follow-up; spliced in-sentence rather
            than template-appended since #180 post-merge follow-up, finding
            2 - see that method's docstring). `_place_trailing_remainder`
            returns the label's own droppable qualifier (e.g. ", Dutchess
            County, New York") instead of nothing, and `_timeline_value_html`
            splices it in immediately after the matched mention - not
            tacked onto the end of the whole rendered sentence, which used
            to misattribute the qualifier to whatever place name happened to
            come after the mention instead of the mention itself. A
            coordinated compound ("Trinidad and Tobago") has no such
            remainder and keeps the prior commit's all-or-nothing behavior
            regardless of `place_id` - see `_place_trailing_remainder`'s
            docstring.
          - #128: the SQL sorts rows by `date_min` (a widened, sortable value)
            but decade grouping reads `date_edtf` via `_decade_header` - a
            DIFFERENT field, deliberately (see that function's docstring): an
            approximate '1840~' widens date_min to '1839-01-01' and would
            group into the wrong decade if grouping used date_min too. Those
            two fields can disagree for an uncertain/ranged date, so a
            straight linear pass over date_min order can split one decade's
            entries into two non-contiguous groups with another decade's
            heading between them. The fix sorts a COPY of the rows by decade
            before grouping; Python's sort is stable, so date_min order
            survives as the within-decade tiebreak.
          - #140: a claim's value text can carry internal-only encoding a
            reader was never meant to see - a bare `(C-xxxxxxxxxx)` claim-id
            parenthetical, or a raw `[..YYYY]` "before" date bracket - so
            `_scrub_internal_encoding` runs on it before `_place_mention_span`
            (see below) and before `_timeline_value_html` escapes it for
            display.
        """
        status_filter = (_ACCEPTED_OR_PARKED_SQL if self.linked
                         else "c.status = 'accepted'")
        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        rows = self.conn.execute(
            "SELECT DISTINCT c.id, c.date_edtf, c.date_min, c.date_max, c.type, c.value, c.place_id, c.place_text, c.source_id, "
            "c.status, c.confidence, c.reviewed, c.anchor "
            "FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id "
            f"WHERE cp.person_id = ? AND {status_filter} {living_filter} "
            f"ORDER BY {claim_date_order_sql('c')}",
            (pid,),
        ).fetchall()
        # Standalone: show the event with its citation redacted when the source is
        # merely withheld (names a living person); omit only a restricted claim or a
        # hard-restricted source. Events about a living person are already excluded
        # by `living_filter`.
        if not self.linked:
            rows = [r for r in rows
                    if normalize_id(str(r['id'])) not in self.restricted_claims
                    and not self._source_hard_restricted(r['source_id'])]
        # Family rows: her father's death and her children's births sit
        # between her own records, each saying how old she was
        # (`_lib.family_life_events`). A claim shown as a family row is not
        # shown again as her own bare "birth" line.
        family = self._family_events(pid)
        # Her wedding is one line, linking its page, in place of the records
        # of it (SPEC §16): only events the shared reader shows, so a
        # withheld one leaves its records to show as their own lines.
        event_lines = self._person_event_lines(pid, family['death'])
        member_claims = {cid for _eid, _role, view in event_lines for cid in view.claims}
        rows = [r for r in rows if normalize_id(str(r['id'])) not in member_claims]
        family['events'] = [ev for ev in family['events']
                            if normalize_id(str(ev['claim_id'])) not in member_claims]
        # One record of a house fire that names her and her daughter as
        # deceased is still her own death line as well.
        family_claims = {ev['claim_id'] for ev in family['events']}
        rows = [r for r in rows
                if (r['id'] not in family_claims
                    and not self._repeats_family_event(r, family['events']))
                or claim_is_own_vital(self.conn, pid, r['id'], r['type'],
                                      self._vital_subjects)]
        own_birth, own_death = family['birth'], family['death']

        # Own rows keep the SQL order; a family row goes after own rows on
        # the same day, in source and claim id order, so two builds match.
        items: list[tuple] = []
        for seq, r in enumerate(rows):
            bound = (r['date_max'] if (r['date_edtf'] or '').startswith('[..')
                     else r['date_min'])
            items.append(((0 if r['date_min'] else 1, bound or '', 0, (seq,)), r, None))
        for ev in family['events']:
            items.append(((0, ev['sort_key'][1], 1, ev['sort_key'][3:]), None, ev))
        for seq, (eid, role, view) in enumerate(event_lines, start=len(rows)):
            date, lo, hi = self._event_date(view)
            items.append(((0 if lo else 1, lo or '', 0, (seq,)), None,
                          {'kind': 'event-record', 'eid': eid, 'role': role, 'view': view,
                           'date_edtf': date, 'date_min': lo, 'date_max': hi}))
        # Place-history context rows: when a place the person was recorded at
        # changed government between their first and last record there, the
        # timeline says so, marked as background about the place. A shared
        # (standalone) page names only places that have a page. A context row
        # sorts after own and family rows on the same day.
        keep = None if self.linked else (lambda p: p in self.place_pages)
        context = place_history_context(self.conn, place_visits_from_rows(rows, keep))
        if keep:
            context = [c for c in context if keep(c['place_id'])]
        for c in context:
            items.append((c['sort_key'], c, None))
        items.sort(key=lambda item: item[0])

        def _decade_sort_key(decade: str | None) -> tuple[int, int]:
            if decade is None:
                return (1, 0)   # undated sorts after every dated decade
            return (0, int(decade[:-1]))   # '1930s' -> 1930

        rows_with_decade = [((r, ev), _decade_header(
                                (r or ev)['date_iso'] if isinstance(r, dict) else (r or ev)['date_edtf']))
                            for _key, r, ev in items]
        rows_with_decade.sort(key=lambda item: _decade_sort_key(item[1]))

        groups: list[dict] = []
        current: str | None = '\x00'   # sentinel distinct from None (undated)
        entries: list[dict] = []
        for (r, ev), decade in rows_with_decade:
            if decade != current:
                if entries:
                    groups.append({'decade': None if current == '\x00' else current, 'entries': entries})
                current = decade
                entries = []
            if ev is not None and ev.get('kind') == 'event-record':
                entries.append(self._event_timeline_entry(pid, ev, page_dir,
                                                          own_birth, own_death))
                continue
            if ev is not None:
                entries.append(self._family_entry(pid, ev, page_dir))
                continue
            if isinstance(r, dict):
                # Background about the place, not a record of the family:
                # no citation, no age, no confidence flag.
                name = _escape(r['name'])
                sentence = _escape(place_history_phrase(r))
                if name and r['place_id'] in self.place_pages:
                    href = html.escape(_rel_href(self.places_dir / _page_filename(r['place_id']), page_dir), quote=True)
                    sentence = sentence.replace(name, f'<a href="{href}">{name}</a>', 1)
                entries.append({'kind': 'context', 'date': r['date_iso'], 'type': 'place history',
                                'sentence': self._markup(sentence), 'value': '', 'place': '',
                                'place_redundant': True, 'source_html': '', 'status': '',
                                'confidence': '', 'unconfirmed': False, 'parked': ''})
                continue
            # Scrubbed the same as value_text below (adversarial review,
            # round 4 audit): place_label feeds `_place_trailing_remainder`,
            # whose OWN output is spliced straight into the rendered sentence
            # (`_timeline_value_html`) with no further scrub of its own - an
            # unscrubbed place_text carrying a bare citation id or date
            # bracket would reach the reader unchanged.
            # A private address reads as its public town, linked and matched
            # in the sentence as that town (`_shared_place`).
            place_text, place_id = self._shared_place(r['place_text'], r['place_id'])
            place_label = _scrub_internal_encoding(self._place_label(place_text, place_id))
            # #140: scrub BEFORE the place-mention span is computed, so a
            # length change from stripping a claim-id parenthetical or
            # expanding a `[..YYYY]` date never desyncs `mention`'s indices
            # from the text `_timeline_value_html` actually renders.
            value_text = _scrub_internal_encoding(r['value'] or '')
            mention = _place_mention_span(value_text, place_label)
            place_linkable = bool(place_id) and place_id in self.place_pages
            # The remainder is computed here (not inside _timeline_value_html
            # itself) because it needs `place_label`, which that method never
            # otherwise sees - but it is SPLICED there, immediately after
            # `mention` rather than appended to the whole rendered sentence
            # (#180 post-merge follow-up, finding 2; see that method's
            # docstring for the misattribution bug this fixes).
            remainder = _place_trailing_remainder(value_text, place_label, mention, place_linkable)
            value_html = self._timeline_value_html(value_text, mention, place_id, page_dir, remainder)
            if not self.linked and self._claim_unworded(r['id']):
                # A baptism naming a living godparent: the line says whose
                # event it was, never the record's wording, which names him.
                value_html = self._markup(self._unworded_claim_html(r['id'], r['type'], page_dir))
                mention = None
            entries.append({
                'date': r['date_edtf'] or '(undated)', 'type': r['type'],
                'value': value_html,
                'place': self._place_html(place_text, place_id, page_dir),
                'place_redundant': mention is not None,
                'source_html': self._markup(self._source_link(r['source_id'], page_dir)) if r['source_id'] else '',
                'status': r['status'], 'confidence': r['confidence'] or '',
                'unconfirmed': r['status'] == 'suggested',
                'parked': r['reviewed'] or '',
                'kind': 'own',
                'age_text': self._own_age_text(pid, r, own_birth, own_death),
                # "listen": the minute this was said, when its recording plays.
                'listen': self._listen_link(r['source_id'], r['anchor'], page_dir, players),
            })
        if entries:
            groups.append({'decade': None if current == '\x00' else current, 'entries': entries})
        return groups

    def _family_events(self, pid: str) -> dict:
        """The family rows for one person's timeline, under this build's
        privacy line (`_lib.family_life_events`).

        On the shared site a relative is named only when their own page could
        be shown: a living, unknown, restricted or by-request brother (merges
        followed) gives no row at all, not a "Living Person" row, since a
        family tie is itself personal. Every claim used must be publishable
        (accepted, not restricted, not on a restricted or DNA source) and not
        withheld for a living person's sake (SPEC §21); a record kept because
        it only names a living godparent is fine, as the row names only the
        relative. Each tie must rest on a publishable claim about that tie,
        the rule the family lists and charts use (`_tie_row_shown`), and no tie may run
        through a restricted or by-request person. A tie may run through a
        living or unknown parent, who is never named (owner decision D16,
        the rule the relationship line follows): her brother is her brother
        even when their father's record is still marked unknown. The linked
        preview and the workbench show everything, parked claims flagged."""
        if self.linked:
            person_ok = claim_ok = edge_ok = None
        else:
            def person_ok(other: str) -> bool:
                meta = self.person_meta.get(other)
                return meta is not None and not self._person_is_redacted(meta)

            def claim_ok(row: dict) -> bool:
                return (self._claim_row_is_publishable(row['id'], row['source_id'], row['status'])
                        and self._claim_verdicts.get(row['id']) != CLAIM_WITHHELD)

            def edge_ok(person_id, rel, other_id, claim_id) -> bool:
                if self._pid_is_restricted(person_id) or self._pid_is_restricted(other_id):
                    return False
                if claim_id is None:
                    return True
                row = self.conn.execute(
                    'SELECT source_id, status FROM claims WHERE id = ?', (claim_id,)).fetchone()
                if row is None:
                    return True     # a bare edge with nothing behind it to hide
                return self._claim_row_is_publishable(claim_id, row['source_id'], row['status'])
        if self._family_kin is None:
            # One family graph per build for the "half-brother" word, under
            # the same edge test as the rows themselves.
            self._family_kin = kin_graph(self.conn, edge_ok=None if edge_ok is None else (
                lambda row: edge_ok(row['person_id'], row['rel'], row['other_id'],
                                    row['claim_id'])))
        return family_life_events(
            self.conn, pid, include_parked=self.linked, person_ok=person_ok,
            claim_ok=claim_ok, edge_ok=edge_ok, cache=self._vital_subjects,
            kin=self._family_kin)

    def _repeats_family_event(self, r, events: list[dict]) -> bool:
        """Ethel's birth written in both the register and the family bible
        shows once on her mother's page, as the labelled family row, not again
        as a bare "birth" line. True when this own-row claim records the same
        relative's same event as a family row: a birth, death or burial (each
        happens once), or a marriage to the same spouse. The other record
        still sits in her Sources list. A record he accepted is never hidden
        behind a family row that is still unconfirmed (preview only)."""
        return repeats_family_event(self.conn, r, events, self._vital_subjects)

    def _own_age_text(self, pid: str, r, own_birth: dict | None,
                      own_death: dict | None) -> str:
        """"aged 21 or 22" for one of the person's own timeline lines, or ''.

        None on their own birth, with no recorded birth, when the dates are
        too loose to say within a year (`_lib.age_between`), and on a record
        dated after their death (a will proved years later is not something
        they did at 60)."""
        return own_line_age_text(self.conn, pid, r, own_birth, own_death,
                                 self._vital_subjects)

    def _family_entry(self, pid: str, ev: dict, page_dir: Path) -> dict:
        """One family row as a timeline entry: "Her father Caleb Comstock
        Hartley died at Easton. She was 5 or 6." Possessive and pronoun come
        from the person's recorded sex only; with none, the first word of
        their name stands in ("Margaret's father", "Margaret was 5"), never a
        guess from the name. The relative's name links to their page when
        there is one. Flags match the person's own rows, so `has_qa_badges`
        and the legend still work."""
        row = self.person_meta.get(pid)
        sex = ((row['sex'] if row is not None else '') or '').strip().upper()
        first = ((row['name'] if row is not None else '') or fmt_id_display(pid)).split()[0]
        possessive, subject = {'M': ('His', 'He'), 'F': ('Her', 'She')}.get(
            sex, (f"{first}'s", first))
        name = self._person_link(ev['relative_id'], page_dir)
        place = str(self._place_html(ev['place_text'], ev['place_id'], page_dir))
        at = f' at {place}' if place else ''
        verb = {'birth': 'was born', 'death': 'died', 'burial': 'was buried'}.get(ev['type'])
        if ev['type'] == 'marriage':
            other = f" {self._person_link(ev['other_id'], page_dir)}" if ev['other_id'] else ''
            what = f'married{other}{at}.'
        else:
            what = f'{verb}{at}.'
        sentence = f'{_escape(possessive)} {_escape(ev["relation"])} {name} {what}'
        if ev['age'] is not None:
            sentence += f' {_escape(subject)} was {_escape(age_phrase(ev["age"]))}.'
        return {
            'kind': 'family', 'date': ev['date_edtf'] or '(undated)', 'type': ev['type'],
            'sentence': self._markup(sentence),
            'source_html': (self._markup(self._source_link(ev['source_id'], page_dir))
                            if ev['source_id'] else ''),
            'status': ev['status'], 'confidence': ev['confidence'] or '',
            'unconfirmed': ev['status'] == 'suggested',
            'parked': ev['reviewed'] or '',
            'age_text': '',
        }

    def _person_event_lines(self, pid: str, own_death: dict | None) -> list[tuple]:
        """The shown events on this person's timeline, as (e-id, role, view):
        role 'event' for a person the event is about, 'attended' for anyone
        else it may name (everyone, on a group event), by date.

        Only `self.event_views` is read, so an event the shared reader keeps
        home gives no line, no link and no count (SPEC §21a invariant 2). A
        guest whose recorded death ends before the event can begin (the
        "late" father a wedding notice names) gets no attended line, as in
        `fha views timeline`, and the records keep their own lines."""
        out = []
        for eid in self._sorted_event_ids(self.event_views):
            view = self.event_views[eid]
            if pid not in view.people:
                continue
            role = 'event' if (pid in view.subjects and not view.group) else 'attended'
            if role == 'attended' and own_death is not None and own_death.get('date_max'):
                _d, lo, _hi = self._event_date(view)
                if lo and lo > own_death['date_max']:
                    continue
            out.append((eid, role, view))
        return out

    def _event_timeline_entry(self, pid: str, ev: dict, page_dir: Path,
                              own_birth: dict | None, own_death: dict | None) -> dict:
        """One event line: "1871-02/1871-03 - event: Hartley-Cole wedding at
        Fairview", linking the event's page, citing every record the page
        lists, with her age when the dates allow it."""
        view: PublicEvent = ev['view']
        link = self._event_link(ev['eid'], page_dir)
        place = self._event_place_html(view, page_dir)
        sentence = f'{_escape(ev["role"])}: {link}' + (f' at {place}' if place else '')
        # The event's records, then the record behind each of its claims (a
        # claim's source with no page of its own reads as the restricted
        # footnote, as on the line the claim would otherwise have had).
        cited: list[str] = [s for s in view.sources if s in self.source_meta]
        for cid in view.claims:
            sid = self._claim_source(cid)
            if sid and sid in self.source_meta and sid not in cited:
                cited.append(sid)
        cites = ' '.join(self._source_link(sid, page_dir) for sid in cited)
        lows = [self.conn.execute('SELECT confidence FROM claims WHERE id = ?',
                                  (cid,)).fetchone() for cid in view.claims]
        all_low = bool(lows) and all(r is not None and r['confidence'] == 'low' for r in lows)
        age = ''
        if ev['date_edtf']:
            age = own_line_age_text(
                self.conn, pid, {'id': '', 'type': 'event', 'date_edtf': ev['date_edtf'],
                                 'date_min': ev['date_min']},
                own_birth, own_death, self._vital_subjects)
        return {
            'kind': 'event', 'date': ev['date_edtf'] or '(undated)', 'type': ev['role'],
            'sentence': self._markup(sentence), 'source_html': self._markup(cites),
            'status': 'accepted', 'confidence': 'low' if all_low else '',
            'unconfirmed': False, 'parked': '', 'age_text': age,
        }

    def _person_sources(self, pid: str, page_dir: Path) -> list[dict]:
        """The person's Sources as a numbered footnote list - each source's human
        name linked to its page, keyed to the superscript numbers used inline.

        Called after the summary/timeline (which already numbered the sources they
        cite, in reading order); any remaining sources that cite the person but are
        not referenced inline are appended so the list stays complete. The same
        two-table UNION as `fha views sources-index`."""
        status_filter = '' if self.linked else "AND c.status = 'accepted'"
        rows = self.conn.execute(
            f'SELECT DISTINCT c.source_id FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id '
            f'WHERE cp.person_id = ? {status_filter} '
            'UNION SELECT DISTINCT source_id FROM source_people WHERE person_id = ?',
            (pid, pid),
        ).fetchall()
        for r in rows:
            sid = normalize_id(str(r[0])) if r[0] else None
            if not sid or sid not in self.source_meta:
                continue
            if not self.linked and sid not in self.source_pages:
                continue
            self._footnote_number(sid)          # ensure every person-source is numbered
        return self._footnote_list(page_dir)

    def _footnote_list(self, page_dir: Path) -> list[dict]:
        """The numbered sources list under a page's footnoted prose, in
        citation order, as [{'num', 'html'}]: each source's title, linked
        when it has a page, and the one shared "restricted" entry for every
        withheld source (its identity and count never show)."""
        out: list[dict] = []
        for sid in (self._footnote_seq or []):
            if sid == _RESTRICTED_FN:      # the single shared "restricted source" entry
                out.append({'num': self._footnotes[sid],
                            'html': self._markup(f'<span class="redacted">{_RESTRICTED_LABEL}</span>')})
                continue
            row = self.source_meta.get(sid)
            if row is None:
                continue
            title = _escape(row['title'] or fmt_id_display(sid))
            if sid in self.source_pages:
                href = html.escape(_rel_href(self.sources_dir / _page_filename(sid), page_dir), quote=True)
                title = f'<a href="{href}">{title}</a>'
            out.append({'num': self._footnotes[sid], 'html': self._markup(title)})
        return out

    def _person_milestone_sources(self, pid: str) -> list[dict]:
        """id/title pairs for the workbench milestone modal's Source picker -
        every source that already cites this person, so 'Add a milestone' can
        point at real evidence instead of the person composing a raw S-id from
        memory. Workbench mode always runs --linked (redaction is moot: the
        combination workbench+standalone is refused in run_site), so this skips
        the footnote numbering and redacted-source placeholder `_person_sources`
        needs for the public page and just lists id + title, sorted by title."""
        rows = self.conn.execute(
            'SELECT DISTINCT c.source_id FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id '
            'WHERE cp.person_id = ? '
            'UNION SELECT DISTINCT source_id FROM source_people WHERE person_id = ?',
            (pid, pid),
        ).fetchall()
        out: list[dict] = []
        seen: set[str] = set()
        for r in rows:
            sid = normalize_id(str(r[0])) if r[0] else None
            if not sid or sid in seen or sid not in self.source_meta:
                continue
            seen.add(sid)
            title = self.source_meta[sid]['title'] or fmt_id_display(sid)
            out.append({'id': fmt_id_display(sid), 'title': title})
        out.sort(key=lambda e: e['title'].lower())
        return out

    def _has_public_claim(self, pid1: str, pid2: str) -> bool:
        """Return True if the relationship between two persons may be shown.

        A relationship is suppressed only when its every backing claim is a
        restricted claim or is sourced *exclusively* from a hard-restricted source
        (restricted / DNA / by-request / publication_ok:false). A relationship
        evidenced only by a source withheld because it names a living person is
        still shown - the living person is redacted elsewhere, but the deceased
        pair's relationship is not (only living people are redacted outright).

        Standalone, only an ACCEPTED claim can vouch for a tie (owner decision
        2026-07-22: the public site publishes settled facts only) - a pair whose
        every backing claim is still reviewed-but-open is withheld until one is
        accepted. The query still fetches those rows so the no-claims
        fallback below stays correct: a tie with parked evidence is "claimed
        but unsettled" (hidden), NOT "no claims at all" (a YAML-only belief,
        which renders as such)."""
        rows = self.conn.execute(
            "SELECT c.id, c.source_id, c.status FROM claims c "
            "JOIN claim_persons cp1 ON c.id = cp1.claim_id AND cp1.person_id = ? "
            "JOIN claim_persons cp2 ON c.id = cp2.claim_id AND cp2.person_id = ? "
            f"WHERE {_ACCEPTED_OR_PARKED_SQL}",
            (pid1, pid2),
        ).fetchall()
        for r in rows:
            if self._claim_row_is_publishable(r['id'], r['source_id'], r['status']):
                return True
        return not rows  # no claims at all → relationship came from YAML directly, show it

    def _claim_row_is_publishable(self, claim_id, source_id, status) -> bool:
        """Return True if ONE specific claim (already known to name whoever the
        caller cares about) may be shown - the per-claim rule `_has_public_claim`
        applies to every row of a pair's claims before OR-ing them together.
        Exposed separately so a caller that must know whether a SPECIFIC edge is
        public - not just "is there SOME public claim connecting these two
        people, about anything at all" - can ask the narrower, correct question
        (site.py Codex review, PR #152 round, P1: `_has_public_claim`'s pair-wide
        OR let a restricted parent-child tie read as public whenever the same two
        people also shared an unrelated public claim, e.g. a census entry).

        A `relationships` row whose `claim_id` names no row that actually
        exists in `claims` (`status is None` after the LEFT JOIN - a bare
        edge with no backing claim at all, e.g. a hand-written
        `relationships:` entry) is publishable: the same "nothing to hide
        behind" rule `_has_public_claim` applies via its own `not rows`
        fallback for a pair with zero claims connecting them. A real claim
        row always carries a non-null status, so `status is None` is the
        correct "no such claim" signal - not `claim_id is None`, since a
        dangling/placeholder claim_id (present but naming nothing real) must
        read the same way."""
        if status is None:
            return True
        if not self.linked and status != 'accepted':
            return False
        if normalize_id(str(claim_id)) in self.restricted_claims:
            return False
        return not self._source_hard_restricted(source_id)

    def _tie_row_shown(self, a: str, b: str, r) -> bool:
        """May a shared build draw the tie that `relationships` row `r`
        records from `a` to `b`?

        A tie is judged by the record behind that tie itself. A public census
        line naming a father and a child must not draw a parent tie the owner
        sealed: the census may name them both, but only a record about the
        tie says they are parent and child. `_has_public_claim` asks the wider
        question (is any record naming the pair publishable), so it is asked
        only for a row with no claim behind it (a tie written straight into
        a person's record), where there is no tie record to judge.

        Every place the site draws a family tie asks this one rule, so the
        tree explorer, the home tree, the family chart and the family lists
        cannot disagree about a tie. The caller handles `--linked` (which
        shows every tie)."""
        if r['status'] is None:
            return self._has_public_claim(a, b)
        return self._claim_row_is_publishable(r['claim_id'], r['source_id'], r['status'])

    def _has_public_tie(self, a: str, rel: str, b: str) -> bool:
        """Whether some `rel` tie from `a` to `b` (`parent`, `child`,
        `spouse`, ...) may be drawn on a shared build: any one of the records
        behind that tie passes `_tie_row_shown`."""
        return any(self._tie_row_shown(a, b, r)
                   for r in self._tree_relationship_rows(a, rel) if r['other_id'] == b)

    def _is_living_tagged_photo(self, alias_path: str) -> bool:
        """Return True when any person tagged to this photo in the catalog is living/unknown.

        Source-page image derivatives must skip photos co-tagged to living persons
        even when the source itself is otherwise public - the same rule applied
        to person photo strips applies here.

        Both spellings of the path are checked. When reconcile has flagged a
        photo missing, its tags move to the 'MISSING:' key while `source_files`
        still names the plain path - so a photo that comes back (a reconnected
        drive) before the next scan would otherwise look untagged and publish
        the living person the gate exists to protect.

        THIS GATE FAILS OPEN. With no catalog to ask - it was never built, it is
        out of date, it will not open - the answer is False and the photo
        publishes. That is the owner's decision (2026-08-16): the site is meant
        to build without `.cache/photos.sqlite`, and refusing every source image
        until someone runs `fha photoindex` costs more than it saves. What the
        build owes the researcher instead is to say so, once, in words - which
        is `_warn_living_photo_check_unavailable`'s whole job. Watching for that
        warning is how this stays safe.

        An OUT-OF-DATE catalog is still asked (`photos_gate_conn`). Its tags
        were true at the last scan, and skipping it would publish every photo it
        already knows names a living person. Only a tag added since then goes
        unseen, and the warning says exactly that.

        Except for a photo the out-of-date catalog has no row for at all,
        because it was added, moved or renamed since the last scan. Nothing
        checked that one, and `_gate_last_unknown` says so, so the warning
        does not claim otherwise (#204 audit)."""
        self._gate_last_unknown = False
        conn = self.photos_conn if self.photos_conn is not None else self.photos_gate_conn
        if conn is None:
            return False
        keys = (alias_path, f'{_MISSING_PREFIX}{_live_alias(alias_path)}')
        try:
            rows = conn.execute(
                'SELECT person_ref FROM photo_people WHERE path = ? OR path = ?', keys,
            ).fetchall()
            if conn is self.photos_gate_conn and not rows:
                self._gate_last_unknown = conn.execute(
                    'SELECT 1 FROM photos WHERE path = ? OR path = ? LIMIT 1', keys,
                ).fetchone() is None
        except sqlite3.DatabaseError:
            # The catalog opened and then failed a query: from here on it can
            # answer nothing, so the build's warning must name it as unreadable
            # rather than as whatever it looked like at open time.
            self.photos_status = 'unreadable'
            return False
        for row in rows:
            person = self.person_meta.get(row['person_ref'] or '')
            # A deceased `restricted: by-request` person is redacted too, not just
            # living/unknown - mirror the person photo strips, which gate on the
            # full _person_is_redacted predicate.
            if person and self._person_is_redacted(person):
                # A photo the owner placed by hand ships anyway (owner
                # decision on #622), with a warning; every other use withholds.
                return not self._hand_pick_allows(
                    alias_path, self._shows_reason(row['person_ref'] or ''))
        # A photo marked `RELATED: p-…` for a living person names them as
        # surely as a face tag does (SPEC §21): withheld the same way.
        tied = [t for t in self._related_people_of(conn, keys) if self._pid_is_redacted(t)]
        if tied:
            return not self._hand_pick_allows(alias_path, self._related_reason(tied))
        # A face on any version named for someone who may be living or
        # private holds it too (SPEC §20 rule 8), here as on the strips.
        gkey = self._path_group_key(alias_path)
        if self._group_face_names_redacted(gkey):
            return not self._face_name_hand_placed(alias_path, gkey)
        return False

    def _related_people_of(self, conn: sqlite3.Connection, keys) -> set[str]:
        """The people any version of the photo at `keys` is marked
        `RELATED:` to, read from `conn` (fresh or out-of-date catalog)."""
        out: set[str] = set()
        try:
            rows = conn.execute(
                'SELECT pk.keyword FROM photo_keywords pk JOIN photos ph ON ph.path = pk.path '
                'WHERE ph.path IN (?, ?) OR (ph.group_id IS NOT NULL AND ph.group_id IN '
                '(SELECT group_id FROM photos WHERE path IN (?, ?)))',
                (*keys, *keys)).fetchall()
        except sqlite3.DatabaseError:
            return out
        for r in rows:
            target = related_keyword_target(r[0])
            if target and target.startswith('p-'):
                out.add(target)
        return out | {self._merge_survivor(t) for t in out}

    def _warn_living_photo_check_unavailable(self, *, unknown_to_catalog: bool = False) -> None:
        """Say once that this build published photos nobody checked for living-person tags.

        Called when a standalone build has just put a real image on a page while
        `_is_living_tagged_photo` had no catalog to consult. The check is the
        only thing standing between a photo tagged to a living person and a
        snapshot meant to be handed round the family, and it failed open - so
        the researcher is the check now, and a person cannot watch for something
        nobody told him about.

        Once per build, not once per photo: a site with two hundred scans would
        bury the one sentence that matters under two hundred copies of it, and a
        warning nobody finishes reading is a warning nobody read. It carries the
        cause and the two ways out - rebuild the catalog, or look through the
        images yourself - because a message that names no fix is a dead end.

        Two wordings, each given at most once. 'partial': an out-of-date
        catalog checked the photo against the tags it held at its last scan.
        'unchecked': nothing checked it - no usable catalog, a catalog that
        failed partway through the build, or a photo the out-of-date catalog
        has never seen (`unknown_to_catalog`). Once 'unchecked' has been said,
        'partial' adds nothing, so it is not given after it.
        """
        partial = (self.photos_status == 'stale' and self.photos_gate_conn is not None
                   and not unknown_to_catalog)
        kind = 'partial' if partial else 'unchecked'
        if kind in self._living_photo_warnings_sent or (
                kind == 'partial' and 'unchecked' in self._living_photo_warnings_sent):
            return
        self._living_photo_warnings_sent.add(kind)
        if partial:
            # The check ran, against the tags the catalog held at its last
            # scan. Say what it could not see, not that nothing was checked.
            self.messages.append(
                'WARNING: the photo catalog is out of date, so the photos '
                'published in this site were checked for tags naming living '
                'people only against the tags it held when `fha photoindex` '
                'last ran - a tag added since then was NOT seen, so a '
                'photograph of someone still living may be in it. Run '
                '`fha photoindex`, then `fha site` again, to check against '
                'every tag; until then, look through the pictures on the home '
                'page, the person pages, the family trees and the source pages '
                'yourself before you share this site.'
            )
            return
        reason = _PHOTO_CATALOG_TROUBLE.get(
            self.photos_status, 'the photo catalog is not available')
        if self.photos_status == 'stale' and unknown_to_catalog:
            reason = ('the photo catalog is out of date and has never seen some of '
                      'the photos in this site (added, moved or renamed since '
                      '`fha photoindex` last ran)')
        self.messages.append(
            f'WARNING: {reason}, so the photos published in this site were NOT '
            'checked against it for tags naming living people - a photograph '
            'of someone still living may be in it. Run `fha photoindex`, then '
            '`fha site` again, to have that check applied; until then, look '
            'through the pictures on the home page, the person pages, the '
            'family trees and the source pages yourself before you share this '
            'site.'
        )

    def _warn_if_published_photo_went_unchecked(self) -> None:
        """Call right after a standalone page has put a real image in the snapshot.

        Every picture a shareable site publishes passes `_is_living_tagged_photo`
        first: the files on a source page and its portrait, the homepage hero,
        `![[...]]` embeds, and profile photos (which also appear in the trees and
        the family chart). When that gate had no fresh catalog to ask, this is
        the moment the build learns it published something not fully checked -
        and the only honest moment to say so. It is called after the image is
        made rather than inside the gate, so a build with nothing but text
        attachments, or one where Pillow left every image out, raises no alarm
        about photos it never published.

        One helper, called from each place a picture is published, so the
        source pages and the hero / embed / profile photos cannot drift apart
        on when the researcher is told (#235: they had). It reads
        `_gate_last_unknown`, so it belongs straight after the gate call for
        the image just published, with no other gate call in between.
        """
        if not self.linked and self.photos_status != 'fresh':
            self._warn_living_photo_check_unavailable(
                unknown_to_catalog=self._gate_last_unknown)

    def _person_family(self, pid: str, page_dir: Path) -> list[dict]:
        """Friends & Family from the relationships edges, grouped by relation."""
        rows = self.conn.execute(
            'SELECT DISTINCT rel, other_id FROM relationships WHERE person_id = ? '
            'ORDER BY rel, other_id', (pid,)
        ).fetchall()
        by_rel: dict[str, list[str]] = {}
        for r in rows:
            # Standalone: omit the relationship entirely rather than showing a "Living
            # Person" placeholder - the existence and type of a family link is itself
            # personal information that should not be published.
            if not self.linked:
                meta = self.person_meta.get(r['other_id'])
                if meta and self._person_is_redacted(meta):
                    continue
                # Omit a tie whose own records are all withheld (restricted,
                # DNA, publication_ok=false), even when a public record names
                # the pair.
                if not self._has_public_tie(pid, r['rel'], r['other_id']):
                    continue
            by_rel.setdefault(r['rel'], []).append(self._person_link(r['other_id'], page_dir))
        groups = []
        for rel, label in _FAMILY_GROUPS:
            if rel in by_rel:
                groups.append({'label': label, 'members': [self._markup(m) for m in sorted(by_rel[rel])]})
        return groups

    def _person_family_strip(self, pid: str, page_dir: Path) -> dict | None:
        """A compact parents / spouses / siblings / children map for the head of
        a person page - one hop up, sideways, and down, plus siblings, and
        nothing deeper. Redaction + public-claim gates match Friends & Family
        (and the same gate `_build_family_wings` applies to the pedigree's
        spouse/child columns); siblings are reached only through a public,
        non-redacted parent."""
        def edge(person: str, rel: str) -> list[str]:
            return [r['other_id'] for r in self.conn.execute(
                'SELECT DISTINCT other_id FROM relationships WHERE person_id = ? AND rel = ? '
                'ORDER BY other_id',
                (person, rel))]

        def links(ties):
            # `ties` is (other, from, rel): the tie from `from` to `other`
            # that puts `other` on the strip, judged by its own records.
            out, seen = [], set()
            for oid, ev, rel in ties:
                if oid == pid or oid in seen:
                    continue
                meta = self.person_meta.get(oid)
                if not self.linked:
                    # A stub (no meta row) has no page and no known living
                    # status; skip rather than emit a raw P-id chip.
                    if meta is None:
                        continue
                    if self._person_is_redacted(meta):
                        continue
                    if not self._has_public_tie(ev, rel, oid):
                        continue
                seen.add(oid)
                out.append(self._markup(self._person_link(oid, page_dir)))
            return out

        parent_ids = edge(pid, 'parent')
        child_ids = edge(pid, 'child')
        spouse_ids = edge(pid, 'spouse')
        parents = links([(p, pid, 'parent') for p in parent_ids])
        children = links([(c, pid, 'child') for c in child_ids])
        spouses = links([(s, pid, 'spouse') for s in spouse_ids])

        sib_ties = []
        for par in parent_ids:
            pm = self.person_meta.get(par)
            if not self.linked and ((pm and self._person_is_redacted(pm))
                                    or not self._has_public_tie(pid, 'parent', par)):
                continue
            # The tie that makes a sibling is the shared parent's tie to them.
            sib_ties.extend((k, par, 'child') for k in edge(par, 'child'))
        siblings = links(sib_ties)

        groups = {'parents': parents, 'spouses': spouses, 'siblings': siblings, 'children': children}
        if self.workbench:
            # `person.relate`'s whole output for an unsourced tie is a
            # `relationships:` hypothesis entry, never an accepted claim, so
            # it never reaches the `relationships` index table the groups
            # above are built from - the "+ add" button's own write would
            # otherwise be invisible on the very page it was added from (P2
            # codex finding, round 7, PR #30). Workbench-only: merged in
            # after the accepted groups, never counted for `not self.linked`
            # standalone/redaction purposes (this whole branch never runs there).
            # `claim_backed` lets the merge skip a hypothesis whose tie an
            # accepted claim already draws - the normal "+ add now, source it
            # in review later" lifecycle leaves the hypothesis entry in the
            # record until lint walks the human through linking its claim, and
            # without the skip the strip would show that person twice.
            claim_backed = {'parents': set(parent_ids),
                            'spouses': set(spouse_ids),
                            'siblings': {k for k, _, _ in sib_ties if k != pid},
                            'children': set(child_ids)}
            hyp_groups = self._person_hypothesis_ties(pid, page_dir,
                                                      skip=claim_backed)
            for key, hyp_links in hyp_groups.items():
                groups[key] = groups[key] + hyp_links
        if not any(groups.values()):
            return None
        return groups

    def _person_hypothesis_ties(self, pid: str, page_dir: Path,
                                skip: dict[str, set] | None = None) -> dict[str, list[str]]:
        """Workbench-only companion to `_person_family_strip`: this person's
        OWN `relationships:` entries with `status: hypothesis` (SPEC §9 -
        the whole output of an unsourced `person.relate` / the family
        strip's "+ add" button), read straight from the record file since
        a hypothesis is never indexed - the `relationships` table only ever
        carries accepted-claim-backed edges (`fha xref`'s "typed
        relationship graph" reads only genetic/social edges the same way).
        Grouped by the entry's own `type` into the same four keys
        `_person_family_strip` uses, so its caller can merge them straight
        in; each link is tagged "(hypothesis)" so it is never mistaken for
        a sourced tie.

        `skip` maps each group key to the P-ids the caller already shows
        from claim-backed edges: a hypothesis for a tie a claim already
        draws is suppressed rather than shown as a duplicate row - the
        state a normal "+ add first, source it later" lifecycle passes
        through until lint walks the human through linking the claim."""
        row = self.person_meta.get(pid)
        if row is None:
            return {}
        try:
            rec = read_record(self.archive_root / row['path'],
                               on_decode_error=_ignore_decode_error)
        except Exception:  # noqa: BLE001 - an unreadable record just contributes nothing here
            return {}
        if rec.get('undecodable'):
            # Same file `_person_prose` already reads for this page and
            # warns about; contributing nothing here is deliberate, not an
            # oversight - see `_ignore_decode_error`.
            return {}
        meta = rec['meta']
        out: dict[str, list[str]] = {}
        for group, target in self._hypothesis_tie_ids_from_meta(meta, pid):
            if skip is not None and target in skip.get(group, ()):
                continue
            # Build the whole raw HTML string first, then wrap it ONCE -
            # `_person_link` returns a plain (already-escaped-at-the-leaves)
            # string, and concatenating a `Markup`-wrapped fragment with a
            # plain string via `+` would re-escape the plain side, turning
            # this span's own tags into literal text.
            link_html = self._person_link(target, page_dir) + ' <span class="wb-hypothesis-tag">(hypothesis)</span>'
            out.setdefault(group, []).append(self._markup(link_html))
        return out

    @staticmethod
    def _hypothesis_tie_ids_from_meta(meta: dict, pid: str) -> list[tuple[str, str]]:
        """(group, target P-id) pairs for a record's `relationships:` entries
        with `status: hypothesis` - the shared id-level core of
        `_person_hypothesis_ties` (family strip) and the pedigree's
        slot-occupancy check. Groups are the family-strip keys
        ('parents'/'spouses'/'siblings'/'children')."""
        group_of_type = {'parent': 'parents', 'spouse': 'spouses',
                         'sibling': 'siblings', 'child': 'children'}
        out: list[tuple[str, str]] = []
        for entry in (meta.get('relationships') or []):
            if not isinstance(entry, dict):
                continue
            if str(entry.get('status') or '').strip().lower() != 'hypothesis':
                continue
            group = group_of_type.get(str(entry.get('type') or '').strip().lower())
            if group is None:
                continue
            target_ids = extract_bare_ids(str(entry.get('to') or ''))
            if not target_ids:
                continue
            target = normalize_id(target_ids[0])
            if target == pid:
                continue
            out.append((group, target))
        return out

    def _hypothesis_parent_ids(self, pid: str) -> list[str]:
        """Workbench-only: parent P-ids this person records as frontmatter
        `relationships:` hypotheses (never indexed - the `relationships`
        table carries only accepted-claim-backed edges). The pedigree's
        slot-occupancy check counts these so a parent just added through
        the add-family flow fills their slot instead of leaving an
        'Unknown - add' card that would mint a duplicate stub (P2 codex
        finding, round 3, PR #31)."""
        row = self.person_meta.get(pid)
        if row is None:
            return []
        try:
            rec = read_record(self.archive_root / row['path'],
                               on_decode_error=_ignore_decode_error)
        except Exception:  # noqa: BLE001 - an unreadable record just contributes nothing here
            return []
        if rec.get('undecodable'):
            # Contributing nothing here is deliberate, not an oversight - see
            # `_ignore_decode_error`. Kept symmetric with the sibling read in
            # `_person_hypothesis_ties`, which stays quiet for the same reason
            # (see its comment), and staying quiet costs no coverage even
            # though this one is reached for ancestors rather than only for
            # the page's own subject. This method reads the record of whoever
            # the pedigree walk is standing on, and it only runs at all under
            # `if self.workbench:` - a mode that builds a page for EVERY
            # person in the index, stubs included (see `prepare()`'s
            # person_pages loop). So whoever's file this is has a page of
            # their own in this same build, and `_person_prose` names the file
            # there. `prepare()`'s file-scan warning is indeed standalone-only
            # and never runs here, but it is not the only channel: the page
            # build is. A warning here would just repeat that line once per
            # descendant whose pedigree walks through this ancestor.
            return []
        meta = rec['meta']
        out: list[str] = []
        for group, target in self._hypothesis_tie_ids_from_meta(meta, pid):
            if group == 'parents' and target not in out:
                out.append(target)
        return out

    def _person_photos(self, pid: str, page_dir: Path) -> list[dict]:
        """Photo strip from `.cache/photos.sqlite` (`photo_people`), one entry
        per variation group. Omitted silently when the photo index is absent or
        stale (`self.photos_conn` None) - it is an optional enrichment, never a
        build blocker. Uses the connection opened once in `prepare()`.

        Rows reconcile has flagged 'MISSING:' are dropped at the query, not at
        render time: the file is gone, so it could only ever produce a broken
        picture - and, worse, a vanished row still carries `is_primary`, so
        leaving it in would let it win the one-entry-per-group pick below and
        take the still-present back scan off the page with it."""
        if self.photos_conn is None:
            return []
        try:
            rows = self.photos_conn.execute(
                'SELECT DISTINCT ph.group_id, ph.path, ph.caption, ph.is_primary, ph.source_id '
                'FROM photo_people pp JOIN photos ph ON pp.path = ph.path '
                'WHERE pp.person_ref = ? AND ph.path NOT LIKE ?',
                (pid, f'{_MISSING_PREFIX}%'),
            ).fetchall()
        except sqlite3.DatabaseError:
            return []
        return self._photo_strip(rows, page_dir)

    def _related_photo_rows(self, targets) -> list:
        """Catalog rows of every photo group carrying `RELATED:` one of
        `targets` (person, event or place ids), every version of the group,
        so the strip can pick its primary. Present files only."""
        wanted = {normalize_id(str(t)) for t in targets if t}
        if self.photos_conn is None or not wanted:
            return []
        keys = {key for key, m in self._photo_marks().items() if m['related'] & wanted}
        if not keys:
            return []
        rows = []
        try:
            for r in self.photos_conn.execute(
                    'SELECT group_id, path, caption, is_primary, source_id FROM photos '
                    'WHERE path NOT LIKE ? ORDER BY path', (f'{_MISSING_PREFIX}%',)):
                if (r['group_id'] or r['path']) in keys:
                    rows.append(r)
        except sqlite3.DatabaseError:
            return []
        return rows

    def _person_related_photos(self, pid: str, page_dir: Path, shown: list[dict]) -> list[dict]:
        """"Connected to Thomas": photos marked `RELATED: p-…` for him - one he
        took, his house, his tools - that he is not in. A photo already in
        his own strip is not repeated here."""
        rows = self._related_photo_rows([pid])
        if not rows:
            return []
        hrefs = {p['href'] for p in shown}
        return [p for p in self._photo_strip(rows, page_dir) if p['href'] not in hrefs]

    def _place_photos(self, source_ids, page_dir: Path, place_ids=()) -> list[dict]:
        """A place page's photo strip: the pictures of the photo sources that
        name the place in `places:` or hold a claim the page shows, and the
        photos marked `RELATED: l-…` for it, under the person strip's rules
        (`_photo_strip`), so a photo taken on the farm with a living
        grandchild in it stays off the shared page."""
        wanted = sorted({str(s).lower() for s in source_ids if s})
        rows = []
        if self.photos_conn is not None and wanted:
            marks = ','.join('?' * len(wanted))
            try:
                rows = self.photos_conn.execute(
                    'SELECT DISTINCT group_id, path, caption, is_primary, source_id FROM photos '
                    f'WHERE lower(source_id) IN ({marks}) AND path NOT LIKE ? ORDER BY path',
                    (*wanted, f'{_MISSING_PREFIX}%'),
                ).fetchall()
            except sqlite3.DatabaseError:
                rows = []
        rows = list(rows) + self._related_photo_rows(place_ids)
        if not rows:
            return []
        return self._photo_strip(rows, page_dir)

    def _photo_marks(self) -> dict[str, dict]:
        """For each photo group in the fresh catalog (its group id, or the
        path of a photo with none): is any version a source, is any version
        marked `PUBLISH: Family Site`, and which people, events and places a
        `RELATED:` keyword ties it to (SPEC §20 rule 9). Keywords count for
        the whole group, so marking the front marks its back. Read once."""
        if self._photo_marks_cache is None:
            marks: dict[str, dict] = {}
            conn = self.photos_conn
            if conn is not None:
                try:
                    for r in conn.execute('SELECT path, group_id, source_id FROM photos'):
                        m = marks.setdefault(r['group_id'] or r['path'],
                                             {'source': False, 'publish': False, 'related': set()})
                        if r['source_id']:
                            m['source'] = True
                    for r in conn.execute(
                            'SELECT ph.path, ph.group_id, pk.keyword FROM photo_keywords pk '
                            'JOIN photos ph ON ph.path = pk.path'):
                        m = marks.setdefault(r['group_id'] or r['path'],
                                             {'source': False, 'publish': False, 'related': set()})
                        if is_publish_keyword(r['keyword']):
                            m['publish'] = True
                        target = related_keyword_target(r['keyword'])
                        if target:
                            m['related'].add(target)
                            if target.startswith('p-'):
                                # A merged-away id is the survivor's (SPEC §9).
                                m['related'].add(self._merge_survivor(target))
                except sqlite3.DatabaseError:
                    pass
            self._photo_marks_cache = marks
        return self._photo_marks_cache

    def _group_may_ship(self, row) -> bool:
        """May a shared build show this photo at all, before the privacy
        gates? A source photo always may; any other photo only when the owner
        marked it `PUBLISH: Family Site`, or `site: photos: all` says every
        photo with a home goes (SPEC §21). The linked preview shows all."""
        if self.linked:
            return True
        if row['source_id']:
            return True
        key = row['group_id'] or row['path']
        mark = self._photo_marks().get(key)
        if mark is not None and (mark['source'] or mark['publish']
                                 or self.site_photos_mode == 'all'):
            return True
        # A photo a source record lists in `files:` is a source photo even
        # when the file never got its SOURCE: keyword (attached by hand).
        return self._group_is_filed(key)

    def _group_is_filed(self, key: str) -> bool:
        """Is any version of this photo group a file some source record lists
        (`source_files`), matched the way `_file_has_withheld_source` matches:
        by the record's spelling, then by the file itself (links, `.` and
        `..`, case where the disk ignores it)? Read once per group."""
        if key in self._filed_groups:
            return self._filed_groups[key]
        spelled, canon = self._source_file_keys()
        found = False
        try:
            paths = [r[0] for r in self.photos_conn.execute(
                'SELECT path FROM photos WHERE group_id = ? OR path = ?', (key, key))]
        except (sqlite3.DatabaseError, AttributeError):
            paths = []
        for path in paths:
            alias = _live_alias(path)
            if posixpath.normpath(alias).lower() in spelled:
                found = True
                break
            try:
                c = self._canonical_file(resolve_path(alias, self.fha_config, self.archive_root))
            except Exception:  # noqa: BLE001 - an unresolvable row is no source file
                c = None
            if c is not None and c in canon():
                found = True
                break
        self._filed_groups[key] = found
        return found

    def _source_file_keys(self):
        """Every file a source record lists: (lowercased normalised
        spellings, a function giving their canonical on-disk paths, worked out
        the first time it is asked)."""
        if self._source_files_spelled is None:
            try:
                rows = [r[0] for r in self.conn.execute('SELECT path FROM source_files') if r[0]]
            except sqlite3.DatabaseError:
                rows = []
            self._source_files_rows = [posixpath.normpath(str(r).replace('\\', '/')) for r in rows]
            self._source_files_spelled = {r.lower() for r in self._source_files_rows}

        def canon() -> set[str]:
            if self._source_files_canon is None:
                out: set[str] = set()
                for r in self._source_files_rows:
                    try:
                        c = self._canonical_file(resolve_path(r, self.fha_config, self.archive_root))
                    except Exception:  # noqa: BLE001
                        c = None
                    if c is not None:
                        out.add(c)
                self._source_files_canon = out
            return self._source_files_canon
        return self._source_files_spelled, canon

    def _path_group_withheld(self, alias_path: str) -> bool:
        """`_group_withheld` for a file a source page lists, by its path: its
        group in the catalog when the catalog knows it."""
        return self._group_withheld(self._path_group_key(alias_path))

    def _path_group_key(self, alias_path: str) -> str:
        """The photo group a file belongs to in the fresh or the out-of-date
        catalog, or the path itself when no catalog knows it."""
        conn = self.photos_conn if self.photos_conn is not None else self.photos_gate_conn
        if conn is not None:
            try:
                row = conn.execute('SELECT group_id FROM photos WHERE path = ?',
                                   (alias_path,)).fetchone()
            except sqlite3.DatabaseError:
                row = None
            if row is not None and row[0]:
                return row[0]
        return alias_path

    def _group_withheld(self, key: str) -> bool:
        """Does any version of this physical photo belong to a source the
        shared site withholds: a `SOURCE:` keyword naming one, or a file one
        lists in `files:`? Then every version is held back - a restored copy
        or a crop of a sealed photo is the sealed photo. `key` is a group id,
        or the path of a photo with none. Read once per group, from the fresh
        or the out-of-date catalog; with neither, only the path itself."""
        if key in self._withheld_groups:
            return self._withheld_groups[key]
        conn = self.photos_conn if self.photos_conn is not None else self.photos_gate_conn
        rows: list = []
        if conn is not None:
            try:
                rows = conn.execute(
                    'SELECT path, source_id FROM photos WHERE group_id = ? OR path = ? '
                    'OR group_id = (SELECT group_id FROM photos WHERE path = ?)',
                    (key, key, key)).fetchall()
            except sqlite3.DatabaseError:
                rows = []
        if not rows:
            rows = [(key, None)]
        published = {s.lower() for s in self.source_pages}
        held = False
        for path, sid in rows:
            if sid and str(sid).lower() not in published:
                held = True
                break
            # The SOURCE: keyword or the file itself, never a name alone.
            try:
                disk = resolve_path(_live_alias(path), self.fha_config, self.archive_root)
            except Exception:  # noqa: BLE001 - an unresolvable row is held on its own
                continue
            if self._file_has_withheld_source(disk):
                held = True
                break
        self._withheld_groups[key] = held
        return held

    def _path_may_ship(self, path: str) -> bool:
        """`_group_may_ship` for one catalog path. An automatic face-crop
        portrait is cut only from a photo that may ship, so a face from an
        unmarked snapshot never becomes the portrait on a shared page."""
        if self.linked:
            return True
        if self.photos_conn is None:
            return False
        try:
            row = self.photos_conn.execute(
                'SELECT group_id, path, source_id FROM photos WHERE path = ?', (path,)).fetchone()
        except sqlite3.DatabaseError:
            return False
        return row is not None and self._group_may_ship(row)

    def _group_related_redacted(self, key: str) -> bool:
        """Is this photo group marked `RELATED:` to a living, unknown or
        restricted person? Then the shared build withholds it like a photo
        showing them: the keyword names them (SPEC §21)."""
        mark = self._photo_marks().get(key)
        return bool(mark) and any(t.startswith('p-') and self._pid_is_redacted(t)
                                  for t in mark['related'])

    def _photo_strip(self, rows: list, page_dir: Path) -> list[dict]:
        """The photos of `rows` (photo catalog rows: group_id, path, caption,
        is_primary, source_id) a page may show, one entry per variation group.
        Shared by the person, place and event strips, so a photo one leaves
        out the others leave out too; which ones is `_photo_strip_keep`. Each
        photo shown is noted against the page being built, so its own photo
        page can say where else it appears."""
        entries = []
        for r in self._photo_strip_keep(rows):
            entry = self._photo_entry(r, page_dir)
            if entry is None:
                continue
            if self._page_label:
                seen = self._photo_seen_on.setdefault(r['group_id'] or r['path'], [])
                if self._page_label not in seen:
                    seen.append(self._page_label)
            entries.append(entry)
        return entries

    def _photo_strip_keep(self, rows: list, *, count_unmarked: bool = True) -> list:
        """The rows of `rows` a page may show, one per variation group (its
        primary when present): the one rule every automatic photo surface
        uses, the strips, the photo pages and the galleries alike. A shared
        build drops a photo that is not a source and not marked for the
        family site (`_group_may_ship`), a photo whose source has no page
        here, and every group that also pictures, is marked related to, or
        has a face named for a living, unknown or restricted person; the
        linked preview keeps them all. Nothing is made or written here, so
        `--dry-run` can count the photo pages with it."""
        # Photos nobody marked are taken off last, after every privacy hold,
        # so the closing "left out" count names only photos that marking
        # would really put on the site - never one showing a living person.
        unmarked = ({r['group_id'] or r['path'] for r in rows if not self._group_may_ship(r)}
                    if not self.linked else set())
        # Standalone: exclude photos from withheld sources.
        # photos.source_id is stored lowercase by normalize_id; compare case-insensitively.
        # The catalog's source_id comes from the file's SOURCE: keyword, which
        # a file attached by hand may not carry, so the main index's
        # source_files is asked too (#236 audit).
        # The whole physical photo: a restored copy or a crop of a sealed
        # source's photo is that photo too, listed or not (`_group_withheld`).
        if not self.linked:
            rows = [r for r in rows if not self._group_withheld(r['group_id'] or r['path'])
                    and not self._photo_row_has_withheld_source(r['path'])]
        # Standalone: exclude groups that are also tagged to a living person,
        # or marked related to one.
        if not self.linked:
            safe: set[str] = set()
            unsafe: set[str] = set()
            for r in rows:
                gkey = r['group_id'] or r['path']
                if gkey in safe or gkey in unsafe:
                    continue
                if self._group_related_redacted(gkey) or self._group_face_names_redacted(gkey):
                    unsafe.add(gkey)
                    continue
                try:
                    if r['group_id']:
                        co_refs = self.photos_conn.execute(
                            'SELECT DISTINCT pp.person_ref FROM photo_people pp '
                            'JOIN photos ph ON pp.path = ph.path WHERE ph.group_id = ?',
                            (r['group_id'],),
                        ).fetchall()
                    else:
                        co_refs = self.photos_conn.execute(
                            'SELECT DISTINCT person_ref FROM photo_people WHERE path = ?',
                            (r['path'],),
                        ).fetchall()
                except sqlite3.DatabaseError:
                    safe.add(gkey)
                    continue
                has_living = any(
                    self._person_is_redacted(self.person_meta[ref['person_ref']])
                    for ref in co_refs if ref['person_ref'] in self.person_meta
                )
                (unsafe if has_living else safe).add(gkey)
            rows = [r for r in rows if (r['group_id'] or r['path']) not in unsafe]
        if unmarked:
            if count_unmarked:
                self._unmarked_left_out.update(
                    k for k in (r['group_id'] or r['path'] for r in rows) if k in unmarked)
            rows = [r for r in rows if (r['group_id'] or r['path']) not in unmarked]

        # One representative per group: prefer the group's primary.
        best: dict[str, sqlite3.Row] = {}
        for r in rows:
            key = r['group_id'] or r['path']
            if key not in best or (r['is_primary'] and not best[key]['is_primary']):
                best[key] = r
        return list(best.values())

    def _group_face_names_redacted(self, key: str) -> bool:
        """Does a face marked on any version of this photo carry a name that
        could be a living, unknown or restricted person's? The catalog ties a
        face to a person only when its name means one person, so a face
        named "John Smith" where two people have that name ties to no one,
        yet one of them may be the living cousin. The photo then stays off
        the shared build like any photo showing a living person, and its box
        is never labelled "Unidentified", which would invite a relative to
        name him (SPEC §20 rule 8).

        A face tag settles the name, as it does for `_region_is_person`: when
        a person's `face_tags:` carries the name, only the tagged people are
        asked, so tagging the Leo who died releases the photo. Only a name no
        tag carries falls back to the people of that name. A photo held for a
        name several people share is noted (`_face_name_notes`), so the owner
        can settle it with `fha photoindex tag-person`. Read from the fresh
        catalog, else the out-of-date one, like the other holds."""
        if key in self._face_named_redacted:
            return self._face_named_redacted[key]
        held = False
        conn = self.photos_conn if self.photos_conn is not None else self.photos_gate_conn
        try:
            rows = conn.execute(
                'SELECT fr.name, ph.path FROM photo_face_regions fr JOIN photos ph ON ph.path = fr.path '
                'WHERE ph.group_id = ? OR ph.path = ? ORDER BY ph.path', (key, key)).fetchall()
        except (sqlite3.DatabaseError, AttributeError):
            rows = []
        if rows:
            tags, by_name = self._face_names()
            # The people a `p-` keyword names on the photo (what `fha
            # photoindex tag-person` writes): that settles a shared name too.
            try:
                keyed = {r[0] for r in conn.execute(
                    'SELECT pp.person_ref FROM photo_people pp JOIN photos ph ON ph.path = pp.path '
                    "WHERE (ph.group_id = ? OR ph.path = ?) AND pp.via = 'pid-keyword'", (key, key))}
            except sqlite3.DatabaseError:
                keyed = set()
            for name, path in rows:
                if not name:
                    continue
                people = tags.get(name) or by_name.get(name, set())
                if len(people) > 1 and people & keyed:
                    people = people & keyed
                if any(self._pid_is_redacted(pid) for pid in people):
                    held = True
                    if len(people) > 1:
                        self._face_name_notes.setdefault(key, _live_alias(path))
                    break
        self._face_named_redacted[key] = held
        return held

    def _face_name_hand_placed(self, path: str, key: str) -> bool:
        """`_hand_pick_allows` for the face-name hold. A photo the owner
        placed by hand shows with the usual warning, and the closing note
        for held photos leaves it out: the warning already speaks for it."""
        if not self._hand_pick_allows(path, _FACE_NAME_REASON):
            return False
        self._face_name_placed.add(key)
        return True

    def _photo_row_has_withheld_source(self, alias_path: str) -> bool:
        """`_file_has_withheld_source` for a catalog row, by its stored path."""
        try:
            disk = resolve_path(alias_path, self.fha_config, self.archive_root)
        except Exception:  # noqa: BLE001 - an unresolvable row publishes nothing anyway
            return True
        return self._file_has_withheld_source(disk)

    def _photo_entry(self, row: sqlite3.Row, page_dir: Path) -> dict | None:
        """One photo-strip entry. Standalone makes an EXIF-stripped derivative;
        linked points at the real file. A missing/unprocessable image is dropped
        from the strip (with a warning in standalone) rather than shown broken."""
        try:
            resolved = resolve_path(row['path'], self.fha_config, self.archive_root)
        except Exception:
            return None
        caption = (row['caption'] or '').strip()
        if not resolved.exists():
            return None
        try:
            key = row['group_id'] or row['path']
        except (KeyError, IndexError):   # an event's member-record photo: a path alone
            key = self._path_group_key(row['path'])
        # The photo's own page, where its back, its other versions and the
        # people in it are; the strip links there rather than to the file.
        page = (_rel_href(self.photos_dir / photo_page_name(key), page_dir)
                if key in self._photo_page_groups() else None)
        if self.linked:
            href = self._asset_href(resolved, page_dir)
            return {'href': href, 'full_href': href, 'caption': caption, 'page_href': page}
        if not _PIL_AVAILABLE:
            return None
        self._warn_if_moved_sealed(resolved)
        dest = self._media_dest(row['path'], 'people')
        if not self._derive(resolved, dest):
            self.messages.append(f'WARNING: could not build a web image for {row["path"]} (omitted from photo strip)')
            return None
        href = _rel_href(dest, page_dir)
        return {'href': href, 'full_href': href, 'caption': caption, 'page_href': page}

    # - photo pages (TOOLING §12, "Photo pages") -

    def _photo_page_groups(self) -> dict[str, sqlite3.Row]:
        """Every photo that gets a page of its own: group key -> the row its
        tiles show (the group's primary when it may ship).

        A photo gets a page when it has a home on the site and passes the
        strips' rule (`_photo_strip_keep`): a person with a page is tagged in
        it, it is marked `RELATED:` to a person, event or place with a page,
        or it is the photo of a source with a page. Worked out from the
        catalog alone, with no picture made, so `--dry-run` counts the same
        pages a build writes. Read once per build; empty with no fresh
        catalog, as the strips are."""
        if self._photo_pages is not None:
            return self._photo_pages
        self._photo_pages = {}
        conn = self.photos_conn
        if conn is None:
            return self._photo_pages
        missing = f'{_MISSING_PREFIX}%'
        try:
            rows = conn.execute(
                'SELECT group_id, path, caption, is_primary, source_id FROM photos '
                'WHERE path NOT LIKE ? ORDER BY path', (missing,)).fetchall()
            tagged = {r[0] or r[1] for r in conn.execute(
                'SELECT ph.group_id, ph.path, pp.person_ref FROM photo_people pp '
                'JOIN photos ph ON ph.path = pp.path WHERE ph.path NOT LIKE ?', (missing,))
                if r[2] in self.person_pages}
        except sqlite3.DatabaseError:
            return self._photo_pages
        homes = set(self.person_pages) | set(self.event_views) | set(self.place_pages)
        related = {k for k, m in self._photo_marks().items() if m['related'] & homes}
        published = {s.lower() for s in self.source_pages}
        wanted = [r for r in rows
                  if (r['group_id'] or r['path']) in tagged or (r['group_id'] or r['path']) in related
                  or (r['source_id'] and str(r['source_id']).lower() in published)]
        for r in sorted(self._photo_strip_keep(wanted, count_unmarked=False),
                        key=lambda r: r['group_id'] or r['path']):
            self._photo_pages[r['group_id'] or r['path']] = r
        return self._photo_pages

    def build_photo_pages(self) -> None:
        """One page per photo the site shows (`_photo_page_groups`)."""
        for key in self._photo_page_groups():
            self.build_photo_page(key)

    def _photo_versions(self, key: str) -> list:
        """Every file of one physical photo still on disk (its front, back,
        restored copy, crops, negative, pages, envelope), the group's main
        file first and then in the order a reader looks at them
        (`_version_rank`)."""
        try:
            rows = self.photos_conn.execute(
                'SELECT path, caption, title, is_primary, source_id, variant_role, variant_copy '
                'FROM photos WHERE (group_id = ? OR path = ?) AND path NOT LIKE ?',
                (key, key, f'{_MISSING_PREFIX}%')).fetchall()
        except sqlite3.DatabaseError:
            return []
        return sorted(rows, key=lambda r: (0 if r['is_primary'] else 1,
                                           _version_rank(r['variant_role']),
                                           r['variant_copy'] or '', r['path']))

    def _photo_version_href(self, path: str, page_dir: Path) -> str | None:
        """The picture a photo page shows for one version: the stripped web
        copy the strips use (`media/people/`, so the main one is made once),
        or the real file in the linked preview. None when it cannot be made."""
        try:
            resolved = resolve_path(path, self.fha_config, self.archive_root)
        except Exception:  # noqa: BLE001 - an unresolvable row shows nothing
            return None
        if not resolved.is_file():
            return None
        if self.linked:
            return self._asset_href(resolved, page_dir)
        if not _PIL_AVAILABLE:
            return None
        self._warn_if_moved_sealed(resolved)
        dest = self._media_dest(path, 'people')
        if not self._derive(resolved, dest):
            self.messages.append(f'WARNING: could not build a web image for {path} (left off its photo page)')
            return None
        return _rel_href(dest, page_dir)

    def _photo_faces(self, path: str, people_keys: dict[str, str]) -> tuple[list[dict], list[dict]]:
        """The faces marked on one version, as boxes over its picture:
        ([named or unidentified boxes], [unidentified faces for the list]).

        A face whose name means exactly one person (a face tag, else the
        name, as `_region_is_person` reads it) is boxed with that person's
        name. A face whose name means nobody in the archive is
        "Unidentified". A name that could be several people is left
        unboxed, since the box would be a guess; on a shared build a name
        that could be a private person keeps the photo off the site
        altogether (`_group_face_names_redacted`). Boxes are fractions of the
        picture (MWG `Area`: centre x, y, width, height), so they stay on
        the faces however large the picture is drawn. A region of another
        kind (a pet, a focus point) is not a face."""
        try:
            regions = self.photos_conn.execute(
                'SELECT name, region_type, area_json FROM photo_face_regions WHERE path = ? '
                'ORDER BY rowid', (path,)).fetchall()
        except sqlite3.DatabaseError:
            return [], []
        turn = self._displayed_orientation(path)
        tags, names = self._face_names()
        boxes, unknown = [], []
        for r in regions:
            if (r['region_type'] or 'Face').lower() != 'face':
                continue
            try:
                area = json.loads(r['area_json'] or '')
                box = tuple(float(area[k]) for k in ('X', 'Y', 'W', 'H'))
            except (ValueError, TypeError, KeyError):
                continue
            if (str(area.get('Unit', 'normalized')).lower() != 'normalized'
                    or not (0 <= box[0] <= 1 and 0 <= box[1] <= 1 and 0 < box[2] <= 1 and 0 < box[3] <= 1)):
                continue
            x, y, w, h = _upright_area(box, turn)
            place = {'left': round((x - w / 2) * 100, 2), 'top': round((y - h / 2) * 100, 2),
                     'width': round(w * 100, 2), 'height': round(h * 100, 2)}
            name = (r['name'] or '').strip()
            hit = (tags.get(name) or names.get(name) or set()) if name else set()
            if len(hit) == 1:
                pid = next(iter(hit))
                if pid not in people_keys:
                    continue   # not someone this page may name
                boxes.append({**place, 'face': pid, 'label': people_keys[pid], 'unknown': False})
            elif not hit:
                face = f'unknown-{len(unknown) + 1}'
                boxes.append({**place, 'face': face, 'label': 'Unidentified', 'unknown': True})
                unknown.append({'face': face})
        return boxes, unknown

    def _displayed_orientation(self, path: str) -> int | None:
        """How the page's picture of `path` is turned from the stored pixels
        the face regions are measured on. The web copy keeps the stored
        pixels, so none; the linked preview shows the original, which a
        browser turns upright by its Exif Orientation, so that."""
        if not self.linked or not _PIL_AVAILABLE:
            return None
        try:
            with Image.open(resolve_path(path, self.fha_config, self.archive_root)) as im:
                return im.getexif().get(0x0112)
        except Exception:  # noqa: BLE001 - an unreadable picture draws its boxes as stored
            return None

    def _photo_people(self, key: str, page_dir: Path) -> list[dict]:
        """Who the catalog says is in this photo (any version: a `p-`
        keyword, a face tag or a face's name), each linked when they have a
        page, with how they are related to the home person. A private
        person never reaches a shared build's list: the photo itself is
        withheld then, and this skips them again for safety."""
        try:
            refs = [r[0] for r in self.photos_conn.execute(
                'SELECT DISTINCT pp.person_ref FROM photo_people pp JOIN photos ph '
                'ON ph.path = pp.path WHERE ph.group_id = ? OR ph.path = ? ORDER BY pp.person_ref',
                (key, key))]
        except sqlite3.DatabaseError:
            refs = []
        people = []
        kc = self._kinship_context() if refs else None
        for pid in refs:
            meta = self.person_meta.get(pid)
            if meta is None or (not self.linked and self._person_is_redacted(meta)):
                continue
            name = self._shown_row(meta)['name'] or fmt_id_display(pid)
            kin = None
            found = self._kin_words(pid)
            anchor = kc['anchor'] if kc else None
            if found is not None and anchor in self.person_meta:
                home = self._shown_row(self.person_meta[anchor])['name'] or fmt_id_display(anchor)
                kin = f"{home}'s {found[0]}"
            elif anchor and pid == anchor:
                kin = 'The home person of this site'
            people.append({'face': pid, 'name': name, 'kin': kin,
                           'link_html': self._markup(self._person_link(pid, page_dir))})
        people.sort(key=lambda p: (_index_plain(p['name']), p['face']))
        return people

    def _photo_places(self, key: str, sid: str | None, page_dir: Path) -> list:
        """Where the photo was taken, from the archive's own records only:
        the places it is marked `RELATED:` to and, for a photo that is a
        source, the places its record names. A place without a page on
        this site (a private address) is not named. The catalog's own
        location fields and GPS are never read here: nothing ties them to a
        place the owner chose to show."""
        ids: list[str] = []
        mark = self._photo_marks().get(key) or {}
        ids += sorted(t for t in mark.get('related', ()) if t.startswith('l-'))
        if sid:
            try:
                ids += [normalize_id(str(r[0])) for r in self.conn.execute(
                    'SELECT DISTINCT place_id FROM source_places WHERE source_id = ? ORDER BY place_id',
                    (sid,)) if r[0]]
            except sqlite3.DatabaseError:
                pass
        out, seen = [], set()
        for lid in ids:
            if lid in seen or lid not in self.place_pages:
                continue
            seen.add(lid)
            out.append(self._markup(self.render_token(fmt_id_display(lid), page_dir)))
        return out

    def _photo_appears(self, key: str, sid: str | None, page_dir: Path) -> list[dict]:
        """The pages that show this photo in their strips, and its source's
        page: what a reader follows to see it in context."""
        labels = list(self._photo_seen_on.get(key, []))
        if sid and f'sources/{sid}.html' not in labels:
            labels.insert(0, f'sources/{sid}.html')
        out = []
        for label in labels:
            folder, _, name = label.partition('/')
            rid = name[:-5] if name.endswith('.html') else name
            if folder == 'persons' and rid in self.person_meta:
                title = self._shown_row(self.person_meta[rid])['name'] or fmt_id_display(rid)
                what = 'Person'
            elif folder == 'places' and rid in self.place_pages:
                title, what = self.place_names.get(rid) or fmt_id_display(rid), 'Place'
            elif folder == 'events' and rid in self.event_views:
                title, what = self.event_views[rid].title, 'Event'
            elif folder == 'sources' and rid in self.source_meta:
                title, what = self.source_meta[rid]['title'] or fmt_id_display(rid), 'Source'
            else:
                continue
            out.append({'href': _rel_href(self.out_dir / label, page_dir), 'title': title,
                        'what': what})
        return out

    def build_photo_page(self, key: str) -> None:
        """One photo's page (TOOLING §12, "Photo pages"): the picture large,
        with zoom and its face boxes; its versions (front, back, restored
        copy, crops) as a row that swaps the picture; who is in it and how
        they are related; what it shows as evidence when it is a source;
        what is written on its back; the details the archive holds; and the
        pages it appears on. Only what the archive holds is shown, and a
        section with nothing in it is left out."""
        page_dir = self.photos_dir
        self._page_label = f'photos/{photo_page_name(key)}'
        versions = []
        for r in self._photo_versions(key):
            href = self._photo_version_href(r['path'], page_dir)
            if href is None:
                continue
            label, what = _version_words(r['variant_role'], r['variant_copy'])
            versions.append({'path': r['path'], 'href': href, 'label': label, 'what': what,
                             'role': (r['variant_role'] or 'front').lower(),
                             'caption': (r['caption'] or '').strip(),
                             'title': (r['title'] or '').strip(), 'source_id': r['source_id']})
        if not versions:
            self._page_label = ''
            self.messages.append(
                f'WARNING: no picture could be made for the photo {self._photo_pages[key]["path"]}, '
                'so it has no page of its own.')
            return
        sid = next((normalize_id(str(v['source_id'])) for v in versions
                    if v['source_id'] and normalize_id(str(v['source_id'])) in self.source_pages), None)
        source = self._source_page_ctx.get(sid) if sid else None
        people = self._photo_people(key, page_dir)
        names = {p['face']: p['name'] for p in people}
        unknown: list[dict] = []
        face_count = 0
        for i, v in enumerate(versions, 1):
            v['index'] = i
            v['faces'], u = self._photo_faces(v['path'], names)
            for f in v['faces']:
                if f['unknown']:   # numbered across the whole photo
                    f['face'] = f'v{i}-{f["face"]}'
            unknown += [{'face': f'v{i}-{x["face"]}'} for x in u]
            face_count += len(v['faces'])
        main = versions[0]
        date = None
        try:
            g = self.photos_conn.execute(
                'SELECT edtf_resolved FROM photo_groups WHERE group_id = ?', (key,)).fetchone()
            date = g[0] if g else None
            if date is None:
                one = self.photos_conn.execute('SELECT edtf, date_pattern FROM photos WHERE path = ?',
                                               (main['path'],)).fetchone()
                date = one[0] if one else None
        except sqlite3.DatabaseError:
            pass
        date_how = None
        if source and source['date']:
            date, date_how = source['date'], "The record's date"
        elif date:
            date_how = ('A best guess, written on the photo' if '~' in str(date)
                        else 'Written on the photo')
        caption = main['caption'] or next((v['caption'] for v in versions if v['caption']
                                           and not v['role'].startswith('back')), '')
        places = self._photo_places(key, sid, page_dir)
        place_words = html.unescape(re.sub('<[^>]+>', '', str(places[0]))) if places else ''
        title = ((source['title'] if source else '') or main['title']
                 or _photo_title_from_caption(caption) or _photo_title_from_people(people)
                 or ', '.join(['Photo'] + [w for w in (place_words, str(date or '')) if w]))
        backs = [v for v in versions if v['role'] == 'back' or v['role'].startswith('back-')]
        back = None
        if backs:
            back = {'index': backs[0]['index'],
                    'text': next((b['caption'] for b in backs if b['caption']), '')}
        mailto = (_photo_mailto(self.contact_email, title)
                  if unknown and self.contact_email and not self.linked else None)
        for u in unknown:
            u['mailto'] = mailto
        files = []
        for v in versions:
            size = _picture_size(resolve_path(v['path'], self.fha_config, self.archive_root))
            # A file name often says who is in the picture: a shared build
            # names the files only of a photo that is a source, whose record
            # page lists them already.
            name = Path(_live_alias(v['path'])).name if (self.linked or sid) else None
            if size or name:
                files.append({'label': v['label'], 'name': name,
                              'size': f'{size[0]:,} by {size[1]:,} pixels' if size else None})
        ctx = {
            'title': title, 'caption': caption, 'versions': versions, 'face_count': face_count,
            'people': people, 'unknown': unknown, 'date': date, 'date_how': date_how,
            'places': places, 'back': back,
            'source': ({**source, 'href': _rel_href(self.sources_dir / _page_filename(sid), page_dir)}
                       if source else None),
            'files': files, 'appears': self._photo_appears(key, sid, page_dir),
        }
        self._write_page(self.photos_dir / photo_page_name(key), 'photo.html',
                         {'photo': ctx, 'root_prefix': '..'})

    # - profile photo (a person's chosen main portrait) -

    def _profile_photo_file(self, pid: str) -> Path | None:
        """The publishable image file for a person's `profile_photo:` field - a
        fresh EXIF-stripped derivative in standalone, the original in linked - or
        None when unset, unresolvable, or withheld. Resolved once per person and
        reused across their page and every tree node they appear in."""
        if pid not in self._profile_photo_cache:
            chosen = self._resolve_profile_photo(pid)
            if chosen is None:
                chosen = self._resolve_face_photo(pid)
            self._profile_photo_cache[pid] = chosen
        return self._profile_photo_cache[pid]

    def _face_names(self) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
        """(face tag -> people, name or variant -> people), read once from the
        index: how a name written on a photo's face region finds its person,
        as `photoindex._resolve_photo_people` does."""
        if self._face_name_maps is None:
            tags: dict[str, set[str]] = {}
            names: dict[str, set[str]] = {}
            try:
                for tag, pid in self.conn.execute('SELECT tag, person_id FROM person_face_tags'):
                    tags.setdefault(tag, set()).add(pid)
                for name, pid in self.conn.execute('SELECT name, id FROM persons'):
                    if name:
                        names.setdefault(name, set()).add(pid)
                for name, pid in self.conn.execute('SELECT variant, person_id FROM person_variants'):
                    if name:
                        names.setdefault(name, set()).add(pid)
            except sqlite3.DatabaseError:
                pass
            self._face_name_maps = (tags, names)
        return self._face_name_maps

    def _region_is_person(self, region_name: str, pid: str) -> bool:
        """Does a face region's written name mean exactly this person? A tag
        wins; only without one is the plain name tried; either must name one
        person, never a guess between two."""
        tags, names = self._face_names()
        hit = tags.get(region_name) or names.get(region_name)
        return bool(hit) and hit == {pid}

    def _resolve_face_photo(self, pid: str) -> Path | None:
        """Great-aunt Ada has no portrait chosen, but a photo names her face:
        her portrait is that face, cut out of the photo. Used wherever a
        portrait shows (her page, the trees, the wall calendar).

        The photo must pass every gate a photo-strip photo passes - its source
        published, nobody living, withheld or unknown tagged anywhere in its
        group - even though a crop shows one face: a crop of a living
        person's photo is still person's photo. Needs a fresh photo catalog and
        Pillow, and is left out of a linked preview (which makes no pictures);
        with none of those, nothing is shown and nothing is said. Of the
        photos that name her, the group's primary comes first, then the
        biggest face, then the path."""
        if self.photos_conn is None or self.linked or not _PIL_AVAILABLE:
            return None   # a linked preview makes no pictures (TOOLING §12)
        meta = self.person_meta.get(pid)
        if meta is None or self._person_is_redacted(meta):
            return None
        try:
            rows = self.photos_conn.execute(
                'SELECT ph.path, ph.is_primary, ph.source_id, fr.name, fr.area_json '
                'FROM photo_people pp JOIN photos ph ON ph.path = pp.path '
                'JOIN photo_face_regions fr ON fr.path = pp.path '
                "WHERE pp.person_ref = ? AND pp.via = 'face-tag' AND ph.path NOT LIKE ?",
                (pid, f'{_MISSING_PREFIX}%')).fetchall()
        except sqlite3.DatabaseError:
            return None
        found = []
        for r in rows:
            if not self._region_is_person(r['name'], pid):
                continue
            try:
                area = json.loads(r['area_json'] or '')
                box = tuple(float(area[k]) for k in ('X', 'Y', 'W', 'H'))
            except (ValueError, TypeError, KeyError):
                continue
            if (str(area.get('Unit', 'normalized')).lower() != 'normalized'
                    or not (0 <= box[0] <= 1 and 0 <= box[1] <= 1 and 0 < box[2] <= 1 and 0 < box[3] <= 1)):
                continue
            found.append((0 if r['is_primary'] else 1, -box[2] * box[3], r['path'], box, r['source_id']))
        faces_in: dict[str, list[tuple[float, float]]] = {}
        for r in rows:   # every named face in each photo, to keep a neighbour out of a crop
            try:
                a = json.loads(r['area_json'] or '')
                faces_in.setdefault(r['path'], []).append((float(a['X']), float(a['Y']), float(a['W']), float(a['H'])))
            except (ValueError, TypeError, KeyError):
                continue
        for _primary, _area, path, box, source_id in sorted(found):
            if (not self._path_may_ship(path) or not self._photo_is_public(path)
                    or self._photo_row_has_withheld_source(path)):
                continue
            try:
                src = resolve_path(path, self.fha_config, self.archive_root)
            except Exception:  # noqa: BLE001 - an unresolvable row publishes nothing
                continue
            if not src.is_file() or self._crop_holds_a_neighbour(src, box, faces_in.get(path, [])):
                continue
            self._warn_if_moved_sealed(src)
            dest = self._media_dest(f'{path}@{pid}', 'faces')
            if self._derive(src, dest, max_px=_FACE_MAX_PX, crop=box):
                self._face_photo_source[pid] = source_id.lower() if source_id else None
                return dest
        return None

    @staticmethod
    def _crop_holds_a_neighbour(src: Path, box: tuple, faces: list) -> bool:
        """Would the face crop take in another person's face? Packed shoulder
        to shoulder, a neighbour's face lands in the margin, and that neighbour
        was not asked about. True when another face's centre falls inside the
        square (or the picture cannot be measured)."""
        try:
            with Image.open(src) as im:
                size = im.size
        except Exception:  # noqa: BLE001
            return True
        left, top, right, bottom = _face_box(box, size)
        for x, y, w, h in faces:
            if (x, y, w, h) == box:
                continue
            if (x * size[0] - w * size[0] / 2 < right and x * size[0] + w * size[0] / 2 > left
                    and y * size[1] - h * size[1] / 2 < bottom and y * size[1] + h * size[1] / 2 > top):
                return True
        return False

    def _portrait_note(self, pid: str, page_dir: Path):
        """Under a face cut from a group photo, say so, and link the photo's
        source page when it has one. Empty when the portrait is a chosen one."""
        if self._profile_photo_file(pid) is None or pid not in self._face_photo_source:
            return self._markup('')
        sid = self._face_photo_source[pid]
        if sid and sid in {s.lower() for s in self.source_pages}:
            href = html.escape(_rel_href(self.sources_dir / _page_filename(sid), page_dir), quote=True)
            return self._markup(f'From a <a href="{href}">group photo</a>.')
        return self._markup('From a group photo.')

    def _profile_photo_href(self, pid: str, page_dir: Path) -> str | None:
        f = self._profile_photo_file(pid)
        return self._asset_href(f, page_dir) if f else None

    def _resolve_asset_path(self, ref: str) -> Path | None:
        """Best-effort resolve a human-written photo reference to a file on disk:
        a path under a configured root, an archive-relative path, or a bare
        filename found under the photos root. Lets hero / embeds / profile_photo
        work without the (exiftool-based) photo catalog."""
        ref = str(ref).strip().replace('\\', '/')
        if not ref:
            return None
        cands: list[Path] = []
        try:
            cands.append(resolve_path(ref, self.fha_config, self.archive_root))
        except Exception:  # noqa: BLE001
            pass
        cands.append(self.archive_root / ref)
        roots = self.fha_config.get('roots')
        photos_root = roots.get('photos') if isinstance(roots, dict) else None
        if photos_root:
            pr = Path(photos_root)
            if not pr.is_absolute():
                pr = self.archive_root / pr
            cands.append(pr / ref)
            cands.append(pr / ref.rsplit('/', 1)[-1])
        for c in cands:
            try:
                if c and Path(c).is_file():
                    return Path(c)
            except OSError:
                continue
        # Documented layout is photos/<year>/<file>. When the ref is a bare
        # filename (no directory component) and the direct paths above missed,
        # scan the photos root for a unique basename match so a hero /
        # profile_photo written as "foo.jpg" still resolves without a photo
        # catalog. Restricted to image suffixes to cap traversal cost.
        #
        # `photos_ignore:` (#35) prunes this guess exactly as it prunes the
        # scan: a bulk photo-service export is not the family library, so a
        # bare filename must not be answered from one - the file was never
        # cataloged, nobody reviewed who is in it, and the ambiguity warning
        # below would fire on names the human never meant to offer. An
        # explicitly written path is a different matter and is honored above:
        # ignoring a folder says "don't go looking in here", not "this file
        # may never be published".
        if photos_root and '/' not in ref and Path(ref).suffix.lower() in _IMAGE_SUFFIXES:
            pr = Path(photos_root)
            if not pr.is_absolute():
                pr = self.archive_root / pr
            try:
                is_ignored = photos_ignore_matcher(photos_ignore_patterns(self.fha_config))
            except RuntimeError:
                # A malformed photos_ignore: is the scan's error to report in
                # plain words; the site just declines to guess rather than
                # failing a whole build over a setting it only reads.
                return None
            #
            # Walked with an error seam, not `rglob`. The guard this loop
            # exists to enforce is "only publish a bare filename when exactly
            # ONE file answers to it", and a folder that will not list makes
            # two matches look like one - so the site would publish, on the
            # front page, a photo chosen by which folder happened to open.
            # That is the guard failing OPEN, and a published photo cannot be
            # unpublished. When the walk is incomplete the answer is
            # 'I don't know', which here means no hero image and a line saying
            # why.
            unreadable: list[Path] = []
            try:
                matches: list[Path] = []
                if pr.is_dir():
                    for m in walk_files(
                            pr, on_error=unreadable_dir_recorder(unreadable)):
                        # `PurePath.match` on a bare name is exactly what
                        # `rglob(ref)` matched (same fnmatch rules, same
                        # platform case-sensitivity), so a ref that happens to
                        # carry a `*` or `?` still behaves as it always did.
                        if not m.match(ref):
                            continue
                        try:
                            rel = m.relative_to(pr).as_posix()
                        except ValueError:  # pragma: no cover - walk result is under pr
                            continue
                        if _under_ignored_path(rel, is_ignored):
                            continue
                        if m.is_file():
                            matches.append(m)
                            if len(matches) > 1:
                                break
                # Only a folder this guess would have ANSWERED from can spoil
                # the count. `unreadable` is collected over the whole photos
                # root, but the loop above refuses every match under
                # `photos_ignore:` anyway, so a shut folder inside a
                # `Flickr Export` subtree cannot hide a second candidate: there
                # are no candidates in there to hide. Dropping the hero photo
                # over it is a refusal the guard has not earned - and
                # `photos_ignore:` exists precisely to name bulk exports, which
                # are exactly the things that sit on drives that come and go.
                unreadable = [
                    d for d in unreadable
                    if not _under_ignored_dir(d, pr, is_ignored)
                ]
                if unreadable and len(matches) < 2:
                    self.messages.append(
                        f'WARNING: photo reference {ref!r} was not used: '
                        f'{len(unreadable)} folder(s) in your photos folder '
                        f'could not be opened, so there is no way to tell '
                        f'whether more than one photo has that name. Reconnect '
                        f'the drive (or fix the folder), or write the '
                        f'reference as `<year>/{ref}` to name the exact file.')
                    return None
                if len(matches) == 1:
                    return matches[0]
                if len(matches) > 1:
                    self.messages.append(
                        f'WARNING: photo reference {ref!r} matched multiple files under photos root; '
                        'qualify with a subdirectory (e.g. `<year>/foo.jpg`).')
            except OSError:
                pass
        return None

    def _resolve_sid_image(self, ref: str) -> Path | None:
        """Resolve an `S-id` photo reference through the main index's
        `source_files` table (no photo catalog needed). The source page and the
        rest of the site already read this table, so an S-id must always
        resolve - even when `.cache/photos.sqlite` is absent or stale - so long
        as its source is publishable. Returns None if the id is not S-shaped,
        the source has no attached file on disk, or the source is withheld.

        Standalone: each image passes the same living-person gate the source
        page applies to that very file (`_is_living_tagged_photo`, which falls
        back to an out-of-date catalog), and one it withholds is passed over
        for the source's next image - so a hero or embed written as an S-id
        can never show a picture the source's own page leaves out (#235)."""
        if not re.match(r'(?i)^s-[0-9a-z]+$', ref.strip()):
            return None
        sid = normalize_id(ref.strip())
        if (not self.linked and sid not in self.source_pages
                and not self._hand_pick_allows(ref.strip(), self._source_reason([sid]))):
            return None
        try:
            rows = self.conn.execute(
                'SELECT path FROM source_files WHERE source_id = ? '
                'AND COALESCE(exists_on_disk,1) = 1 '
                'ORDER BY COALESCE(derived,0), path',
                (sid,),
            ).fetchall()
        except sqlite3.DatabaseError:
            return None
        for r in rows:
            p = r['path']
            if not p:
                continue
            if Path(p).suffix.lower() not in _IMAGE_SUFFIXES:
                continue
            try:
                cand = resolve_path(p, self.fha_config, self.archive_root)
            except Exception:  # noqa: BLE001
                cand = self.archive_root / p
            try:
                if not (cand and Path(cand).is_file()):
                    continue
            except OSError:
                continue
            if not self.linked and self._is_living_tagged_photo(p):
                continue
            return Path(cand)
        return None

    def _resolve_image_source(self, ref: str, use: str | None = None) -> Path | None:
        """The publishable on-disk file for a photo reference, or None.

        Standalone: a file attached to a source that gets no page in this
        snapshot - restricted, DNA, `rights.publication_ok: false`, or held
        back because a claim names someone living - is never published as a
        hero, embed or portrait either, whatever state the photo catalog is in
        (`_file_has_withheld_source`, SPEC §21). The catalog only knows a
        photo's source from the `SOURCE:` keyword in the file, which may be
        missing or out of date; the main index's `source_files` is not (#236
        audit)."""
        # Every caller places the image by hand: an embed, a portrait, the
        # banner. `use` says which; while it is set, a privacy hold lets the
        # picture through with a warning (`_hand_pick_allows`, owner decision
        # on #622). Automatic choices never run under it.
        self._hand_pick = use or 'a photo placed by hand'
        self._hand_pick_reasons = []
        try:
            found = self._find_image_source(ref)
            if found is None or self.linked:
                return found
            # The file's own attachment, and - whatever state the catalog is
            # in - its physical photo's other versions: a restored copy of a
            # sealed photo is the sealed photo, out-of-date catalog or not.
            alias = self._display_path(found)
            group = self._path_group_key(alias)
            if ((self._file_has_withheld_source(found) or self._group_withheld(group))
                    and not self._hand_pick_allows(
                        alias, self._source_reason(self._sources_listing(alias)
                                                   + self._group_sources(group)))):
                return None
            self._warn_hand_picked(found)
            self._warn_if_moved_sealed(found)
            return found
        finally:
            self._hand_pick = None
            self._hand_pick_reasons = []

    def _find_image_source(self, ref: str) -> Path | None:
        """The on-disk source file for a photo reference. Prefers a catalogued
        photo (S-id or indexed path), applying the strip's privacy gate; else a
        hand-written path/filename on disk. If a fresh photo catalog is
        available in standalone mode, an uncatalogued disk hit is fail-closed -
        the author who wrote a bare filename should either catalog the file or
        accept the safe default. None if nothing resolves.

        Without a fresh catalog, an S-id or disk hit goes through exactly the
        gate the source pages use (`_is_living_tagged_photo`): an out-of-date
        catalog still withholds every photo it knows is tagged to someone
        living, and with no catalog at all the photo publishes and the build
        says so (`_warn_if_published_photo_went_unchecked`, called by whoever
        makes the image). Editing anyone's `living:` makes the catalog out of
        date, so before #235 that was exactly when a newly-living person's
        photo went out as the hero, an embed or a profile photo."""
        cat = self._resolve_photo_ref(ref)
        if cat:
            # A catalog match that the privacy gate rejects must NOT fall through to
            # the on-disk fallback: that would re-publish the very file the gate meant
            # to withhold (a co-tagged living/restricted person, a withheld source).
            if not self.linked and not self._photo_is_public(cat):
                return None
            try:
                r = resolve_path(cat, self.fha_config, self.archive_root)
                if r and r.exists():
                    return r
            except Exception:  # noqa: BLE001
                pass
        # An S-id resolves via `source_files` too, so a stale/absent photo
        # catalog does not silently drop hero / embed / profile images.
        sid_hit = self._resolve_sid_image(ref)
        if sid_hit is not None:
            return sid_hit
        disk = self._resolve_asset_path(ref)
        if disk is None:
            return None
        if self.linked:
            return disk
        # Standalone + a fresh catalog: a disk hit that has no catalog entry
        # (or one that fails the privacy gate) is fail-closed.
        if self.photos_conn is not None:
            cat_path = self._catalog_path_for_disk(disk)
            if cat_path is None:
                if self._hand_pick_allows(
                        disk.name, 'it is not in the photo catalog, so nothing checked who is in it '
                                   '(run fha photoindex)'):
                    return disk
                return None
            if not self._photo_is_public(cat_path):
                return None
            return disk
        # No fresh catalog: the source pages' gate, keyed the way the catalog
        # keys a photo (its photos-root alias). An out-of-date catalog still
        # answers it; with none, the photo publishes and the caller warns.
        if self._is_living_tagged_photo(
                path_to_alias(disk, 'photos', self.fha_config, self.archive_root)):
            return None
        return disk

    def _file_has_withheld_source(self, disk: Path) -> bool:
        """True when the file at `disk` is attached to any source this
        standalone snapshot does not publish.

        Read from the main index's `source_files` - which `fha index` rebuilds
        from the source records themselves, so it needs no photo catalog and
        cannot be out of date the way the catalog's `SOURCE:` keywords can.

        Compared by the FILE, not by how a record spells it: both sides are
        reduced to the canonical on-disk path (`_canonical_file`), so a
        `files:` entry written through a junction or link, or as
        `photos/./x.jpg` or `photos/sub/../x.jpg`, still names the file a hero
        or embed resolves to (#236 delta audit). The spellings themselves are
        kept as a second key - normalised, lowercased, under every root alias
        - in case the canonical form cannot be taken. A file name alone never
        makes a photo a source's (owner decision on #622): a picture that only
        shares a name with a listed file that cannot be found is not that
        file. When the index will not answer, every picture is held back.
        Restricted material must never reach public output (SPEC §21), and
        this is enrichment, not something the build needs to finish."""
        withheld = self._withheld_source_files()
        if withheld is None:
            return True
        canon_keys, alias_keys = withheld
        canon = self._canonical_file(disk)
        if canon is not None and canon in canon_keys:
            return True
        keys = set()
        for alias in ASSET_ROOT_ALIASES:
            try:
                a = path_to_alias(disk, alias, self.fha_config, self.archive_root)
            except Exception:  # noqa: BLE001 - a root that will not resolve
                continue
            if a.startswith(alias + '/'):
                keys.add(a.lower())
        try:
            keys.add(disk.resolve().relative_to(self.archive_root.resolve()).as_posix().lower())
        except (OSError, ValueError):
            pass
        return not keys.isdisjoint(alias_keys)

    def _warn_if_moved_sealed(self, disk: Path) -> None:
        """A photo the shared build is publishing shares its file name with a
        file a withheld source lists that cannot be found. A file name alone
        never makes it that record's photo (owner decision on #622), so it
        ships - but it may be that photo, moved, so the owner hears about it
        once: the photo and the page, never the record's title or code."""
        if self.linked:
            return
        self._withheld_source_files()
        if disk.name.lower() not in self._missing_withheld_names:
            return
        shown = self._display_path(disk)
        if shown in self._moved_sealed_warned:
            return
        self._moved_sealed_warned.add(shown)
        where = self._page_label or 'the site'
        self.messages.append(
            f'WARNING: {shown} is on the shared site ({where}), and a private record lists '
            f'a file with the same name that cannot be found. It may be that record\'s '
            f'photo, moved. Check it; if it is, fix the record\'s `file:` line (or run '
            f'`fha reconcile` to see same-named candidates) and build again.')

    def _display_path(self, disk: Path) -> str:
        """A file's path the way the archive writes it (`photos/1950/x.jpg`),
        falling back to its archive-relative path, then its name."""
        for alias in ASSET_ROOT_ALIASES:
            try:
                a = path_to_alias(disk, alias, self.fha_config, self.archive_root)
            except Exception:  # noqa: BLE001
                continue
            if a.startswith(alias + '/'):
                return a
        try:
            return disk.resolve().relative_to(self.archive_root.resolve()).as_posix()
        except (OSError, ValueError):
            return disk.name

    @staticmethod
    def _canonical_file(path: Path) -> str | None:
        """The one spelling of an existing file: links and junctions followed,
        `.` and `..` gone, case folded where the disk ignores case. None when
        the file is not there to ask."""
        try:
            real = Path(path).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        return os.path.normcase(str(real))

    def _withheld_source_files(self):
        """The files attached to sources this snapshot withholds, two ways:
        canonical on-disk paths and normalised lowercased stored spellings.

        Only withheld sources' rows are resolved - usually a handful - so the
        filesystem is asked a few times per build, not once per attached file.
        Read once per build; None if the index will not answer."""
        if self._withheld_files_cache is None:
            try:
                rows = self.conn.execute(
                    'SELECT source_id, path FROM source_files').fetchall()
            except sqlite3.DatabaseError:
                return None
            canon_keys: set[str] = set()
            alias_keys: set[str] = set()
            for r in rows:
                stored, sid = r['path'], r['source_id']
                if not stored or not sid or normalize_id(str(sid)) in self.source_pages:
                    continue
                spelled = posixpath.normpath(str(stored).replace('\\', '/'))
                alias_keys.add(spelled.lower())
                canon = None
                try:
                    canon = self._canonical_file(
                        resolve_path(spelled, self.fha_config, self.archive_root))
                except Exception:  # noqa: BLE001 - a root that will not resolve
                    canon = None
                if canon is not None:
                    canon_keys.add(canon)
                else:
                    # Not on disk: remembered by name only to WARN about a
                    # published photo that shares it (`_warn_if_moved_sealed`),
                    # never to hold one back (owner decision on #622).
                    self._missing_withheld_names.add(posixpath.basename(spelled).lower())
            self._withheld_files_cache = (canon_keys, alias_keys)
        return self._withheld_files_cache

    def _catalog_path_for_disk(self, disk: Path) -> str | None:
        """The catalog-stored path (if any) that names the file at `disk`. Tries
        the archive-relative path first, then a basename LIKE. Returns None when
        the file has no catalog entry.

        A row reconcile flagged 'MISSING:' is a valid answer here - this is the
        "which catalog row describes this file" question, not "can it be
        opened", and the file in hand may be the very one that came back - but
        a still-current row is preferred when the basename matches both."""
        if self.photos_conn is None:
            return None
        try:
            rel = str(disk.resolve().relative_to(self.archive_root.resolve()))
        except (OSError, ValueError):
            rel = None
        try:
            if rel:
                row = self.photos_conn.execute(
                    'SELECT path FROM photos WHERE path = ?', (rel,)).fetchone()
                if row:
                    return row['path']
            # The file name matched literally (a `_` in it is not a wildcard,
            # as it was under LIKE), case folded as LIKE folded it.
            tail = '/' + disk.name
            row = self.photos_conn.execute(
                'SELECT path FROM photos WHERE path = ? OR lower(substr(path, -?)) = lower(?) '
                'ORDER BY (substr(path, 1, ?) = ?), path',
                (disk.name, len(tail), tail, len(_MISSING_PREFIX), _MISSING_PREFIX)).fetchone()
            if row:
                return row['path']
        except sqlite3.DatabaseError:
            return None
        return None

    def _resolve_profile_photo(self, pid: str) -> Path | None:
        """Read the person's `profile_photo:` field, resolve it (a catalogued
        photo or a path/filename on disk), and produce a small derivative. Any
        miss is a warn-and-skip, never a build failure."""
        meta = self.person_meta.get(pid)
        if meta is None:
            return None
        # A living/redacted person gets no portrait in the shared snapshot.
        if not self.linked and self._person_is_redacted(meta):
            return None
        try:
            rec = read_record(self.archive_root / meta['path'],
                               on_decode_error=_ignore_decode_error)
        except Exception as e:  # noqa: BLE001 - defensive; see _ignore_decode_error
            self.messages.append(
                f'WARNING: could not read {meta["path"]} ({e}); skipping the '
                f'profile photo for {fmt_id_display(pid)}.')
            return None
        if rec.get('undecodable'):
            # Unlike the workbench-only hypothesis-tie helpers above, this one
            # is memoized per pid (`_profile_photo_file`'s cache) and reached
            # for ancestors/spouses/children drawn into ANY tree on the site,
            # not only the broken record's own page - `prepare()`'s file-scan
            # warning (standalone only) may never run and no other read of
            # this file is guaranteed, so this is worth naming once here.
            self.messages.append(
                f'WARNING: could not read {meta["path"]} (this file isn\'t '
                f'saved as UTF-8 text - a Windows editor\'s default encoding, '
                f'often cp1252, is the usual cause); skipping the profile '
                f'photo for {fmt_id_display(pid)}. Open it and save it again '
                f'choosing UTF-8, then run `fha site` again.')
            return None
        ref = str((rec.get('meta') or {}).get('profile_photo') or '').strip()
        if not ref:
            return None
        resolved = self._resolve_image_source(
            ref, use=f'the portrait of {meta["name"] or fmt_id_display(pid)} '
                     f'(profile_photo: in {fmt_id_display(pid)})')
        if resolved is None:
            self.messages.append(
                f'WARNING: profile_photo for {fmt_id_display(pid)} ("{ref}") matched no photo; skipped.')
            return None
        if self.linked:
            return resolved
        if not _PIL_AVAILABLE:
            return None
        dest = self._media_dest(ref, 'profiles')
        if self._derive(resolved, dest, max_px=_PROFILE_MAX_PX):
            self._warn_if_published_photo_went_unchecked()
            return dest
        self.messages.append(
            f'WARNING: could not build a web image for profile_photo {ref} ({fmt_id_display(pid)}); skipped.')
        return None

    def _resolve_photo_ref(self, ref: str) -> str | None:
        """Map a `profile_photo:` value to a stored photo path via the catalog.
        Tries, in order: an S-id (the source's primary photo), the exact stored
        path, then a basename match (so a moved file still resolves). Prefers a
        photo that is still on disk, then the group's primary variant: the
        answer here is going to be opened, and a vanished variant's row keeps
        its `is_primary` flag, so ranking on primary alone would hand back a
        file that cannot be read while a good sibling sat behind it."""
        if self.photos_conn is None:
            return None
        r = ref.strip().replace('\\', '/')

        def pick(sql: str, params: tuple) -> str | None:
            try:
                rows = self.photos_conn.execute(sql, params).fetchall()
            except sqlite3.DatabaseError:
                return None
            if not rows:
                return None
            rows = sorted(
                rows,
                key=lambda x: (1 if _is_missing_key(x['path']) else 0,
                               0 if x['is_primary'] else 1),
            )
            return rows[0]['path']

        if re.match(r'(?i)^s-[0-9a-z]+$', r):
            hit = pick('SELECT path, is_primary FROM photos WHERE lower(source_id) = lower(?)', (r,))
            if hit:
                return hit
        hit = pick('SELECT path, is_primary FROM photos WHERE path = ?', (r,))
        if hit:
            return hit
        base = r.rsplit('/', 1)[-1]
        tail = '/' + base   # literal: a `_` in the name is not a wildcard; case folded
        return pick('SELECT path, is_primary FROM photos WHERE path = ? '
                    'OR lower(substr(path, -?)) = lower(?)',
                    (base, len(tail), tail))

    def _photo_is_public(self, path: str) -> bool:
        """Standalone gate for a single photo: its source (if any) must be
        published, and it must not co-depict a living/redacted person. Mirrors
        the photo-strip rules so a profile portrait can never leak either."""
        if self.photos_conn is None:
            return False
        try:
            row = self.photos_conn.execute(
                'SELECT source_id, group_id FROM photos WHERE path = ?', (path,)).fetchone()
        except sqlite3.DatabaseError:
            return False
        if row is None:
            return False
        if self._group_withheld(row['group_id'] or path) or \
                self._photo_row_has_withheld_source(path):
            if not self._hand_pick_allows(
                    path, self._source_reason(self._group_sources(row['group_id'] or path))):
                return False
        try:
            if row['group_id']:
                refs = self.photos_conn.execute(
                    'SELECT DISTINCT pp.person_ref FROM photo_people pp '
                    'JOIN photos ph ON pp.path = ph.path WHERE ph.group_id = ?',
                    (row['group_id'],)).fetchall()
            else:
                refs = self.photos_conn.execute(
                    'SELECT DISTINCT person_ref FROM photo_people WHERE path = ?', (path,)).fetchall()
        except sqlite3.DatabaseError:
            return False
        for ref in refs:
            m = self.person_meta.get(ref['person_ref'])
            if m is not None and self._person_is_redacted(m):
                if not self._hand_pick_allows(path, self._shows_reason(ref['person_ref'])):
                    return False
                break
        # A face named for someone who may be living or private (SPEC §20 rule 8).
        if self._group_face_names_redacted(row['group_id'] or path):
            if not self._face_name_hand_placed(path, row['group_id'] or path):
                return False
        if self._group_related_redacted(row['group_id'] or path):
            mark = self._photo_marks().get(row['group_id'] or path) or {'related': set()}
            tied = [t for t in mark['related'] if t.startswith('p-') and self._pid_is_redacted(t)]
            return self._hand_pick_allows(path, self._related_reason(tied))
        return True

    # The words a hand-placed photo's warning gives for why it would otherwise
    # be held back (owner decision on #622: "human edits beat everything. But
    # still warn."). They name the kind of hold, never the person or record.

    def _shows_reason(self, pid: str) -> str:
        if pid and self._by_request_pid(pid):
            return 'it shows a person who asked to be left out'
        return 'it shows someone living, whose status is unknown, or who is kept private'

    def _related_reason(self, pids) -> str:
        if any(self._by_request_pid(p) for p in pids):
            return 'it is marked RELATED: to a person who asked to be left out'
        return ('it is marked RELATED: to someone living, whose status is unknown, '
                'or who is kept private')

    def _by_request_pid(self, pid: str) -> bool:
        try:
            return bool(self._person_is_by_request(pid)) or bool(
                self._person_is_by_request(self._merge_survivor(pid)))
        except Exception:  # noqa: BLE001 - only the wording depends on it
            return False

    def _source_reason(self, sids) -> str:
        for sid in sids:
            row = self.source_meta.get(normalize_id(str(sid))) if sid else None
            if row is not None and (row['source_type'] or '') == 'dna':
                return 'it is DNA evidence'
        return 'its record is kept off the shared site'

    def _sources_listing(self, alias_path: str) -> list[str]:
        """The sources whose `files:` list this path, as the record spells it."""
        try:
            return [r[0] for r in self.conn.execute(
                'SELECT source_id FROM source_files WHERE lower(path) = lower(?)', (alias_path,))]
        except sqlite3.DatabaseError:
            return []

    def _group_sources(self, key: str) -> list[str]:
        """Every source any version of this photo belongs to: its SOURCE:
        keyword, or a source that lists the file."""
        conn = self.photos_conn if self.photos_conn is not None else self.photos_gate_conn
        out: list[str] = []
        if conn is None:
            return self._sources_listing(key)
        try:
            rows = conn.execute(
                'SELECT path, source_id FROM photos WHERE group_id = ? OR path = ?',
                (key, key)).fetchall()
        except sqlite3.DatabaseError:
            rows = []
        for path, sid in rows:
            if sid:
                out.append(sid)
            out += self._sources_listing(_live_alias(path))
        return out

    def _hand_pick_allows(self, photo: str, why: str) -> bool:
        """While a photo the owner placed by hand (an embed, a
        `profile_photo:`, `site.hero`) is being resolved, a privacy hold lets
        it through and the build says so; otherwise the hold stands.

        Owner decision on #622: "Hand picked photos should show no matter
        what." The picture still goes out only where it was placed, as the
        stripped web copy; no page, name, link or list opens for anyone kept
        off the site. One warning per photo, use and reason, naming the photo,
        where it was placed and why, never the person."""
        if not self._hand_pick:
            return False
        # Collected, not said yet: one reference can trip several holds on
        # the way to its file (an s- code, then the file itself), and the
        # warning is given once, for the file that ships
        # (`_warn_hand_picked`).
        if why not in self._hand_pick_reasons:
            self._hand_pick_reasons.append(why)
        return True

    def _warn_hand_picked(self, found: Path) -> None:
        """One warning per shipped file and place, naming the file, where it
        was placed and every reason it would otherwise be held back."""
        if not self._hand_pick_reasons:
            return
        try:
            key_file = str(found.resolve())
        except OSError:
            key_file = str(found)
        key = (key_file, self._hand_pick or '')
        if key in self._hand_pick_warned:
            return
        self._hand_pick_warned.add(key)
        self.messages.append(
            f'WARNING: {self._display_path(found)} is on the shared site as {self._hand_pick}, '
            f'because you placed it there, although {" and ".join(self._hand_pick_reasons)}. '
            f'If it should stay private, take it out there.')

    def _image_href(self, ref: str, page_dir: Path, subdir: str,
                    use: str | None = None) -> str | None:
        """Resolve a photo reference (S-id, path, or filename) to a publishable
        image href, or None. Shared by prose embeds and the homepage hero: a
        catalogued photo goes through the strip's privacy gate; a hand-written
        path/filename resolves directly on disk (no catalog / exiftool needed).
        Standalone emits an EXIF-stripped derivative; linked points at the file."""
        resolved = self._resolve_image_source(ref, use=use)
        if resolved is None:
            return None
        if self.linked:
            return self._asset_href(resolved, page_dir)
        if not _PIL_AVAILABLE:
            return None
        dest = self._media_dest(ref, subdir)
        if not self._derive(resolved, dest):
            return None
        self._warn_if_published_photo_went_unchecked()
        return _rel_href(dest, page_dir)

    def _render_embed(self, target: str, caption: str, page_dir: Path) -> str:
        """A `![[S-id|Caption]]` prose embed → a responsive <figure>. The image is
        capped in height by CSS so a large scan never blows up the page. An
        unresolvable or withheld reference renders nothing (never a raw id).

        `_prose_to_html` calls `render_embed` (this method) BEFORE
        `_inline_html`'s per-span scrub (#144 finding 3) ever runs over the
        block, so the caption must be scrubbed of internal-only encoding
        (`_scrub_internal_encoding`, #140) right here - a caption is
        reader-facing prose exactly like a link's label, and an unscrubbed
        claim id would otherwise leak into both the visible <figcaption>
        text and the image's alt attribute (P2, PR #158 follow-up). The
        embed TARGET is never scrubbed - it is an id/path, not prose."""
        href = self._image_href(
            target, page_dir, 'embeds',
            use=f'a picture in the writing on {self._page_label or "a page in " + page_dir.name + "/"}')
        if not href:
            self.messages.append(f'WARNING: embed {target!r} matched no publishable photo; skipped.')
            return ''
        caption = _scrub_internal_encoding(caption) if caption else caption
        cap = _escape(caption) if caption else ''
        # `alt` is an HTML attribute - a caption like `" onerror="alert(1)` would
        # break out of the `_escape(quote=False)` body form. Quote-aware escaping
        # for the attribute; keep the body form for `<figcaption>`.
        cap_attr = html.escape(caption, quote=True) if caption else ''
        figcap = f'<figcaption>{cap}</figcaption>' if cap else ''
        return (f'<figure class="embed"><img class="embed-img" src="{html.escape(href, quote=True)}" '
                f'alt="{cap_attr}" loading="lazy">{figcap}</figure>')

    # - place page -

    @staticmethod
    def _chronology_key(date_edtf, date_min, date_max, kind):
        """Sort key for the place page's year-by-year list: a family reader
        reads it top to bottom, so dated rows go first by their known bound,
        a town's name change before the events of that year, undated last."""
        if not date_min:
            return (1, '', kind)
        bound = date_max if (date_edtf or '').startswith('[..') and date_max else date_min
        return (0, (bound + '-01-01')[:10] if len(bound) == 4 else bound, kind)

    def _then_name(self, c, lid: str) -> str:
        """What the town was called when this claim happened, when that differs
        from today's name; '' when no period wholly covers the claim."""
        if not c['date_min']:
            return ''
        # place_hierarchy_at follows `within:` itself, so a cemetery with no
        # history of its own takes its town's.
        then, period = place_hierarchy_at(self.conn, c['place_id'], c['date_min'], c['date_max'])
        if not then:
            return ''
        # A period open to the present ("1861/..") is today's name however it
        # is spelt against `hierarchy:`, so it is never an old one.
        if period and edtf_bounds(period)[1] >= '9999':
            return ''
        # Compare with today's name of the place whose history answered (the
        # town, for a cemetery with none of its own), or a town that lists
        # its present name in `history:` would show that as an old name.
        owner, seen = c['place_id'], set()
        while owner and owner not in seen:
            seen.add(owner)
            if self.conn.execute('SELECT 1 FROM place_history WHERE place_id = ? LIMIT 1',
                                 (owner,)).fetchone():
                break
            up = self.conn.execute('SELECT within FROM places WHERE id = ?', (owner,)).fetchone()
            owner = up[0] if up and up[0] else None
        meta = self.place_meta.get(owner) if owner else None
        modern = (meta['hierarchy'] if meta is not None else '') or ''
        return then if then != modern else ''

    def _row_place_html(self, place_id: str | None, page_lid: str, page_dir: Path):
        """The "at ..." label of one row on a place's page: empty when the
        row happened at the page's own place, else the place within it where
        it did. A row at a restricted place is labelled at the first place
        above it a shared build may show, so a town's page never lists who
        lived at a private address (SPEC §15)."""
        if not place_id or place_id not in self.place_meta:
            return ''
        shown = self._public_place(place_id)
        if shown is None or shown == page_lid:
            return ''
        return self._markup(self.render_token(fmt_id_display(shown), page_dir))

    def _place_people(self, claim_rows: list, page_dir: Path) -> list[dict]:
        """"Who was here" on a place's page: each person an accepted claim the
        page shows is about, with how they were tied to the place and when
        ("lived 1900-1910, buried 1935") and the records that say so.

        A person counts only through a claim about them (`_lib.claim_subjects`),
        so a witness at a wedding is not listed as married here. A shared build
        names nobody living, unknown or restricted, and a claim it shows
        without its wording adds no one. Oldest first, undated people last."""
        found: dict[str, dict] = {}
        for order, c in enumerate(claim_rows):
            if c['status'] != 'accepted':
                continue
            if not self.linked and self._claim_unworded(c['id']):
                continue
            pairs = claim_role_pairs(
                (r['person_id'], r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (c['id'],)))
            about = set(claim_subjects(c['type'], pairs))
            lo, hi = place_tie_years(c['date_edtf'], c['date_min'], c['date_max'])
            tie = _PLACE_TIE_WORDS.get(c['type'], c['type'] or 'record')
            sid = normalize_id(str(c['source_id'])) if c['source_id'] else None
            for pid in self._shown_claim_people(c['id']):
                if pid not in about or pid not in self.person_meta:
                    continue
                entry = found.setdefault(pid, {'ties': {}, 'sources': []})
                spans = entry['ties'].setdefault(tie, ([], order))[0]
                if (lo, hi) not in spans:
                    spans.append((lo, hi))
                if (sid and sid in self.source_meta and sid not in entry['sources']
                        and (self.linked or sid in self.source_pages)):
                    entry['sources'].append(sid)

        def first_year(spans) -> int | None:
            years = [y for span in spans for y in span if y is not None]
            return min(years) if years else None

        def tie_key(item):
            _word, (spans, order) = item
            first = first_year(spans)
            return (first is None, first or 0, order)

        people = []
        for pid, entry in found.items():
            ties = ', '.join(
                f'{word} {_place_tie_when(word, spans)}'.rstrip()
                for word, (spans, _o) in sorted(entry['ties'].items(), key=tie_key))
            first = first_year([y for spans, _o in entry['ties'].values() for y in spans])
            name = self.person_meta[pid]['name'] or ''
            people.append(((first is None, first or 0, fold_accents(name).lower(), pid), {
                'pid': pid,
                'html': self._markup(self._person_link(pid, page_dir)),
                'ties': ties,
                'sources_html': self._markup(', '.join(
                    self._source_link(sid, page_dir) for sid in entry['sources'])),
            }))
        people.sort(key=lambda kv: kv[0])
        return [p for _k, p in people]

    def _place_sources(self, source_ids, page_dir: Path) -> list[dict]:
        """The "Sources" list of a place's page, oldest record first: each
        source's title linked to its page. A shared build lists only sources
        with a page here, as a person's source list does, and never a withheld
        one, not even as a "restricted" line."""
        shown = [sid for sid in source_ids
                 if sid in self.source_meta and (self.linked or sid in self.source_pages)]
        shown.sort(key=lambda sid: (self.source_meta[sid]['date_min'] or '9999',
                                    fold_accents(self.source_meta[sid]['title'] or '').lower(), sid))
        out = []
        for sid in shown:
            title = _escape(self.source_meta[sid]['title'] or fmt_id_display(sid))
            if sid in self.source_pages:
                href = html.escape(_rel_href(self.sources_dir / _page_filename(sid), page_dir),
                                   quote=True)
                title = f'<a href="{href}">{title}</a>'
            out.append(self._markup(title))
        return out

    def _place_page_prose(self, lid: str, name: object, page_dir: Path) -> dict:
        """What a relative reads about the place in the owner's own words:
        the `## Description`, `## Biography` and `## Stories` of its place
        page (SPEC §15, Part IV), as {'page_file', 'sections', 'sources'}.

        `sections` is [{'heading', 'html'}] for each section with prose left
        once the shared reader (`_lib.public_prose_sections`) has cut
        unaccepted drafts and, on a shared build, private fences and linked
        living or restricted people, exactly as an event's story is cut.
        `## Research Notes` is never read. A damaged AI marker anywhere on
        the page withholds every section, with one warning naming the file
        (SPEC §16c). Citations become numbered footnotes, `sources`, as on a
        person page. A place with no page has none of this. `page_file` is
        the page's archive path, for the workbench's open-file strip."""
        out: dict = {'page_file': None, 'sections': [], 'sources': []}
        path = place_page_path(self.archive_root, lid, name)
        if path is None:
            return out
        rel = path.relative_to(self.archive_root).as_posix()
        out['page_file'] = rel
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError) as e:
            self.messages.append(f'WARNING: could not read {rel} ({e}); skipping its prose.')
            return out
        dp = not self.linked
        if dp and self._prose_anonymizer is None:
            self._prose_anonymizer = prose_person_anonymizer(self.event_privacy_rules())
        sections = public_prose_sections(
            text, PLACE_PAGE_PUBLISHED_SECTIONS, drop_private=dp,
            anonymize=self._prose_anonymizer if dp else None, place_page=True)
        for line_no in place_page_orphan_region_ends(text):
            # His writing above a list whose opening line went missing is held
            # back with the list; say where, so he can put the line back.
            self.messages.append(
                f'WARNING: {rel} line {line_no} ends a list the tools keep, but the list\'s '
                '`<!-- GENERATED-BEGIN … -->` line above it is missing. Everything from the '
                'heading above down to that line is kept off the site until the BEGIN line '
                'is put back (or the list and its END line are deleted).')
        if sections is None:
            self.messages.append(
                f'WARNING: a draft marker in {rel} is damaged - fix the marker or remove '
                'the draft, then rebuild. Until then this place\'s Description, Biography '
                'and Stories are withheld from the site.')
            return out
        self._footnotes = {}
        self._footnote_seq = []
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        for heading, body in sections.items():
            # Fences are already cut on a shared build; the owner's copies
            # keep the fenced words and drop only the fence markers.
            html_text = _prose_to_html(body, render, embed, drop_private=dp,
                                       keep_event=self._event_public)
            if html_text:
                out['sections'].append({'heading': heading, 'html': self._markup(html_text)})
        out['sources'] = self._footnote_list(page_dir)
        self._footnotes = None
        self._footnote_seq = []
        return out

    def build_place_page(self, lid: str) -> None:
        """Render one place page (TOOLING §12): name, coords (an embedded
        OpenStreetMap view plus the plain map link - owner decision, review
        2026-07-16; the iframe degrades to nothing offline and the link always
        works), dated `history:`, the registry's `notes:` prose, claims naming
        the place, contained micro-places (`within:` children), who was here
        with their tie and years (`_place_people`), the photos (`_place_photos`)
        and the sources (`_place_sources`). People links follow the standard
        redaction rule, and "Who was here" omits redacted persons entirely so a
        standalone place page never links to - or even names - a living
        person."""
        self._page_label = f'places/{lid}.html'
        row = self.place_meta[lid]
        page_dir = self.places_dir
        # The owner's own words about the place come first, their citations
        # numbered as on a person page; the lists below cite by name.
        prose = self._place_page_prose(lid, row['name'], page_dir)
        self._footnotes = None        # place-page sources render as named links, not footnotes

        lat, lon = row['lat'], row['lon']
        map_url = None
        map_embed_url = None
        if lat is not None and lon is not None:
            map_url = self._map_links(lat, lon)['map_url']
            # The embed endpoint needs an explicit bounding box; roughly a
            # town-scale window around the pin reads best for family places.
            d_lat, d_lon = 0.03, 0.05
            map_embed_url = (
                'https://www.openstreetmap.org/export/embed.html'
                f'?bbox={lon - d_lon}%2C{lat - d_lat}%2C{lon + d_lon}%2C{lat + d_lat}'
                f'&layer=mapnik&marker={lat}%2C{lon}')

        alt_names = [
            r['alt_name'] for r in self.conn.execute(
                'SELECT alt_name FROM place_names WHERE place_id = ? ORDER BY alt_name', (lid,))
            if r['alt_name']
        ]
        history = [
            {'period': r['period_edtf'] or '', 'hierarchy': r['hierarchy'] or ''}
            for r in self.conn.execute(
                'SELECT period_edtf, date_min, hierarchy FROM place_history WHERE place_id = ? '
                "ORDER BY CASE WHEN date_min IS NULL OR date_min = '' THEN 1 ELSE 0 END, date_min", (lid,))
        ]

        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        # Same audience split as the person timeline (owner decision 2026-07-22):
        # public = accepted only; linked/workbench keeps reviewed-but-open, marked.
        place_status_filter = (_ACCEPTED_OR_PARKED_SQL if self.linked
                               else "c.status = 'accepted'")
        # Claims at the place and at every place `within:` it (a cemetery or
        # house inside the town), so the town's page tells the whole story.
        # SPEC A.9 makes this one hop; the depth cap guards a registry cycle.
        scope = [r[0] for r in self.conn.execute(
            'WITH RECURSIVE scope(id, depth) AS (SELECT ?, 0 UNION '
            'SELECT p.id, scope.depth + 1 FROM places p JOIN scope ON p.within = scope.id '
            'WHERE scope.depth < 8) SELECT DISTINCT id FROM scope ORDER BY id', (lid,))]
        marks = ','.join('?' * len(scope))
        claim_rows = self.conn.execute(
            "SELECT c.id, c.type, c.value, c.date_edtf, c.date_min, c.date_max, c.place_id, "
            "c.source_id, c.status, c.confidence, c.reviewed FROM claims c "
            f"WHERE c.place_id IN ({marks}) AND COALESCE(c.negated, 0) = 0 "
            f"AND {place_status_filter} {living_filter} "
            f"ORDER BY {claim_date_order_sql('c')}",
            scope,
        ).fetchall()
        # Standalone: also withhold events whose only source is restricted/living-linked,
        # and a restricted claim regardless of its source.
        if not self.linked:
            # Match the person-timeline policy (`_source_hard_restricted`): show
            # the event with its citation redacted when the source is merely
            # withheld (names a living person), and omit only a restricted claim
            # or a hard-restricted source. Using `source_pages` here instead
            # would drop the same fact from the place page while the person
            # page still shows it.
            claim_rows = [c for c in claim_rows
                          if not self._source_hard_restricted(c['source_id'])
                          and normalize_id(str(c['id'])) not in self.restricted_claims]
        claims = []
        for c in claim_rows:
            # Reader-facing cell: scrubbed of internal-only encoding, same
            # as the source page's claims table (#144 finding 4). The
            # place page's Events table has no workbench edit-prefill for
            # a claim value, so unlike build_source_page there is no raw
            # counterpart to keep alongside it. A baptism naming a living
            # godparent shows whose it was instead of its wording, and the
            # People cell leaves him out rather than labelling him.
            value = _scrub_internal_encoding(c['value'] or '')
            if not self.linked and self._claim_unworded(c['id']):
                value = self._markup(self._unworded_claim_html(c['id'], c['type'], page_dir))
            claims.append({
                'type': c['type'],
                'value': value,
                'date': c['date_edtf'] or '',
                'persons_html': self._markup(
                    ', '.join(self._person_link(pid, page_dir)
                              for pid in self._shown_claim_people(c['id']))),
                'source_html': self._markup(self._source_link(c['source_id'], page_dir)) if c['source_id'] else '',
                'status': c['status'], 'confidence': c['confidence'] or '',
                'unconfirmed': c['status'] == 'suggested',
                'parked': c['reviewed'] or '',
                'kind': 'event',
                'at_html': self._row_place_html(c['place_id'], lid, page_dir),
                'then_name': self._then_name(c, lid),
                '_sort': self._chronology_key(c['date_edtf'], c['date_min'], c['date_max'], 1),
            })

        # The weddings and reunions held here or at a place within it, each
        # one row linking its page: only events the shared reader shows
        # (SPEC §21a), naming only the people it may name.
        in_scope = set(scope)
        for eid in self._sorted_event_ids(e for e, v in self.event_views.items()
                                          if v.place in in_scope):
            view = self.event_views[eid]
            date, lo, hi = self._event_date(view)
            claims.append({
                'kind': 'event-record', 'type': view.kind,
                'value': self._markup(self._event_link(eid, page_dir)),
                'date': date or '',
                'persons_html': self._markup(', '.join(
                    self._person_link(p, page_dir) for p in view.people)),
                'source_html': self._markup(', '.join(
                    self._source_link(s, page_dir) for s in view.sources if s in self.source_meta)),
                'status': 'accepted', 'confidence': '', 'unconfirmed': False, 'parked': '',
                'at_html': self._row_place_html(view.place, lid, page_dir),
                'then_name': '',
                '_sort': self._chronology_key(date, lo, hi, 1),
            })

        # Merge the place's dated names into the same list, name rows first
        # on a shared date, undated events last (Python's sort is stable, so
        # the SQL's date-and-source order holds within a date).
        for h in self.conn.execute(
                'SELECT period_edtf, date_min, hierarchy FROM place_history WHERE place_id = ? '
                "AND date_min IS NOT NULL AND date_min != ''", (lid,)):
            claims.append({
                'kind': 'name', 'type': 'name', 'value': f"Called {h['hierarchy'] or ''}",
                'date': h['period_edtf'] or '', 'persons_html': '', 'source_html': '',
                'unconfirmed': False, 'parked': '', 'confidence': '', 'at_html': '', 'then_name': '',
                '_sort': self._chronology_key(h['period_edtf'], h['date_min'], None, 0),
            })
        claims.sort(key=lambda e: e['_sort'])
        for e in claims:
            del e['_sort']

        people = self._place_people(claim_rows, page_dir)

        # The records behind the page: every source of a row it shows, and
        # every source that names the place (or a place within it) in its
        # `places:`, so a photo of the farmhouse with no claim yet is listed.
        named_here = {normalize_id(str(r[0])) for r in self.conn.execute(
            f'SELECT DISTINCT source_id FROM source_places WHERE place_id IN ({marks})', scope)
            if r[0]}
        page_sources = {normalize_id(str(c['source_id'])) for c in claim_rows if c['source_id']}
        event_sources = {s for v in self.event_views.values() if v.place in in_scope
                         for s in v.sources}
        sources = self._place_sources(named_here | page_sources | event_sources, page_dir)
        # Photos marked `RELATED: l-…` for this place or one within it; a
        # restricted place has no page, so a photo tied to it alone stays off.
        photos = self._place_photos(named_here | page_sources, page_dir,
                                    place_ids=[p for p in scope if p in self.place_pages])
        # What the Places index counts for this place, and which records the
        # Sources index finds under it: exactly the people and records this
        # page lists, so the two never disagree.
        self._place_tally[lid] = (
            {p['pid'] for p in people},
            {sid for sid in named_here | page_sources | event_sources
             if sid in self.source_meta and (self.linked or sid in self.source_pages)})

        # A restricted place inside this one is left off the list, so the
        # town's page never points at a private address (SPEC §15).
        micro = []
        for r in self.conn.execute('SELECT id FROM places WHERE within = ? ORDER BY id', (lid,)):
            child = r['id']
            if child in self.place_meta and self._public_place(child) == child:
                micro.append(self._markup(self.render_token(fmt_id_display(child), page_dir)))

        # The registry's `notes:` prose - reference context (SPEC §15, loose
        # citations welcome), rendered in both modes; [[links]] resolve like
        # any prose. Workbench mode also splits it into its append-log
        # entries (same grammar as the person/source logs) so each note
        # carries its own edit button driving `fha places edit-note`.
        notes_html = None
        notes_entries: list[dict] = []
        notes_raw = str(row['notes'] or '').strip()
        if notes_raw:
            render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
            embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
            notes_html = self._markup(_prose_to_html(
                notes_raw, render, embed, drop_private=not self.linked, keep_event=self._event_public))
            if self.workbench:
                notes_entries = [
                    {'html': self._markup(_prose_to_html(
                        e, render, embed, drop_private=not self.linked, keep_event=self._event_public)), 'raw': e}
                    for e in split_log_entries(notes_raw)]

        # The owner's own copies keep a restricted place's page and say why a
        # shared build leaves it out (SPEC §15).
        restriction = self.place_restrictions.get(lid) if self.linked else None
        ctx = {
            'display_id': fmt_id_display(lid), 'name': row['name'] or fmt_id_display(lid),
            'restricted_note': (place_restriction_words(
                restriction, lambda x: self.place_names.get(x) or fmt_id_display(x))
                if restriction is not None else ''),
            'hierarchy': row['hierarchy'] or '', 'map_url': map_url,
            'map_embed_url': map_embed_url,
            'alt_names': alt_names, 'history': history, 'claims': claims,
            'people': people, 'sources': sources, 'photos': photos,
            'micro': micro, 'notes_html': notes_html,
            'notes_entries': notes_entries,
            'page_file': prose['page_file'], 'prose': prose['sections'],
            'prose_sources': prose['sources'],
            # Workbench-only prefills (template gates on `workbench`): the
            # current values in exactly the plain shapes the edit modals and
            # `fha places set` speak - "lat, lon", one alias per line (a
            # comma join could not round-trip "Washington, D.C." - P2 codex
            # finding, round 2, PR #31), one "PERIOD | HIERARCHY" line per
            # history entry.
            'lat': lat, 'lon': lon,
            'aka_lines': '\n'.join(alt_names),
            'history_lines': '\n'.join(
                (f"{h['period']} | {h['hierarchy']}" if h['period'] else h['hierarchy'])
                for h in history),
        }
        self._write_page(self.places_dir / _page_filename(lid), 'place.html',
                         {'place': ctx, 'root_prefix': '..'})

    # - questions page -

    def _shared_questions(self) -> list[dict]:
        """The open questions he marked `share: family` that this build may
        show relatives (SPEC §17b), as {'heading_html', 'people', 'sources'}.

        A relative should see only what he chose to share and never a living
        person's name, so a question is dropped whole when anything it names
        is withheld: its home file is the research file of a person with no
        page here, a person in `refs:` has no page here (living, unknown,
        restricted, by-request, or not in the archive), a source in `refs:`
        has no page, a ref is not an ID, or its heading names a withheld
        person or record in any link form. Only the heading and the
        people and sources in `refs:` are published: the working answer, its
        basis and `context:` never are. Sorted by heading, then file, so a
        rebuild is byte-identical."""
        undecodable: list[Path] = []
        page_dir = self.out_dir
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        found: list[tuple[str, str, dict]] = []
        for _key, info in parse_questions(self.archive_root,
                                          on_decode_error=undecodable.append).items():
            if question_state(info['status']) != 'open':
                continue
            if (info.get('share') or '').strip().lower() != 'family':
                continue
            if self._question_origin_is_by_request(info):
                continue
            # A question kept in a person's research file is about that
            # person: if her page is withheld (living, unknown, private), the
            # question stays home too. A file whose owner cannot be read
            # from its name stays home as well (fail closed).
            home = info.get('file') or ''
            if home != 'notes/questions.md':
                parsed = parse_filename(Path(home))
                if (parsed is None or parsed.get('id_type') != 'P'
                        or normalize_id(parsed['id_str']) not in self.person_pages):
                    continue
            # Every ref must be a recognisable ID; a ref written as a
            # wikilink is read for the ID inside it, and anything else
            # (a name, a typo) keeps the question home rather than guessing.
            ref_ids: list[str] | None = []
            for raw in info['refs']:
                ids = [normalize_id(m) for m in _BARE_ID_RE.findall(raw)]
                if not ids:
                    ref_ids = None
                    break
                ref_ids.extend(ids)
            if ref_ids is None:
                continue
            refs = list(dict.fromkeys(ref_ids))
            people = [r for r in refs if r.startswith('p-')]
            sources = [r for r in refs if r.startswith('s-')]
            if any(p not in self.person_pages or self._person_is_by_request(
                    p, question_origin=info.get('file')) for p in people):
                continue
            if any(s not in self.source_pages for s in sources):
                continue
            if any(not self._question_claim_is_shareable(r) for r in refs
                   if r.startswith('c-')):
                continue
            # The heading may name people or records in any link form
            # (`[[p-…]]`, a markdown link to the person's file, a bare ID).
            # Any person or record without a page here keeps it home, and so
            # does a rendered "Living Person" or "Restricted" label: even the
            # label tells relatives something private exists.
            heading_ids = {normalize_id(m) for m in _BARE_ID_RE.findall(info['heading'])}
            if any((h.startswith('p-') and h not in self.person_pages)
                   or (h.startswith('s-') and h not in self.source_pages)
                   or (h.startswith('c-') and not self._question_claim_is_shareable(h))
                   for h in heading_ids):
                continue
            heading_html = _inline_html(info['heading'], render)
            if _LIVING_LABEL in heading_html or _RESTRICTED_LABEL in heading_html:
                continue
            found.append((info['heading'], info['file'], {
                'heading_html': self._markup(heading_html),
                'people': self._markup(', '.join(render(p) for p in people)),
                'sources': self._markup(', '.join(render(s) for s in sources)),
            }))
        for path in undecodable:
            try:
                rel = path.relative_to(self.archive_root).as_posix()
            except ValueError:
                rel = path.as_posix()
            self.messages.append(
                f"WARNING: could not read {rel} (this file isn't saved as UTF-8 text); "
                'its questions are left off the questions page. Open it, save it again '
                'as UTF-8, then run `fha site` again.')
        found.sort(key=lambda t: (t[0], t[1]))
        return [q for _h, _f, q in found]

    def _question_claim_is_shareable(self, cid: str) -> bool:
        """True when a claim a shared question names may be pointed at: its
        record has a page here, neither the claim nor its record is marked
        private, and everyone it names has a page. A question about a living
        cousin's birth record stays home even when the heading never says her
        name. Its review status does not matter: the claim is never shown, and
        a conflict between two records he has not settled yet (lint E009's
        `refs: [c-…, c-…]`) is just the kind of question a relative answers."""
        try:
            row = self.conn.execute('SELECT source_id FROM claims WHERE id = ?',
                                    (cid,)).fetchone()
            named = [r['person_id'] for r in self.conn.execute(
                'SELECT person_id FROM claim_persons WHERE claim_id = ?', (cid,))]
        except sqlite3.DatabaseError:
            return False
        if row is None or not row['source_id'] or row['source_id'] not in self.source_pages:
            return False
        if cid in self.restricted_claims or self._source_hard_restricted(row['source_id']):
            return False
        return all(normalize_id(pid) in self.person_pages for pid in named)

    def build_questions_page(self) -> None:
        """Write questions.html: the open questions he marked `share: family`,
        so relatives can see what he is still trying to find out. Written even
        when none qualify, because the nav link points at it."""
        self._page_label = 'questions.html'
        self._write_page(self.out_dir / 'questions.html', 'questions.html', {
            'questions': self._shared_questions(), 'root_prefix': '.',
        })

    # - discoveries page -

    def build_discoveries_page(self) -> None:
        """Render `notes/discoveries.md` as the discoveries page (TOOLING §12).
        P-id/S-id mentions are linked (and redacted) by the shared token
        renderer, so a living person named in a discovery never leaks here under
        standalone. A missing or empty file yields a plain "nothing logged yet"
        page rather than a broken link from the home teaser."""
        self._page_label = 'discoveries.html'
        body, _entries = self._read_discoveries()
        page_dir = self.out_dir
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        # An `![[S-id|Cap]]` in discoveries prose renders as a `<figure>` on the
        # home teaser; keep the same shape here so the full page matches.
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        content_html = _prose_to_html(body, render, embed, drop_private=not self.linked, keep_event=self._event_public) if body else ''
        self._write_page(self.out_dir / 'discoveries.html', 'discoveries.html', {
            'content_html': self._markup(content_html) if content_html else None,
            'root_prefix': '.',
        })

    def _read_discoveries(self) -> tuple[str, list[str]]:
        """Read notes/discoveries.md and return (body_without_leading_H1,
        recent_entry_chunks). An entry is a `##`/`###` section or a top-level
        `-` bullet - the dated, ref-carrying shape TOOLING §15a appends. The
        schema is loose by design, so this is tolerant: no recognizable entries
        means an empty teaser, never an error. The last five chunks (most
        recently appended) are returned for the home-page teaser. Memoized: the
        discoveries page and the home teaser both call this, but the file is
        parsed once per build."""
        if self._discoveries is not None:
            return self._discoveries
        path = self.archive_root / 'notes' / 'discoveries.md'
        # NOT a plain `read_text` with an `except OSError` (#68): a
        # `UnicodeDecodeError` is a ValueError, so a discoveries.md saved in
        # another codepage (cp1252, a Windows editor's default) sailed straight
        # past that guard and raised out of `run_site` itself - past that
        # function's contract to RETURN a Result, so the CLI fell back to
        # `fha.py`'s catch-all (raw codec text, exit 3) and serve's workbench
        # rebuild, which calls `run_site` directly, took the exception. The
        # only read in this module that could still do that, because it is the
        # only one that does not go through `read_record`.
        # `read_text_or_report` splits the two failures the way this method
        # already wants them split: a missing/unreadable file stays the silent
        # skip it has always been (running without a discoveries log is
        # ordinary), and a bad decode is reported. Memoized like the rest of
        # this method, so the discoveries page and the home teaser - both
        # callers - earn exactly one warning between them.
        undecodable: list[Path] = []
        text = read_text_or_report(path, on_decode_error=undecodable.append)
        if text is None:
            if undecodable:
                self.messages.append(
                    "WARNING: could not read notes/discoveries.md (this file "
                    "isn't saved as UTF-8 text - a Windows editor's default "
                    "encoding, often cp1252, is the usual cause); the "
                    'discoveries page and the home page teaser are empty. Open '
                    'it and save it again choosing UTF-8, then run `fha site` '
                    'again.')
            self._discoveries = ('', [])
            return self._discoveries
        # Exclude unaccepted AI-DRAFT prose before publishing, same as person
        # prose (_person_prose): the standalone site is external output, so a
        # draft must never leak here. Fail closed on a damaged marker - withhold
        # the whole page rather than emit half-parsed draft text or a raw marker.
        #
        # The `<!-- private -->` fence is resolved in the same pass, over the
        # WHOLE file before splitting into entry chunks (otherwise an opener
        # above a `##` heading is stranded in the previous chunk and the entry
        # it fences keeps only its closer). The two used to run drafts-first,
        # which cut a draft back to its heading - fence opener included - and
        # published the fenced text after the draft (round-1 review of #305).
        text, problem = withhold_private_and_drafts(text, drop_private=not self.linked)
        if problem is not None:
            self.messages.append(
                'WARNING: a draft marker in notes/discoveries.md is damaged '
                f'({problem}) - the discoveries page is withheld from the site.')
            self._discoveries = ('', [])
            return self._discoveries
        lines = text.replace('\r\n', '\n').split('\n')
        # Drop a single leading H1 (the page supplies its own title).
        if lines and lines[0].startswith('# '):
            lines = lines[1:]
        body = '\n'.join(lines).strip()

        # Split into entry chunks: prefer ##/### sections, else top-level bullets.
        chunks: list[str] = []
        section_starts = [i for i, ln in enumerate(lines) if re.match(r'^#{2,3}\s+', ln)]
        if section_starts:
            bounds = section_starts + [len(lines)]
            for a, b in zip(section_starts, bounds[1:]):
                chunk = '\n'.join(lines[a:b]).strip()
                if chunk:
                    chunks.append(chunk)
        else:
            chunks = [ln.strip() for ln in lines if _LIST_RE.match(ln)]
        self._discoveries = (body, chunks[-5:])
        # "What's new" shows each entry whole, as the discoveries page does:
        # a top-level bullet keeps its sub-bullets and continuation lines, so
        # a date quoted in a sub-bullet never becomes an entry of its own.
        if section_starts:
            self._discovery_entries = chunks
        else:
            # The top level is the shallowest bullet in the file (a log may be
            # written with every bullet a space or tab in). As in Markdown, a
            # bullet is a sub-bullet only when it sits two or more columns
            # deeper; one stray space still makes a sibling entry.
            def indent_of(ln: str) -> int:
                return len(ln) - len(ln.lstrip(' \t'))

            top = min((indent_of(ln) for ln in lines if _LIST_RE.match(ln)), default=0)
            entries: list[list[str]] = []
            open_entry = False
            for ln in lines:
                bullet = _LIST_RE.match(ln)
                indent = indent_of(ln)
                if bullet and (not open_entry or indent < top + 2):
                    entries.append([ln])
                    open_entry = True
                elif open_entry and (indent > top or not ln.strip()
                                     or entries[-1][-1].strip()):
                    entries[-1].append(ln)    # indented, blank, or a lazy continuation
                else:
                    open_entry = False        # unindented text after a blank line
            self._discovery_entries = ['\n'.join(e).strip() for e in entries]
        return self._discoveries

    # - what's new -

    def _whats_new(self, page_dir: Path) -> tuple[list[dict], bool]:
        """What a returning relative can read as new, month by month, newest
        first: (the 12 most recent months that have anything, whether older
        months were left off).

        Cousin Ann sees only changes to things the shared pages already show.
        A fact is listed when a person page's timeline shows it
        (`_person_timeline`'s own rules: accepted, nobody living, unknown or
        restricted on the claim, not a restricted claim, not a private
        source) and it then passes the shared export reader a second time
        (`export_privacy`, `person_withheld`), so one slip in either cannot
        list a hidden change. Nothing counts or hints at what was left out,
        and a month exists only because something shown happened in it.

        The month is the one in the claim's `reviewed:` date, the day the
        owner accepted it, so the page reads the same whenever it is built;
        the build date is never used. A claim with no `reviewed:` is left
        out. Linked and workbench builds list accepted claims too, so there
        is one rule."""
        if self._whats_new_cache is not None:
            return self._whats_new_cache
        shared = not self.linked
        privacy = export_privacy(self.conn, self.archive_root) if shared else None
        carried = living_carried_to_survivors(self.conn) if shared else {}
        self._footnotes = None            # sources here are named links, not footnotes
        month_re = re.compile(r'^(\d{4})-(\d{2})')

        def month_of(value) -> str | None:
            m = month_re.match(str(value or '').strip())
            return f'{m.group(1)}-{m.group(2)}' if m and 1 <= int(m.group(2)) <= 12 else None

        def type_word(ctype) -> str:
            ctype = (ctype or '').strip()
            if ctype in _VITAL_LABELS:
                return _VITAL_LABELS[ctype].lower()
            return ctype.replace('_', ' ').replace('-', ' ') or 'fact'

        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        facts: dict[str, dict[str, list]] = {}    # month -> pid -> [(reviewed, cid, word)]
        first_seen: dict[str, str] = {}           # pid -> earliest reviewed
        source_first: dict[str, str] = {}         # sid -> earliest reviewed
        for pid in sorted(self.person_pages):
            meta = self.person_meta[pid]
            if meta['merged_into']:
                continue
            if shared and person_withheld(self.conn, meta, privacy, self.person_meta.get,
                                          carried=carried):
                continue
            rows = self.conn.execute(
                "SELECT DISTINCT c.id, c.type, c.source_id, c.reviewed "
                "FROM claim_persons cp JOIN claims c ON cp.claim_id = c.id "
                f"WHERE cp.person_id = ? AND c.status = 'accepted' {living_filter} "
                "AND c.reviewed IS NOT NULL ORDER BY c.reviewed, c.id", (pid,)).fetchall()
            for r in rows:
                month = month_of(r['reviewed'])
                if month is None:
                    continue
                cid = normalize_id(str(r['id']))
                if self._claim_verdicts.get(r['id']) is not None:
                    continue          # names someone withheld: not listed, even reworded
                if shared and (cid in self.restricted_claims
                               or cid in privacy.restricted_claims
                               or self._source_hard_restricted(r['source_id'])):
                    continue
                when = str(r['reviewed']).strip()
                facts.setdefault(month, {}).setdefault(pid, []).append(
                    (when, r['id'], type_word(r['type'])))
                if pid not in first_seen or when < first_seen[pid]:
                    first_seen[pid] = when
                sid = normalize_id(r['source_id']) if r['source_id'] else None
                if sid and sid in self.source_pages and (
                        sid not in source_first or when < source_first[sid]):
                    source_first[sid] = when

        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        # An entry's month is the date it starts with (`- 2026-10-02: ...`, the
        # shape `fha confirm discovery` writes, or a `## 2026-10-02` heading);
        # a date quoted later in its text (a baptism of 1847) is not its month.
        date_re = re.compile(r'^(?:#{2,3}\s+|[-*]\s+)\W*(\d{4}-\d{2}-\d{2})\b')
        discoveries: dict[str, list] = {}
        self._read_discoveries()
        for chunk in self._discovery_entries:
            m = date_re.match(chunk)
            month = month_of(m.group(1)) if m else None
            if month is not None:
                discoveries.setdefault(month, []).append(self._markup(
                    _prose_to_html(chunk, render, embed, drop_private=not self.linked, keep_event=self._event_public)))

        def by_name(pid: str):
            return (fold_accents(self.person_meta[pid]['name'] or '').lower(), pid)

        def by_title(sid: str):
            return (fold_accents(self.source_meta[sid]['title'] or '').lower(), sid)

        # A new event page in the month the owner made the record (its
        # `created:`): only events the shared reader shows (SPEC §21a), so a
        # withheld one adds no line and no month.
        event_month = {eid: month_of(v.created) for eid, v in self.event_views.items()}
        all_months = sorted(
            {m for m in (set(facts) | set(discoveries)
                         | {month_of(v) for v in first_seen.values()}
                         | {month_of(v) for v in source_first.values()}
                         | set(event_month.values())) if m},
            reverse=True)
        months: list[dict] = []
        for key in all_months[:12]:
            people = []
            for pid in sorted(facts.get(key, {}), key=by_name):
                items = sorted(facts[key][pid])
                words: list[str] = []
                for _when, _cid, word in items:
                    if word not in words:
                        words.append(word)
                shown = ', '.join(words[:5]) + (', and more' if len(words) > 5 else '')
                n = len(items)
                people.append(self._markup(
                    f'{self._person_link(pid, page_dir)}: {n} fact{"" if n == 1 else "s"} '
                    f'added ({_escape(shown)})'))
            months.append({
                'key': key,
                'label': f'{_MONTH_NAMES[int(key[5:7]) - 1]} {key[:4]}',
                'people': people,
                'new_pages': [self._markup(self._person_link(pid, page_dir))
                              for pid in sorted(first_seen, key=by_name)
                              if month_of(first_seen[pid]) == key],
                'new_records': [self._markup(self._source_link(sid, page_dir))
                                for sid in sorted(source_first, key=by_title)
                                if month_of(source_first[sid]) == key],
                'new_events': [self._markup(self._event_link(eid, page_dir))
                               for eid in self._sorted_event_ids(
                                   e for e, m in event_month.items() if m == key)],
                'discoveries': discoveries.get(key, []),
            })
        self._whats_new_cache = (months, len(all_months) > 12)
        return self._whats_new_cache

    def build_whats_new_page(self) -> None:
        """Write whats-new.html (fha.yaml `site: whats_new: true`)."""
        self._page_label = 'whats-new.html'
        months, older_not_listed = self._whats_new(self.out_dir)
        self._write_page(self.out_dir / 'whats-new.html', 'whats-new.html', {
            'months': months, 'older_not_listed': older_not_listed, 'root_prefix': '.'})

    # - interactive tree -

    def _person_vitals(self, pid: str) -> dict:
        """First accepted birth/death `date_edtf` for a person, for tree labels.
        Mirrors `fha views tree`'s node vitals (TOOLING §7 D3).

        Negated claims are excluded (COALESCE(c.negated, 0) = 0): a negated
        birth/death is a confirmed absence, not a date to label a pedigree node
        with. Same posture as `_person_summary`.

        So are claims that are a record of somebody else the claim also names
        (`_claim_is_own_vital`, #126). A chart node's life dates are the
        shortest, most quotable fact on the page, and reading them off any
        birth/death claim naming the person is what produced nodes labelled
        `1955-1916` and great-grandparents charted with their own child's birth
        year. Among the claims that survive, the most exact one labels the
        node (`_lib.vital_pick_key`, #201), the same pick `_person_summary`
        makes, so a node and its person page never disagree. The claim id
        is the last tie-break, which keeps the committed example fixtures
        from churning between rebuilds."""
        vitals = {'birth': None, 'death': None}
        for r in self._vital_claim_rows(pid):
            if vitals.get(r['type']) is None:
                vitals[r['type']] = r['date_edtf'] or None
        return vitals

    def _vital_claim_rows(self, pid: str) -> list:
        """The birth and death claims a chart may label `pid` with, best pick
        first: the one list `_person_vitals` (the dates) and
        `_person_birth_place_id` (the heritage chart's birthplace) both read,
        so a node's dates and its birthplace never come from two different
        claims. Every filter documented on `_person_vitals` is applied here."""
        out = []
        for r in sorted(self.conn.execute(
            "SELECT c.id, c.type, c.date_edtf, c.date_min, c.date_max, c.confidence, c.source_id, "
            "c.place_id "
            "FROM claims c JOIN claim_persons cp ON c.id = cp.claim_id "
            "WHERE cp.person_id = ? AND c.type IN ('birth','death') AND c.status = 'accepted' "
            "AND COALESCE(c.negated, 0) = 0 ORDER BY c.id",
            (pid,),
        ).fetchall(), key=vital_pick_key):
            if not self._claim_is_own_vital(pid, r['id'], r['type']):
                continue
            # Standalone: show a (deceased) person's date even when its source is
            # merely withheld - the node carries no citation to redact, and only
            # living people are redacted outright. Drop only a restricted claim or a
            # hard-restricted source (DNA / by-request / publication_ok:false).
            if not self.linked and normalize_id(str(r['id'])) in self.restricted_claims:
                continue
            if not self.linked and self._source_hard_restricted(r['source_id']):
                continue
            # A birth record shared with a living twin is his birthday too, so
            # the node leaves it off as her summary box does (`_claim_verdicts`).
            if self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD:
                continue
            out.append(r)
        return out

    def _person_birth_place_id(self, pid: str) -> str | None:
        """The registered place of the birth claim `_person_vitals` dates the
        person by (the first usable birth claim that carries a date, else the
        first usable one), or None when it names no registered place."""
        births = [r for r in self._vital_claim_rows(pid) if r['type'] == 'birth']
        pick = next((r for r in births if r['date_edtf']), births[0] if births else None)
        return (pick['place_id'] or None) if pick is not None else None

    def _tree_card_kind(self, pid: str) -> str:
        """How the shared site's home family tree draws one person: 'shown'
        (name, dates, link, as always), 'private' (a blank card reading
        "Private"), or 'omit' (left out, as if not recorded). Owner decisions
        D16 and D20 (2026-11-22, build doc 13-1); the one place the rule lives.

        - dead and publishable: 'shown';
        - restricted or by-request, alive or dead (anyone on the `merged_into`
          chain, or an unreadable record): 'omit', and the ancestor walk does
          not pass through them;
        - living or unknown and known to be an adult (`_lib.is_known_adult`:
          a recorded child, or born 18+ years before the build date):
          'private', and their ancestors still draw;
        - living or unknown and not known to be an adult: 'omit'.

        An id the index does not hold is 'omit' too. `--linked` (the local
        preview and workbench) always answers 'shown'. The home tree, the
        person page's family chart and fan, and the descendant explorer
        (`_build_tree_data`) all ask it (chart plan 13-2); person pages,
        timelines and search keep their own rules. The answer depends on the build date (`_today`):
        a child who turns 18 appears on the next rebuild."""
        if self.linked:
            return 'shown'
        meta = self.person_meta.get(pid)
        if meta is None:
            return 'omit'
        chain = self._merge_chain(meta)
        survivor = merge_survivor(chain)
        # A broken merge chain has nobody to read: left out, not guessed at.
        if survivor is None or any(r['id'] in self.restricted_persons for r in chain):
            return 'omit'
        if not self._person_is_redacted(meta):
            return 'shown'
        # The survivor speaks for every finished tombstone (their claims and
        # `birth:` estimates count for it). A record on the chain whose merge
        # was left half done by hand (`merged_into:` without `status: merged`,
        # lint W140) still holds its own evidence, so it is asked too: a
        # "born 2015" there must keep the person out (review of PR #436).
        today = datetime.date.fromisoformat(_today())
        asked = [survivor['id']] + [
            r['id'] for r in chain[:-1]
            if merge_pointer(r['status'], r['merged_into']) is None]
        # A recorded child on any of them makes an adult (D20, owner), but
        # only a child link the site may show: a tie the owner kept private
        # (a restricted record, a by-request child) must not be what earns
        # the card, or the card itself tells a relative it exists.
        adult = (any(self._has_public_child(rid) for rid in asked)
                 or all(is_known_adult(self.conn, rid, today, count_children=False)
                        for rid in asked))
        return 'private' if adult else 'omit'

    def _has_public_child(self, pid: str) -> bool:
        """Whether `pid` has a recorded child the shared site may show: the
        record behind THAT child link is publishable (`_tie_row_shown`: a
        shared public census or address must not vouch for a parent-child
        tie the owner kept private), and the child is not restricted or
        by-request (anyone on their merge chain)."""
        for r in self._tree_relationship_rows(pid, 'child'):
            child = r['other_id']
            if not self._tie_row_shown(pid, child, r):
                continue
            meta = self.person_meta.get(child)
            chain = self._merge_chain(meta) if meta is not None else []
            if merge_survivor(chain) is None or any(
                    c['id'] in self.restricted_persons for c in chain):
                continue
            return True
        return False

    def _tree_card_entry(self, pid: str, page_dir: Path) -> dict:
        """A home-tree card for `pid`, per `_tree_card_kind`. A private card
        carries nothing about the person (no name, dates, link or id): the
        renderer prints the word "Private" and nothing else. An omitted
        person returns the same blank, unnamed entry `_chart_entry` gives a
        redacted one; callers drop them before they reach a chart."""
        kind = self._tree_card_kind(pid)
        if kind == 'shown':
            return self._chart_entry(pid, page_dir)
        blank = {'name': '', 'url': None, 'redacted': True,
                 'dates': {'birth': None, 'death': None}}
        if kind == 'private':
            blank['private'] = True
        return blank

    # - relationship line and family-tree number (under the person's name) -

    def _kinship_edge_ok(self, row: dict) -> bool:
        """Which parent, spouse and sibling ties the relationship line and
        the family-tree number may be worked out through.

        A cousin reading a shared page is told "great-grandmother" and a
        number, and neither may rest on a tie the site will not show. Linked
        and workbench builds are private previews: every tie counts. A shared
        build uses a tie only when its own claim may be shown, and never
        through a restricted or by-request person (their edges are dropped).
        Living and unknown people are fine to pass through (owner decision
        D16): the words never name them."""
        if self.linked:
            return True
        if not self._claim_row_is_publishable(
                row.get('claim_id'), row.get('source_id'), row.get('status')):
            return False
        for key in ('person_id', 'other_id'):
            meta = self.person_meta.get(row.get(key))
            if meta is not None and any(r['id'] in self.restricted_persons
                                        for r in self._merge_chain(meta)):
                return False
        return True

    def _kinship_anchor(self) -> str | None:
        """Whose relative each page says the person is: the person the home
        page is centred on (`site.home_person`, else `root_person`), and in
        the workbench the owner, as "Your ...". A shared build never names a
        living person, so a hub who would be hidden hands off to the closest
        ancestor who may be shown, as the home pedigree's fallback does."""
        site_cfg = self.fha_config.get('site') or {}
        root = normalize_id(str(self.fha_config.get('root_person', '')))
        home = (normalize_id(str(site_cfg.get('home_person') or ''))
                if isinstance(site_cfg, dict) else '')
        if self.workbench and root in self.person_meta:
            return root
        seed = home if home in self.person_meta else (root if root in self.person_meta else '')
        if not seed:
            return None
        if self.linked:
            return seed
        return self._apex_ancestor(seed)

    def _kinship_context(self) -> dict:
        """Once per build: the anchor, the filtered kinship graph and the
        family-tree numbers.

        The number and the sentence never disagree: "Frank Hartley's
        grandmother" carries Frank's number for her (5), not one counted from
        somebody else. When the anchor is `root_person` the numbers are the
        folders' own (`root_generation` sets where the root sits); when the
        home page is centred on someone else, or a hidden living hub has
        handed off to an ancestor, they count from that person as no. 1."""
        if self._kinship is not None:
            return self._kinship
        ok = None if self.linked else self._kinship_edge_ok
        numbers: dict[str, int] = {}
        root = normalize_id(str(self.fha_config.get('root_person', '')))
        anchor = self._kinship_anchor()
        if anchor and anchor == root:
            try:
                seed_pos = root_generation_seed_position(resolve_root_generation(self.fha_config))
                numbers = build_ahnentafel_map(self.conn, root, root_position=seed_pos, edge_ok=ok)
            except FhaConfigError as exc:
                self.messages.append(
                    f'WARNING: {exc} Person pages show no family-tree numbers until it is fixed.')
        elif anchor:
            numbers = build_ahnentafel_map(self.conn, anchor, edge_ok=ok)
        self._kinship = {
            'anchor': anchor, 'root': root, 'numbers': numbers,
            'graph': kin_graph(self.conn, ok) if anchor else None,
            'life_cache': {},
        }
        return self._kinship

    def _kin_words(self, pid: str) -> tuple[str, str | None] | None:
        """How `pid` is related to the home person, as words ("great-
        grandmother", or "father's wife" when the dates cannot settle a
        step tie) and the note the private builds print beside them; None
        for the home person and for anyone with no path. Worked out once per
        person per build: the person page's relationship line and the lines
        that tell two people of one name apart on the index pages and in
        the pickers both ask."""
        if pid in self._kin_words_cache:
            return self._kin_words_cache[pid]
        kc = self._kinship_context()
        anchor = kc['anchor']
        out = None
        if anchor and pid != anchor:
            rel = kin_relationship(
                kc['graph'], anchor, pid,
                life=lambda p: person_life_dates(self.conn, p, kc['life_cache']))
            if rel['kind'] != 'none':
                words = rel['path'] if (rel['kind'] == 'step' and rel['note']) else rel['words']
                out = (words, rel['note'])
        self._kin_words_cache[pid] = out
        return out

    def _person_kinship(self, pid: str) -> dict | None:
        """The line under a person's name: how they are related to the home
        person ("Thomas Hartley's great-grandmother", "Your grandmother" in
        the workbench) and, for a direct-line ancestor, their number in the
        family numbering the folders use. None when there is nothing to say.

        A step tie the dates cannot settle reads as its chain ("father's
        wife"), never as "stepmother". The note ("other parent not recorded")
        is printed only in the private builds."""
        kc = self._kinship_context()
        number = kc['numbers'].get(pid) if pid != kc['anchor'] else None
        lead = None
        note = None
        anchor = kc['anchor']
        found = self._kin_words(pid)
        if found is not None:
            words, rel_note = found
            if self.workbench and anchor == kc['root']:
                lead = f'Your {_escape(words)}'
            else:
                meta = self.person_meta[anchor]
                name = self._shown_row(meta)['name'] or fmt_id_display(anchor)
                if anchor in self.person_pages:
                    name_html = f'<a href="{_page_filename(anchor)}">{_escape(name)}</a>'
                else:
                    name_html = _escape(name)
                lead = f"{name_html}'s {_escape(words)}"
            note = rel_note if self.linked else None
        if lead is None and number is None:
            return None
        return {'lead_html': self._markup(lead) if lead else None,
                'note': note, 'ahnentafel': number}

    def _apex_ancestor(self, root_pid: str) -> str | None:
        """Walk `parent` edges up from `root_pid` and return the CLOSEST
        non-living, non-redacted ancestor reached - the standalone home
        pedigree's redaction-safe hub fallback (#115). Returns None when no
        eligible ancestor exists at all (root_pid's whole recorded line is
        living/unknown/restricted, or every tie to it is unpublishable, or
        nothing is recorded above root_pid and root_pid is itself
        ineligible) - the caller's cue to fall back to a blank hub-only
        render (`_build_family_wings` also withholds root_pid's own spouse/
        children/siblings once it is itself redacted - review fix, PR #152)
        with an explanatory note, rather than a page with nothing on it.

        BFS explores nearer ancestors before farther ones (parents, then
        grandparents, ...), one whole generation at a time, each generation's
        candidates tie-broken by id for a stable, deterministic pick - so the
        result is always the CLOSEST eligible ancestor to root_pid, not
        necessarily that line's true apex (a nearer hub keeps more of the
        pedigree - siblings, first cousins - inside the default rendering
        depth than walking all the way to the most distant recorded ancestor
        would). `root_pid` itself is checked first and returned unchanged when
        it is already eligible - the common case, and the one where no walk
        at all is needed.

        Before #115 this walked ALL THE WAY to the single deepest recorded
        ancestor (ties broken low-id) and was the home page's DESCENDANTS-mode
        seed, fanning the old collapsible-tree explorer forward across the
        whole line; that explorer moved to a per-person opt-in link (see
        `build_person_page`'s `descendants_tree`), so this function lost its
        only caller and is repurposed here rather than deleted, per #115's
        design. The graph walk (BFS over `parent` edges) is UNCHANGED; only
        the selection rule (closest-eligible instead of deepest-of-all) and
        the redaction check are new.

        EDGE eligibility (review fix, PR #152): a candidate is not just the
        far end of SOME parent edge - it is the far end of a specific tie,
        and that tie must itself be publishable, exactly like every other
        ancestor/descendant walk in this file (`_build_ahnentafel`,
        `_build_tree_data`) already requires via `_has_public_tie`. Without
        this, a parent tie backed only by a restricted claim or a claim
        sourced exclusively from a hard-restricted source (DNA/by-request/
        publication_ok:false) - the exact case that mechanism exists to keep
        off the public site - could still promote that ancestor to be the
        home page's PUBLIC-FACING hub: their real name, dates, and a link to
        their own page, once removed from a living seed by nothing sturdier
        than the very tie the marker says not to publish. A non-public edge
        is skipped outright (`continue` before `other` is ever added to
        `seen`/the next level), so - like the other walks - it also cannot be
        used to reach further ancestors THROUGH it: there is no public path
        across an unpublishable tie, so nothing beyond it is reachable
        either. `root_pid` itself needs no such check (it has no incoming
        edge to cross to be considered)."""
        if root_pid in self.person_meta and not self._person_is_redacted(self.person_meta[root_pid]):
            return root_pid
        seen = {root_pid}
        queue = deque([root_pid])
        while queue:
            level: list[str] = []
            for _ in range(len(queue)):
                cur = queue.popleft()
                for r in self.conn.execute(
                    "SELECT DISTINCT other_id FROM relationships WHERE person_id = ? AND rel = 'parent' "
                    "ORDER BY other_id",
                    (cur,),
                ):
                    other = r['other_id']
                    if other in seen:
                        continue
                    if not self.linked and not self._has_public_tie(cur, 'parent', other):
                        continue
                    # A restricted or by-request ancestor is left out of the
                    # home tree, and the search does not climb past them
                    # either: opening the page on their parent would show
                    # their line (review of PR #436, D16). Only them: a
                    # living parent too young to show is passed through to
                    # the dead ancestors behind, as before.
                    if not self.linked:
                        meta = self.person_meta.get(other)
                        chain = self._merge_chain(meta) if meta is not None else []
                        if any(r['id'] in self.restricted_persons for r in chain):
                            continue
                    seen.add(other)
                    level.append(other)
            for pid in sorted(level):
                meta = self.person_meta.get(pid)
                if meta is not None and not self._person_is_redacted(meta):
                    return pid
            queue.extend(level)
        return None

    def _tree_node(self, pid: str, page_dir: Path) -> dict:
        """One neutral-JSON tree node, with redaction and a `url` applied here
        (server-side) so a standalone tree file never carries a living person's
        name, vitals, or a link to a page that wasn't generated."""
        meta = self.person_meta.get(pid)
        display = fmt_id_display(pid)
        if meta is None:
            return {'p_id': display, 'name': display, 'sex': None,
                    'vitals': {'birth': None, 'death': None}, 'url': None}
        if not self.linked and self._person_is_redacted(meta):
            return {'p_id': display, 'name': _LIVING_LABEL, 'sex': None,
                    'vitals': {'birth': None, 'death': None}, 'url': None}
        # A tie recorded with an old merged id shows the survivor (#237).
        meta = self._shown_row(meta)
        shown = meta['id']
        url = None
        if shown in self.person_pages:
            url = _rel_href(self.persons_dir / _page_filename(shown), page_dir)
        return {'p_id': display, 'name': meta['name'] or display, 'sex': meta['sex'],
                'vitals': self._person_vitals(shown), 'url': url,
                'photo': self._profile_photo_href(shown, page_dir)}

    def _tree_relationship_rows(self, pid: str, rel: str) -> list:
        """One person's `relationships` rows for direction `rel`, memoized for
        the whole build (#152 review fix, P2, finding 1 - see
        `_tree_edges_cache`'s comment in `__init__` and `_DESCENDANT_TREE_MAX_
        HOPS`'s comment for why this matters: it is the fix that lets the BFS
        below stay unbounded without re-paying an O(N^2) query cost)."""
        key = (pid, rel)
        rows = self._tree_edges_cache.get(key)
        if rows is None:
            rows = self.conn.execute(
                '''SELECT DISTINCT r.other_id, r.claim_id, c.subtype, c.confidence,
                          c.source_id, c.status, r.date_start, r.date_end
                   FROM relationships r LEFT JOIN claims c ON r.claim_id = c.id
                   WHERE r.person_id = ? AND r.rel = ?
                   ORDER BY r.other_id, r.claim_id''',
                (pid, rel),
            ).fetchall()
            self._tree_edges_cache[key] = rows
        return rows

    def _build_tree_data(self, seed: str, mode: str, max_hops: int | None, page_dir: Path) -> dict:
        """BFS the `relationships` graph from `seed` and emit the neutral tree
        JSON (TOOLING §7/§14b) plus a per-node `url`. `descendants` follows
        `child` edges, `ancestors` follows `parent` edges, and `hourglass`
        runs the ancestors walk then the descendants walk (chart plan 08-10);
        a visited set per walk guards cousin-marriage cycles. Redaction is applied per node in `_tree_node`.
        `max_hops` is a safety net, not a display bound (#152 review fix, P2,
        finding 1) - see `_DESCENDANT_TREE_MAX_HOPS`'s comment. Hitting it
        drops real genealogy data, so callers pass a bound generous enough
        that no real archive should ever reach it, and a hit is warned about
        below rather than silently accepted.

        Version 2 of the JSON (TOOLING §7) says how well each tie is proven,
        so a chart can show which part of his tree rests on a family story:
        each edge's `confidence` is the strongest over the claims behind it
        that the build may show (a sealed certificate must not lift a shared
        family story, or the shared site would hint that stronger, unshown
        evidence exists), and each node's `line_confidence` is the weakest
        tie on their best route to the seed. A tie two records prove is one
        edge, not one per record, so the person no longer appears twice.

        Each parent, child and spouse edge names its family (`family`, chart
        plan 08-8), so the explorer can keep the children of a man's first
        and second marriages under the right wife. For that, a descendant
        tree also carries each child's other parents and each descendant's
        husbands and wives, as one-hop leaves the walk never follows, the
        way `fha views tree` does; the families are the same in both
        (`_tree_families`). A tie to anyone left out is not in the data and
        never in a key. Any tie touching a Private card (parent, child or
        spouse) still draws but carries no date, record id or confidence.

        PRIVATE CARDS (shared build, chart plan 13-2, owner decisions D16 and
        D20): every person past the seed is sorted by `_tree_card_kind`. A
        living adult is a node reading "Private" under a placeholder id
        (`private-1`, `private-2`, in the order reached), with no name,
        dates, sex, photo or link, and the walk carries on through them, so a
        dead grandchild still shows. Anyone left out (a possible child, or
        anyone restricted or by-request) is dropped with everyone reached
        only through them. A stub (a dead person with no page) is an
        unlinked name, so the line is not cut at every uncurated ancestor."""
        rel = 'parent' if mode == 'ancestors' else 'child'
        order = [seed]
        seen = {seed}       # in the data: walked, or a one-hop leaf
        # (a, b, type) -> the one edge for that tie, plus the row it names.
        ties: dict[tuple[str, str, str], dict] = {}
        # A child's other parents and their tie to that child (descendants):
        # one-hop leaves, as `fha views tree` adds them, kept apart until the
        # walk ends so an edge the walk reaches itself keeps its place.
        coparent_ties: dict[tuple[str, str, str], dict] = {}
        coparented: set[str] = set()
        kinds: dict[str, str] = {}

        def card_kind(pid: str) -> str:
            # Asked once per person: a big family reaches one person by many ties.
            if pid not in kinds:
                kinds[pid] = self._tree_card_kind(pid)
            return kinds[pid]

        def tie_shown(a: str, b: str, r) -> bool:
            """May this build show tie row `r` from `a` to `b`?"""
            if self.linked:
                return True
            if card_kind(b) == 'omit':
                return False
            # Each tie is judged by its own records: a census line naming
            # both must not publish a parent tie the owner sealed, or hang
            # the sealed child under a Private card.
            return self._tie_row_shown(a, b, r)

        def add_tie(store: dict, a: str, b: str, etype: str, r) -> None:
            tie = store.get((a, b, etype))
            if tie is None:
                tie = store[(a, b, etype)] = {'row': r, 'confidence': None}
            elif (not is_genetic_parent_subtype(_tree_row_subtype(tie['row']))
                  and is_genetic_parent_subtype(_tree_row_subtype(r))):
                # A father with both a birth record and an adoption record
                # for his son is drawn as the father, as his pedigree
                # seats him; the edge names that birth record.
                tie['row'] = r
            tie['confidence'] = stronger_confidence(tie['confidence'], r['confidence'])

        def add_node(pid: str) -> None:
            if pid not in seen:
                seen.add(pid)
                order.append(pid)

        truncated = False
        # An hourglass (his ancestors above him, his descendants below) is
        # the ancestors walk and then the descendants walk from the same
        # seed, as `fha views tree --mode hourglass` builds it: the
        # ancestors' other children (his brothers and sisters) are never
        # followed. Both walks share one set of cards, so a Private card
        # keeps one placeholder id and the same privacy rules cut both.
        for rel in (('parent', 'child') if mode == 'hourglass' else (rel,)):
            walked = {seed}
            queue: deque[tuple[str, int]] = deque([(seed, 0)])
            while queue:
                cur, hop = queue.popleft()
                if max_hops is not None and hop >= max_hops:
                    truncated = True
                else:
                    for r in self._tree_relationship_rows(cur, rel):
                        other = r['other_id']
                        if not tie_shown(cur, other, r):
                            continue
                        add_tie(ties, cur, other, rel, r)
                        add_node(other)
                        if other not in walked:
                            walked.add(other)
                            queue.append((other, hop + 1))
                        if rel == 'child' and other not in coparented:
                            coparented.add(other)
                            for up in self._tree_relationship_rows(other, 'parent'):
                                if up['other_id'] != cur and tie_shown(other, up['other_id'], up):
                                    add_tie(coparent_ties, up['other_id'], other, 'child', up)
                                    add_node(up['other_id'])
                if rel == 'child':
                    # Husbands and wives as one-hop leaves (never walked, so
                    # an in-law's own family stays out), as `fha views tree`
                    # does.
                    for r in self._tree_relationship_rows(cur, 'spouse'):
                        if r['other_id'] != cur and tie_shown(cur, r['other_id'], r):
                            add_tie(ties, cur, r['other_id'], 'spouse', r)
                            add_node(r['other_id'])
        leaf_keys = set()
        for key, tie in coparent_ties.items():
            if key not in ties:
                ties[key] = tie
                leaf_keys.add(key)
        # A private card's id never reaches the shared site: a placeholder
        # stands in for it, numbered in the order the walk reached them.
        shown_id: dict[str, str] = {}
        placeholders = 0
        for pid in order:
            if pid != seed and not self.linked and card_kind(pid) == 'private':
                placeholders += 1
                shown_id[pid] = f'private-{placeholders}'
            else:
                shown_id[pid] = fmt_id_display(pid)
        families = self._tree_families(ties, shown_id, tie_shown)
        edges: list[dict] = []
        # (from, to, type), one per edge, so the line search below can tell
        # a co-parent's leaf tie from a route onward.
        edge_keys: list[tuple[str, str, str]] = []
        for (cur, other, etype), tie in ties.items():
            r = tie['row']
            # The edge's nature (SPEC §12.2): a non-genetic parent/child bond
            # (adoptive, step, foster, guardian, …) draws distinctly from the
            # genetic line. Unset/legacy subtypes default to genetic.
            subtype = _tree_row_subtype(r)
            if etype == 'spouse' and subtype and self.conn.execute(
                    "SELECT 1 FROM relationships WHERE claim_id = ? "
                    "AND rel IN ('parent', 'child') LIMIT 1", (r['claim_id'],)).fetchone():
                # On a claim that also records a parent tie, `subtype:` is
                # that tie's nature (SPEC §8.2): a wife named on a
                # stepmother record is a wife, not a "step" marriage. Same
                # rule as `fha views tree`. Asked only of a marriage with a
                # subtype, which is rare.
                subtype = None
            genetic = is_genetic_parent_subtype(subtype)
            edge = {
                'type': etype, 'from': shown_id[cur], 'to': shown_id[other],
                'claim_id': fmt_id_display(r['claim_id']) if r['claim_id'] else None,
                'subtype': subtype,
                'genetic': genetic,
                # Edge kind for the renderer (SPEC §12.2): 'genetic', or 'legal'
                # for a non-genetic parent/child bond (adoptive/step/foster/
                # guardian). Lateral 'other' ties (friend/associate/neighbor)
                # are not parent/child edges and never enter the tree. `genetic`
                # is kept for back-compat with the neutral-JSON contract.
                'kind': 'genetic' if genetic else 'legal',
                'confidence': tie['confidence'],
                'dates': {'start': None, 'end': None},
            }
            touches_private = (shown_id[cur].startswith('private-')
                               or shown_id[other].startswith('private-'))
            if touches_private:
                # A living person's ties stay home: the line still draws,
                # but with no record id a relative could look up, no
                # wedding date, no word on how well a record proves it.
                edge['claim_id'] = edge['confidence'] = None
            if etype == 'spouse':
                if not touches_private:
                    edge['dates'] = {'start': r['date_start'] or None,
                                     'end': r['date_end'] or None}
                edge['family'] = family_key([shown_id[cur], shown_id[other]])
            else:
                child, parent = (cur, other) if etype == 'parent' else (other, cur)
                edge['family'] = families[child][parent]
            edge_keys.append((cur, other, etype))
            edges.append(edge)
        if truncated:
            # Should not happen in any real archive (see `_DESCENDANT_TREE_
            # MAX_HOPS`'s comment) - surfaced loudly rather than silently
            # dropping generations from the reusable JSON artifact.
            self.messages.append(
                f'WARNING: {mode} tree for {fmt_id_display(seed)} exceeded '
                f'{max_hops} generations and was truncated; some real '
                f'genealogy data was omitted from its tree JSON.')
        # A co-parent's tie to the child brings them in but is never a route
        # onward, so a wife's strong tie to her son cannot hide that his
        # descent rests on a family story.
        # A Private card carries no detail about itself, and that includes how
        # well its ties are proven. Those ties are claims naming a living
        # person, so they count as unrated (their edges' confidence is already
        # blanked above): a dead grandchild faded only because Pat's own
        # parentage is a family story would tell every visitor that about Pat.
        lines = line_confidence(shown_id[seed], [
            (e['from'], e['to'], e['type'], e['confidence'])
            for key, e in zip(edge_keys, edges) if key not in leaf_keys
        ], leaf_ties=[(e['from'], e['to'], e['confidence'])
                      for key, e in zip(edge_keys, edges) if key in leaf_keys])
        nodes = []
        for pid in order:
            if shown_id[pid].startswith('private-'):
                node = {'p_id': shown_id[pid], 'name': 'Private', 'private': True,
                        'sex': None, 'vitals': {'birth': None, 'death': None}, 'url': None}
            else:
                node = self._tree_node(pid, page_dir)
            node['line_confidence'] = (None if node.get('private')
                                       else lines.get(shown_id[pid]))
            nodes.append(node)
        return {
            'version': 2,
            'seed': fmt_id_display(seed), 'mode': mode,
            'nodes': nodes,
            'edges': edges,
        }

    def _tree_families(self, ties: dict, shown_id: dict, tie_shown) -> dict:
        """{child: {parent: family key}} for every child in the walk's parent
        and child ties, so the explorer can keep the children of a first and
        a second marriage under the right couple (`_lib.family_keys`, chart
        plan 08-8). Keys are written in the ids the build shows (a Private
        card's placeholder), and only from what the build shows: a parent
        the walk left out is in no key, and a step-parent is paired with the
        parent they married only when the build may show that marriage. The
        walk gathers every parent it may show for each child it reaches, so
        the key is the same whichever way the child was reached."""
        parents: dict[str, dict[str, bool]] = {}
        for (a, b, etype), tie in ties.items():
            if etype == 'spouse':
                continue
            child, parent = (a, b) if etype == 'parent' else (b, a)
            parents.setdefault(child, {})[parent] = is_genetic_parent_subtype(
                _tree_row_subtype(tie['row']))
        families: dict[str, dict[str, str]] = {}
        for child, of in parents.items():
            married = {
                frozenset((shown_id[n], shown_id[r['other_id']]))
                for n, genetic in of.items() if not genetic
                for r in self._tree_relationship_rows(n, 'spouse')
                if r['other_id'] in of and r['other_id'] != n and tie_shown(n, r['other_id'], r)}
            keys = family_keys({shown_id[p]: g for p, g in of.items()}, married)
            families[child] = {p: keys[shown_id[p]] for p in of}
        return families
    def _dated_record_years(self, pid: str) -> tuple[int | None, int | None]:
        """The years of this person's earliest and latest dated accepted
        record, for a lifespan bar whose birth or death is not recorded.

        A relative sees a bar run to the last year the archive can show he or
        she was alive. Same filters as `_person_vitals`: a birth or death
        record about somebody else (a child's birth) is not this person's, and
        a shared site skips a restricted claim, a hard-restricted source or a
        record shared with a living twin. Another person's record cannot
        stretch a bar, so only the person's own vitals and the records that
        name them count."""
        years: list[tuple[int, int]] = []
        for r in self.conn.execute(
                "SELECT c.id, c.type, c.date_edtf, c.source_id FROM claims c "
                "JOIN claim_persons cp ON c.id = cp.claim_id "
                "WHERE cp.person_id = ? AND c.status = 'accepted' "
                "AND COALESCE(c.negated, 0) = 0 AND c.date_edtf IS NOT NULL "
                "ORDER BY c.id", (pid,)):
            if r['type'] in ('birth', 'death') and not self._claim_is_own_vital(
                    pid, r['id'], r['type']):
                continue
            if not self.linked and (
                    normalize_id(str(r['id'])) in self.restricted_claims
                    or self._source_hard_restricted(r['source_id'])
                    or self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD):
                continue
            span = _lifespan_years(r['date_edtf'])
            if span:
                years.append(span)
        if not years:
            return None, None
        return min(y[0] for y in years), max(y[1] for y in years)

    def _build_lifespan_rows(self, pid: str, wings: dict, page_dir: Path) -> tuple[list, int]:
        """The rows of the person page's "Who overlapped" chart, and how many
        shown people had no date to draw.

        A relative sees the person's parents (father first), the person,
        each spouse in marriage order, then the children by birth year. Anyone
        the page does not name in a shared site is absent, never a "Living
        Person" bar: a living person's bar would give away a birth year. So
        the rows reuse the family chart's own gates (`_chart_entry` for the
        parents, `_build_family_wings` for spouses and children), and the
        count of people without dates counts only people the page shows."""
        people: list[tuple[str, dict]] = []
        subject = self._chart_entry(pid, page_dir)
        if subject['redacted']:
            return [], 0
        subject['id'] = pid
        parents = []
        seen = {pid}
        for r in self.conn.execute(
                "SELECT r.other_id, p.sex FROM relationships r "
                "LEFT JOIN persons p ON p.id = r.other_id "
                "WHERE r.person_id = ? AND r.rel = 'parent' "
                "GROUP BY r.other_id ORDER BY r.other_id", (pid,)):
            other = r['other_id']
            if not self.linked:
                ometa = self.person_meta.get(other)
                if (ometa is None or self._person_is_redacted(ometa)
                        or not self._has_public_tie(pid, 'parent', other)):
                    continue
            entry = self._chart_entry(other, page_dir)
            if entry['redacted'] or other in seen:
                continue
            seen.add(other)
            entry['id'] = other
            role = {'M': 'father', 'F': 'mother'}.get(r['sex'] or '', 'parent')
            parents.append(({'father': 0, 'mother': 1}.get(role, 2), other, role, entry))
        parents.sort(key=lambda t: t[:2])
        people.extend((role, entry) for _, _, role, entry in parents)
        people.append(('subject', subject))
        for entry in wings['spouses']:
            if entry['id'] not in seen:
                seen.add(entry['id'])
                people.append(('spouse', entry))
        kids = [e for e in wings['children'] if e['id'] not in seen]
        kids.sort(key=lambda e: (
            (_lifespan_years(e['dates']['birth']) or (9999, 9999))[0], e['id']))
        people.extend(('child', e) for e in kids)

        today_year = int(_today()[:4])
        rows, omitted = [], 0
        for role, entry in people:
            other = entry['id']
            birth = _lifespan_years(entry['dates']['birth'])
            death = _lifespan_years(entry['dates']['death'])
            first, last = self._dated_record_years(other)
            if birth is None and death is None and first is None:
                omitted += 1
                continue
            meta = self.person_meta.get(other)
            living = bool(meta is not None and (meta['living'] or '') == 'true'
                          and death is None)
            if living:
                last = today_year
            rows.append({'name': entry['name'], 'role': role, 'birth': birth,
                         'death': death, 'first': first, 'last': last,
                         'living': living,
                         'years': self._lifespan_years_text(entry['dates'], living)})
        return rows, omitted

    @staticmethod
    def _lifespan_years_text(dates: dict, living: bool) -> str:
        """The years printed under a name on the lifespan chart: '1810-1880',
        'abt. 1840-1920', 'b. 1868', 'd. 1890', or 'b. 1990, living'. A range
        or a qualified date on either side spells out both ends instead, so a
        range never reads as a birth and a death."""
        b = _chart_year(dates['birth']).replace('–', ' to ')
        d = _chart_year(dates['death']).replace('–', ' to ')
        if b and d:
            return f'b. {b}, d. {d}' if (' to ' in b or ' to ' in d) else f'{b}-{d}'
        if b:
            return f'b. {b}, living' if living else f'b. {b}'
        return f'd. {d}' if d else ''

    def _chart_entry(self, pid: str, page_dir: Path) -> dict:
        """One redacted display node {'name','url','redacted','dates'} for any
        static chart (pedigree ancestors, and - as of the family-chart win -
        spouses/children too). Shared so every chart node gets identical
        redaction treatment (mirrors `_tree_node`, the interactive-tree
        equivalent): a living/restricted person redacts to a blank name, a
        stub (no meta row) shows its bare id unlinked, everyone else gets
        their real name plus a link when they have a page."""
        no_dates = {'birth': None, 'death': None}
        meta = self.person_meta.get(pid)
        if meta is None:
            return {'name': fmt_id_display(pid), 'url': None, 'redacted': False, 'dates': no_dates}
        if not self.linked and self._person_is_redacted(meta):
            return {'name': '', 'url': None, 'redacted': True, 'dates': no_dates}
        # A tie recorded with an old merged id shows the survivor (#237).
        meta = self._shown_row(meta)
        pid = meta['id']
        url = (_rel_href(self.persons_dir / _page_filename(pid), page_dir)
               if pid in self.person_pages else None)
        # Dates ride along for the pedigree card and the fan's years line; the
        # surname lets the fan put given names and surname on two lines.
        return {'name': meta['name'] or fmt_id_display(pid), 'url': url,
                'redacted': False, 'surname': meta['surname'],
                'dates': self._person_vitals(pid), 'pid': pid}

    def _ancestor_couple_evidence(self, pid1: str, pid2: str) -> str | None:
        """Marriage evidence between two ancestors, for `_build_ahnentafel`'s
        `parents_married` flag (#115 reopened again - P1 post-merge Codex
        review of #187: the ancestor-generation bracket used to draw for ANY
        pair of known co-parents, with no check that the archive actually
        holds a marriage between them - co-parentage is evidence of
        PARENTAGE, not of marriage, and this archive can hold an unmarried
        couple, a co-parent who was never a spouse, or a relationship
        explicitly recorded as NOT a marriage just as easily as a documented
        one).

        Returns 'confirmed' when an accepted, non-negated `rel='spouse'` edge
        exists between the two in the `relationships` table - the EXACT same
        table and rel `_build_family_wings`'s own `collect('spouse')` reads
        for the hub's own spouse bracket, so this is the identical evidence
        bar, not a new or weaker one. That table is rebuilt at index time
        from `WHERE c.status='accepted' AND COALESCE(c.negated,0)=0` claims
        only (`index.py`'s relationship derivation) - a `no_known_marriages`
        person-flag never creates an edge in the first place, and an
        accepted NEGATED marriage claim ("these two did NOT marry") is
        explicitly excluded from ever creating one - so both read back here
        as no evidence with no extra negation-checking code needed. On a
        shared build the marriage must be one the site may draw
        (`_has_public_tie`): a sealed marriage draws no bracket, even when a
        public birth record names the pair as parents.

        Returns 'hypothesis' (workbench only - unsourced ties never publish)
        when no accepted relationship exists but EITHER person's own record
        carries an unindexed frontmatter `relationships: type: spouse`
        hypothesis naming the other - checked from both sides since a
        hand-authored tie is not necessarily reciprocal, unlike an indexed
        claim edge. Mirrors the same `_hypothesis_tie_ids_from_meta` groups
        `_build_family_wings`'s own workbench branch already reads to extend
        a person's spouse/child wings with unsourced ties.

        Returns None - "no bracket" - when neither is true, which covers
        both "never researched" and "researched and found not to be true";
        the render loop cannot and must not tell those two apart."""
        row = self.conn.execute(
            "SELECT 1 FROM relationships WHERE person_id = ? AND rel = 'spouse' "
            "AND other_id = ? LIMIT 1", (pid1, pid2)).fetchone()
        if row is not None and (self.linked or self._has_public_tie(pid1, 'spouse', pid2)):
            return 'confirmed'
        if not self.workbench:
            return None
        for a, b in ((pid1, pid2), (pid2, pid1)):
            row_meta = self.person_meta.get(a)
            if row_meta is None:
                continue
            try:
                rec = read_record(self.archive_root / row_meta['path'],
                                   on_decode_error=_ignore_decode_error)
            except Exception:  # noqa: BLE001 - an unreadable record contributes nothing here
                continue
            if rec.get('undecodable'):
                continue
            for group, target in self._hypothesis_tie_ids_from_meta(rec['meta'], a):
                if group == 'spouses' and target == b:
                    return 'hypothesis'
        return None

    def _build_ahnentafel(self, seed: str, max_gen: int, page_dir: Path, *,
                          private_cards: bool = False) -> tuple[dict, dict]:
        """Ahnentafel map {number: {'name','url','redacted', 'sex_derived'}} for
        the fan chart, walking `parent` edges from the seed, plus a second map
        {number: pid} of each EMPTY ancestor slot's known child (workbench mode
        wires this onto the pedigree's 'Unknown' placeholder so it opens 'add
        family' scoped to that child - the slot that is actually missing a
        parent, not a fixed subject). Father (a parent recorded M) takes the
        even slot, mother (F) the odd one; unknown-sex parents fill whatever
        slot is free.

        GENETIC LINE ONLY (#152 review fix, P2, SPEC §12.2). The Ahnentafel
        numbering - and the branch coloring it drives - means "the genetic
        pedigree": a parent edge whose claim carries an explicit non-genetic
        `subtype` (adoptive/step/foster/guardian/surrogate-gestational/social)
        never occupies a slot here, so a social/legal parent (and their whole
        ancestor line behind them) is never falsely presented as biological
        ancestry. An unset/legacy/unrecognised subtype defaults to genetic
        (`is_genetic_parent_subtype`, back-compat, SPEC §12.2) - the person/
        relationship views already draw a non-genetic child distinctly
        (bracket labels, W127); this is that same distinction applied to
        pedigree eligibility rather than to display styling, per the review's
        own steer ("filtering out is simpler and safer"). Decided per OTHER_ID
        across every claim behind that edge, not per row: the schema does not
        actually forbid two separate claims about the same parent-child pair
        carrying different subtypes, so one genuinely genetic claim is enough
        to seat the parent even if some other claim about the same pair
        happens to carry a social subtype too.

        SLOT-ASSIGNMENT PROVENANCE (#152 review fix, P2). Each filled slot's
        label also carries `sex_derived`: True when the occupant was matched
        by an explicit recorded sex (father via `sex: M`, mother via `sex: F`),
        False when it was placed by elimination - the only candidate(s) left
        after the sex match, e.g. two parents who are both unknown-sex, or an
        unknown-sex parent paired with a same-sex-recorded co-parent. Only the
        SEED's own two immediate parents (slots 2/3) actually affect anything
        downstream: `_ancestor_branch` reduces every deeper slot back to 2 or
        3 by halving, so a slot-4-vs-5 (etc) elimination never crosses the
        paternal/maternal boundary - but this is tracked uniformly at every
        generation rather than special-cased to slot 2/3, both because it
        costs nothing extra here and so the field stays meaningful if a future
        caller ever wants it deeper. `_render_pedigree_svg` reads it (via the
        labels dict) to withhold branch coloring from a slot whose parity was
        never actually evidenced by a `sex:` value.

        MARRIAGE EVIDENCE (#115 reopened again, post-merge Codex review of
        #187, P1). Once BOTH of a slot's own two parents are placed, the
        CHILD's own label - `labels[num]`, already present by the time that
        slot is processed - gets `parents_married` set to whatever
        `_ancestor_couple_evidence` found for that pair ('confirmed',
        'hypothesis', or left unset for no evidence at all). This is a fact
        about the PAIR, not either individual, so it rides on the shared
        child slot rather than being duplicated onto both parent slots.
        `_render_pedigree_svg` reads it to decide whether that pair's two
        parent slots earn the shared-vertex couple bracket or fall back to
        the plain two-elbow rendering - two known co-parents are evidence of
        PARENTAGE, never of marriage, by themselves.

        PRIVATE CARDS (`private_cards`: the shared home tree, and the person
        page's fan and family chart (chart plan 13-2); owner
        decisions D16 and D20, 2026-11-22). A relative opening the shared
        site sees the tree behind a living adult instead of a gap: every
        person is sorted by `_tree_card_kind`. A living adult fills their
        slot as a blank "Private" card and the walk carries on to their
        parents (D16: a tie may pass through a person the page does not
        name). Someone left out (a possible child, or anyone restricted or
        by-request) is skipped exactly like today's redacted parent: the slot
        draws as an unresearched 'Unknown' and nothing behind them is
        reached. A private card's `sex_derived` is False, so its slot never
        tints a branch paternal or maternal. Off, the walk is unchanged.

        CONFIDENCE (chart plan 08-6, drawn by 08-7). Each ancestor's label
        carries `tie_confidence`, the strongest confidence among the
        publishable genetic claims that seat them (None when unrated), and
        `line_confidence`, the weakest rated tie between them and the subject
        (`_lib.weaker_confidence` along the slot's own chain). So when
        Grandpa Thomas's parents rest on one family story, everyone above him
        can be drawn faded. The subject has neither."""
        entry_for = self._tree_card_entry if private_cards else self._chart_entry
        labels: dict[int, dict] = {1: entry_for(seed, page_dir)}
        if not labels[1].get('redacted'):
            labels[1]['pid'] = seed       # the heritage chart reads birthplaces by id
        missing_parent_of: dict[int, str] = {}
        queue: deque[tuple[int, str]] = deque([(1, seed)])
        seen = {seed}
        while queue:
            num, pid = queue.popleft()
            if num.bit_length() - 1 >= max_gen:
                continue
            # other_id -> {'sex', 'genetic'}: aggregated across every claim
            # backing that one edge, since adding claim_id/subtype to the
            # SELECT means DISTINCT no longer collapses multiple claims about
            # the same pair into one row the way the old sex-only query did.
            parent_rows: dict[str, dict] = {}
            for r in self.conn.execute(
                '''SELECT DISTINCT r.other_id, p.sex, r.claim_id, c.subtype,
                          c.source_id, c.status, c.confidence
                   FROM relationships r JOIN persons p ON r.other_id = p.id
                   LEFT JOIN claims c ON r.claim_id = c.id
                   WHERE r.person_id = ? AND r.rel = 'parent'
                   ORDER BY r.other_id, r.claim_id''', (pid,)):
                other = r['other_id']
                # A deceased ancestor without a page (stub) still fills its slot as a
                # name (unlinked); only a living/unknown/restricted ancestor stays a
                # blank redaction. Each row is judged by its own record, so
                # a restricted birth record cannot seat a parent through a
                # public adoption or census naming the pair. --linked shows
                # every edge, same as everywhere else on this page.
                ometa = self.person_meta.get(other)
                if not self.linked and private_cards:
                    if self._tree_card_kind(other) == 'omit':
                        continue
                elif not self.linked and (ometa is None or self._person_is_redacted(ometa)):
                    continue
                if not self.linked and not self._tie_row_shown(pid, other, r):
                    continue
                subtype = (r['subtype'] or '').strip().lower() or None
                entry = parent_rows.setdefault(
                    other, {'sex': (r['sex'] or '').upper(), 'genetic': False,
                            'confidence': None})
                if is_genetic_parent_subtype(subtype):
                    entry['genetic'] = True
                    # How well the tie is proven: the strongest claim that
                    # seats this parent (chart plan 08-6).
                    entry['confidence'] = stronger_confidence(
                        entry['confidence'], r['confidence'])
            parents: list[tuple[str, str]] = [
                (other, info['sex']) for other, info in parent_rows.items() if info['genetic']]
            # Workbench only: a parent recorded as a frontmatter hypothesis
            # (the add-family flow's whole output - never indexed) occupies
            # their slot too. Without this the slot still drew 'Unknown - add'
            # and a second click minted a duplicate parent stub (P2 codex
            # finding, round 3, PR #31). The card is tagged so the chart
            # never passes an unsourced belief off as a claim-backed edge;
            # standalone/plain-linked builds are untouched (unsourced ties
            # must not publish). Unsourced, so there is no claim to carry a
            # subtype - a hypothesis parent is always treated as genetic
            # (matches the "unset defaults to genetic" back-compat rule).
            hyp_parents: set[str] = set()
            if self.workbench:
                known = {p for p, _ in parents}
                for hp in self._hypothesis_parent_ids(pid):
                    if hp in known or hp in hyp_parents:
                        continue
                    hrow = self.person_meta.get(hp)
                    if hrow is None:
                        continue
                    hyp_parents.add(hp)
                    parents.append((hp, (hrow['sex'] or '').upper()))
            father = next((p for p, s in parents if s == 'M'), None)
            father_derived = father is not None
            mother = next((p for p, s in parents if s == 'F' and p != father), None)
            mother_derived = mother is not None
            rest = [p for p, s in parents if p not in (father, mother)]
            if father is None and rest:
                father = rest.pop(0)
            if mother is None and rest:
                mother = rest.pop(0)
            for slot_num, ppid, sex_derived in (
                    (2 * num, father, father_derived), (2 * num + 1, mother, mother_derived)):
                if not ppid:
                    missing_parent_of[slot_num] = pid
                    continue
                labels[slot_num] = entry_for(ppid, page_dir)
                # The fan marks an ancestor who fills two places (cousins
                # married). It may only say so from ties the page shows: a
                # Private card, or anyone reached through one, is never
                # grouped, so a repeat can't give away that two blanks are
                # one living person or that a hidden person links the lines.
                behind_private = bool(labels[num].get('private')
                                      or labels[num].get('behind_private'))
                labels[slot_num]['behind_private'] = behind_private
                if not labels[slot_num].get('redacted'):
                    labels[slot_num]['pid'] = ppid     # never set on a withheld person
                # How well this ancestor is tied to the subject (chart plan
                # 08-6): the slot tree is a tree, so the weakest tie along
                # the slot's own chain is exact. A hypothesis parent has no
                # claim, so the tie is unrated (it is drawn as a guess).
                tie = (parent_rows[ppid]['confidence']
                       if ppid in parent_rows and ppid not in hyp_parents else None)
                # A tie to or from a Private card is a claim naming a living
                # person, so it never fades anyone: a grandparent faded behind
                # a Private parent would tell visitors her parentage is weak.
                if labels[num].get('private') or labels[slot_num].get('private'):
                    tie = None
                labels[slot_num]['tie_confidence'] = tie
                labels[slot_num]['line_confidence'] = weaker_confidence(
                    tie, labels[num].get('line_confidence'))
                # A private card shows no sex, so its slot is no evidence of
                # which line is paternal (`_render_pedigree_svg`'s tint rule).
                labels[slot_num]['sex_derived'] = (
                    sex_derived and not labels[slot_num].get('private'))
                # A father's or mother's line may be followed through a
                # Private card (their slot already says which side they are
                # on); only a slot placed by guesswork breaks it.
                labels[slot_num]['line_ok'] = bool(
                    sex_derived and labels[num].get('line_ok', True))
                if ppid in hyp_parents:
                    labels[slot_num]['hypothesis'] = True
                if ppid not in seen:          # pedigree collapse: show, don't re-walk
                    seen.add(ppid)
                    queue.append((slot_num, ppid))
            # #115 reopened again (P1, post-merge Codex review of #187): both
            # parent slots being placed above is evidence these two are
            # PARENTS of `pid` - it says nothing about whether the archive
            # holds a marriage between THEM. Only record `parents_married` on
            # `pid`'s own already-existing label (`labels[num]`, set either
            # as the walk's own seed entry or when `num` was originally
            # discovered as somebody else's parent slot) when both halves of
            # the couple actually made it onto the chart; `_render_pedigree_
            # svg`'s bracket check reads this same key to decide bracket vs.
            # plain elbows for slots `2*num`/`2*num+1`.
            if father and mother:
                evidence = self._ancestor_couple_evidence(father, mother)
                if evidence:
                    labels[num]['parents_married'] = evidence
        return labels, missing_parent_of

    def _heritage_bucket(self, pid: str) -> str:
        """Where one ancestor the page may show was born, for the heritage
        chart: a country, or "Birthplace unknown". "Not traced" for a living or
        unknown person (their birthplace is a living person's data, in the
        preview as in the shared site, the rule the completeness ring follows)
        and for a restricted one.

        The country is today's: the last part of the registered place's
        `hierarchy:` (`_lib._place_country`), with a U.S. state or Canadian
        province folded to its country, anything else as written. Wales stays
        Wales and a town in 1850 Prussia reads as the country it is in now,
        so one family's chart does not split by who ruled a village in a given
        year. A person with no birth place, a place that is not registered
        and a registered place with no hierarchy are all "Birthplace unknown":
        never guessed from a child or a spouse."""
        meta = self.person_meta.get(pid)
        if meta is None:
            return _HERITAGE_UNKNOWN          # a bare-id stub: nothing to read
        if self._person_is_redacted(meta):
            return _HERITAGE_UNTRACED
        meta = self._shown_row(meta)
        place_id = self._person_birth_place_id(meta['id'])
        if not place_id:
            return _HERITAGE_UNKNOWN
        raw = _place_country(
            {k: {'hierarchy': v['hierarchy'], 'within': v['within']}
             for k, v in self.place_meta.items()}, place_id)
        if not raw:
            return _HERITAGE_UNKNOWN
        folded = census_country_key(raw)
        return folded if folded in ('United States', 'Canada') else raw

    def _heritage_rows(self, ahnen: dict, max_gen: int) -> list[dict]:
        """The heritage chart's rows from the Ahnentafel walk: for generation
        g, 2^g places, each counted in one bucket (`_heritage_bucket`, or "Not
        traced" for an empty place or one a person we may not show would
        fill). Rows stop at the last generation with any person in it.

        PEDIGREE COLLAPSE. The walk shows a repeated ancestor in every place
        but climbs above them once. Here each repeat is expanded to the same
        parents as its first place, so cousins who married count their shared
        grandparents twice: ancestry adds up that way (that is two of the
        four grandparent places, not one). No share is handed down from a
        child to an unknown parent."""
        parents_of: dict[str, tuple] = {}
        for num in sorted(ahnen):
            pid = ahnen[num].get('pid')
            if pid and pid not in parents_of:
                parents_of[pid] = (ahnen.get(2 * num, {}).get('pid'),
                                   ahnen.get(2 * num + 1, {}).get('pid'))
        level: list = [ahnen.get(1, {}).get('pid')]
        cache: dict[str, str] = {}
        rows: list[dict] = []
        for gen in range(1, max_gen + 1):
            level = [p for pid in level
                     for p in (parents_of.get(pid, (None, None)) if pid else (None, None))]
            counts: dict[str, int] = {}
            for pid in level:
                if pid is None:
                    bucket = _HERITAGE_UNTRACED
                else:
                    if pid not in cache:
                        cache[pid] = self._heritage_bucket(pid)
                    bucket = cache[pid]
                counts[bucket] = counts.get(bucket, 0) + 1
            rows.append({'label': _heritage_generation_label(gen), 'slots': len(level),
                         'counts': counts})
        while rows and set(rows[-1]['counts']) == {_HERITAGE_UNTRACED}:
            rows.pop()
        return rows

    def _build_family_wings(self, pid: str, page_dir: Path, *,
                            include_siblings: bool = False,
                            private_cards: bool = False) -> dict:
        """Spouse(s) and children for the person-page family chart (the win-1
        extension of the ancestor pedigree), as two lists of `_chart_entry`
        dicts, keyed 'spouses' / 'children'.

        `include_siblings` (#115, home pedigree hub only - never set by
        `build_person_page`) adds a third 'siblings' list, from `_hub_siblings`.
        Kept opt-in rather than always-on so an ordinary person's own chart is
        byte-for-byte unchanged: the "lost aunts/uncles/cousins" gap this
        mitigates is specific to the home page's pedigree-only first screen,
        not a defect in a person's own chart (which already links every
        relative from Friends & Family).

        Unlike ancestor slots, a redacted spouse or child is not shown as a
        faint 'Unknown' placeholder - you cannot enumerate someone's unknown
        children the way an unresearched parent slot can be drawn, so the
        entry is dropped outright. This mirrors what already happens to a
        redacted ANCESTOR in practice: `_build_ahnentafel`'s walk excludes a
        living/restricted parent from `parents` before it ever reaches
        `_chart_entry`, so that slot renders as the ordinary empty-ancestor
        placeholder rather than a labelled redaction. Dropping the person here
        is the same outcome translated to a column with no placeholder to
        fall back on: the safest rendering is silence, not a 'Living Person'
        chip that would out them as an unnamed close relative.

        The gate is identical to the ancestor one: standalone mode requires a
        meta row, a non-redacted person, and at least one public (non-hard-
        restricted) claim behind the edge. `--linked` shows every edge.

        SUBJECT redaction (review fix, PR #152). Every check above protects
        the OTHER person in each edge; ordinarily that is the whole story,
        because `pid` here is always a page subject and a redacted person
        never gets a page (`person_pages` excludes them under standalone) -
        so `pid` itself was never redacted in practice, until #115 gave this
        function one caller where that assumption breaks: the home
        pedigree's hub-only fallback (`_build_home_pedigree`) can call this
        with `pid` = the still-living/redacted seed itself, when no eligible
        substitute ancestor was found. Showing that seed's real, dated,
        linked spouse(s)/children/siblings bracketed directly onto their own
        blank 'Living Person' card is the mirror image of the leak this
        function already guards against above - a named close relative
        wired to an otherwise-silent redacted person - so the same "dropped
        outright, no placeholder" rule applies to the SUBJECT side too: when
        `pid` is itself redacted (standalone only), every wing (including
        `_hub_siblings`, which this short-circuit also skips calling) comes
        back empty rather than naming who a living person's family is.

        PRIVATE CARDS (`private_cards`, the shared home tree only; owner
        decisions D16 and D20, 2026-11-22). A relative opening the shared
        site sees the owner's own family row: a living adult spouse, child or
        sibling is a blank "Private" card that names nobody, a living person
        not known to be an adult is left out with no gap in the row, and the
        dead are shown in full. Every person, the subject included, is sorted
        by `_tree_card_kind`. That replaces PR #152's "withhold all three
        lists when the subject is redacted" for this caller: a private card
        names nobody, and possible children are now left out by age. The
        lists still come back empty when the subject is themself left out."""
        if not self.linked:
            pid_meta = self.person_meta.get(pid)
            if private_cards:
                subject_hidden = self._tree_card_kind(pid) == 'omit'
            else:
                subject_hidden = pid_meta is None or self._person_is_redacted(pid_meta)
            if subject_hidden:
                return ({'spouses': [], 'children': [], 'siblings': []} if include_siblings
                        else {'spouses': [], 'children': []})

        def collect(rel: str) -> list[dict]:
            # Spouses arrive marriage-date-first: the renderer draws the FIRST
            # spouse as the solid primary bracket and later ones dotted, so
            # "first" must mean the earliest marriage, not the luck of id
            # ordering. `date_start` is the marriage claim's date carried onto
            # the relationship edge; undated marriages sort after dated ones,
            # then by id for a stable draw order. Children keep plain id
            # order - their edges rarely carry dates and nothing downstream
            # reads meaning into their sequence.
            if rel == 'spouse':
                query = ('SELECT other_id FROM relationships '
                         'WHERE person_id = ? AND rel = ? GROUP BY other_id '
                         'ORDER BY MIN(date_start) IS NULL, MIN(date_start), other_id')
            else:
                query = ('SELECT DISTINCT other_id FROM relationships '
                         'WHERE person_id = ? AND rel = ? ORDER BY other_id')
            out: list[dict] = []
            for r in self.conn.execute(query, (pid, rel)):
                other = r['other_id']
                if other == pid:
                    continue
                if not self.linked and not self._has_public_tie(pid, rel, other):
                    continue
                if not self.linked and private_cards:
                    if self._tree_card_kind(other) == 'omit':
                        continue
                elif not self.linked:
                    ometa = self.person_meta.get(other)
                    if ometa is None or self._person_is_redacted(ometa):
                        continue
                entry = (self._tree_card_entry(other, page_dir) if private_cards
                         else self._chart_entry(other, page_dir))
                # Internal only (lanes and co-parents); the renderer never
                # prints a wing entry's id.
                entry['id'] = other
                out.append(entry)
            return out

        spouses = collect('spouse')
        children = collect('child')
        # Workbench only: spouses/children recorded as frontmatter
        # `relationships:` hypotheses (the add-family flow's whole output,
        # never indexed) join the wings too, tagged exactly like the
        # hypothesis ancestor slots - the chart and the family strip must
        # agree about who is in the immediate family, and until this the
        # just-added spouse/child showed on the strip but the chart stayed
        # unchanged (P2 codex finding, round 5, PR #31). Appended after the
        # indexed edges: a hypothesis marriage has no date, so it belongs in
        # the undated tail anyway, and the renderer draws later spouses
        # dotted - the honest look for an unsourced tie. Standalone and
        # plain-linked builds never take this branch (unsourced ties do not
        # publish).
        if self.workbench:
            row = self.person_meta.get(pid)
            meta = None
            if row is not None:
                try:
                    rec = read_record(self.archive_root / row['path'],
                                       on_decode_error=_ignore_decode_error)
                except Exception:  # noqa: BLE001 - an unreadable record contributes nothing
                    rec = None
                # Same file `_person_prose` reads for this same page, earlier
                # in `build_person_page` - its own WARNING already names an
                # undecodable one, so contributing nothing here (rather than
                # repeating it) is deliberate, not an oversight.
                if rec is not None and not rec.get('undecodable'):
                    meta = rec['meta']
            if meta:
                have = {'spouses': {normalize_id(str(s['id'])) for s in spouses},
                        'children': {normalize_id(str(c['id'])) for c in children}}
                wing_of = {'spouses': spouses, 'children': children}
                for group, target in self._hypothesis_tie_ids_from_meta(meta, pid):
                    if group not in wing_of or target in have[group]:
                        continue
                    if self.person_meta.get(target) is None:
                        continue
                    entry = self._chart_entry(target, page_dir)
                    entry['id'] = target
                    entry['hypothesis'] = True
                    wing_of[group].append(entry)
                    have[group].add(target)
        # Each child's OTHER parent(s), so the renderer can hang the child off
        # the right couple's junction - a person with children by two spouses
        # draws two family brackets, each splitting to its own children. A
        # child whose co-parent is not among the drawn spouses (unrecorded, or
        # redacted - the spouse list already excludes redacted people) falls
        # back to hanging off the subject alone, which is also the privacy-safe
        # rendering: it never hints at who the withheld parent is.
        # A co-parent counts only through a tie the build may draw: a child
        # hung under a couple tells the reader whose child it is.
        for ch in children:
            ch['co_parents'] = [
                r['other_id'] for r in self.conn.execute(
                    "SELECT DISTINCT other_id FROM relationships "
                    "WHERE person_id = ? AND rel = 'parent' "
                    "ORDER BY other_id", (ch['id'],))
                if r['other_id'] != pid and (
                    self.linked or self._has_public_tie(ch['id'], 'parent', r['other_id']))
            ]
        result = {'spouses': spouses, 'children': children}
        if include_siblings:
            result['siblings'] = self._hub_siblings(pid, page_dir, private_cards=private_cards)
        return result

    def _hub_siblings(self, pid: str, page_dir: Path, *,
                      private_cards: bool = False) -> list[dict]:
        """The home pedigree hub's own siblings (#115 lost-relatives
        mitigation): everyone else who shares at least one of the hub's own
        recorded parents, found by re-querying the same `relationships` rows
        the ancestor walk already reads for parent edges - no new edge type,
        no dedicated 'sibling' relationship needed (none is derived by the
        indexer - see `_FAMILY_GROUPS`'s comment). A half-sibling (one shared
        parent) counts the same as a full sibling: genealogically both are
        siblings, and the alternative (silently dropping half-siblings) has
        no basis in the design decision, which just says 'the same two
        parents' loosely.

        Gated like an ancestor slot, not like a spouse/child: standalone mode
        drops a candidate who is redacted (living/unknown/restricted), OR
        whose OWN parent-child claim (linking them to the shared parent) is
        hard-restricted - the same `_has_public_tie` check `_build_ahnentafel`
        runs for a parent slot, applied here from the shared parent's side
        since hub and sibling rarely share a claim naming them TOGETHER (each
        child's birth/baptism is usually its own separate record). Dropped
        outright, never a placeholder - like a redacted spouse/child, you
        cannot show 'a sibling exists' without showing who.

        A candidate is gated on its BEST tie, not its first-visited one
        (#152 review fix): every shared-parent link is collected before any
        inclusion decision is made, so a full sibling (sharing BOTH of the
        hub's parents) whose tie to the first-visited shared parent happens
        to be non-public still qualifies via the OTHER shared parent's tie,
        if that one is public. The earlier version marked a candidate `seen`
        the moment it was first reached and never revisited that decision,
        so the exact same full sibling was silently excluded whenever the
        two parent ids happened to sort with the non-public tie first -
        under-inclusion only (never a privacy leak: a candidate still needs
        at least one public tie and a clean redaction check to appear at
        all), but a real completeness bug.

        A parent must be one the HUB is itself PUBLICLY tied to before it
        contributes any sibling candidate at all (#152 review fix, P1,
        privacy-adjacent). The candidate-side check below (a sibling's own
        tie to the shared parent) is not enough on its own: it protects the
        CANDIDATE's privacy, but says nothing about the HUB's. If the hub's
        own parent-child claim to a parent is restricted (a sealed/DNA-only
        source, say) while that SAME parent has a perfectly public tie to
        some other child, the old code still walked that parent's children
        and published the other child as the hub's sibling - which tells a
        reader "the hub is tied to this parent" exactly as surely as
        printing the parent's name on the hub's own card would, defeating
        the restriction's whole point. A parent the hub is not publicly
        tied to is therefore dropped BEFORE it is ever used as a source of
        candidates - in standalone mode; `--linked` shows every edge, same
        as everywhere else on this page."""
        parent_ids = [r['other_id'] for r in self.conn.execute(
            "SELECT DISTINCT other_id FROM relationships WHERE person_id = ? AND rel = 'parent'",
            (pid,))]
        if not self.linked:
            # The hub's own tie to `p`, judged by its own records: a census
            # naming them both does not make a sealed tie public.
            parent_ids = [p for p in parent_ids if self._has_public_tie(pid, 'parent', p)]
            if private_cards:
                # A by-request or restricted parent is left out of the home
                # tree, and so is every sibling reached only through them.
                parent_ids = [p for p in parent_ids if self._tree_card_kind(p) != 'omit']
        # other_id -> every shared parent_id tying them to the hub, in
        # first-discovered order (a plain dict preserves insertion order) -
        # collected in full before any candidate is gated, so a later
        # parent's public tie can still qualify someone an earlier parent's
        # non-public tie alone would have excluded.
        ties: dict[str, list[str]] = {}
        for parent_id in sorted(parent_ids):
            for r in self.conn.execute(
                    "SELECT DISTINCT other_id FROM relationships "
                    "WHERE person_id = ? AND rel = 'child' ORDER BY other_id", (parent_id,)):
                other = r['other_id']
                if other == pid:
                    continue
                ties.setdefault(other, []).append(parent_id)

        out: list[dict] = []
        for other, via_parents in ties.items():
            if not self.linked:
                ometa = self.person_meta.get(other)
                if private_cards:
                    # The shared home tree (D16/D20): a living adult sibling
                    # is a private card, a possible child is left out.
                    if self._tree_card_kind(other) == 'omit':
                        continue
                elif ometa is None or self._person_is_redacted(ometa):
                    continue
                if not any(self._has_public_tie(par, 'child', other) for par in via_parents):
                    continue
            entry = (self._tree_card_entry(other, page_dir) if private_cards
                     else self._chart_entry(other, page_dir))
            entry['id'] = other
            out.append(entry)
        return out

    def _make_tree_ctx(self, seed: str, mode: str, max_hops: int | None,
                       page_dir: Path, caption: str, *, initial_depth: int | None = None,
                       home_id: str | None = None, chart_name: str = '') -> dict | None:
        """Build a tree, write its `data/tree_{seed}_{mode}.json` artifact, and
        return the template context (inline-embeddable JSON + caption). Returns
        None when the tree has no parent or child edges (a lone node, or a
        person with a wife but no children, is not worth rendering), so the
        page simply omits the tree section. `initial_depth` bounds the
        renderer's initial paint (deeper nodes start collapsed) for potentially
        large descendant explorers; None shows every generation expanded."""
        tree = self._build_tree_data(seed, mode, max_hops, page_dir)
        if not any(e['type'] in ('parent', 'child') for e in tree['edges']):
            return None
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            (self.data_dir / f'tree_{normalize_id(seed)}_{mode}.json').write_text(
                json.dumps(tree, indent=2, ensure_ascii=False), encoding='utf-8')
        except OSError as e:
            self.messages.append(f'WARNING: could not write tree data for {fmt_id_display(seed)} ({e}).')
        return {'data_json': self._markup(_json_for_script(tree)), 'caption': caption,
                'initial_depth': initial_depth,
                'has_weak': any(n.get('line_confidence') == 'low' for n in tree['nodes']),
                'weak_key': _WEAK_LINE_KEY,
                'home_id': fmt_id_display(home_id) if home_id else None,
                'chart_name': chart_name}

    def _copy_vendor(self) -> None:
        """Copy the vendored tree renderer + adapter into the site so it stays
        self-contained and offline (no CDN). The bundle lives beside the
        templates; a missing bundle is a packaging error, surfaced plainly."""
        src = Path(__file__).parent / 'templates' / 'vendor'
        if not src.is_dir():
            self.messages.append('WARNING: tools/templates/vendor is missing; interactive trees will not load.')
            return
        try:
            shutil.copytree(src, self.vendor_dir, dirs_exist_ok=True)
        except OSError as e:
            self.messages.append(f'WARNING: could not copy the tree library into the site ({e}).')

    def _copy_assets(self) -> None:
        """Copy the design system - stylesheet, user override, self-hosted fonts -
        into the site so it is self-contained and offline (no CDN). The canonical
        source is the repo-root `design/` package (see docs/DESIGN.md); a missing
        package is a packaging error, surfaced plainly rather than silently
        leaving every page unstyled."""
        src = Path(__file__).resolve().parent.parent / 'design'
        if not src.is_dir():
            self.messages.append('WARNING: design/ package is missing; generated pages will be unstyled.')
            return
        try:
            self.assets_dir.mkdir(parents=True, exist_ok=True)
            for name in ('styles.css', 'custom.css'):
                f = src / name
                if f.is_file():
                    shutil.copy2(f, self.assets_dir / name)
            # Pages always link custom.css; write an empty stub if the source has
            # none so the link never 404s.
            if not (self.assets_dir / 'custom.css').is_file():
                (self.assets_dir / 'custom.css').write_text(
                    '/* Local overrides - linked after styles.css. See docs/DESIGN.md. */\n',
                    encoding='utf-8')
            fonts = src / 'fonts'
            if fonts.is_dir():
                shutil.copytree(fonts, self.assets_dir / 'fonts', dirs_exist_ok=True)
            # Workbench mode ships the serve chrome's own stylesheet + script
            # into assets/ so the served pages (built here, plus serve's own
            # /review and /inbox which reference the same assets/ dir) stay
            # self-contained under the snapshot root. These files never exist in
            # a standalone/linked build - they are only copied when workbench.
            if self.workbench:
                wb_src = Path(__file__).resolve().parent / 'templates' / 'workbench'
                for name in ('workbench.css', 'workbench.js'):
                    f = wb_src / name
                    if f.is_file():
                        shutil.copy2(f, self.assets_dir / name)
        except OSError as e:
            self.messages.append(f'WARNING: could not copy the design assets into the site ({e}).')

    # - home pedigree (#115) -

    def _home_pedigree_depth(self, site_cfg: dict) -> int:
        """`site.home_pedigree_generations` (#115), defaulting to
        `_HOME_PEDIGREE_GENERATIONS_DEFAULT` (5) and clamped to
        `_HOME_PEDIGREE_GENERATIONS_MAX` - "depth control, not an infinite
        canvas" is the decided design: each extra generation DOUBLES the
        ancestor-slot count (2**(N+1) slots total), so an unclamped typo like
        `50` would try to lay out over a quadrillion slots. A malformed or
        out-of-range value degrades to the nearest sane default with a
        warning rather than failing the whole build - the home page is worth
        finishing even when one setting is wrong.

        Genuinely-a-whole-number check (#152 review fix, P2): `int(raw)`
        alone is not that check - it silently TRUNCATES a float instead of
        raising (`int(3.9) == 3`), so a fractional YAML value degraded the
        chart a generation or more shallower than configured with no warning
        at all, and it accepts a YAML boolean as `1`/`0` (`bool` is an `int`
        subclass in Python) even though a boolean was plainly never meant as
        a generation count. A `bool` is rejected outright (never a generation
        count, whatever its int value), and a genuinely fractional or
        non-finite float (`3.5`, `.nan`, `.inf`) takes the warned default
        fallback the same way a non-numeric string already does.

        A FLOAT WHOSE VALUE IS WHOLE (`3.0`) is different (#152 follow-up
        review fix, P2, finding 6): PyYAML parses a hand-edited
        `home_pedigree_generations: 3.0` as a Python `float`, not an `int` -
        an easy, harmless slip for a human editing YAML by hand, and
        mathematically an actual whole number the reader plainly meant as
        one. Silently substituting the default depth (5) instead of the
        requested 3 is not the recoverable-loose-input behavior this
        fallback exists for elsewhere in this method (a bad string, an
        out-of-range int) - so a finite float that survives an integer round
        trip (`int(raw) == raw`) is coerced to that `int` and accepted like
        any other whole number, no warning needed since nothing was actually
        wrong with what the human wrote."""
        raw = site_cfg.get('home_pedigree_generations')
        if raw is None:
            return _HOME_PEDIGREE_GENERATIONS_DEFAULT
        if isinstance(raw, bool):
            self.messages.append(
                f'WARNING: fha.yaml site.home_pedigree_generations {raw!r} is not a whole number; '
                f'using the default of {_HOME_PEDIGREE_GENERATIONS_DEFAULT}.')
            return _HOME_PEDIGREE_GENERATIONS_DEFAULT
        if isinstance(raw, float):
            if not math.isfinite(raw) or raw != int(raw):
                self.messages.append(
                    f'WARNING: fha.yaml site.home_pedigree_generations {raw!r} is not a whole '
                    f'number; using the default of {_HOME_PEDIGREE_GENERATIONS_DEFAULT}.')
                return _HOME_PEDIGREE_GENERATIONS_DEFAULT
            raw = int(raw)   # 3.0 -> 3: a whole number, just spelled as a float
        try:
            n = int(raw)
        except (TypeError, ValueError):
            self.messages.append(
                f'WARNING: fha.yaml site.home_pedigree_generations {raw!r} is not a whole number; '
                f'using the default of {_HOME_PEDIGREE_GENERATIONS_DEFAULT}.')
            return _HOME_PEDIGREE_GENERATIONS_DEFAULT
        if n < 1:
            self.messages.append(
                'WARNING: fha.yaml site.home_pedigree_generations must be at least 1; using the '
                f'default of {_HOME_PEDIGREE_GENERATIONS_DEFAULT}.')
            return _HOME_PEDIGREE_GENERATIONS_DEFAULT
        if n > _HOME_PEDIGREE_GENERATIONS_MAX:
            self.messages.append(
                f'WARNING: fha.yaml site.home_pedigree_generations {n} is above the maximum of '
                f'{_HOME_PEDIGREE_GENERATIONS_MAX}; using {_HOME_PEDIGREE_GENERATIONS_MAX}.')
            return _HOME_PEDIGREE_GENERATIONS_MAX
        return n

    def _build_home_pedigree(self, seed: str, page_dir: Path, site_cfg: dict) -> dict:
        """Build the home page's marriage-aware ancestor pedigree (#115): the
        static SVG that replaced the descendant explorer as the home page's
        centrepiece. `seed` is the already-validated configured hub
        (`site.home_person`, falling back to `root_person` - resolved and
        checked against the index by the caller, `build_index_page`); this
        method's own job is deciding whether that seed is safe to actually
        SHOW as the hub and, when it is not, finding one that is.

        REDACTION-SAFE HUB (standalone only). `seed` is typically the living
        archive owner - a standalone/public build must not open on a hub card
        reading blank ('Living Person') with an entire chart hanging off it.
        A non-redacted seed is used unchanged. A redacted seed hands off to
        `_apex_ancestor` (repurposed - see its own docstring) to find the
        CLOSEST eligible ancestor on the recorded line; when even that finds
        nobody at all, the fallback is a blank hub-only render - just
        `seed`'s own blank card, NO ancestor columns (`ancestor_generations=0`)
        AND no spouse/children/siblings row either, plus a plain-language
        `note` the template shows instead of a chart, rather than a page
        mostly built of blank/'Unknown' cards.

        Review fix (PR #152): this last case used to still draw `seed`'s own
        family row - real, dated, linked spouse(s)/children/siblings
        bracketed onto that same blank card - which outs a living person's
        specific close relatives on the single highest-traffic page of the
        site, the mirror image of the leak `_build_family_wings` already
        guards against for every OTHER redacted person. `_build_family_wings`
        now withholds all three lists outright (same function, same call
        below) whenever its own subject is itself redacted, which in
        practice is only ever true in this one fallback branch - see its
        docstring. `--linked`/workbench never substitutes - the local
        preview always seeds on the real configured person, and never hits
        this branch's redaction checks at all.

        THE HUB STAYS THE HOME PERSON (owner decisions D16 and D20,
        2026-11-22, build doc 13-1). A relative opening the shared site now
        sees the tree start where the archive is centred, with both sides of
        the family behind it, instead of whichever dead ancestor the walk
        reached first. When `_tree_card_kind(seed)` is 'shown' or 'private'
        the seed is the hub: a living adult hub is a blank "Private" card,
        and the chart, its family row and the ancestors behind it are built
        with private cards (`_build_ahnentafel`/`_build_family_wings`'s
        `private_cards`). `_apex_ancestor` above is now only the fallback for
        a seed that is left out ('omit': restricted, by-request, or living
        and not known to be an adult).

        Returns the index.html template context: {'svg', 'caption', 'note'}.
        `note` is None on every ordinary build; it is set only in that last,
        rare case."""
        hub = seed
        note: str | None = None
        if not self.linked:
            if self._tree_card_kind(seed) == 'omit':
                found = self._apex_ancestor(seed)
                if found is not None:
                    hub = found
                else:
                    hub = seed
                    note = ("No ancestor eligible to publish was found on this person's recorded "
                            "line, and their own spouse, children, and siblings cannot be shown "
                            "here without naming a living person, so no pedigree is shown on the "
                            "home page.")

        hub_meta = self.person_meta.get(hub)
        hub_private = self._tree_card_kind(hub) == 'private'
        if not self.linked and hub_meta and self._person_is_redacted(hub_meta):
            hub_name = _LIVING_LABEL
        elif hub_meta and self._shown_row(hub_meta)['name']:
            hub_name = self._shown_row(hub_meta)['name']
        else:
            hub_name = fmt_id_display(hub)

        depth = 0 if note else self._home_pedigree_depth(site_cfg)
        ahnen, missing_parent_of = self._build_ahnentafel(hub, depth, page_dir,
                                                          private_cards=True)
        wings = self._build_family_wings(hub, page_dir, include_siblings=True,
                                         private_cards=True)
        # hub_name is always the blank _LIVING_LABEL here (`note` is only set
        # when `seed`/`hub` is itself redacted), so a caption built from it
        # ("Living Person's recorded family") would name nothing real - the
        # explanatory `note` below already carries the actual message. A
        # private hub's caption names nobody either.
        if note:
            caption = 'No public pedigree is available for the home page.'
        elif hub_private:
            caption = 'The family, tracing back through the generations →'
        else:
            caption = f"{hub_name}'s family, tracing back through the generations →"
        axis_label = 'ancestors →' if depth else None
        svg = _render_pedigree_svg(
            ahnen, wings['spouses'], wings['children'], missing_parent_of=missing_parent_of,
            workbench=self.workbench, siblings=wings.get('siblings'),
            ancestor_generations=depth, branch_color=bool(depth), axis_label=axis_label, home=True)
        # The saved file is named for the family's surname, shown on the page;
        # a private or unnamed hub gives just "family-tree".
        hub_surname = ''
        if hub_meta and not hub_private and hub_name != _LIVING_LABEL:
            hub_surname = person_surname(hub_name, self._shown_row(hub_meta)['surname']) or ''
        chart_name = _chart_name(hub_surname, 'family-tree')
        return {'svg': self._markup(_tag_chart(svg, chart_name)), 'caption': caption,
                'note': note, 'chart_name': chart_name,
                'weak_key': _WEAK_LINE_KEY if _any_weak_slot(ahnen, depth) else None}

    # - index / home page -

    def build_index_page(self) -> None:
        """The home page (TOOLING §12): a surname A-Z index of people and
        a recent-discoveries teaser (last five entries), plus source and place
        navigation so every generated page is reachable. The surname index is
        built from `person_pages`, which already excludes redacted persons under
        standalone - so the home page never lists or links a living person."""
        self._page_label = 'index.html'
        page_dir = self.out_dir
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731

        # Surname A-Z: group people by surname initial. In the workbench every
        # recorded person is in person_pages (stubs included - owner decision,
        # live review 2026-07-16), so a stub lists inline in its surname group
        # as a linked entry marked stub (its page carries the open-file escape
        # hatch; the list itself stays clean - owner request, 2026-07-16).
        # Published/standalone output stays curated-only (person_pages already
        # excludes stubs there).
        by_letter: dict[str, list[dict]] = {}
        # Walk the page sets in sorted order, and break name/title ties on the
        # link: a set's order changes with every run's hash seed, so two
        # people (or sources) with the same name swapped places between two
        # builds of an unchanged archive, and the homepage never came out the
        # same twice (the build is deterministic by contract, TOOLING §12).
        for pid in sorted(self.person_pages):
            meta = self.person_meta[pid]
            name = meta['name'] or fmt_id_display(pid)
            surname = (meta['surname'] or name or '?').strip()
            letter = surname[:1].upper() if surname[:1].isalpha() else '#'
            by_letter.setdefault(letter, []).append(
                {'name': name, 'href': f'persons/{_page_filename(pid)}',
                 'stub': (meta['tier'] or '') == 'stub'})
        if self.workbench:
            # A person named in claims with NO record at all (lint's E005 set)
            # is otherwise invisible: list them under '#' with the wireframe's
            # mint '+' so one click creates their stub REUSING the claim's
            # P-id (person.new accepts person_id), keeping every claim that
            # names them pointing at the same person.
            recordless = [
                r['person_id'] for r in self.conn.execute(
                    'SELECT DISTINCT person_id FROM claim_persons')
                if r['person_id'] not in self.person_meta
            ]
            for pid in sorted(recordless):
                by_letter.setdefault('#', []).append(
                    {'name': fmt_id_display(pid), 'href': None, 'stub': True,
                     'recordless': True, 'person_id': fmt_id_display(pid)})
        # Each family name that has a page, under the letter it starts with.
        name_links: dict[str, list[dict]] = {}
        for grp in self._surname_groups():
            first = grp['display'][:1].upper()
            name_links.setdefault(first if first.isalpha() else '#', []).append(
                {'name': grp['display'], 'count': len(grp['pids']),
                 'href': f'surnames/{grp["slug"]}.html'})
        surnames = [
            {'letter': letter,
             'people': sorted(by_letter[letter], key=lambda p: (p['name'].lower(), p['href'] or '')),
             'names': sorted(name_links.get(letter, []),
                             key=lambda n: (fold_accents(n['name']).lower(), n['href']))}
            for letter in sorted(by_letter)
        ]

        _body, entries = self._read_discoveries()
        discoveries = [self._markup(_prose_to_html(chunk, render, embed, drop_private=not self.linked, keep_event=self._event_public))
                       for chunk in entries]

        # Sources, grouped by the decade of the record's own date (a census
        # year, a letter's postmark - `date_min` is the EDTF lower bound the
        # index already computed) so a growing list stays scannable: decades
        # in order, alphabetical within each, undated records last under
        # their own heading (owner request, review 2026-07-16).
        by_decade: dict[str, list[dict]] = {}
        for sid in sorted(self.source_pages):
            row = self.source_meta[sid]
            year = (row['date_min'] or '')[:4]
            label = f'{int(year) // 10 * 10}s' if year.isdigit() else 'Undated'
            by_decade.setdefault(label, []).append(
                {'title': row['title'] or fmt_id_display(sid),
                 'href': f'sources/{_page_filename(sid)}'})
        source_groups = [
            {'label': label,
             'sources': sorted(by_decade[label], key=lambda s: (s['title'].lower(), s['href']))}
            for label in sorted(by_decade, key=lambda g: (g == 'Undated', g))
        ]
        places = sorted(
            ({'name': self.place_meta[lid]['name'] or fmt_id_display(lid),
              'href': f'places/{_page_filename(lid)}'} for lid in sorted(self.place_pages)),
            key=lambda p: (p['name'].lower(), p['href']))
        # Homepage intro: notes/home.md (markdown, human + AI curated) when present,
        # else a default line. Its [[links]] and ![[S-id|caption]] embeds resolve
        # exactly as in any prose (and redact under standalone).
        default_intro = ('A safe-to-share snapshot of this family archive.' if not self.linked
                         else 'Local developer preview (linked mode - not redacted, do not share).')
        intro = self._markup(f'<p>{_escape(default_intro)}</p>')
        # The raw text `home.edit` would overwrite - workbench-only, so the
        # "Edit the homepage intro" replacement editor can prefill with what
        # is actually there instead of starting blank (a whole-section
        # REPLACE that started empty would delete the existing intro).
        intro_raw = ''
        home_md = self.archive_root / 'notes' / 'home.md'
        if home_md.is_file():
            try:
                body = (read_record(home_md,
                                     on_decode_error=_raise_friendly_decode_error)
                        .get('body') or '').strip()
                if body:
                    # The text AS WRITTEN - any pending AI-DRAFT block intact -
                    # captured before draft-stripping below, for the workbench
                    # editor prefill (`home.edit`'s whole-file REPLACE target).
                    # Reusing the stripped `body` here would silently delete a
                    # pending draft the moment any small homepage edit was
                    # applied, bypassing `fha confirm draft` entirely (P2
                    # codex finding, round 7, PR #30 - the same fix already
                    # applied to the person Biography editor in round 5).
                    body_as_written = body
                    # Fail-closed on `<!-- AI-DRAFT ... -->`: unaccepted drafts
                    # must not slip into the homepage prose, and a damaged marker
                    # withholds the whole intro rather than leak partial draft.
                    # The private fence goes in the same pass (drafts-first
                    # cut a fence opener away with the draft and published the
                    # fenced text after it - round-1 review of #305).
                    body, problem = withhold_private_and_drafts(
                        body, drop_private=not self.linked)
                    if problem is not None:
                        self.messages.append(
                            'WARNING: a draft marker in notes/home.md is damaged '
                            f'({problem}) - the homepage intro is withheld until it is fixed.')
                    elif body.strip():
                        intro = self._markup(_prose_to_html(body, render, embed, drop_private=not self.linked, keep_event=self._event_public))
                        if self.workbench:
                            intro_raw = body_as_written
            except Exception as e:  # noqa: BLE001 - a bad home.md just falls back to the default
                self.messages.append(
                    f'WARNING: notes/home.md could not be read ({e}); using the default intro.')

        # Optional hero banner. `fha.yaml site: hero:` is either a scalar photo
        # ref (an S-id or path - legacy shape) or a mapping documented in
        # CUSTOMIZING_SITE.md as `{image, title, tagline}`. Missing/unresolved →
        # the template shows a default patterned band.
        site_cfg = self.fha_config.get('site') if isinstance(self.fha_config.get('site'), dict) else {}
        hero: dict | None = None
        hero_cfg = site_cfg.get('hero')
        if isinstance(hero_cfg, dict):
            hero_ref = str(hero_cfg.get('image') or '').strip()
            hero_title = str(hero_cfg.get('title') or '').strip() or None
            hero_tagline = str(hero_cfg.get('tagline') or '').strip() or None
        else:
            hero_ref = str(hero_cfg or '').strip()
            hero_title = None
            hero_tagline = None
        hero_image = None
        if hero_ref:
            hero_image = self._image_href(hero_ref, page_dir, 'hero',
                                          use='the homepage banner (site: hero)')
            if not hero_image:
                self.messages.append(
                    f'WARNING: site.hero {hero_ref!r} matched no publishable photo; using the default banner.')
        if hero_image or hero_title or hero_tagline:
            hero = {'image': hero_image, 'title': hero_title, 'tagline': hero_tagline}

        # Home pedigree (#115): the marriage-aware, static ancestor pedigree
        # that replaced the interactive descendant explorer as the home
        # page's centrepiece (that explorer is demoted, not deleted - see
        # `build_person_page`'s `descendants_tree`, the same
        # `_build_tree_data`/fha-tree.js/tree-adapter.js pipeline, now a
        # per-person opt-in link instead of the app's front door). Seeded on
        # `site.home_person`, falling back to `root_person` - the config key
        # `home_person` used to exist only to steer the OLD tree's 'Home'
        # button; it is now the pedigree's own seed, so a misconfigured value
        # here is worth its own warning rather than silently reverting to
        # root_person with no explanation.
        pedigree = None
        root_person = normalize_id(str(self.fha_config.get('root_person', '')))
        configured_home = normalize_id(str(site_cfg.get('home_person') or ''))
        root_valid = bool(root_person) and root_person in self.person_meta
        home_valid = bool(configured_home) and configured_home in self.person_meta

        if configured_home and not home_valid:
            self.messages.append(
                f"WARNING: fha.yaml site.home_person {fmt_id_display(configured_home)} is not in "
                "the index; falling back to root_person for the home pedigree. Check the id, or "
                "run `fha index` if it was just added."
            )
        # root_person's own problem is only worth naming when it is the thing
        # that actually cost the reader the pedigree - a broken root_person
        # behind a WORKING home_person never reaches the page at all, and a
        # warning claiming "the home pedigree was skipped" on a build that
        # built it fine (from home_person) would blame the wrong cause.
        if root_person and not root_valid and not home_valid:
            self.messages.append(
                f"WARNING: fha.yaml root_person {fmt_id_display(root_person)} is not in the index; "
                "the home pedigree was skipped. Check the id, or run `fha index` if it was just added."
            )

        hub_seed = configured_home if home_valid else (root_person if root_valid else '')
        if hub_seed:
            pedigree = self._build_home_pedigree(hub_seed, page_dir, site_cfg)

        self._write_page(self.out_dir / 'index.html', 'index.html', {
            'surnames': surnames, 'discoveries': discoveries, 'source_groups': source_groups,
            'places': places, 'intro': intro, 'intro_raw': intro_raw, 'pedigree': pedigree,
            'hero': hero, 'root_prefix': '.', 'has_graves': bool(self._graves()),
            'has_whats_new': self.show_whats_new,
            'statistics': self.show_statistics,
            # The workbench shows this week instead of the shared site's month
            # panel: it is the owner's daily view, as `fha report`'s is.
            'calendar': (self._family_calendar(page_dir)
                         if self.show_calendar and not self.workbench else None),
            'wall_calendar': self._wall_calendar_on(),
            'week_calendar': self._workbench_week(page_dir) if self.workbench else None,
        })

    # - family calendar (site.calendar) -

    def _family_calendar(self, page_dir: Path) -> dict:
        """The home page's "This month in the family": every month's events,
        from the shared engine (`_lib.family_calendar_events`, accepted claims
        only), so the panel and `fha calendar` cannot disagree about whose
        event a record is or which day it fell on.

        The site is a snapshot, so all twelve months are rendered here and a
        small script in the page shows the visitor's current month; without
        the script the page shows the month it was built in, with every month
        below it. Each event is checked against this site's own privacy rules
        (`_calendar_event_is_shown`), not the engine's flags alone."""
        try:
            build_month = int(_today()[5:7])
        except ValueError:
            build_month = 1
        months = []
        for month in range(1, 13):
            events = []
            for ev in family_calendar_events(self.conn, month=month):
                if self._calendar_event_is_shown(ev):
                    events.append(self._calendar_event_entry(ev, page_dir))
            months.append({'num': month, 'name': _MONTH_NAMES[month - 1], 'events': events})
        return {'months': months, 'current': months[build_month - 1]}

    def build_wall_calendar_page(self) -> None:
        """Write calendar.html: a relative can see the whole year of family
        birthdays, weddings and deaths on one page, each name linked, with
        the person's chosen portrait beside it. Only people who have died
        and whose records are open are on it, and a month with nothing to
        show says so without hinting that anything was left off.

        Built when `site: calendar` is on, in shared and linked builds (the
        workbench keeps its own week panel). The events are
        `_lib.family_calendar_year`'s (accepted claims, dates recorded to the
        month or day), each held to `_calendar_event_is_shown` like the home
        page's month panel, and the months are laid out by the same
        `_lib.wall_month_html` as the private printed calendar. The year
        is the build's own (`_today`): the site is a snapshot, and a rebuild
        next January makes next year's. A 29 February moves to the 28th in a
        year without one, as on the printed calendar."""
        self._page_label = 'calendar.html'
        try:
            year = int(_today()[:4])
        except ValueError:
            year = datetime.date.today().year
        page_dir = self.out_dir

        def person(p: dict) -> str:
            link = self._person_link(p['id'], page_dir)
            href = self._profile_photo_href(p['id'], page_dir)
            if not href:
                return link
            return (f'<img class="wall-face" src="{_escape(href)}" alt="" '
                    f'width="28" height="28" loading="lazy"> {link}')

        months = []
        for entry in family_calendar_year(self.conn, year):
            days = {d: [ev for ev in evs if self._calendar_event_is_shown(ev)]
                    for d, evs in entry['days'].items()}
            months.append({
                'month': entry['month'],
                'days': {d: evs for d, evs in days.items() if evs},
                'month_only': [ev for ev in entry['month_only']
                               if self._calendar_event_is_shown(ev)]})
        self._write_page(self.out_dir / 'calendar.html', 'calendar.html', {
            'root_prefix': '.', 'year': year,
            'months': [self._markup(wall_month_html(year, m, person)) for m in months]})

    def _calendar_event_is_shown(self, ev: dict) -> bool:
        """May this calendar event appear on this build's home page?

        The engine says who counts as living and whether a source behind the
        event is restricted, but not whether a claim or a person is marked
        restricted (the index does not carry those). So the event is held to
        the same rules as a timeline line, claim by claim (`_person_timeline`),
        and every claim behind it must pass, not just one: a second, open
        copy of a record does not make a private one public. Dropped when:
          - anyone the event belongs to is withheld by `_person_is_redacted`
            (merges followed): living or unknown in every build, so a living
            relative's birthday never reaches a home page, even the linked
            preview's; restricted, including by-request, in a shared build
            (the linked preview reads no restriction markers);
          - any claim behind it is withheld by who it names, as the timeline's
            filter is (`_lib.claim_people_verdict`): it is about a withheld
            person, or names a restricted one in any role. A son's birth
            that names his living mother stays: the line names only him;
          - any claim behind it is not publishable (`_claim_row_is_publishable`:
            a restricted claim, or one on a restricted, DNA, by-request or
            not-for-publication source; in a shared build, an unaccepted one).
        """
        if ev.get('source_restricted'):
            return False
        for person in ev['people']:
            meta = self.person_meta.get(person['id'])
            if meta is None or self._person_is_redacted(meta):
                return False
        for cid in ev['claims']:
            row = self.conn.execute(
                'SELECT id, source_id, status FROM claims WHERE id = ?', (cid,)).fetchone()
            if row is None or not self._claim_row_is_publishable(
                    row['id'], row['source_id'], row['status']):
                return False
            pairs = claim_role_pairs(
                (normalize_id(str(r['person_id'])), r['role']) for r in self.conn.execute(
                    'SELECT person_id, role FROM claim_persons WHERE claim_id = ? '
                    'ORDER BY position', (cid,)))
            if claim_people_verdict(ev['type'], pairs, withheld=self._pid_is_redacted,
                                    restricted=self._pid_is_restricted) == CLAIM_WITHHELD:
                return False
        return True

    def _pid_is_redacted(self, pid: str) -> bool:
        """`_person_is_redacted` for an id; an id with no record is not."""
        meta = self.person_meta.get(pid)
        return meta is not None and self._person_is_redacted(meta)

    def _pid_is_restricted(self, pid: str) -> bool:
        """Does this person, or anyone on their merge chain, carry a
        `restricted:` marker (by-request included)?"""
        meta = self.person_meta.get(pid)
        return meta is not None and any(
            r['id'] in self.restricted_persons for r in self._merge_chain(meta))

    def event_privacy_rules(self) -> EventPrivacyRules:
        """This site's own rules, handed to the shared event reader
        (`_lib.public_event_view`, SPEC §21a), so a funeral page can never
        show a relative, photo, source or claim this site keeps off every
        other page. Built here once, from the very checks the names, photos,
        source pages and timelines use; no event surface builds its own.
        Call after `prepare()`, which decides the source pages."""
        conn = self.conn

        def claim_public(cid: str) -> bool:
            row = conn.execute('SELECT status, source_id FROM claims WHERE id = ?',
                               (cid,)).fetchone()
            if row is None or row['status'] != 'accepted':
                return False
            if self._claim_verdicts.get(cid) == CLAIM_WITHHELD:
                return False
            return self._claim_row_is_publishable(cid, row['source_id'], row['status'])

        def source_photos(sid: str) -> list[str]:
            if self.photos_conn is None:
                return []
            return [r[0] for r in self.photos_conn.execute(
                'SELECT path FROM photos WHERE source_id = ?', (sid,))]

        return event_privacy_rules(
            conn,
            person_living=self._pid_is_redacted,
            person_restriction=lambda pid: True if self._pid_is_restricted(pid) else None,
            claim_public=claim_public,
            source_public=lambda sid: sid in self.source_pages,
            source_photos=source_photos,
            photo_public=self._photo_is_public,
            alias_map=self.alias_map,
            alias_candidates=self._alias_candidates,
        )

    def _calendar_event_entry(self, ev: dict, page_dir: Path) -> dict:
        """One calendar line: the date in words, what happened, and who -
        each person linked to their page when this site has one (a stub's
        name is plain text), through the same `_person_link` every page uses."""
        month_name = _MONTH_NAMES[ev['month'] - 1]
        date = (f"{ev['day']} {month_name} {ev['year']}" if ev['day']
                else f"{month_name} {ev['year']}")
        people = ' and '.join(self._person_link(p['id'], page_dir) for p in ev['people'])
        text = f"{_escape(ev['word'])}: {people}"
        place = ev.get('place')
        row = self.conn.execute('SELECT place_text, place_id FROM claims WHERE id = ?',
                                (ev.get('place_claim'),)).fetchone() if place else None
        if row is not None:
            shown = self._shared_place(row['place_text'], row['place_id'])
            if shown != (row['place_text'], row['place_id']):
                place = self._place_label(*shown)   # a private address: its town
        if place:
            text += f" - {_escape(place)}"
        # A wedding with a page of its own links it ("see Hartley-Cole
        # wedding"): only an event the shared reader shows (SPEC §21a).
        claims = {normalize_id(str(c)) for c in ev.get('claims') or ()}
        shown = self._sorted_event_ids(e for e, v in self.event_views.items()
                                       if claims & set(v.claims))
        if shown:
            text += ' (see ' + ', '.join(self._event_link(e, page_dir) for e in shown) + ')'
        return {'date': date, 'html': self._markup(text), 'type': ev['type']}

    def _workbench_week(self, page_dir: Path) -> dict:
        """The workbench home page's "This week in the family": today and the
        six days after it, from `_lib.family_calendar_week` - the same week
        `fha report`'s on-this-day section reads, accepted claims only, dates
        recorded to the day only - so the briefing and the page agree.

        The workbench is the owner's private view on his own machine, so,
        like the report, it names everyone, living relatives included, and
        applies none of the shared site's withholding
        (`_calendar_event_is_shown` is for pages visitors read). Each person
        is linked to their workbench page through `_person_link`, stubs
        included, since the workbench builds a page for every stub too.
        "Today" is the build's own date (`_today`); serve rebuilds its
        snapshot when the day changes, so the week never goes stale."""
        try:
            today = datetime.date.fromisoformat(_today())
        except ValueError:
            today = datetime.date.today()
        last = today + datetime.timedelta(days=6)
        entries = []
        for ev in family_calendar_week(self.conn, today, statuses=('accepted',)):
            entry = self._calendar_event_entry(ev, page_dir)
            entry['ago'] = calendar_years_ago_phrase(ev['years_ago'])
            entries.append(entry)
        return {'first': f'{today.day} {_MONTH_NAMES[today.month - 1]}',
                'last': f'{last.day} {_MONTH_NAMES[last.month - 1]}',
                'events': entries}

    # - rendering plumbing -

    def _markup(self, raw_html: str):
        """Wrap pre-rendered HTML so Jinja's autoescape leaves it intact. The
        only un-escaped HTML reaching a template comes through here, and every
        such string was built by our own helpers (escaped at the leaves)."""
        return jinja2.utils.markupsafe.Markup(raw_html)

    # Site search (TOOLING §12, "Search")

    def _vitals_cached(self, pid: str) -> dict:
        """`_person_vitals(pid)`, worked out once per person per build: the
        search file, and the pages that list people with their years, ask for
        the same pair many times."""
        if pid not in self._vitals_cache:
            self._vitals_cache[pid] = self._person_vitals(pid)
        return self._vitals_cache[pid]

    def _public_other_names(self, pid: str) -> list[str]:
        """The other names a person can be searched by: `name_variants`,
        `name_at_birth`, `married_name` and `also_known_as`, read from the
        record (the index stores a private one mangled, so it cannot tell),
        each through `_lib.person_other_name_entries`.

        A shared build drops a name marked restricted (a former name the
        person keeps private) and any name equal to one of this person's
        restricted names (`restricted_names`, which also carries a merged
        record's private names onto the survivor), the rule the page header
        (`_person_header_meta`) follows. The linked preview keeps every name.
        A record that will not read gives no other names; on a shared build
        that person is withheld anyway (`_load_restriction_markers`)."""
        return [value for _field, value in self._public_other_name_entries(pid)]

    def _public_other_name_entries(self, pid: str) -> list[tuple[str, str]]:
        """`_public_other_names` with the field each name came from
        (`married_name`, `name_variants`, ...), under the same rules: the
        People index reads a married name from it to write "Edith Louise
        (Hartley) Haines"."""
        if pid in self._other_names_cache:
            return self._other_names_cache[pid]
        meta: dict = {}
        row = self.person_meta.get(pid)
        if row is not None and row['path']:
            try:
                rec = read_record(self.archive_root / row['path'],
                                  on_decode_error=_ignore_decode_error)
            except Exception:   # noqa: BLE001 (an unreadable record has no names to add)
                rec = None
            if rec is not None and not rec.get('undecodable') and not rec['parse_errors']:
                meta = rec['meta'] or {}
        private = set() if self.linked else (
            self.restricted_names.get(pid, set()) | person_restricted_names(meta))
        names: list[tuple[str, str]] = []
        for field, value, marker in person_other_name_entries(meta):
            marked = str('' if marker is None else marker).strip().lower() not in (
                '', 'false', 'none', '0')
            if not self.linked and (marked or same_name_key(value) in private):
                continue
            names.append((field, value))
        self._other_names_cache[pid] = names
        return names

    def _search_entries(self) -> dict:
        """The people, places and records the search box can find, as
        `{'people': [...], 'places': [...], 'sources': [...]}`.

        The search file is downloaded by every visitor, so it holds only
        what the site's own pages already show, and only names, years and
        titles: no claim values, prose or citations that could carry
        something private with them. On a shared build an entry has to pass
        two gates. The site's: a page exists for it (`person_pages`,
        `source_pages`, decided once in `prepare()`) and, for a married
        name, the spouse and the marriage tie are shown on the page
        (`_person_is_redacted`, `_claim_row_is_publishable`,
        `_has_public_claim`). And the shared export reader every non-site
        export asks (`_lib.export_privacy`, `person_withheld`,
        `public_source_sql`): living, unknown, restricted and by-request
        people, private records and private claims stay out. The two agree
        today; asking both means a future slip in one cannot put a name in
        a file nobody can take back. Nothing counts who was left out.

        A married partner's surname finds a person ("Hartley" finds
        Margaret Cole), with no guess about who took whose name. One
        `m` entry per distinct spouse, labelled "married {name}"."""
        if self._index_entries is not None:
            return self._index_entries
        shared = not self.linked
        privacy = export_privacy(self.conn, self.archive_root) if shared else None
        carried = living_carried_to_survivors(self.conn) if shared else {}
        public_sources = {r[0] for r in self.conn.execute(
            f'SELECT s.id FROM sources s WHERE {public_source_sql("s")}')} if shared else set()

        def person_shown(row) -> bool:
            if not shared:
                return True
            return not (self._person_is_redacted(row)
                        or person_withheld(self.conn, row, privacy, self.person_meta.get,
                                           carried=carried))

        def source_public(sid) -> bool:
            return not shared or (sid in public_sources and sid not in privacy.restricted_sources)

        def married(pid: str, own: set[str]) -> list[dict]:
            found: dict[str, dict] = {}
            for r in self.conn.execute(
                    "SELECT r.other_id, r.claim_id, c.source_id, c.status FROM relationships r "
                    "LEFT JOIN claims c ON c.id = r.claim_id "
                    "WHERE r.person_id = ? AND r.rel = 'spouse' ORDER BY r.other_id, r.claim_id",
                    (pid,)):
                srow = self.person_meta.get(r['other_id'])
                if srow is None or not person_shown(srow):
                    continue
                spouse = self._shown_row(srow)
                if spouse['id'] in (pid, *found) or not spouse['surname']:
                    continue
                if not self._claim_row_is_publishable(r['claim_id'], r['source_id'], r['status']):
                    continue
                if shared:
                    if r['status'] is not None and (
                            normalize_id(str(r['claim_id'])) in privacy.restricted_claims
                            or not source_public(r['source_id'])):
                        continue
                    if not self._has_public_claim(pid, r['other_id']):
                        continue
                tokens = [t for t in _search_tokens(spouse['surname']).split() if t not in own]
                if tokens:
                    found[spouse['id']] = {'t': ' '.join(tokens),
                                           'label': f'married {spouse["name"]}'}
            return [found[k] for k in sorted(found, key=lambda k: (found[k]['label'].lower(), k))]

        people = []
        for pid in sorted(self.person_pages):
            row = self.person_meta[pid]
            if row['merged_into'] or not person_shown(row):
                continue   # a merged duplicate's page shows its survivor, listed already
            name = row['name'] or fmt_id_display(pid)
            tokens = _search_tokens(name, *self._public_other_names(pid))
            vitals = self._vitals_cached(pid)
            born, died = _search_year(vitals.get('birth')), _search_year(vitals.get('death'))
            years = (f'{born}-{died}' if born and died else
                     f'b. {born}' if born else f'd. {died}' if died else '')
            entry = {'name': name, 'years': years, 'href': f'persons/{_page_filename(pid)}',
                     't': tokens}
            spouses = married(pid, set(tokens.split()))
            if spouses:
                entry['m'] = spouses
            # What the People index and the pickers show beside the name:
            # the name as the family knew her, the year to sort by, and one
            # line that tells two people of one name apart.
            full = self._maiden_form(pid, name)
            if full != name:
                entry['full'] = full
            if born:
                entry['born'] = born
            line = self._distinguishing_line(pid)
            if line:
                entry['line'] = line
            people.append(entry)

        alt_names: dict[str, list[str]] = {}
        for lid, alt in self.conn.execute(
                'SELECT place_id, alt_name FROM place_names ORDER BY place_id, alt_name'):
            alt_names.setdefault(lid, []).append(alt)
        places = []
        for lid in sorted(self.place_pages):
            name = self.place_names.get(lid) or fmt_id_display(lid)
            within = self.place_meta[lid]['within']
            places.append({
                'name': name, 'href': f'places/{_page_filename(lid)}',
                't': _search_tokens(name, *alt_names.get(lid, ())),
                'within': (self.place_names.get(within) or '') if within in self.place_pages else ''})

        sources = []
        for sid in sorted(self.source_pages):
            if not source_public(sid):
                continue
            # A census kept for a dead grandfather whose living grandson is
            # in it has a page, linked from the grandfather's, but its title
            # may name the grandson: search never finds him through it.
            if shared and sid in self._sources_naming_living:
                continue
            row = self.source_meta[sid]
            title = row['title'] or fmt_id_display(sid)
            # The record's own date, as written ("1940~" is 1940; its
            # date_min would say 1939).
            year = _search_year(row['date_edtf'])
            entry = {'title': title, 'href': f'sources/{_page_filename(sid)}',
                     't': _search_tokens(title), 'year': year,
                     'type': _source_type_label(row['source_type'])}
            if year:
                entry['d'] = int(year) // 10 * 10
            # Where it is held or published, as its page says it: the
            # Sources index shows it on each card and sorts by it.
            repository = ' '.join(str(row['repository'] or '').split())
            if repository:
                entry['r'] = repository
            sources.append(entry)

        # Events by their public title (linked names already anonymized),
        # only those the shared reader shows (SPEC §21a): a withheld event
        # is not in the file, and nothing counts it.
        events = []
        for eid, view in self.event_views.items():
            date, _lo, _hi = self._event_date(view)
            words = view.title.replace(LIVING_PERSON_LABEL, ' ').replace(
                RESTRICTED_PERSON_LABEL, ' ')
            events.append({'title': view.title, 'href': f'events/{_page_filename(eid)}',
                           't': _search_tokens(words, view.kind),
                           'year': _search_year(date)})

        people.sort(key=lambda e: (e['name'].lower(), e['href']))
        places.sort(key=lambda e: (e['name'].lower(), e['href']))
        sources.sort(key=lambda e: (e['title'].lower(), e['href']))
        events.sort(key=lambda e: (e['title'].lower(), e['href']))
        # Which shown people and places each record is listed under, as
        # positions in the people and places lists, for "narrow by person"
        # and "narrow by place" on the Sources index.
        self._link_sources(people, places, sources)
        out = {'people': people, 'places': places, 'sources': sources}
        if events:
            out['events'] = events
        self._index_entries = out
        return out

    def _write_data_js(self, name: str, global_name: str, data: dict, lost: str) -> None:
        """Write one of the site's list files under `data/` (a script that
        sets `window.{global_name}`, so it loads from a USB stick). A file
        that cannot be written is a warning naming what stops working
        (`lost`) and the fix."""
        path = self.data_dir / name
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_search_data_js(data, global_name), encoding='utf-8', newline='\n')
        except OSError as e:
            self.messages.append(
                f'WARNING: could not write {path.name} ({e}), so {lost}. '
                'Close any program using that file and run `fha site` again.')

    def build_search_page(self) -> None:
        """Write `data/search-data.js` (the people, places and events the
        box can find) and `search.html` (the results page every page's box
        sends a query to). The records are in `data/sources-data.js`, which
        the Sources index writes. Called only when `site: search` is on;
        `_reset_targets` removes an old `search.html` on every rebuild, so
        turning search off, or a person becoming private, never leaves a
        stale copy behind."""
        self._page_label = 'search.html'
        entries = self._search_entries()
        data = {'v': 1, 'fold': _search_fold_table(),
                **{k: v for k, v in entries.items() if k != 'sources'}}
        self._write_data_js('search-data.js', 'FHA_SEARCH', data, 'the search box finds nothing')
        self._write_page(self.out_dir / 'search.html', 'search.html',
                         {'root_prefix': '.', 'linked': self.linked})

    # - the index pages (TOOLING §12, "Indexes") -

    def _maiden_form(self, pid: str, name: str) -> str:
        """A married woman's name as the family knew her, for the People
        index and the surname pages: "Edith Louise (Hartley) Bradford" from
        `name: Edith Louise Hartley` and `married_name: Edith Bradford`.

        The birth surname is the person's `surname`; the later one is the
        last word of the last public `married_name` (a private one never
        shows, `_public_other_name_entries`). Anything that does not fit
        that one shape (no married name, a name that does not end in the
        surname, a married name with the same surname) gives `name` as it
        is."""
        row = self.person_meta.get(pid)
        surname = str((row['surname'] if row is not None else '') or '').strip()
        married = [v for field, v in self._public_other_name_entries(pid) if field == 'married_name']
        words = str(name or '').split()
        if not surname or surname.startswith('{') or not married or len(words) < 2:
            return name
        later = married[-1].split()[-1]
        if same_name_key(later) == same_name_key(surname) or same_name_key(words[-1]) != same_name_key(surname):
            return name
        return f'{" ".join(words[:-1])} ({words[-1]}) {later}'

    def _distinguishing_line(self, pid: str) -> str:
        """The one line beside a name in the People index, the search box's
        suggestions and the pickers, so an archive with three Mary Hartleys
        tells them apart: how she is related to the home person ("Thomas
        Edward Hartley's granddaughter", "Your grandmother" in the
        workbench), else where she was born ("born in Fairview"), else
        nothing. Both come through the readers the person page uses
        (`_kin_words`, `_surname_birthplace`), so the line says nothing her
        own page does not."""
        kin = self._kin_line(pid)
        if kin:
            return kin
        place = self._surname_birthplace(pid)
        return f'born in {place}' if place else ''

    def _kin_line(self, pid: str) -> str:
        """How `pid` is related to the home person, as one line ("Thomas
        Edward Hartley's granddaughter", "Your grandmother" in the
        workbench), or '' when there is no path (the home person included).
        Read through `_kin_words`, so it says nothing her own page does
        not."""
        found = self._kin_words(pid)
        if found is None:
            return ''
        kc = self._kinship_context()
        anchor = kc['anchor']
        if self.workbench and anchor == kc['root']:
            return f'Your {found[0]}'
        anchor_name = self._shown_row(self.person_meta[anchor])['name'] or fmt_id_display(anchor)
        return f"{anchor_name}'s {found[0]}"

    def _link_sources(self, people: list[dict], places: list[dict], sources: list[dict]) -> None:
        """Add to each record entry the people (`p`) and places (`l`) the
        Sources index narrows it by, as positions in the `people` and
        `places` lists of `data/search-data.js`.

        A person is linked through a claim the site shows on the record
        (`_claim_row_is_publishable`, its people through
        `_shown_claim_people`) or the record's own `people:` list, and only
        when the person has an entry in the list: nobody withheld can be
        chosen, and choosing someone finds nothing their page would not
        list. A place is linked when its page lists the record
        (`_place_tally`, filled as place pages are built), so the place
        filter and the place page always agree."""
        person_at = {_href_id(e['href']): i for i, e in enumerate(people)}
        place_at = {_href_id(e['href']): i for i, e in enumerate(places)}
        source_at = {_href_id(e['href']): e for e in sources}
        linked_people: dict[str, set[int]] = {}

        def add(sid: str, pid: str) -> None:
            meta = self.person_meta.get(pid)
            if meta is None:
                return
            shown = self._shown_row(meta)['id']
            if shown in person_at:
                linked_people.setdefault(sid, set()).add(person_at[shown])

        status = '' if self.linked else "AND status = 'accepted'"
        for r in self.conn.execute(
                f'SELECT id, source_id, status FROM claims WHERE source_id IS NOT NULL {status} '
                'ORDER BY id').fetchall():
            sid = normalize_id(str(r['source_id']))
            if sid not in source_at:
                continue
            if not self.linked and (
                    not self._claim_row_is_publishable(r['id'], r['source_id'], r['status'])
                    or self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD):
                continue
            for pid in self._shown_claim_people(r['id']):
                add(sid, pid)
        for r in self.conn.execute('SELECT source_id, person_id FROM source_people ORDER BY 1, 2'):
            sid = normalize_id(str(r['source_id'] or ''))
            if sid in source_at:
                add(sid, r['person_id'])
        linked_places: dict[str, set[int]] = {}
        for lid, (_pids, sids) in self._place_tally.items():
            if lid not in place_at:
                continue
            for sid in sids:
                if sid in source_at:
                    linked_places.setdefault(sid, set()).add(place_at[lid])
        for sid, entry in source_at.items():
            if linked_people.get(sid):
                entry['p'] = sorted(linked_people[sid])
            if linked_places.get(sid):
                entry['l'] = sorted(linked_places[sid])

    def build_people_index(self) -> None:
        """`people.html`, the way in to the people on the site (TOOLING §12,
        "Indexes"). Nobody is listed until the visitor types a name in its
        box (searched in the browser over `data/search-data.js`, 50 at a
        time) or opens a family name: an A to Z row, then every family name
        with a page and how many people the site shows under it, each
        linking its surname page. With JavaScript off the family names are
        plain links. A shared build says once that living people are not
        listed, and no number anywhere counts who was left out."""
        self._page_label = 'people.html'
        entries = self._search_entries()['people']
        groups = sorted(self._surname_groups(),
                        key=lambda g: (fold_accents(g['display']).lower(), g['slug']))
        by_letter: dict[str, list[dict]] = {}
        for g in groups:
            first = fold_accents(g['display'])[:1].upper()
            letter = first if 'A' <= first <= 'Z' else '#'
            by_letter.setdefault(letter, []).append({
                'display': g['display'], 'count': len(g['pids']),
                'href': f'surnames/{g["slug"]}.html'})
        alphabet = [chr(c) for c in range(ord('A'), ord('Z') + 1)] + (['#'] if '#' in by_letter else [])
        letters = [{'letter': ch, 'key': 'other' if ch == '#' else ch.lower(),
                    'present': ch in by_letter} for ch in alphabet]
        def row(e: dict) -> dict:
            return {'name': e.get('full') or e['name'], 'href': e['href'], 'years': e['years']}

        # With no family-name pages (switched off, or no surnames) the page
        # lists everyone, so nobody is out of reach with JavaScript off.
        # Otherwise the people on no surname page (one name only, "Cher",
        # or a family name kept private) get a short list of their own.
        everyone, no_surname = [], []
        if not groups:
            everyone = [row(e) for e in entries]
        else:
            on_a_page = {pid for g in groups for pid in g['pids']}
            no_surname = [row(e) for e in entries if _href_id(e['href']) not in on_a_page]
        self._write_page(self.out_dir / 'people.html', 'people.html', {
            'root_prefix': '.', 'linked': self.linked, 'show_search': self.show_search,
            'count': len(entries), 'letters': letters,
            'groups': [{'letter': ch, 'key': next(x['key'] for x in letters if x['letter'] == ch),
                        'names': by_letter[ch]} for ch in alphabet if ch in by_letter],
            'everyone': everyone, 'no_surname': no_surname, 'nav_current': 'people'})

    def build_sources_index(self) -> None:
        """`sources.html` and `data/sources-data.js` (TOOLING §12,
        "Indexes"): every record the search box may find, filtered by type
        and decade, narrowed by person and place with a picker, sorted four
        ways and shown 50 at a time in the browser. The page itself holds
        the first 50, oldest first under decade headings, so it is useful
        with JavaScript off and quick to open however many records there
        are. The list file is the search box's record list too."""
        self._page_label = 'sources.html'
        entries = self._search_entries()
        sources = entries['sources']
        for e in sources:
            # The claims its page shows, on each record card.
            count = self._source_claim_counts.get(_href_id(e['href']))
            if count:
                e['n'] = count
        shipped = sources
        if not self.show_search:
            # Without the name list, positions into it mean nothing.
            shipped = [{k: v for k, v in e.items() if k not in ('p', 'l')} for e in sources]
        self._write_data_js('sources-data.js', 'FHA_SOURCES', {'v': 1, 'sources': shipped},
                            'the Sources page cannot filter and the search box finds no records')
        ordered = sorted(sources, key=lambda e: (int(e['year']) if e['year'] else 9999,
                                                 _index_plain(e['title'])))
        decade_counts: dict[str, int] = {}
        for e in ordered:
            label = f'{e["d"]}s' if 'd' in e else 'Undated'
            decade_counts[label] = decade_counts.get(label, 0) + 1
        people = entries['people']
        rows, last = [], None
        for e in ordered[:_INDEX_PAGE_SIZE]:
            label = f'{e["d"]}s' if 'd' in e else 'Undated'
            if label != last:
                rows.append({'group': label, 'count': decade_counts[label]})
                last = label
            rows.append({'title': e['title'], 'href': e['href'], 'year': e['year'],
                         'line': _source_card_line(e, people)})
        types: dict[str, int] = {}
        for e in sources:
            types[e['type']] = types.get(e['type'], 0) + 1
        decades = sorted({e['d'] for e in sources if 'd' in e})
        self._write_page(self.out_dir / 'sources.html', 'sources.html', {
            'root_prefix': '.', 'linked': self.linked, 'show_search': self.show_search,
            'rows': rows, 'total': len(sources),
            'count_text': _index_count_text(min(len(sources), _INDEX_PAGE_SIZE), len(sources),
                                            ('record', 'records')),
            'more': len(sources) > _INDEX_PAGE_SIZE,
            'types': [{'label': t, 'count': types[t]} for t in sorted(types, key=_index_plain)],
            'decades': [{'value': str(d), 'label': f'{d}s'} for d in decades]
                       + ([{'value': 'undated', 'label': 'Undated'}]
                          if any('d' not in e for e in sources) else []),
            'nav_current': 'sources'})

    def build_events_index(self) -> None:
        """`events.html` (TOOLING §12, "Indexes"): every event the shared
        reader shows (`event_views`), as a dated list with its kind, place
        and how many people it names, oldest first, filtered by kind and
        decade in the browser. Built only when there is an event to list;
        a withheld event is not counted anywhere."""
        self._page_label = 'events.html'
        if not self.event_views:
            return
        page_dir = self.out_dir
        rows = []
        for eid, view in self.event_views.items():
            date, _lo, _hi = self._event_date(view)
            year = _search_year(date)
            place = self._event_place_html(view, page_dir)
            people = len(view.people)
            kind = (view.kind or '').strip()
            bits = [kind[:1].upper() + kind[1:]] if kind else []
            if people:
                bits.append(f'{people} {"person" if people == 1 else "people"}')
            rows.append({
                'sort': (int(year) if year else 9999, _index_plain(view.title), eid),
                'year': year, 'decade': str(int(year) // 10 * 10) if year else 'undated',
                'kind': kind.lower(), 'title_html': self._markup(self._event_link(eid, page_dir)),
                'text': f'{view.title} {kind} {html.unescape(re.sub("<[^>]+>", "", place))}',
                'place_html': self._markup(place), 'line': ', '.join(bits)})
        rows.sort(key=lambda r: r['sort'])
        kinds = sorted({r['kind'] for r in rows if r['kind']})
        decades = sorted({r['decade'] for r in rows if r['decade'] != 'undated'})
        self._write_page(self.out_dir / 'events.html', 'events.html', {
            'root_prefix': '.', 'linked': self.linked, 'rows': rows,
            'count_text': _index_count_text(len(rows), len(rows), ('event', 'events')),
            'kinds': [{'value': k, 'label': k[:1].upper() + k[1:]} for k in kinds],
            'decades': [{'value': d, 'label': f'{d}s'} for d in decades]
                       + ([{'value': 'undated', 'label': 'Undated'}]
                          if any(r['decade'] == 'undated' for r in rows) else []),
            'nav_current': 'events'})

    def _place_parent(self, lid: str) -> str | None:
        """The place a place sits `within:` that has a page here, walking past
        any that has none (a private address), or None."""
        seen: set[str] = set()
        within = self.place_meta[lid]['within']
        while within:
            w = normalize_id(str(within))
            if w in seen or w not in self.place_meta:
                return None
            seen.add(w)
            if w in self.place_pages:
                return w
            within = self.place_meta[w]['within']
        return None

    def _place_tree(self) -> list[dict]:
        """The Places index as a tree, largest place first: country, state,
        county, town, address.

        A place registered `within:` another sits under it. Any other place
        sits under the larger places its `hierarchy:` names ("Fairview,
        Breton County, Kansas, USA" goes under USA, then Kansas, then Breton
        County); one of those that is itself a registered place is that
        place's node, else it is a heading with no page. Each node counts
        the people and records the pages under it list (`_place_tally`, the
        place pages' own lists), each person and record once, and only
        people and records the indexes show. A place with no page on this
        build is never a node, and a heading is made only from the
        `hierarchy:` of a place that has one."""
        entries = self._search_entries()
        shown_people = {_href_id(e['href']) for e in entries['people']}
        shown_sources = {_href_id(e['href']) for e in entries['sources']}

        def fold(text: str) -> str:
            return fold_accents(str(text)).lower().strip()

        pages = sorted(self.place_pages)
        text_path: dict[str, tuple[str, ...]] = {}
        parent_of: dict[str, str | None] = {}
        for lid in pages:
            parent_of[lid] = self._place_parent(lid)
            if parent_of[lid] is not None:
                continue
            row = self.place_meta[lid]
            parts = [p.strip() for p in str(row['hierarchy'] or '').split(',') if p.strip()]
            name = str(row['name'] or '')
            if parts and fold(parts[0]) == fold(name):
                parts = parts[1:]
            # A part whose whole path is a place this build holds back
            # never becomes a heading (SPEC 15: no private address on the
            # shared site). Matched by path, never by name alone: a public
            # town that shares a private farmhouse's name keeps its heading.
            largest_first = list(reversed(parts))
            if not self.linked:
                kept = []
                for i in range(len(largest_first)):
                    prefix = tuple(fold(x) for x in largest_first[:i + 1])
                    at = self.shared_place_names.at_full_path().get(prefix, set())
                    if at and not (at & self.place_pages) and at & set(self.place_restrictions):
                        continue
                    kept.append(largest_first[i])
                largest_first = kept
            text_path[lid] = tuple(largest_first)

        # Every place's full path, largest first, whether it hangs by
        # `within:` or by its text, so "Fairview, Kansas, USA" finds the
        # registered Kansas that sits `within:` the registered USA instead
        # of making a second Kansas heading beside it.
        full_path: dict[str, tuple[str, ...]] = {}

        def path_of(lid: str, seen: frozenset = frozenset()) -> tuple[str, ...]:
            if lid in full_path:
                return full_path[lid]
            name = str(self.place_meta[lid]['name'] or '')
            parent = parent_of.get(lid)
            if parent is not None and parent not in seen:
                path = path_of(parent, seen | {lid}) + (name,)
            else:
                path = text_path.get(lid, ()) + (name,)
            full_path[lid] = path
            return path

        registered_at: dict[tuple[str, ...], str] = {}
        for lid in pages:
            registered_at.setdefault(tuple(fold(x) for x in path_of(lid)), lid)

        nodes: dict[tuple, dict] = {}
        child_keys: dict[tuple, list[tuple]] = {}
        roots: list[tuple] = []

        def node(key: tuple, name: str, href: str | None) -> dict:
            if key not in nodes:
                nodes[key] = {'name': name, 'href': href, 'people': set(), 'sources': set()}
            return nodes[key]

        def attach(parent: tuple | None, key: tuple) -> None:
            siblings = child_keys.setdefault(parent, []) if parent is not None else roots
            if key not in siblings:
                siblings.append(key)

        for lid in pages:
            key = ('l', lid)
            pids, sids = self._place_tally.get(lid, (set(), set()))
            n = node(key, str(self.place_meta[lid]['name'] or fmt_id_display(lid)),
                     f'places/{_page_filename(lid)}')
            n['people'] |= pids & shown_people
            n['sources'] |= sids & shown_sources
            if parent_of[lid] is not None:
                attach(('l', parent_of[lid]), key)
                continue
            parent = None
            path = text_path[lid]
            for i in range(1, len(path) + 1):
                folded = tuple(fold(x) for x in path[:i])
                reg = registered_at.get(folded)
                if reg is not None and reg != lid:
                    parent = ('l', reg)    # that place attaches itself, by its own path
                    continue
                tkey = ('t', folded)
                node(tkey, path[i - 1], None)
                attach(parent, tkey)
                parent = tkey
            attach(parent, key)

        def build(key: tuple, seen: set) -> dict:
            seen.add(key)
            n = nodes[key]
            kids = [build(k, seen) for k in child_keys.get(key, []) if k not in seen]
            kids.sort(key=lambda c: (_index_plain(c['name']), c['href'] or ''))
            people, sources = set(n['people']), set(n['sources'])
            for c in kids:
                people |= c['_people']
                sources |= c['_sources']
            return {'name': n['name'], 'href': n['href'], 'children': kids,
                    'people': len(people), 'sources': len(sources),
                    '_people': people, '_sources': sources}

        seen: set = set()
        tree = [build(k, seen) for k in roots]
        # A `within:` loop leaves its places unreached from any root: list
        # them at the top rather than lose them.
        tree += [build(('l', lid), seen) for lid in pages if ('l', lid) not in seen]
        tree.sort(key=lambda c: (_index_plain(c['name']), c['href'] or ''))
        return tree

    def build_places_index(self) -> None:
        """`places.html` (TOOLING §12, "Indexes"): every place with a page,
        as a tree from country down to address (`_place_tree`), each with
        how many people and records are tied to it, a box that finds a
        place by name, and a sort by name or by number of people. The map
        (`map.html`) is the map view; places with no position are listed
        under it there."""
        self._page_label = 'places.html'
        tree = self._place_tree()

        def strip(nodes: list[dict]) -> int:
            total = 0
            for n in nodes:
                n.pop('_people', None)
                n.pop('_sources', None)
                total += (1 if n['href'] else 0) + strip(n['children'])   # headings are not places
            return total

        total = strip(tree)
        self._write_page(self.out_dir / 'places.html', 'places.html', {
            'root_prefix': '.', 'linked': self.linked, 'tree': tree,
            'count_text': _index_count_text(total, total, ('place', 'places')),
            'has_map': self._map_data() is not None, 'nav_current': 'places'})

    # - the statistics page (`site: statistics: true`) -

    def _stats_eligible(self) -> set[str]:
        """Who the statistics may count: people who have a page here and are
        known to be dead. Living and unknown people are left out in every
        build, the local preview and workbench included (statistics about the
        living are not worth the risk), and so is anyone restricted or
        by-request."""
        # Every record merged into a person speaks for them too: a duplicate
        # marked living or by-request keeps the survivor out, as it does on
        # the shared site.
        merged_in: dict[str, list] = {}
        if self.linked:
            for row in self.person_meta.values():
                if row['merged_into']:
                    survivor = merge_survivor(self._merge_chain(row))
                    if survivor is not None:
                        merged_in.setdefault(survivor['id'], []).append(row)
        out: set[str] = set()
        for pid in self.person_pages:
            meta = self.person_meta.get(pid)
            # The workbench keeps a merged duplicate's page so it can be
            # edited; counting it too would count one life twice.
            if meta is None or meta['merged_into']:
                continue
            if pid in self.restricted_persons:
                continue
            records = [meta] + merged_in.get(pid, [])
            if any((r['living'] or 'unknown').strip().lower() != 'false' for r in records):
                continue
            if self.linked and any(self._stats_marker_withholds(r) for r in records):
                continue
            out.add(pid)
        return out

    def _stats_marker_withholds(self, row) -> bool:
        """The local preview skips the restriction scan, but a counted number
        is shared with whoever is shown the preview: read the record's own
        marker here, and treat an unreadable file as restricted."""
        if not row['path']:
            return False
        marker, trouble = read_restriction_marker(self.archive_root / row['path'])
        return trouble is not None or _is_restricted_value(marker)

    def _marriage_pick(self, pid: str) -> int | None:
        """The year of a person's first marriage, from their own accepted
        marriage claims, through the same filters as `_person_summary` (no
        negated claim, nobody else's marriage, no restricted claim or source,
        nothing withheld). None when no marriage date is known to within a
        couple of years, including when the earliest marriage shown is dated
        too loosely to say (a `184X` wedding and an 1860 remarriage give no
        age, not the age at the second wedding)."""
        living_filter = '' if self.linked else _NO_REDACTED_PERSON_SQL
        dates: list[tuple[str, str]] = []
        for r in self.conn.execute(
            "SELECT c.id, c.type, c.date_edtf, c.source_id FROM claims c "
            "JOIN claim_persons cp ON c.id = cp.claim_id "
            "WHERE cp.person_id = ? AND c.type = 'marriage' AND c.status = 'accepted' "
            f"AND COALESCE(c.negated, 0) = 0 {living_filter} ORDER BY c.id", (pid,)):
            if not self._claim_is_own_vital(pid, r['id'], 'marriage'):
                continue
            if not self.linked and normalize_id(str(r['id'])) in self.restricted_claims:
                continue
            if not self.linked and self._source_hard_restricted(r['source_id']):
                continue
            if self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD:
                continue
            if not r['date_edtf']:
                continue
            try:
                lo, hi = edtf_bounds_strict(str(r['date_edtf']))
            except (ValueError, TypeError):
                return None     # an unreadable date might be the first one
            dates.append((lo, hi, _stat_year(r['date_edtf'])))
        precise = [d for d in dates if d[2] is not None]
        if not precise:
            return None
        first_lo, _first_hi, first_year = min(precise)
        # A loosely dated marriage stops the count only when it must have
        # come first (its whole range ends before the dated one begins). A
        # census "married before 1850" beside an 1840 register entry may be
        # the same wedding, and leaves the 1840 standing.
        if any(hi < first_lo for _lo, hi, year in dates if year is None):
            return None
        return first_year

    def _stats_seed_behind(self, seed: str) -> bool:
        """Whether the generation table may start behind a starting person
        it does not count: a living adult the home tree draws as a "Private"
        card (owner decisions D16 and D20), never a restricted or by-request
        one. The local preview reads the markers itself."""
        meta = self.person_meta.get(seed)
        if meta is None or meta['merged_into']:
            return False
        if not self.linked:
            return self._tree_card_kind(seed) == 'private'
        chain = [r for r in self.person_meta.values()
                 if r['id'] == seed or (r['merged_into'] and
                                        (merge_survivor(self._merge_chain(r)) or {'id': None})['id'] == seed)]
        return not any(self._stats_marker_withholds(r) for r in chain)

    def _stats_parents(self, pid: str, eligible: set[str]) -> set[str]:
        """The counted people recorded as this person's genetic parents,
        through edges a shared page would show. A parent the statistics do not
        count is simply absent, never a gap a visitor could read."""
        found: set[str] = set()
        for r in self.conn.execute(
            "SELECT r.other_id, r.claim_id, c.subtype, c.source_id, c.status "
            "FROM relationships r LEFT JOIN claims c ON c.id = r.claim_id "
            "WHERE r.person_id = ? AND r.rel = 'parent' ORDER BY r.other_id, r.claim_id", (pid,)):
            other = r['other_id']
            if other not in eligible or other in found:
                continue
            if not is_genetic_parent_subtype((r['subtype'] or '').strip().lower() or None):
                continue
            if not self.linked and not self._claim_row_is_publishable(
                    r['claim_id'], r['source_id'], r['status']):
                continue
            found.add(other)
        return found

    @staticmethod
    def _stat_name_rows(counter: dict[str, dict[str, int]], limit: int = 10) -> list[dict]:
        """The commonest names, folded so `Müller` and `Muller` count together,
        shown under the spelling used most (ties: alphabetical)."""
        rows = []
        for spellings in counter.values():
            shown = sorted(spellings, key=lambda n: (-spellings[n], n))[0]
            rows.append({'name': shown, 'count': sum(spellings.values())})
        rows.sort(key=lambda r: (-r['count'], r['name'].lower(), r['name']))
        return rows[:limit]

    @staticmethod
    def _stat_generation_label(gen: int) -> str:
        if gen == 0:
            return 'Starting person'
        if gen == 1:
            return 'Parents'
        if gen == 2:
            return 'Grandparents'
        if gen == 3:
            return 'Great-grandparents'
        n = gen - 2
        suffix = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
        return f'{n}{suffix} great-grandparents'

    def _age_at_death(self, pid: str, born: dict[str, int]) -> int | None:
        if pid not in born:
            return None
        dy = _stat_year(self._vitals_cached(pid).get('death'))
        if dy is None or not 0 <= dy - born[pid] <= 120:
            return None
        return dy - born[pid]

    def _statistics_context(self) -> dict:
        """Everything the statistics page prints, worked out from counted
        people only (`_stats_eligible`) and dates known to within a couple of
        years."""
        eligible = self._stats_eligible()
        pids = sorted(eligible)
        born: dict[str, int] = {}
        lifespans: list[tuple[str, int, int]] = []    # (sex, born year, age at death)
        wedded: list[tuple[str, int, int]] = []       # (sex, born year, age at first marriage)
        no_sex = 0
        for pid in pids:
            vitals = self._vitals_cached(pid)
            by = _stat_year(vitals.get('birth'))
            sex = (self.person_meta[pid]['sex'] or '').strip().upper()
            if by is None:
                continue
            born[pid] = by
            age = self._age_at_death(pid, born)
            if age is not None:
                lifespans.append((sex, by, age))
            my = self._marriage_pick(pid)
            if my is not None and 0 <= my - by <= 100:
                if sex in ('F', 'M'):
                    wedded.append((sex, by, my - by))
                else:
                    no_sex += 1

        def by_century(items: list[tuple[str, int, int]], sexes: tuple[str, ...]) -> list[dict]:
            groups: dict[str, list[int]] = {}
            for sex, year, value in items:
                if not sexes or sex in sexes:
                    groups.setdefault(_stat_century(year), []).append(value)
            return [{'label': f'Born in the {century}', 'short': century,
                     'value': _stat_median(groups[century]), 'count': len(groups[century])}
                    for century in sorted(groups)]

        # Children per family: a couple of two counted people with at least one
        # counted genetic child; a child belongs to the couple only when
        # exactly two counted people are their genetic parents.
        families: dict[tuple[str, str], int] = {}
        for pid in pids:
            parents = sorted(self._stats_parents(pid, eligible))
            if len(parents) == 2:
                key = (parents[0], parents[1])
                families[key] = families.get(key, 0) + 1
        sizes: dict[int, int] = {}
        for n_children in families.values():
            k = min(n_children, 11)
            sizes[k] = sizes.get(k, 0) + 1
        child_rows = [{'label': ('11 or more' if k == 11 else str(k)), 'count': sizes[k]}
                      for k in sorted(sizes)]

        # Common names.
        given: dict[str, dict[str, dict[str, int]]] = {'F': {}, 'M': {}}
        surnames: dict[str, dict[str, int]] = {}
        for pid in pids:
            meta = self.person_meta[pid]
            name = (meta['name'] or '').strip()
            if not name or is_placeholder_name(name):
                continue
            sex = (meta['sex'] or '').strip().upper()
            first = bracket_given_name(name)
            if first and ' ' not in first and sex in given:
                spell = given[sex].setdefault(fold_accents(first).lower(), {})
                spell[first] = spell.get(first, 0) + 1
            surname = person_surname(name, meta['surname']) or ''
            if surname:
                spell = surnames.setdefault(fold_accents(surname).lower(), {})
                spell[surname] = spell.get(surname, 0) + 1

        # Generation by generation: the direct line of the home person (or the
        # root person), through counted people only. The walk stops at anyone
        # the statistics do not count, so nothing hides behind a gap.
        generations: list[dict] = []
        site_cfg = self.fha_config.get('site') if isinstance(self.fha_config.get('site'), dict) else {}
        seed = normalize_id(str(site_cfg.get('home_person') or ''))
        if seed not in self.person_meta:
            seed = normalize_id(str(self.fha_config.get('root_person', '')))
        levels: list[list[str]] = []
        if seed in eligible:
            levels = [[seed]]
        elif self._stats_seed_behind(seed):
            # The usual starting person is the living owner: he is not
            # counted, but his parents and their line are, as on the home
            # page's tree. His own row is left off.
            levels = [[], sorted(self._stats_parents(seed, eligible))]
            if not levels[1]:
                levels = []
        if levels:
            # Each entry is one place in the tree with the line that led to
            # it, so a cousin marriage counts the shared ancestor in every
            # generation he fills, and a record that loops back stops.
            frontier = [(pid, (pid,)) for pid in levels[-1]]
            while len(levels) < 16 and frontier:
                nxt: list[tuple[str, tuple]] = []
                for pid, path in frontier:
                    for parent in sorted(self._stats_parents(pid, eligible)):
                        if parent not in path:
                            nxt.append((parent, path + (parent,)))
                if not nxt:
                    break
                levels.append(sorted({p for p, _ in nxt}))
                frontier = nxt
            for gen, members in enumerate(levels):
                if gen == 0 and not members:
                    continue
                ages = [a for a in (self._age_at_death(p, born) for p in members) if a is not None]
                generations.append({
                    'label': self._stat_generation_label(gen),
                    'known': f'{len(members)} of {2 ** gen}',
                    'born': _stat_median([born[p] for p in members if p in born]),
                    'age': _stat_median(ages)})

        return {
            'lived': by_century(lifespans, ()),
            'married_women': by_century(wedded, ('F',)),
            'married_men': by_century(wedded, ('M',)),
            'no_sex': no_sex,
            'children': child_rows,
            'women': self._stat_name_rows(given['F']),
            'men': self._stat_name_rows(given['M']),
            'surnames': self._stat_name_rows(surnames),
            'generations': generations,
        }

    def build_statistics_page(self) -> None:
        """`statistics.html`: how long the family lived, how old they were at
        their first marriage, how many children they had, the commonest
        names, and the direct line generation by generation. Written only
        when fha.yaml says `site: statistics: true`."""
        self._page_label = 'statistics.html'
        ctx = self._statistics_context()

        def table(rows: list[dict]) -> list[dict]:
            return [{'label': r['label'], 'count': r['count'],
                     'text': None if r['value'] is None else f"{r['value']} years"}
                    for r in rows]

        def chart(rows: list[dict], title: str) -> str:
            shown = [(r['short'], r['value']) for r in rows if r['value'] is not None]
            if not shown:
                return ''
            return self._markup(_stats_bar_svg(shown, max(v for _, v in shown), title, ' years'))

        kids = ctx['children']
        enough_kids = sum(r['count'] for r in kids) >= _STATS_MIN_PEOPLE
        kids_svg = ''
        if enough_kids:
            kids_svg = self._markup(_stats_bar_svg(
                [(r['label'], r['count']) for r in kids], max(r['count'] for r in kids),
                'Number of families, by how many children they had'))
        self._write_page(self.out_dir / 'statistics.html', 'statistics.html', {
            'lived': table(ctx['lived']),
            'lived_svg': chart(ctx['lived'], 'Median age at death, by century of birth'),
            'women': table(ctx['married_women']),
            'women_svg': chart(ctx['married_women'],
                               'Median age at first marriage, women, by century of birth'),
            'men': table(ctx['married_men']),
            'men_svg': chart(ctx['married_men'],
                             'Median age at first marriage, men, by century of birth'),
            'no_sex': ctx['no_sex'],
            'children': kids, 'children_svg': kids_svg, 'enough_children': enough_kids,
            'women_names': ctx['women'], 'men_names': ctx['men'],
            'surnames': ctx['surnames'], 'generations': ctx['generations'],
            'root_prefix': '.',
        })

    # - surname pages (site.surname_pages) -

    def _surname_people(self) -> list[tuple[str, str]]:
        """The people a surname page may list, as `(person id, surname as
        written)`, sorted by id.

        A relative reading the shared site must not learn that a name is
        carried by someone living, so the list is exactly the people the site
        gives a page, held to the same two gates the search file uses: the
        site's own (`_person_is_redacted`) and the shared export reader
        (`person_withheld`). A surname only withheld people carry is absent
        from this list, which is why it gets no page, no index line and no
        link anywhere. The linked preview and the workbench list everyone with
        a page."""
        shared = not self.linked
        privacy = export_privacy(self.conn, self.archive_root) if shared else None
        carried = living_carried_to_survivors(self.conn) if shared else {}
        found: list[tuple[str, str]] = []
        for pid in sorted(self.person_pages):
            row = self.person_meta[pid]
            if row['merged_into']:
                continue
            if shared and (self._person_is_redacted(row)
                           or person_withheld(self.conn, row, privacy, self.person_meta.get,
                                              carried=carried)):
                continue
            surname = (row['surname'] or '').strip()
            if not surname or surname.lower() == 'unknown':
                continue
            if surname.startswith('{'):
                # `surname: {value: ..., restricted: true}` is not a form the
                # SPEC gives `surname:`; the index holds it as text, and
                # printing that would show the hidden name. Leave it off.
                continue
            if shared and same_name_key(surname) in self.restricted_names.get(pid, ()):
                continue   # he marked this name private in another name field
            found.append((pid, surname))
        return found

    def _surname_groups(self) -> list[dict]:
        """One group per family name (TOOLING §12, "Surname pages"), worked
        out once per build: `{'slug', 'display', 'pids', 'spellings', 'also',
        'note'}`, sorted by folded name.

        Spellings that differ only by accent or case share a group (Müller,
        Muller). A Polish feminine form (Kowalska) or a Czech one (Nováková)
        joins the masculine form only when that form is also among the people
        listed, so a family with only Kowalskas is not renamed Kowalski.
        `notes/surnames/{slug}.md` with `also: [Kowalsky]` folds more spellings
        in. Empty when the switch is off."""
        if self._surname_cache is not None:
            return self._surname_cache
        groups: list[dict] = []
        if self.show_surnames:
            groups = self._build_surname_groups()
        self._surname_cache = groups
        return groups

    def _build_surname_groups(self) -> list[dict]:
        people = self._surname_people()
        keys = {fold_accents(s).lower() for _pid, s in people}

        def home_key(key: str) -> str:
            for fem, masc in _SURNAME_FEMININE_ENDINGS:
                if key.endswith(fem) and len(key) > len(fem):
                    target = key[:-len(fem)] + masc
                    if target in keys and target != key:
                        return target
            return key

        by_key: dict[str, dict] = {}
        for pid, surname in people:
            key = fold_accents(surname).lower()
            home = home_key(key)
            grp = by_key.setdefault(home, {'home': home, 'keys': set(), 'pids': [],
                                           'spellings': {}, 'own': {}, 'by_key': {}})
            grp['keys'].add(key)
            grp['pids'].append(pid)
            grp['by_key'].setdefault(key, []).append((pid, surname))
            grp['spellings'][surname] = grp['spellings'].get(surname, 0) + 1
            if key == home_key(key):
                grp['own'][surname] = grp['own'].get(surname, 0) + 1

        def display_of(grp: dict) -> str:
            pool = grp['own'] or grp['spellings']
            return sorted(pool, key=lambda sp: (-pool[sp], sp))[0]

        def assign_slugs(groups: list[dict]) -> None:
            used: dict[str, int] = {}
            for grp in groups:
                slug = _surname_slug(grp['display'])
                used[slug] = used.get(slug, 0) + 1
                grp['slug'] = slug if used[slug] == 1 else f'{slug}-{used[slug]}'

        ordered = [by_key[k] for k in sorted(by_key)]
        for grp in ordered:
            grp['display'] = display_of(grp)
        assign_slugs(ordered)
        by_slug = {grp['slug']: grp for grp in ordered}

        # `also:` lists in the human's notes fold more spellings into a page.
        # Each listed spelling moves on its own (its people, not the whole
        # page it sat on), and only onto a page still there under its own
        # name, so two notes never chain one family into another.
        owner = {k: grp for grp in ordered for k in grp['keys']}
        claimed: dict[str, str] = {}
        notes_dir = self.archive_root / 'notes' / 'surnames'
        note_files = sorted(notes_dir.glob('*.md')) if notes_dir.is_dir() else []
        for path in note_files:
            target = by_slug.get(path.stem.lower())
            if target is None or target['home'] in claimed:
                continue   # no page of its own (any more) for this note to gather onto
            try:
                meta = read_record(path, on_decode_error=_ignore_decode_error)['meta'] or {}
            except Exception:   # noqa: BLE001 (an unreadable note adds no spellings)
                continue
            also = meta.get('also')
            for spelling in ([also] if isinstance(also, str) else also if isinstance(also, list) else []):
                key = fold_accents(str(spelling)).lower().strip()
                other = owner.get(key)
                if other is None or other is target:
                    continue
                if key in claimed and claimed[key] != path.name:
                    self.messages.append(
                        f'WARNING: {path.name} and {claimed[key]} both list {spelling!r} under '
                        f'also:; it stays on the page of {claimed[key]}.')
                    continue
                # The page's own spelling takes the feminine forms joined to
                # it along (Kowalski brings Kowalska); a joined form moves alone.
                moving_keys = sorted(other['keys']) if key == other['home'] else [key]
                moving = []
                for k in moving_keys:
                    claimed.setdefault(k, path.name)
                    owner[k] = target
                    other['keys'].discard(k)
                    target['keys'].add(k)
                    batch = other['by_key'].pop(k, [])
                    target['by_key'].setdefault(k, []).extend(batch)
                    moving += batch
                for pid, surname in moving:
                    other['pids'].remove(pid)
                    target['pids'].append(pid)
                    for pool in ('spellings', 'own'):
                        if surname in other[pool]:
                            other[pool][surname] -= 1
                            if not other[pool][surname]:
                                del other[pool][surname]
                    target['spellings'][surname] = target['spellings'].get(surname, 0) + 1
        ordered = [g for g in ordered if g['pids']]

        for grp in ordered:
            grp['display'] = display_of(grp)
        assign_slugs(ordered)
        for grp in ordered:
            grp['pids'] = sorted(set(grp['pids']))
            others = sorted((sp for sp in grp['spellings'] if sp != grp['display']),
                            key=lambda sp: (fold_accents(sp).lower(), sp))
            grp['also'] = others
        return ordered

    def _surname_places(self, pids: list[str]) -> list[tuple[str, int]]:
        """The registered places the group's people are most often found in
        (up to five), each person counted once per place, from accepted claims
        the site may show whose place has a page."""
        seen: dict[str, set[str]] = {}
        for pid in pids:
            for r in self.conn.execute(
                    'SELECT c.id, c.source_id, c.status, c.place_id FROM claims c '
                    'JOIN claim_persons cp ON cp.claim_id = c.id '
                    "WHERE cp.person_id = ? AND c.status = 'accepted' "
                    "AND COALESCE(c.negated, 0) = 0 AND c.place_id IS NOT NULL "
                    "AND c.place_id != '' ORDER BY c.id", (pid,)):
                lid = normalize_id(str(r['place_id']))
                if lid not in self.place_pages:
                    continue
                if not self._claim_row_is_publishable(r['id'], r['source_id'], r['status']):
                    continue
                if self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD:
                    continue
                seen.setdefault(lid, set()).add(pid)
        ranked = sorted(seen, key=lambda lid: (-len(seen[lid]),
                                               (self.place_names.get(lid) or '').lower(), lid))
        return [(lid, len(seen[lid])) for lid in ranked[:5]]

    def _surname_birthplace(self, pid: str) -> str:
        """Where a person was born, as the site shows it, or ''."""
        for r in sorted(self.conn.execute(
                'SELECT c.id, c.type, c.date_edtf, c.date_min, c.date_max, c.confidence, '
                'c.source_id, c.status, c.place_id, c.place_text FROM claims c '
                'JOIN claim_persons cp ON cp.claim_id = c.id '
                "WHERE cp.person_id = ? AND c.type = 'birth' AND c.status = 'accepted' "
                'AND COALESCE(c.negated, 0) = 0 ORDER BY c.id', (pid,)).fetchall(),
                key=vital_pick_key):
            if not self._claim_is_own_vital(pid, r['id'], r['type']):
                continue
            if not self._claim_row_is_publishable(r['id'], r['source_id'], r['status']):
                continue
            if self._claim_verdicts.get(r['id']) == CLAIM_WITHHELD:
                continue
            # A private address reads as its public town (`_place_label`).
            label = self._place_label(r['place_text'], normalize_id(str(r['place_id'] or '')))
            if label:
                return label
        return ''

    def _surname_records(self, pids: list[str], page_dir: Path) -> tuple[list[dict], int]:
        """The records that mention the group's people: published sources
        cited by an accepted claim the site may show, grouped by kind, the
        ones naming most of the family first. At most 30; the second number
        is how many more there were."""
        counts: dict[str, set[str]] = {}
        for pid in pids:
            for r in self.conn.execute(
                    'SELECT c.id, c.source_id, c.status FROM claims c '
                    'JOIN claim_persons cp ON cp.claim_id = c.id '
                    "WHERE cp.person_id = ? AND c.status = 'accepted' ORDER BY c.id", (pid,)):
                sid = normalize_id(str(r['source_id'] or ''))
                if sid not in self.source_pages:
                    continue
                if not self.linked and sid in self._sources_naming_living:
                    continue
                if not self._claim_row_is_publishable(r['id'], r['source_id'], r['status']):
                    continue
                counts.setdefault(sid, set()).add(pid)
        ranked = sorted(counts, key=lambda sid: (-len(counts[sid]),
                                                 (self.source_meta[sid]['title'] or '').lower(), sid))
        shown, extra = ranked[:30], max(0, len(ranked) - 30)
        by_type: dict[str, list[str]] = {}
        for sid in shown:
            label = str(self.source_meta[sid]['source_type'] or 'other').replace('-', ' ')
            by_type.setdefault(label.capitalize(), []).append(sid)
        rows = [{'label': label, 'entries': [self._markup(self._source_link(sid, page_dir))
                                           for sid in by_type[label]]}
                for label in sorted(by_type)]
        return rows, extra

    def _surname_note(self, slug: str, page_dir: Path):
        """The human's own words about the name (`notes/surnames/{slug}.md`),
        read the way `notes/home.md` is: the private fence and unaccepted AI
        drafts come out of a shared build, and a damaged draft marker
        withholds the whole note."""
        self._page_label = f'surnames/{slug}.html'
        path = self.archive_root / 'notes' / 'surnames' / f'{slug}.md'
        if not path.is_file():
            return None
        render = lambda tok, disp=None: self.render_token(tok, page_dir, disp)  # noqa: E731
        embed = lambda t, c: self._render_embed(t, c, page_dir)  # noqa: E731
        try:
            body = (read_record(path, on_decode_error=_raise_friendly_decode_error)
                    .get('body') or '').strip()
            body, problem = withhold_private_and_drafts(body, drop_private=not self.linked)
            if problem is not None:
                self.messages.append(
                    f'WARNING: a draft marker in notes/surnames/{slug}.md is damaged ({problem}); '
                    'the notes on that surname page are withheld until it is fixed.')
                return None
            if body.strip():
                return self._markup(_prose_to_html(body, render, embed,
                                                   drop_private=not self.linked, keep_event=self._event_public))
        except Exception as e:  # noqa: BLE001 - a bad note must not stop the page
            self.messages.append(
                f'WARNING: notes/surnames/{slug}.md could not be read ({e}); its page has no notes.')
        return None

    def build_surname_pages(self) -> None:
        """Write `surnames/{slug}.html` for every family name the build shows
        a person for (TOOLING §12); the People index (`people.html`) is the
        way to them. Each lists its people in birth order, each with the
        name as the family knew her ("Edith Louise (Hartley) Bradford") and
        how she is related to the home person, 50 at a time in the browser.
        Nothing is written when no name qualifies: an empty page would
        reveal that a name exists only because someone hidden carries it.
        `_reset_targets` clears the folder on every rebuild."""
        self._page_label = 'surnames/index.html'
        groups = self._surname_groups()
        if not groups:
            return
        page_dir = self.surnames_dir
        self._footnotes = None
        for grp in groups:
            pids = grp['pids']
            vitals = {pid: self._vitals_cached(pid) for pid in pids}
            born = [y for y in (_search_year(v.get('birth')) for v in vitals.values()) if y]
            died = [y for y in (_search_year(v.get('death')) for v in vitals.values()) if y]
            first = min(born) if born else (min(died) if died else '')
            last = max(died) if died else (max(born) if born else '')
            rows = []
            for pid in pids:
                b = _search_year(vitals[pid].get('birth'))
                d = _search_year(vitals[pid].get('death'))
                years = f'{b}-{d}' if b and d else f'b. {b}' if b else f'd. {d}' if d else ''
                name = self.person_meta[pid]['name'] or fmt_id_display(pid)
                full = self._maiden_form(pid, name)
                if full != name and pid in self.person_pages:
                    href = html.escape(_rel_href(self.persons_dir / _page_filename(pid), page_dir),
                                       quote=True)
                    link = f'<a href="{href}">{_escape(full)}</a>'
                else:
                    link = self._person_link(pid, page_dir)
                kin = self._kin_words(pid)
                rows.append({'sort': (b or '9999', name.lower(), pid), 'years': years,
                             'html': self._markup(link),
                             'kin': self._distinguishing_line(pid) if kin else '',
                             'place': self._surname_birthplace(pid)})
            rows.sort(key=lambda r: r['sort'])
            places = [{'html': self._markup(self.render_token(fmt_id_display(lid), page_dir)),
                       'count': n} for lid, n in self._surname_places(pids)]
            records, more_records = self._surname_records(pids, page_dir)
            self._write_page(page_dir / f'{grp["slug"]}.html', 'surname.html', {
                'root_prefix': '..', 'linked': self.linked, 'display': grp['display'],
                'also': grp['also'], 'count': len(pids), 'first': first, 'last': last,
                'places': places, 'prose': self._surname_note(grp['slug'], page_dir),
                'people': rows, 'records': records, 'more_records': more_records})
        # The old list of family names lived here; a bookmark to it now
        # lands on the People page, which lists them.
        self._write_page(page_dir / 'index.html', 'surnames-moved.html', {'root_prefix': '..'})

    def _page_count(self) -> int:
        """How many pages a build writes: one per source, person, place,
        shown event and photo page, plus discoveries.html and index.html, plus search.html when
        search is on, plus graves.html when anyone has a grave to list, plus
        calendar.html when the calendar is on (not in the workbench), plus
        statistics.html when statistics are on, plus questions.html when the
        questions page is on, plus map.html when a place has a pin, plus one
        page per surname and surnames/index.html, plus the indexes (people.html, places.html,
        sources.html, and events.html when an event is shown). `run()` and
        `--dry-run` both report this one number."""
        return (len(self.source_pages) + len(self.person_pages) + len(self.place_pages)
                + len(self.event_views) + len(self._photo_page_groups())
                + 2 + (1 if self.show_search else 0) + (1 if self._graves() else 0)
                + (1 if self._wall_calendar_on() else 0)
                + (1 if self.show_whats_new else 0)
                + (1 if self.show_statistics else 0)
                + (1 if self.show_questions else 0)
                + (1 if self._map_data() else 0)
                # one page per surname and surnames/index.html, which sends
                # an old bookmark on to people.html
                + (len(self._surname_groups()) + 1 if self._surname_groups() else 0)
                # people.html, places.html and sources.html, and events.html
                # when there is an event to list.
                + 3 + (1 if self.event_views else 0))

    def _wall_calendar_on(self) -> bool:
        """Does this build write calendar.html? With `site: calendar` on, yes,
        except in the workbench, which shows the week instead."""
        return bool(self.show_calendar and not self.workbench)

    def _write_page(self, path: Path, template: str, ctx: dict) -> None:
        """Render `template` with shared context and write it. Per-page failures
        are caught and reported so one bad page never aborts the whole build."""
        try:
            self._write_page_now(path, template, ctx)
        finally:
            # The page is done: a hand-placed photo's warning on the next page
            # must never name this one (`_page_label`).
            self._page_label = ''

    def _write_page_now(self, path: Path, template: str, ctx: dict) -> None:
        try:
            tmpl = self.env.get_template(template)
            site_cfg = self.fha_config.get('site') if isinstance(self.fha_config.get('site'), dict) else {}
            full = {
                # Customizable in fha.yaml under `site: archive_name:` (with a legacy
                # top-level `archive_name:` fallback); else the default.
                'site_title': (str(site_cfg.get('archive_name')
                                   or self.fha_config.get('archive_name') or '').strip()
                               or 'Family History Archive'),
                'footer_note': (
                    'Generated by fha site. Living people and restricted material are excluded from this snapshot.'
                    if not self.linked else
                    'Generated by fha site (linked preview - unredacted; do not publish).'
                ),
                # The search box in every page's header (base.html).
                'show_search': self.show_search,
                # The "Map" item in every page's menu, only when map.html is built.
                'has_map': self._map_data() is not None,
                # Nav link to questions.html (base.html): only when this
                # build writes that page, so the link never points nowhere.
                'questions_page_built': self.show_questions,
                # The "Events" link in the header: only when events.html is built.
                'has_events': bool(self.event_views),
            }
            # Workbench chrome (serve only). base.html gates the serve bar, the
            # CSRF meta tag, the workbench assets, and the modal templates on
            # `workbench`; the runtime values it needs (port, per-process CSRF
            # token, review/inbox counts) are supplied by serve as
            # workbench_context. Both stay absent (falsy) in every `fha site`
            # build, so no chrome can leak into a shared snapshot.
            if self.workbench:
                full['workbench'] = True
                # Which vitals get a provisional (unsourced) slot, computed once
                # from _lib.PROVISIONAL_VITAL_FIELDS and handed to workbench.js
                # via a meta tag - the client-side milestone router reads this
                # instead of hardcoding its own birth/death literal, so the two
                # halves of the milestone feature cannot drift apart.
                full['provisional_vital_fields'] = ' '.join(sorted(PROVISIONAL_VITAL_FIELDS))
                full.update(self.workbench_context)
            full.update(ctx)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(tmpl.render(**full), encoding='utf-8')
        except Exception as e:  # noqa: BLE001 - one page's failure must not abort the build
            self.messages.append(f'WARNING: could not generate {path.name} ({e}); skipped.')

    def run(self) -> int:
        """Generate the whole site. Returns the number of pages written."""
        self._reset_output()
        # Stamp ownership the moment _reset_output succeeds: the tool owns the
        # dir it just cleared/created, and an interrupted FIRST build must not
        # lock its own output (a crash mid-build used to leave a non-empty,
        # unmarked folder that the next run refused as not-ours). The marker
        # is written again on completion so its Last-build date is the
        # finished build's, not the aborted attempt's.
        self._write_marker()
        if self._picture_setting_warning:
            self.messages.append(self._picture_setting_warning)
        self.messages.extend(self._switch_warnings)
        self._copy_vendor()
        self._copy_assets()
        for sid in sorted(self.source_pages):
            self.build_source_page(sid)
        if self._recordings_without_ffmpeg:
            self.messages.append(
                f'NOTE: {self._recordings_without_ffmpeg} recording(s) were left off the '
                'shareable site because ffmpeg is not installed. Install ffmpeg (it comes '
                'with ffprobe), then run fha site again.')
        for pid in sorted(self.person_pages):
            self.build_person_page(pid)
        for lid in sorted(self.place_pages):
            self.build_place_page(lid)
        for eid in sorted(self.event_views):
            self.build_event_page(eid)
        # After every strip, so each photo page can say where it appears.
        self.build_photo_pages()
        if not self.linked:
            # One note per photo held only because a face's name is shared
            # with someone private: the photo is named, never the person.
            for path in sorted({p for k, p in self._face_name_notes.items()
                                if k not in self._face_name_placed}):
                self.messages.append(
                    f'NOTE: the photo {path} is left off the shared site because a face on it '
                    'carries a name that more than one person in the archive has, and one of '
                    'them is living or kept private. If the face is someone who has died, say who '
                    "with `fha photoindex tag-person` or in that person's `face_tags:`, "
                    'then build again.')
        if self._unmarked_left_out and not self.linked:
            n = len(self._unmarked_left_out)
            self.messages.append(
                f'NOTE: {n} photo{"s" if n != 1 else ""} of people, places or events '
                f'{"are" if n != 1 else "is"} not marked for the family site and '
                f'{"were" if n != 1 else "was"} left out. Mark the ones to share with '
                '`fha photoindex publish`, or set `site: photos: all` in fha.yaml to '
                'show every photo.')
        self.build_graves_page()
        self.build_map_page()
        self.build_discoveries_page()
        if self.show_whats_new:
            self.build_whats_new_page()
        if self.show_questions:
            self.build_questions_page()
        self.build_surname_pages()
        self.build_index_page()
        if self._wall_calendar_on():
            self.build_wall_calendar_page()
        # The indexes come after every place page, whose lists they count.
        self.build_people_index()
        self.build_places_index()
        self.build_sources_index()
        self.build_events_index()
        if self.show_search:
            self.build_search_page()
        if self.show_statistics:
            self.build_statistics_page()
        self._finish_pictures()
        if self.needs_serial_rebuild:
            return 0   # `_site_payload` builds again, one picture at a time
        if self.derivative_cache is not None:
            self.derivative_cache.prune()
            self.cache_notes = self.derivative_cache.notes()
        self._write_marker()
        return self._page_count()

    def _reset_targets(self) -> list[Path]:
        """The output paths a rebuild clears - the one list `_reset_output`
        deletes from and `reset_preview` reports, so preview and deletion can
        never drift apart."""
        return [self.persons_dir, self.sources_dir, self.places_dir,
                # Cleared on every rebuild, so an event that becomes withheld
                # (a guest turns out to be the subject, a record is sealed)
                # loses its page (SPEC §21a invariant 2).
                self.events_dir,
                # A photo that becomes withheld loses its page the same way.
                self.photos_dir,
                self.media_dir, self.data_dir, self.vendor_dir, self.assets_dir,
                self.out_dir / 'index.html', self.out_dir / 'discoveries.html',
                self.out_dir / 'graves.html', self.out_dir / 'map.html',
                self.out_dir / 'questions.html',
                # Listed whether the calendar is on or off, so switching it
                # off, or a person becoming private, removes the old page.
                self.out_dir / 'calendar.html',
                # Listed whether "What's new" is on or off, so switching it off
                # removes the old page.
                self.out_dir / 'whats-new.html',
                # Listed whether surname pages are on or off, so switching
                # them off, or the last person carrying a name becoming
                # private, never leaves an old page naming that family.
                self.surnames_dir,
                # Listed whether search is on or off, so switching it off
                # removes the old page (the search data lives in data/).
                self.out_dir / 'search.html',
                # Same for statistics: switching it off removes the old page.
                self.out_dir / 'statistics.html',
                # The indexes; events.html is listed when no event is left
                # to list, so its old page goes.
                self.out_dir / 'people.html', self.out_dir / 'places.html',
                self.out_dir / 'sources.html', self.out_dir / 'events.html']

    def reset_preview(self) -> list[str]:
        """Names of the existing files/subtrees a rebuild would first remove,
        relative to the output dir - the `--dry-run` would-remove report."""
        names: list[str] = []
        for t in self._reset_targets():
            if t.is_dir():
                names.append(t.name + '/')
            elif t.exists():
                names.append(t.name)
        return names

    def _write_marker(self) -> None:
        """Stamp the output dir as fha-site-owned, so the next rebuild knows it
        may clear this folder (`_unowned_output_reason` checks for it).

        Called twice per build: right after `_reset_output` (so a crash or
        Ctrl-C mid-build cannot leave a partial site the next run refuses to
        rebuild) and again at completion (refreshing the Last-build date).

        A write failure is a warning, not a failed build: the finished site is
        valid either way, and the pre-marker back-compat rule (index.html +
        vendor/fha-tree.js) will still recognize the folder next time."""
        marker = self.out_dir / _SITE_MARKER_NAME
        try:
            marker.write_text(
                'This folder was generated by `fha site`.\n'
                'A rebuild clears and rewrites the site files in here - '
                'keep your own files somewhere else.\n'
                f'Last build: {_today()}\n',
                encoding='utf-8',
            )
        except OSError as e:
            self.messages.append(
                f'WARNING: could not write the {_SITE_MARKER_NAME} marker file ({e}); '
                'the next rebuild may ask you to point --out at a new or empty folder.'
            )

    def _reset_output(self) -> None:
        """Clear only the subtrees this tool owns, so a rebuild drops pages for
        records that became redacted (idempotent regeneration - TOOLING §12)
        without disturbing anything else a human keeps in the output directory.

        Ownership of the output dir itself was already verified upstream
        (`_unowned_output_reason` in `_site_payload`) before any build reaches
        this point, so a non-empty folder that was never an fha-site build is
        refused rather than cleared.

        Standalone builds raise OSError if a subtree cannot be removed - leaving a
        previously generated page for a now-redacted person would be a privacy leak.
        Linked (dev preview) mode silently ignores removal failures."""
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for target in self._reset_targets():
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=self.linked)
            elif target.exists():
                target.unlink()


# ── Core / CLI ──────────────────────────────────────────────────────────────

def _site_payload(
    archive_root: Path,
    out_dir: Path,
    *,
    linked: bool = False,
    dry_run: bool = False,
    workbench: bool = False,
    workbench_context: dict | None = None,
) -> dict:
    """Build the site and return a result dict.

    Returns {'status', 'messages', 'out_dir', 'pages'} where status is one of:
      'no-jinja'    - Jinja2 not installed (CLI prints an install hint)
      'no-index'    - index absent/unreadable/stale (open_index_db already explained;
                      standalone builds refuse a stale index - run `fha index` first)
      'bad-config'  - fha.yaml is malformed (message carries the detail)
      'bad-output'  - output dir would clobber archive content, or is a non-empty
                      folder fha site never built into (no .fha-site marker) -
                      the message names the fix in both cases
      'dry-run'     - would build N pages; nothing written. Carries an extra
                      'reset_preview' key: the existing files/subtrees a real
                      rebuild would first remove from the output dir
      'ok'          - built; 'messages' non-empty means finished with warnings.
                      Carries an extra 'notes' key: plain lines about places
                      the address rule held back and about the
                      saved-picture cache (`_DerivativeCache.notes`) that
                      need nothing from the human, so - like 'reset_preview'
                      - they live beside 'messages', not in it, and never
                      count as warnings
    """
    if jinja2 is None:
        return {'status': 'no-jinja', 'messages': [], 'out_dir': out_dir, 'pages': 0}

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as exc:
        return {'status': 'bad-config', 'messages': [str(exc)], 'out_dir': out_dir, 'pages': 0}

    roots = fha_config.get('roots', {})
    if not isinstance(roots, dict):
        return {'status': 'bad-config', 'messages': [
            'fha.yaml: `roots` must be a mapping of alias: path pairs'
        ], 'out_dir': out_dir, 'pages': 0}
    for _alias, _val in roots.items():
        if not isinstance(_val, str):
            return {'status': 'bad-config', 'messages': [
                f'fha.yaml: roots.{_alias} must be a string path, got {type(_val).__name__}'
            ], 'out_dir': out_dir, 'pages': 0}

    unsafe = _unsafe_output_reason(out_dir, archive_root, fha_config)
    if unsafe:
        return {'status': 'bad-output', 'messages': [unsafe], 'out_dir': out_dir, 'pages': 0}

    # Archive protection first (the message above is more specific), then
    # ownership: a non-empty folder fha site never built into is refused
    # BEFORE anything opens or writes, so its contents stay intact.
    unowned = _unowned_output_reason(out_dir)
    if unowned:
        return {'status': 'bad-output', 'messages': [unowned], 'out_dir': out_dir, 'pages': 0}

    # Standalone builds refuse a stale index to avoid publishing redacted persons whose
    # living flag was changed since the last `fha index` run.  Linked (dev preview)
    # mode only warns - a slightly stale preview beats no preview.
    conn = open_index_db(archive_root, _REQUIRED_TABLES, strict=not linked)
    if conn is None:
        return {'status': 'no-index', 'messages': [], 'out_dir': out_dir, 'pages': 0}

    builder = _SiteBuilder(conn, archive_root, fha_config, out_dir, linked=linked,
                           workbench=workbench, workbench_context=workbench_context)
    try:
        builder.prepare()
        if dry_run:
            return {
                'status': 'dry-run', 'messages': builder.messages, 'out_dir': out_dir,
                'pages': builder._page_count(),
                # What a real rebuild would first clear from the output dir -
                # the preview half of _reset_output's delete (never a warning,
                # so it lives beside 'messages', not in it).
                'reset_preview': builder.reset_preview(),
            }
        try:
            pages = builder.run()
            if builder.needs_serial_rebuild:
                # A picture the workers made failed, and pages were written as
                # if it had worked (`_SiteBuilder._derive`). Build again, one
                # picture at a time: that build is exactly a build without
                # workers, so its pages, warnings and media/ are what this
                # build must produce. Every picture the workers did make was
                # saved, so it is copied, not decoded again.
                first = builder
                first.close()
                builder = _SiteBuilder(conn, archive_root, fha_config, out_dir, linked=linked,
                                       workbench=workbench, workbench_context=workbench_context,
                                       derivative_cache=first.derivative_cache,
                                       picture_pool=False)
                builder.prepare()
                pages = builder.run()
        except OSError as exc:
            # _reset_output raises in standalone mode if stale pages can't be removed.
            msg = (
                f'ERROR: could not clear the previous site output: {exc}. '
                'Close any programs using those files and run `fha site` again.'
            )
            return {'status': 'reset-failed', 'messages': [msg], 'out_dir': out_dir, 'pages': 0}
        return {'status': 'ok', 'messages': builder.messages, 'out_dir': out_dir, 'pages': pages,
                'notes': builder.place_notes + builder.cache_notes}
    finally:
        builder.close()
        conn.close()


def run_site(
    archive_root: Path,
    out_dir: Path,
    *,
    linked: bool = False,
    dry_run: bool = False,
    workbench: bool = False,
    workbench_context: dict | None = None,
) -> Result:
    """Library entry point. Build the site and return a Result.

    `data` is the `_site_payload` dict ({'status', 'messages', 'out_dir',
    'pages'}); Result exposes dict-style access (_lib.py), so callers keep
    reading `result['status']` / `result['pages']` unchanged.  A real build lists
    the written output directory in `changed`; a --dry-run (status 'dry-run')
    writes nothing and leaves `changed` empty.

    `workbench` (serve only - never exposed on the `fha site` CLI) turns on the
    editing chrome and the /root/ asset-href rewrite. It REQUIRES `linked`:
    workbench+standalone is refused here, because the workbench is the private,
    unredacted local view by definition. `workbench_context` carries serve's
    runtime values (port, CSRF token, review/inbox counts) baked into the bar.
    """
    if workbench and not linked:
        return Result(
            ok=False, exit_code=EXIT_FAILURE,
            data={'status': 'bad-config', 'out_dir': str(out_dir), 'pages': 0,
                  'messages': ['workbench mode requires linked mode (it is the '
                               'unredacted local view). This is an internal serve '
                               'call - report it as a bug.']},
        ).add('error', 'workbench mode requires linked mode.')
    if is_working_copy(archive_root):
        # Warning-level refusal, not a failure: ok stays True, exit stays clean,
        # data.status='working-copy' is the machine discriminator (TOOLING §13d).
        # data['messages'] carries the human-facing text (as _cmd_site prints
        # it, same as every other status); .add() below is for headless
        # callers reading Result.messages.
        warning_text = (
            'fha site is not available in working-copy mode - '
            'the photo and document files are on the main machine. '
            'Build the site there.'
        )
        return Result(
            ok=True,
            exit_code=EXIT_CLEAN,
            data={'status': 'working-copy', 'out_dir': str(out_dir), 'pages': [],
                  'messages': [warning_text]},
        ).add(
            'warning',
            warning_text,
        )
    payload = _site_payload(archive_root, out_dir, linked=linked, dry_run=dry_run,
                            workbench=workbench, workbench_context=workbench_context)
    status = payload['status']
    changed = [str(payload['out_dir'])] if status == 'ok' else []
    # Mirror _cmd_site's per-status exit codes so headless callers returning
    # Result.exit_code see a failed build as a failure, not a clean 0.
    if status in ('ok', 'dry-run'):
        exit_code = EXIT_WARNINGS if payload.get('messages') else EXIT_CLEAN
    else:  # no-jinja, no-index, bad-config, bad-output, reset-failed
        exit_code = EXIT_FAILURE
    result = Result(ok=(status in ('ok', 'dry-run')), exit_code=exit_code,
                    data=payload, changed=changed)
    for note in payload.get('notes') or []:
        result.add('info', note)   # headless callers (fha serve) see them too
    return result


def _unsafe_output_reason(out_dir: Path, archive_root: Path, fha_config: dict) -> str | None:
    """Return a plain refusal message if writing the site to `out_dir` would
    overwrite or pollute archive content, else None.

    `fha site` clears its owned subtrees (`persons/`, `sources/`, `places/`,
    `media/`, `data/`, `vendor/`) of the output directory before regenerating
    (idempotent rebuild). Two of those - `sources/` and `places/` - share names
    with the archive's own record trees, so pointing `--out` at the archive root
    would delete real records. And building *into* a record or asset tree (e.g.
    `--out sources`) would scatter generated pages among the originals. Refuse
    both before any write. The default `generated/site/` is always safe.
    """
    try:
        out_res = out_dir.resolve()
        root_res = archive_root.resolve()
    except OSError:
        return None
    if out_res == root_res:
        return (
            f'Refusing to build the site into the archive root ({archive_root}). '
            'The site clears its own sources/ folder when it rebuilds, which would '
            'delete your records. Pick a separate folder, e.g. `--out generated/site` (the default).'
        )
    # A different archive (its own fha.yaml + record tree) must not be clobbered.
    if (out_dir / 'fha.yaml').exists():
        return (
            f'Refusing to build the site into {out_dir}: it looks like another archive '
            '(it has an fha.yaml). Choose an empty or site-only folder, e.g. the default `generated/site`.'
        )
    # Building at or inside a record/asset tree would pollute the originals.
    protected = ['sources', 'people', 'places', 'events', 'notes', 'inbox']
    candidates = [archive_root / name for name in protected]
    for alias in ('documents', 'photos'):
        try:
            candidates.append(resolve_path(alias, fha_config, archive_root))
        except Exception:
            pass
    for cand in candidates:
        try:
            cand_res = cand.resolve()
        except OSError:
            continue
        if out_res == cand_res or cand_res in out_res.parents:
            return (
                f'Refusing to build the site into {out_dir}: that is inside your archive\'s '
                f'"{cand.name}" folder, where it would mix generated pages in with your originals. '
                'Choose a separate folder, e.g. the default `generated/site`.'
            )
    return None


def _unowned_output_reason(out_dir: Path) -> str | None:
    """Refuse a non-empty output dir that fha site did not create, else None.

    Why: `_reset_output` clears generically named subtrees (sources/, media/,
    data/, ...) plus index.html/discoveries.html inside the output dir. Pointed
    at a folder that merely happens to contain such names (say `--out
    ~/Documents`), that clearing would delete files that were never the
    site's. So every successful build stamps the dir with a `.fha-site`
    marker file, and a rebuild proceeds only when the target is brand new,
    empty, or marked.

    Back-compat: a site built before the marker existed carries no
    `.fha-site`, but is recognizable by its own output shape - an index.html
    plus the vendored `vendor/fha-tree.js` renderer. Such a folder is
    accepted, and gains the marker when this rebuild finishes.
    """
    if not out_dir.exists():
        return None
    if not out_dir.is_dir():
        return (
            f'Refusing to build the site at {out_dir}: that is a file, not a folder. '
            'Point --out at a new or empty folder.'
        )
    if (out_dir / _SITE_MARKER_NAME).exists():
        return None
    try:
        has_entries = any(out_dir.iterdir())
    except OSError as e:
        # Fail closed: if the folder cannot even be listed, it cannot be
        # safely cleared either.
        return (
            f'Could not check the site output folder {out_dir} ({e}). '
            'Fix the folder permissions, or point --out at a new folder.'
        )
    if not has_entries:
        return None
    if (out_dir / 'index.html').is_file() and (out_dir / 'vendor' / 'fha-tree.js').is_file():
        return None   # a pre-marker fha site build (see docstring)
    return (
        f"Refusing to build the site into {out_dir}: that folder has files in it and "
        "wasn't created by fha site (no .fha-site marker), so rebuilding could delete "
        "files that are not the site's. Point --out at a new or empty folder, or "
        'delete that folder yourself first if you no longer need its contents.'
    )


def _display_path(p: Path, archive_root: Path) -> str:
    try:
        return str(p.relative_to(archive_root))
    except ValueError:
        return str(p)


def _cmd_site(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    # Deliverables live under a visible `generated/` parent (the databases stay in
    # the hidden `.cache/`). Standalone and the linked preview default to separate
    # subfolders so a preview build never overwrites the shareable snapshot.
    default_sub = 'site-linked' if getattr(args, 'linked', False) else 'site'
    out_dir = Path(getattr(args, 'out', None) or Path('generated') / default_sub)
    if not out_dir.is_absolute():
        out_dir = archive_root / out_dir

    result = run_site(
        archive_root, out_dir,
        linked=getattr(args, 'linked', False),
        dry_run=getattr(args, 'dry_run', False),
    )

    for m in result['messages']:
        print(m, file=sys.stderr)

    status = result['status']
    if status == 'no-jinja':
        print(
            'ERROR: building the site needs Jinja2. Install it with '
            f'`{pip_command("jinja2")}`, then run `fha site` again.',
            file=sys.stderr,
        )
        return EXIT_FAILURE
    if status == 'no-index':
        return EXIT_FAILURE   # open_index_db already printed the cause + fix
    if status == 'bad-config':
        return EXIT_FAILURE   # the config error message is already in result['messages']
    if status == 'bad-output':
        return EXIT_FAILURE   # the refusal message is already in result['messages']
    if status == 'reset-failed':
        return EXIT_FAILURE   # the OSError detail is already in result['messages']
    if status == 'working-copy':
        return EXIT_CLEAN   # the refusal warning is already in result['messages']

    mode = 'linked preview' if getattr(args, 'linked', False) else 'standalone snapshot'
    where = _display_path(result['out_dir'], archive_root)
    if status == 'dry-run':
        print(f'(dry run - no files written) Would build {result["pages"]} pages ({mode}) in {where}')
        preview = result.get('reset_preview') or []
        if preview:
            print(f'A real build would first remove these from {where}: ' + ', '.join(preview))
        else:
            print('Nothing from a previous build to remove there.')
        return EXIT_WARNINGS if result['messages'] else EXIT_CLEAN

    print(f'Site built: {result["pages"]} pages ({mode}) in {where}')
    for note in result.get('notes') or []:
        print(note, file=sys.stderr)
    if not getattr(args, 'linked', False) and not _PIL_AVAILABLE:
        print('Note: Pillow is not installed, so images were omitted. Install it with '
              f'`{pip_command("pillow")}` for photos in the standalone site.', file=sys.stderr)
    return EXIT_WARNINGS if result['messages'] else EXIT_CLEAN


def _add_site_args(p: argparse.ArgumentParser) -> None:
    p.add_argument('--out', metavar='PATH', dest='out',
                   help='Output directory (default: generated/site/, or generated/site-linked/ with --linked).')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--standalone', dest='linked', action='store_false',
                      help='Self-contained, redacted snapshot safe to share (default).')
    mode.add_argument('--linked', dest='linked', action='store_true',
                      help='Local developer preview: real paths, no copies, no redaction.')
    p.set_defaults(linked=False)
    p.add_argument('--dry-run', action='store_true', dest='dry_run',
                   help='Report how many pages would be built and what a rebuild would '
                        'first remove from the output folder, without writing anything.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Build a browsable family website you can open in any browser.

  fha site                Build the shareable snapshot (redacted, self-contained)
  fha site --standalone   The same shareable snapshot, named explicitly
  fha site --linked       An unredacted local preview (for yourself, not to share)

The site opens from a plain file with no server: build it, then open it.
Living people and restricted material are redacted by default."""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    p = subs.add_parser(
        'site',
        help='Generate the static HTML family explorer (standalone snapshot or linked preview).',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_site_args(p)
    p.set_defaults(func=_cmd_site)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha site', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_site_args(parser)
    parser.set_defaults(func=_cmd_site)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
