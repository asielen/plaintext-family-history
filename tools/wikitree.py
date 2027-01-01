#!/usr/bin/env python3
"""
wikitree.py - fha wikitree: render a curated profile to the WikiTree dialect.

  fha wikitree <p-id> [--out FILE] [--root PATH]

Renders one curated person's profile prose into the user's extended **WikiTree
dialect** (TOOLING §13) - the markup family-tree wikis expect, not vanilla
markdown. The profile `.md` body is the input; the structured index supplies
source citations, person links, and the place/date behind each cited claim.

WHAT IT EMITS
-------------
- **Named-ref reuse.** Every `[S-id]` token in the body becomes a self-closing
  `<ref name="S-id"/>` at the use site; the full `<ref name="S-id">{citation}</ref>`
  definitions are gathered once into the hidden
  `<div name="references" style="display: none">` block at the top (deduplicated,
  in first-use order). `== Sources ==` ends with `<references/>` so the wiki
  renders them.
- **Spacetime spans.** A factual sentence carrying exactly one `[S-id]` whose
  (subject, source) pair resolves to a single dated+placed claim is wrapped in
  `<span class="spacetime" data-loc="{place}" data-date="{ISO}">…</span>` - the
  dialect's machine-readable annotation, emitted from claims instead of by hand.
  Sentences with several citations (e.g. the summary block) are left unwrapped:
  one span can only carry one place/date, so a multi-fact sentence is not forced
  into a single misleading annotation.
- **Person links.** `[P-id]` → `[[{external_ids.wikitree}|{name}]]` when a
  WikiTree id is recorded for that person, else the plain name.
- **Ancestry images.** Ancestry image URLs in a source's `external_links`
  become `{{Ancestry Image|db|id}}`, appended to that source's reference.
- **Template hooks.** Optional claim-type → infobox mappings in
  `tools/wikitree_templates.yaml` (e.g. military service → `{{US Civil War}}`)
  render the configured templates near the top.

Privacy: a `living: true`/`living: unknown` subject is refused, and profile
prose that cites restricted or DNA sources, links restricted people, spells a
restricted name (as a `[[Deadname]]` link or a `[[P-id|Deadname]]` display), or
name-links a living/unknown person is refused rather than partly rewritten;
only the `[[P-id]]` ID-token form of a living person is redacted in place to
`[living person]`. WikiTree output is external-facing (AGENTS.md privacy rule).
Output goes to stdout, or `--out FILE`; it is never uploaded.

Draft prose: text still inside `<!-- AI-DRAFT ... -->` markers (AGENTS.md: it
stays there "until the human accepts it" via `fha confirm draft`) is silently
EXCLUDED from the exported body. Unlike restricted material it earns no
refusal: a draft is simply not-yet-content - a normal in-progress state, not
something the human must clean up - and refusing would block exporting the
accepted remainder of the profile. The one exception is a DAMAGED marker
(usually a missing `-->`): then draft can no longer be told from accepted
prose, so the export refuses (status `broken-draft-marker`, same refusal
family as the privacy scans) with the file and the fix named, rather than
risk shipping unaccepted text.

Unwritten sections: a §16 section that still holds only the record template's
own authoring instructions - or nothing at all - is dropped with its heading
(#125, `_lib.strip_unfilled_person_sections`). Those instructions are written
to the archive owner, not to a wiki reader, and publishing them puts "Write
their story in plain sentences..." on a public profile as if it were what the
family had to say about this person.

CODE MAP
--------
  Source data
    _load_templates                  - parse tools/wikitree_templates.yaml
    _ancestry_image_template         - Ancestry URL → {{Ancestry Record|db|id}} / {{Ancestry Image|db|id}}
    _source_reference                - one source's citation text + image templates
    _person_link                     - [P-id] → wiki link or plain name
    _spacetime_index                 - (subject, source) → single dated+placed claim

  Privacy scans (all fail closed; the human gets a cleanup list)
    _restricted_source_refs          - cited restricted/DNA/no-publication sources
    _restricted_person_refs          - linked restricted persons (ID or name link)
    _restricted_name_refs            - deadnames as name-links or in-token displays
    _living_person_refs              - living/unknown persons behind name-links
    _person_record_flagged           - one person file: restricted, or unreadable (fail closed)
    _chain_flagged_record            - the first record on an id's merge chain that is flagged
    _broken_merge_notes              - old ids whose merge chain is broken, with the fix

  Rendering
    (withhold_private_and_drafts     - drop `<!-- private -->` fenced prose and
                                       `<!-- AI-DRAFT … -->` prose + AI markers in the one
                                       order that cannot leak; fail-closed on an unclosed
                                       fence or a damaged marker - lives in _lib)
    (strip_unfilled_person_sections  - drop §16 sections still holding only the record
                                       template's authoring instructions - lives in _lib)
    _convert_heading                 - markdown ## / ### → == / ===
    _render_token, _transform_line, _split_sentences
    _render_templates                - infobox templates from the hooks file
    run_wikitree                     - assemble the full document

  CLI
    _cmd_wikitree, register, _standalone_main
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).parent))

import yaml  # noqa: F401 - a missing PyYAML fails here, where fha.py explains it

from _lib import (
    PARKED_CLAIM_SQL,
    PERSON_SOURCES_PLACEHOLDER,
    EXIT_CLEAN,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    ExportPrivacy,
    Result,
    SharedPlaceNames,
    VITAL_TYPES,
    claim_is_own_vital,
    configure_utf8_stdout,
    claim_date_order_sql,
    edtf_bounds,
    export_place_names,
    export_line_words,
    export_privacy,
    claim_source_lookup,
    cited_source_ids,
    extract_link_tokens,
    extract_token_ids,
    extract_tokens,
    token_source_id,
    link_parts,
    fmt_id_display,
    id_type_of,
    is_valid_id,
    index_merge_survivors,
    merge_survivor,
    merged_into_survivor,
    normalize_id,
    open_index_db,
    carried_living_message,
    CLAIM_SHOWN,
    CLAIM_UNWORDED,
    CLAIM_WITHHELD,
    indexed_claim_verdict,
    living_carried_to_survivors,
    person_is_living,
    person_merge_chain,
    person_restricted_names,
    read_record,
    read_restriction_marker,
    resolve_root_arg,
    sentence_spans,
    strip_purpose_block,
    strip_unfilled_person_sections,
    strip_generated_region,  # cut the profile's generated summary region (SPEC §16)
    SUMMARY_REGION,
    strip_source_event_notes,  # cut the Sources list's event notes (SPEC §21a rule 4)
    undecodable_file_recorder,
    unlink_event_links,
    withhold_private_and_drafts,
    safe_load_yaml,
    same_name_key,
)

configure_utf8_stdout()

_REQUIRED_TABLES = (
    'persons', 'person_variants', 'person_external', 'sources', 'claims',
    'claim_persons', 'places', 'aliases',
)


# ── The `restricted` marker (SPEC §19, §21) ────────────────────────────────────
# WikiTree is a public-publication path, so it fails closed on anything
# `restricted` - a source, a claim, a person, or a name - with no opt-in. The
# index carries no person/name-level `restricted`, so those are read from the
# record file. Duplicated per export tool (tools never import tools, TOOLING §15).

def _is_restricted_value(value) -> bool:
    """True when a `restricted:` value withholds a record from public output.

    The marker is open (SPEC §19): the plain boolean `true` or any free-text
    type all mean restricted; only absent/false is not. (`read_record` coerces
    booleans to `'true'`/`'false'`.) A public path has no opt-in - even
    `restricted: by-request` is honored - so one truthiness test suffices."""
    return value not in (None, False, '', 'false')

# The tail every "this file is not UTF-8" message in the suite ends with (#68:
# `fha lint`'s W128, `fha index`'s build warning). Kept word-for-word alongside
# them on purpose - the human meets this sentence from whichever command they
# happened to run, and it must read as one archive speaking, not three tools.
# Duplicated rather than imported for the same reason the `restricted` helpers
# above are (tools never import tools, TOOLING §15). It names `fha lint` at the
# end because W128 is the one surface that lists EVERY file with this problem:
# an export refuses at the first one it meets, so a human fixing them one
# export at a time would find them one at a time.
_NOT_UTF8_ADVICE = (
    'The file itself is fine and nothing about it was changed - it is only '
    'saved in an older encoding (a Windows editor defaults to one, commonly '
    'cp1252). Open it and save it again choosing UTF-8 (in Notepad: Save As, '
    'then pick UTF-8 from the Encoding menu), then run `fha wikitree` again. '
    '`fha lint` names every file in the archive with the same problem (W128).'
)

_TEMPLATES_FILE = Path(__file__).parent / 'wikitree_templates.yaml'

# Only the placeholders the tools write, so his own "(none yet found in the
# 1890 census)" stays.
_PLACEHOLDER_RE = re.compile(
    rf'^\s*(?:\*?\(none yet\)\*?|{re.escape(PERSON_SOURCES_PLACEHOLDER)})\s*$', re.I)

_TODO_MARKER_RE = re.compile(r'\(TODO:', re.I)


# ── Template hooks ──────────────────────────────────────────────────────────────

def _load_templates(path: Path = _TEMPLATES_FILE) -> dict:
    """Load the optional claim-type → infobox mapping file. Missing/empty/invalid
    → {} (the feature is opt-in; a bad hooks file must not break the export)."""
    if not path.exists():
        return {}
    try:
        data = safe_load_yaml(path.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


# ── Ancestry images and records ─────────────────────────────────────────────────
#
# WikiTree has one template for each kind of Ancestry address, and a record is
# not an image: {{Ancestry Record|db|record}} links the index entry, {{Ancestry
# Image|db|image}} the scan in the image viewer. Before PR #258 a record's
# address (/discoveryui-content/view/{record}:{db}, or an old search link's
# dbid=…&h=…, where h is the record) was written as {{Ancestry Image}} with
# the record's number in the image's place, so a WikiTree reader following
# the citation landed on the wrong page or none. Any other Ancestry address -
# a photo someone shared (/mediaui-viewer/…), a tree - gets no template.

_ANCESTRY_DBID_RE = re.compile(r'[?&]dbid=(\d+)', re.I)
_ANCESTRY_H_RE = re.compile(r'[?&]h=(\d+)', re.I)
# A record: /discoveryui-content/view/{recordId}:{dbId}, or today's
# /search/collections/{dbId}/records/{recordId}.
_ANCESTRY_VIEW_RE = re.compile(r'/discoveryui-content/view/(\d+):(\d+)', re.I)
_ANCESTRY_RECORD_RE = re.compile(r'/search/collections/(\d+)/records/(\d+)', re.I)
# A scan in the image viewer: /imageviewer/collections/{dbId}/images/{imageId}.
_ANCESTRY_IMAGE_RE = re.compile(r'/imageviewer/collections/(\d+)/images/([A-Za-z0-9._-]+)', re.I)


def _ancestry_image_template(url: str) -> str | None:
    """Map an Ancestry address to the WikiTree template for what it is -
    `{{Ancestry Image|db|image}}` for a scan, `{{Ancestry Record|db|record}}`
    for a record - else None."""
    if 'ancestry.' not in url.lower():
        return None
    image = _ANCESTRY_IMAGE_RE.search(url)
    if image:
        return f'{{{{Ancestry Image|{image.group(1)}|{image.group(2)}}}}}'
    view = _ANCESTRY_VIEW_RE.search(url)
    if view:
        record_id, db = view.group(1), view.group(2)
        return f'{{{{Ancestry Record|{db}|{record_id}}}}}'
    record = _ANCESTRY_RECORD_RE.search(url)
    if record:
        return f'{{{{Ancestry Record|{record.group(1)}|{record.group(2)}}}}}'
    dbid = _ANCESTRY_DBID_RE.search(url)
    h = _ANCESTRY_H_RE.search(url)
    if dbid and h:
        return f'{{{{Ancestry Record|{dbid.group(1)}|{h.group(1)}}}}}'
    return None


def _external_link_urls(meta: dict) -> list[str]:
    """Flatten a source's `external_links` (list or dict of str) into urls."""
    raw = meta.get('external_links') or []
    urls: list[str] = []
    if isinstance(raw, dict):
        raw = list(raw.values())
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                urls.append(item)
            elif isinstance(item, dict):
                for v in item.values():
                    if isinstance(v, str):
                        urls.append(v)
    elif isinstance(raw, str):
        urls.append(raw)
    return urls


def _source_reference(archive_root: Path, source_row: sqlite3.Row,
                      words: Callable[[str | None], str]) -> str:
    """Citation text for a source's `<ref>` definition: the record's `citation`
    field (collapsed to one line), falling back to its title, plus any Ancestry
    record or image templates derived from its `external_links`. `words`
    (`_lib.export_line_words`) reads the people either one links as this
    public page may name them."""
    citation = ''
    image_templates: list[str] = []
    try:
        rec = read_record(archive_root / source_row['path'])
        meta = rec['meta']
        citation = ' '.join(str(meta.get('citation', '') or '').split())
        for url in _external_link_urls(meta):
            tpl = _ancestry_image_template(url)
            if tpl and tpl not in image_templates:
                image_templates.append(tpl)
    except Exception:
        pass
    if not citation:
        citation = source_row['title'] or ''
    citation = words(citation) or fmt_id_display(source_row['id'])
    if image_templates:
        citation = f'{citation} ' + ' '.join(image_templates)
    return citation


# ── Person links & spacetime ────────────────────────────────────────────────────

def _person_info(conn: sqlite3.Connection, pid: str, cache: dict) -> tuple[str | None, list[str], str | None, str | None]:
    """Return (name, name-forms, wikitree_id, living) for a P-id, memoized per run.

    name-forms are the strings that, if they already appear in the prose right
    before the cross-ref token, identify a "Name [P-id]" pattern: the full name,
    its first given word, and any recorded name variants - longest first so the
    fullest match wins.
    """
    if pid in cache:
        return cache[pid]
    # A merged duplicate's old id is the person it was merged into (#237):
    # it shows the survivor's name and WikiTree id - the tombstone's `name:`
    # may be a former name the survivor marked restricted - and a living
    # survivor is redacted behind the old id too.
    chain = person_merge_chain(conn, pid)
    row = chain[0] if chain else None
    shown = merge_survivor(chain) or row
    name = shown['name'] if shown else None
    living = 'unknown'      # a number with no record counts as living (SPEC §21)
    if row:
        living = ('true' if any((r['living'] or '') in ('true', 'unknown') for r in chain)
                  else row['living'])
    wt = conn.execute(
        "SELECT ext_id FROM person_external WHERE person_id = ? AND system = 'wikitree'",
        (shown['id'] if shown else pid,),
    ).fetchone()
    wikitree_id = wt['ext_id'] if wt and wt['ext_id'] else None

    def name_forms(rec) -> list[str]:
        out: list[str] = []
        if rec and rec['name']:
            out.append(rec['name'])
            parts = rec['name'].split()
            if parts:
                out.append(parts[0])
            for v in conn.execute(
                'SELECT variant FROM person_variants WHERE person_id = ?', (rec['id'],)
            ).fetchall():
                variant = v['variant']
                # Restricted name variants (deadnames, SPEC §18) are excluded from
                # person_variants at index time, so every entry here is public.
                if variant:
                    out.append(variant)
        return out

    forms = name_forms(shown)
    if living in ('true', 'unknown') and row is not shown:
        # Redaction strips a preceding name in prose; the old record's name
        # is one the prose may use, so strip that too.
        forms += name_forms(row)
    # Deduplicate, longest first so 'Margaret A. Cole' beats 'Margaret'.
    forms = sorted({f for f in forms if f}, key=len, reverse=True)
    result = (name, forms, wikitree_id, living)
    cache[pid] = result
    return result


def _person_token_form(pid: str, name: str | None, wikitree_id: str | None) -> str:
    """Standalone [P-id] rendering (no preceding name to fold into a link)."""
    if wikitree_id:
        return f'[[{wikitree_id}|{name or fmt_id_display(pid)}]]'
    return name or fmt_id_display(pid)


def _fold_preceding_name(rendered: str, forms: list[str], wikitree_id: str | None) -> str | None:
    """If `rendered` ends with one of the person's name forms (on a word
    boundary), fold the cross-ref into it: linkify the name when a WikiTree id
    exists, else leave the name untouched (the token is redundant display-wise).
    Returns the rewritten `rendered`, or None if no preceding name was found."""
    tail = rendered.rstrip()
    trailing_ws = rendered[len(tail):]
    low = tail.lower()
    for form in forms:
        fl = form.lower()
        if low.endswith(fl):
            start = len(tail) - len(form)
            # Word boundary before the matched name (start-of-text or non-word char).
            if start > 0 and (tail[start - 1].isalnum() or tail[start - 1] == '_'):
                continue
            if wikitree_id:
                head = tail[:start]
                return f'{head}[[{wikitree_id}|{tail[start:]}]]{trailing_ws}'
            return rendered  # name already present; drop the token only
    return None


def _redact_living_name(rendered: str, forms: list[str]) -> str | None:
    """If `rendered` ends with one of the person's name forms, strip it for
    privacy redaction. Returns the stripped text, or None if no match."""
    tail = rendered.rstrip()
    trailing_ws = rendered[len(tail):]
    low = tail.lower()
    for form in forms:
        fl = form.lower()
        if low.endswith(fl):
            start = len(tail) - len(form)
            if start > 0 and (tail[start - 1].isalnum() or tail[start - 1] == '_'):
                continue
            return tail[:start].rstrip() + trailing_ws
    return None


def _spacetime_index(conn: sqlite3.Connection, pid: str,
                     privacy: ExportPrivacy,
                     places: SharedPlaceNames | None = None,
                     ) -> dict[str, tuple[str, str]]:
    """Map source_id → (place, ISO date) for sources whose claims about `pid`
    pin down exactly one dated+placed fact.

    Only sources with a *single* such claim qualify: an unambiguous spacetime
    annotation needs one place and one date, and a source contributing several
    placed/dated claims (a census naming residence, occupation, …) can't be
    reduced to one without guessing.

    Accepted claims only (owner decision 2026-07-22): a spacetime span stamps
    a place and date onto a published sentence as fact, and a parked claim -
    still `suggested`, looked at but unsettled (SPEC §8.1) - must not
    do that. Parked claims reach WikiTree another way: recast as open
    questions in the Research Notes section (`_research_notes_lines`).

    Negated claims are excluded (COALESCE(c.negated, 0) = 0): a confirmed
    *absence* - "not in Topeka in 1880" - is the one dated+placed fact on its
    source often enough that including it would stamp `data-loc`/`data-date`
    onto a sentence, machine-asserting the very presence the claim denies.
    Same posture as the relationship-derivation exclusion in `index.py`.

    A claim GEDCOM keeps out puts no place or date on the sentence either
    (#438): one marked `restricted:` or from a source whose file says so
    (`_claim_restricted`, read by `_lib.export_privacy`), and one that names
    a living or restricted relative (`_claim_verdict` withholds it) - a
    wedding with a relative kept private by request must not stamp its date
    and town on the public page just because the profile does not link her.

    A claim at a restricted place is stamped with the nearest place above it
    that is not restricted, and with no place when there is none (SPEC §15,
    `_lib.export_place_names`).
    """
    rows = conn.execute(
        """
        SELECT c.id, c.source_id, c.type, c.date_edtf, c.date_min, c.place_id, c.place_text
        FROM claim_persons cp
        JOIN claims c ON cp.claim_id = c.id
        WHERE cp.person_id = ?
          AND c.status = 'accepted'
          AND COALESCE(c.negated, 0) = 0
          AND c.date_edtf IS NOT NULL AND c.date_edtf != ''
          AND ((c.place_text IS NOT NULL AND c.place_text != '')
               OR (c.place_id IS NOT NULL AND c.place_id != ''))
        """,
        (pid,),
    ).fetchall()
    by_source: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        by_source.setdefault(r['source_id'], []).append(r)
    # Count before withholding: a source with two dated, placed claims gets
    # no span even when one is private, or the other's town would be
    # stamped on the private one's sentence.
    carried = living_carried_to_survivors(conn)
    by_source = {sid: claims for sid, claims in by_source.items()
                 if len(claims) == 1 and not _claim_restricted(claims[0], privacy)
                 and _claim_verdict(conn, privacy, claims[0]['id'], claims[0]['type'], carried)
                 != CLAIM_WITHHELD}

    places = places if places is not None else export_place_names(conn)
    place_cache: dict[str, str] = {}
    out: dict[str, tuple[str, str]] = {}
    for sid, claims in by_source.items():
        if len(claims) != 1:
            continue
        c = claims[0]
        place, place_id = places.shown(c['place_text'], c['place_id'])
        if not place and place_id:
            if place_id not in place_cache:
                prow = conn.execute(
                    'SELECT name, hierarchy FROM places WHERE id = ?', (place_id,)
                ).fetchone()
                place_cache[place_id] = (prow['name'] or prow['hierarchy']) if prow else ''
            place = place_cache[place_id]
        iso = c['date_min'] or edtf_bounds(c['date_edtf'])[0]
        if place and iso:
            out[sid] = (' '.join(str(place).split()), iso)
    return out


_WIKILINK_TARGET_RE = re.compile(r'\[\[([^\]|]+)(?:\|([^\]]*))?\]\]')


def _resolve_wikilink_ids(conn: sqlite3.Connection, text: str) -> tuple[set[str], set[str]]:
    """Return (source_ids, person_ids) resolved from bare name-style wikilinks.

    extract_token_ids() handles [[S-id]] / [[P-id]] tokens; this catches the
    alias form [[Source Title]] or [[Person Name]] where the target is a title
    or name alias rather than a bare ID.  Each target is looked up in the
    aliases table and split by kind (S → source, P → person).

    This is a privacy gate, so an ambiguous name (one alias resolving to several
    records) fails CLOSED: EVERY candidate is collected, not an arbitrary one, so
    a `[[Common Name]]` that resolves to both a public and a restricted person
    still flags the restricted one for cleanup rather than silently slipping it
    into public output."""
    source_ids: set[str] = set()
    person_ids: set[str] = set()
    for m in _WIKILINK_TARGET_RE.finditer(text):
        # Both halves of a name-style wikilink can name a record: the display
        # half `[[Some Target|Ken Smith]]` publishes "Ken Smith", so a living or
        # restricted person written there must resolve and be caught too - not
        # just the target half. (extract_token_ids handles ID *tokens*; a name
        # display on an ID target is checked by the variant scan.)
        for raw in (m.group(1), m.group(2)):
            if not raw:
                continue
            # Drop an Obsidian #heading / #^block fragment before lookup: the
            # alias table stores names without it, so `[[Restricted Person#bio]]`
            # would otherwise miss the lookup and slip past the privacy scan.
            # A file-stem target reads as its ID (`link_parts`), which
            # extract_token_ids already handles.
            target = link_parts(raw.split('#', 1)[0])[0]
            if not target or is_valid_id(target):
                continue  # blank, or an ID already handled by extract_token_ids
            for row in conn.execute(
                'SELECT canonical_id FROM aliases WHERE alias = ? COLLATE NOCASE',
                (target,),
            ).fetchall():
                cid = row['canonical_id']
                if not cid:
                    continue
                kind = id_type_of(cid)
                if kind == 'S':
                    source_ids.add(cid)
                elif kind == 'P':
                    person_ids.add(cid)
    return source_ids, person_ids


def _restricted_source_refs(conn: sqlite3.Connection, archive_root: Path, text: str,
                            on_decode_error=None) -> list[sqlite3.Row]:
    """Non-publishable source tokens cited in the profile body.

    SPEC §21 bars restricted, DNA, and publication_ok=false sources from
    public output. The WikiTree exporter works from curated prose, so
    deleting just the `<ref>` would leave an unsupported public fact behind.
    Failing closed gives the human a precise cleanup list and avoids silent
    leakage. A free-text restricted type (`restricted: by-request`) stores
    `restricted=0` in the index, so cited sources are also read from their
    record files to catch it.

    `on_decode_error` (#68) is the caller's channel for a record whose BYTES
    are not UTF-8: with it, `read_record` REPORTS the path instead of raising,
    so the caller can name the encoding as the reason this export refused
    rather than sending the human to remove a restriction that is not there.
    Without it the read raises as it always has and the `except` arm catches
    it. Either way the source is flagged - and flagging it explicitly is not
    optional: a reported decode failure comes back as an EMPTY record with no
    `parse_errors`, so both tests below would read it as a clean, publishable
    source. That is the exact invisibility `_lib.read_record`'s docstring
    warns about, so `undecodable` is tested first and fails closed on its own.
    """
    extra_sids, _ = _resolve_wikilink_ids(conn, text)
    # A claim link cites the source holding the claim, so a restricted
    # source cited as `[[c-…]]` or `[[source#Claims|c-…]]` is caught too.
    # A source link shown as another source's claim counts as both, so a
    # restriction on either refuses (`for_gate`).
    source_ids = sorted(set(cited_source_ids(text, claim_source_lookup(conn), for_gate=True))
                        | extra_sids)
    if not source_ids:
        return []
    placeholders = ','.join('?' * len(source_ids))
    rows = conn.execute(
        f"""
        SELECT id, title, source_type, restricted, publication_ok, path
        FROM sources
        WHERE id IN ({placeholders})
        ORDER BY id
        """,
        source_ids,
    ).fetchall()
    flagged: list[sqlite3.Row] = []
    for row in rows:
        bad = (
            (row['restricted'] or 0) != 0
            or (row['source_type'] or '') == 'dna'
            or (row['publication_ok'] is not None and int(row['publication_ok']) == 0)
        )
        if not bad and row['path']:
            # The source's own marker, read the one way every exporter reads
            # it (`_record_marker`): a record that cannot say it is public is
            # not publishable. A broken claims block alone does not count -
            # the source-level marker lives in the frontmatter (#267 review).
            value, unreadable = _record_marker(archive_root / row['path'], on_decode_error)
            bad = unreadable or _is_restricted_value(value)
        if bad:
            flagged.append(row)
    return flagged


def _restricted_person_refs(conn: sqlite3.Connection, archive_root: Path, text: str,
                            on_decode_error=None) -> list[sqlite3.Row]:
    """Restricted person tokens linked in the profile body.

    A `[[P-id]]` link to a person whose record carries a `restricted` marker
    (any value) can't appear in public WikiTree output. The index has no
    person-level `restricted` column, so each linked person's record file is
    read. Returns the offending persons (id + name) for the cleanup message.

    `on_decode_error` (#68) is the same channel `_restricted_source_refs`
    documents, for the same reason and with the same fail-closed `undecodable`
    test: a person record saved in another codepage is flagged either way, and
    the channel is only what lets the refusal name the encoding instead of a
    restriction the human will not find in the file."""
    _, extra_pids = _resolve_wikilink_ids(conn, text)
    person_ids = sorted({
        normalize_id(t) for t in extract_token_ids(text) if id_type_of(t) == 'P'
    } | extra_pids)
    flagged: list[dict] = []
    for pid in person_ids:
        hit = _chain_flagged_record(conn, archive_root, pid, on_decode_error=on_decode_error)
        if hit is not None:
            # The id as linked, named as the person it is (the survivor, when
            # an old merged id is linked), plus the record that carries the
            # restriction when that is a different one - a tombstone merged
            # into the survivor, say (#304 review: the message used to pair
            # the survivor's id with the tombstone's name).
            shown = merge_survivor(person_merge_chain(conn, pid)) or hit
            flagged.append({'id': normalize_id(pid), 'name': shown.get('name') or hit['name'],
                            'path': hit['path'],
                            'carrier': hit['id'] if hit['id'] != shown.get('id') else None})
    return flagged


def _record_marker(record_path: Path, on_decode_error=None) -> tuple[object, bool]:
    """One record's own `restricted:` value, and whether it could NOT be read.

    `_lib.read_restriction_marker` is the rule, shared with `fha gedcom`,
    `fha site` and `fha packet` (#267 review): a file that will not open or
    decode, has no frontmatter block, or whose frontmatter is not valid YAML
    or not a block of fields cannot say whether it is private, and is assumed
    private (AGENTS.md privacy rule, fail closed). An absent file is index
    staleness and reads as unmarked, as it always has here.

    `on_decode_error` keeps #68's reporting channel: when the marker could not
    be read and the caller has a recorder, the file is read once more through
    `read_record` so a not-UTF-8 file is reported by path and the refusal can
    name the encoding as its cause."""
    value, trouble = read_restriction_marker(record_path, missing_ok=True)
    if trouble is None:
        return value, False
    if on_decode_error is not None:
        try:
            read_record(record_path, on_decode_error=on_decode_error)
        except Exception:   # noqa: BLE001 - reporting only; the verdict stands
            pass
    return None, True


def _person_record_flagged(archive_root: Path, rel_path: str, on_decode_error=None) -> bool:
    """True when one person record's file says `restricted:` (any value) or
    cannot be trusted to say it (`_record_marker`, fail closed).

    The index carries no person-level `restricted`, so the file is read."""
    value, unreadable = _record_marker(archive_root / rel_path, on_decode_error)
    return unreadable or _is_restricted_value(value)


def _chain_flagged_record(conn: sqlite3.Connection, archive_root: Path, pid: str, *,
                          on_decode_error=None) -> dict | None:
    """The first record on `pid`'s merge chain whose file is flagged by
    `_person_record_flagged`, or None.

    An old merged id is the person it was merged into (SPEC §9), so a link
    using it must obey the survivor's `restricted:` marker, not just the
    tombstone's (#237). Every record on the chain is checked: a marker on any
    of them withholds. An id the index does not hold is not checked, as
    before; a broken chain's stand-in has no file, and `person_is_living`
    already treats it as living. The profile-body refusals use this, because
    they name the record to fix; the generated items read the same rule from
    `_lib.export_privacy` (`_claim_verdict`)."""
    for rec in person_merge_chain(conn, pid):
        rel = rec.get('path')
        if not rel:
            continue
        if _person_record_flagged(archive_root, rel, on_decode_error):
            return rec
    chain = person_merge_chain(conn, pid)
    if chain:
        return _merged_record_flagged(conn, archive_root, chain[-1]['id'],
                                      on_decode_error=on_decode_error)
    return None


def _merged_record_flagged(conn: sqlite3.Connection, archive_root: Path, pid: str, *,
                           on_decode_error=None) -> dict | None:
    """The first record MERGED INTO `pid` whose file is flagged, or None.

    `fha index` hands a tombstone's claims to its survivor (SPEC §9), so a
    `restricted:` marker on the tombstone - the same person's request, made
    under the old record - must still withhold the survivor, or those claims
    would publish under the survivor's name (#304 review). The map is
    `_lib.index_merge_survivors`, the one the index wrote the claims with."""
    for tid in merged_into_survivor(index_merge_survivors(conn), pid):
        row = conn.execute('SELECT id, name, path FROM persons WHERE id = ?', (tid,)).fetchone()
        if row is None or not row['path']:
            continue
        if _person_record_flagged(archive_root, row['path'], on_decode_error):
            return {'id': row['id'], 'name': row['name'], 'path': row['path']}
    return None


def _broken_merge_notes(conn: sqlite3.Connection, text: str) -> list[str]:
    """One plain note per person the profile body links whose merge record is
    broken: a `merged_into:` that loops back or names a person not in the
    index. There is no survivor to read, so the export treats them as living
    - a dead ancestor shown as [living person] for no visible reason - and
    the note names the line to fix, as `fha site` does."""
    _, extra_pids = _resolve_wikilink_ids(conn, text)
    pids = sorted({normalize_id(t) for t in extract_token_ids(text) if id_type_of(t) == 'P'}
                  | extra_pids)
    notes: list[str] = []
    seen: set[str] = set()
    for pid in pids:
        chain = person_merge_chain(conn, pid)
        if not chain or merge_survivor(chain) is not None:
            continue
        culprit = chain[-2]     # the last real record: its merged_into: is the broken one
        if culprit['id'] in seen:
            continue
        seen.add(culprit['id'])
        why = ('its chain of merges loops back on itself' if chain[-1]['broken'] == 'loop'
               else f'no person {fmt_id_display(chain[-1]["id"])} is in the index')
        notes.append(
            f'{chain[0]["name"] or fmt_id_display(pid)} ({fmt_id_display(pid)}) is recorded '
            f'as merged into another person, but {why}, so there is no way to tell who '
            f'they really are. WikiTree shows them as [living person] and will not name '
            f'them. Fix the `merged_into:` line in {culprit["path"] or "their record"}, '
            f'then run `fha index` and `fha wikitree` again.')
    return notes


def _restricted_name_refs(conn: sqlite3.Connection, archive_root: Path, text: str) -> list[tuple[str, str]]:
    """Prose references whose visible text is a restricted name variant (a deadname).

    A deadname (SPEC §18) is a restricted NAME of a person who may not themselves
    be restricted, so `_restricted_person_refs` (which checks the person record's
    own `restricted` marker) misses it. Two written forms would print the name
    verbatim, and both are caught here:

      - a name-style wikilink, `[[Deadname]]`: the alias layer resolves it, but
        `_render_tokens` re-emits a non-ID wikilink untouched;
      - an ID token with an in-token display, `[[P-x|Deadname]]` (or the legacy
        `[P-x|Deadname]`): `_render_tokens` re-emits the display as link text.

    WikiTree is public with no opt-in, so either form must block the export.
    Returns (person_id_display, deadname) pairs for the cleanup message."""
    variant_cache: dict[str, set[str]] = {}

    def _restricted_variants(pid: str) -> set[str]:
        """Restricted name values from pid's record file, as `same_name_key`
        gives them, so a copy typed with two spaces or with its accent as a
        separate mark still matches (every
        name field, `_lib.person_restricted_names`)
        (the index carries no name-level `restricted`), memoized per export. An
        absent or unreadable record contributes no variants here, but that is not
        a leak: every deadname reference resolves to a P-id (name-link alias or
        `[[P-id|...]]` token), and `_restricted_person_refs` - which runs first
        and now fails closed on an unreadable record - already refuses the export
        when the linked person's record cannot be read."""
        if pid not in variant_cache:
            values: set[str] = set()
            # An old merged id is the survivor: their restricted names bind
            # it too (#237), so every record on the merge chain is read.
            for prow in person_merge_chain(conn, pid):
                if not prow.get('path'):
                    continue
                try:
                    meta = read_record(archive_root / prow['path'])['meta']
                except Exception:
                    meta = {}
                # Every name field, not only name_variants: a restricted
                # birth or married name is as private (SPEC §9).
                values |= person_restricted_names(meta)
            variant_cache[pid] = values
        return variant_cache[pid]

    # A bare [[Zoë  Quenby]] typed with two spaces, or with its accent as a
    # separate mark, names the same person as the private name the index
    # holds, so the alias table is also read by `same_name_key` (built once,
    # only when a name-link needs it).
    alias_by_key: dict[str, set[str]] | None = None

    def _alias_candidates(target: str, key: str) -> list[str]:
        nonlocal alias_by_key
        ids = [row['canonical_id'] for row in conn.execute(
            'SELECT canonical_id FROM aliases WHERE alias = ? COLLATE NOCASE',
            (target,),
        ).fetchall()]
        if alias_by_key is None:
            alias_by_key = {}
            for row in conn.execute('SELECT alias, canonical_id FROM aliases').fetchall():
                alias_by_key.setdefault(same_name_key(row['alias'] or ''), set()).add(
                    row['canonical_id'])
        ids += sorted(alias_by_key.get(key, set()) - set(ids))
        return ids

    flagged: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in _WIKILINK_TARGET_RE.finditer(text):
        target = m.group(1).split('#', 1)[0].strip()
        if not target or is_valid_id(target):
            continue
        # The display half `[[Public Name|Deadname]]` publishes "Deadname". A
        # name-target wikilink whose display is a restricted variant of the
        # resolved person leaks the deadname even though the target itself is a
        # public name - so check both halves against the person's variants.
        display = (m.group(2) or '').split('#', 1)[0].strip()
        key = same_name_key(target)
        disp_key = same_name_key(display)
        if key in seen and (not disp_key or disp_key in seen):
            continue
        # An ambiguous alias resolves to EVERY candidate, so collect every
        # person whose restricted variants match - the cleanup message must
        # name each of them. (A `break` after the first match here once
        # silently dropped the rest of the list - round-2 finding 19/X4.)
        matched_ids: set[str] = set()
        for cid in _alias_candidates(target, key):
            if not cid or id_type_of(cid) != 'P' or cid in matched_ids:
                continue
            variants = _restricted_variants(cid)
            if key in variants:
                flagged.append((fmt_id_display(cid), target))
                matched_ids.add(cid)
            elif disp_key and disp_key in variants:
                flagged.append((fmt_id_display(cid), display))
                matched_ids.add(cid)
        if matched_ids:
            seen.add(key)
            if disp_key:
                seen.add(disp_key)
    # In-token displays name their person by ID, so the variant check goes
    # straight to that person's record - no alias lookup involved.
    for tid, display, _fragment, _span in extract_tokens(text):
        if not display or id_type_of(tid) != 'P':
            continue
        key = same_name_key(display)
        if not key or key in seen:
            continue
        pid = normalize_id(tid)
        if key in _restricted_variants(pid):
            flagged.append((fmt_id_display(pid), display.strip()))
            seen.add(key)
    return flagged


def _living_person_refs(conn: sqlite3.Connection, text: str) -> list[sqlite3.Row]:
    """Living persons reached by a name-style wikilink in the profile body.

    `living: unknown` counts as living (SPEC §19 - uncertainty is safe by
    default). `_render_tokens` redacts a living person only behind an ID token;
    a `[[Ken Smith]]` name-link is not an ID token, so it would pass through as
    literal text naming a living person. Name-links already resolve through the
    alias layer for the restricted scans above; this is the same resolution
    pass consulting `living`. The posture is the scanner family's: fail closed
    with a refusal naming the person and the fix, never a silent rewrite -
    in-place redaction is the ID-token path's contract, while every name-link
    privacy hit in this exporter is surfaced for the human to clean up (usually
    by pinning the link to its `[[P-id]]` token). Ambiguous names resolve to
    every candidate, so one living candidate is enough to refuse."""
    _, extra_pids = _resolve_wikilink_ids(conn, text)
    if not extra_pids:
        return []
    placeholders = ','.join('?' * len(extra_pids))
    rows = conn.execute(
        f"SELECT id, name FROM persons WHERE id IN ({placeholders}) ORDER BY id",
        sorted(extra_pids),
    ).fetchall()
    # Merges followed: a name that resolves to a merged duplicate of a
    # living person names that living person (#237).
    carried = living_carried_to_survivors(conn)
    return [r for r in rows if person_is_living(conn, r['id'], carried=carried)]


# ── Rendering ────────────────────────────────────────────────────────────────────

# The AI-DRAFT prose exclusion (strip_unaccepted_drafts) lives in _lib - one
# implementation shared with fha site, fail-closed on damaged markers.
# Consumed in _wikitree_payload below.


# The generated Sources list, and a picture or note shown inside the page, as
# `_strip_archive_only_lines` finds them.
_SOURCES_LIST_RE = re.compile(
    r'<!-- GENERATED-BEGIN sources-index\b.*?<!-- GENERATED-END sources-index -->', re.S)
_SOURCES_LIST_NOTE_RE = re.compile(
    r'^(?:<!-- GENERATED-(?:BEGIN|END) [^\n]*-->|\*\(Generated by [^\n]*\)\*)[ \t]*(?:\n|$)', re.M)
_RECORD_PATH_TAIL_RE = re.compile(r'[ \t]+- sources/[^\n]*\.md[ \t]*$', re.M)
# `![[target|label]]` or `![label](address)`, the second also as the face of a
# link (`[![label](small)](large)`). An address may hold one pair of brackets.
_ADDRESS = r'\((?:[^()\n]|\([^()\n]*\))*\)'
_MD_PICTURE = rf'!\[(?P<alt%s>(?:[^\[\]\n]|\[[^\[\]\n]*\])*)\](?P<url%s>{_ADDRESS})'
_EMBED_RE = re.compile(
    r'!\[\[(?P<target>[^\[\]|\n]+)(?:\|(?P<label>[^\n]*?))?\]\]'
    rf'|\[[ \t]*{_MD_PICTURE % (1, 1)}[ \t]*\]{_ADDRESS}|{_MD_PICTURE % (2, 2)}')
_BARE_LINE_RE = re.compile(r'[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d+[.)])[ \t]*)?')
# A comment, or code that shows one: the code is matched first, and kept.
_COMMENT_OR_CODE_RE = re.compile(
    r'^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n(?:.*?^ {0,3}(?P=fence)[`~]*[ \t]*$|.*\Z)'
    r'|`[^`\n]+`|<!--(?P<comment>.*?)-->', re.S | re.M)
# The comments tools and the person template write, by first and last words
# (older templates too), so one he added a note to is still named as his.
_TOOL_COMMENT_RE = re.compile(
    r'GENERATED-(?:BEGIN|END)\b.*'
    r'|The summary lines \(Born, Died, Married, Parents, Children\) go here\.'
    r'.* the tools will leave them alone\.'
    r'|A quick summary\. Point at the source for each fact .* delete the rest\.'
    r'|Recording a job, home, school, .* mention them in the Biography below\.'
    r'|Generated by a tool \(`fha views sources-index`\), .* nothing to do here now\.'
    r'|To keep one note out of anything you share, .* and your local preview\.')
_PICTURE_SIZE_RE = re.compile(r'\d+(?:x\d+)?')


def _short(text: str) -> str:
    return text if len(text) <= 100 else text[:97].rstrip() + '...'


def _tidy_cut(line: str) -> str | None:
    """A line whose cut parts are marked `\\0`, with the gaps they leave
    closed; None when nothing but its bullet is left."""
    line = re.sub(r'[ \t]*\0(?=[ \t]*[.,;:)]|[ \t]*$)', '', line)
    line = re.sub(r'\0[ \t]*', '', line).rstrip()
    return None if _BARE_LINE_RE.fullmatch(line) else line


def _strip_comments(body: str) -> tuple[str, list[str]]:
    """Cut each `<!-- ... -->`, which his own pages never show but WikiTree
    would keep in the text, and return the page and what he wrote in them.
    Code that shows a comment stays."""
    cut: list[str] = []

    def _drop(m: re.Match) -> str:
        if m['comment'] is None:
            return m.group(0)
        words = ' '.join(m['comment'].split())
        if words and not _TOOL_COMMENT_RE.fullmatch(words):
            cut.append(_short(words))
        return '\0'

    lines = [_tidy_cut(line) if '\0' in line else line
             for line in _COMMENT_OR_CODE_RE.sub(_drop, body).split('\n')]
    return '\n'.join(line for line in lines if line is not None), cut


def _strip_embeds(body: str) -> tuple[str, list[str]]:
    """Cut each picture, recording or note shown inside the page, which
    WikiTree does not have, and return the page and what was cut, named by
    its label and file.

    The words beside it on the line stay; the label is the picture's own and
    goes with it. A line left with nothing but its bullet goes too. "He
    won![[s-…]]" is his exclamation mark and a citation, not a picture.
    """
    cut: list[str] = []
    lines: list[str] = []
    for line in body.split('\n'):
        found = False

        def _drop(m: re.Match) -> str:
            nonlocal found
            target = (m['target'] or m['url1'] or m['url2'] or '').strip()
            if (m['target'] and m.start() and line[m.start() - 1].isalnum()
                    and id_type_of(target) in ('S', 'C')):
                return m.group(0)
            found = True
            label = (m['label'] or m['alt1'] or m['alt2'] or '').strip()
            # `\\|` is how a label's bar is typed inside a table.
            target = target.rstrip('\\') if m['target'] else target[1:-1].strip()
            cut.append(f'"{label}" ({target})'
                       if label and not _PICTURE_SIZE_RE.fullmatch(label) else target)
            return '\0'

        text = _EMBED_RE.sub(_drop, line)
        if not found:
            lines.append(line)
            continue
        text = _tidy_cut(text)
        if text is not None:
            lines.append(text)
    return '\n'.join(lines), cut


def _strip_archive_only_lines(body: str) -> tuple[str, list[str], list[str]]:
    """Cut what only means something inside the archive; return the page,
    the pictures and notes it showed, and the comments he typed, for the
    owner to be told of.

    What he pastes into WikiTree is read by strangers, so the page must not
    open with "This person's record - yours to write", nor list each source
    with the path of a file on his computer, nor show the raw
    `![[portrait.jpg]]` of a picture WikiTree does not have. The Sources list
    itself stays: each entry keeps its title and its citation.
    """
    body = strip_purpose_block(body.replace('\r\n', '\n'))
    body = _SOURCES_LIST_RE.sub(
        lambda m: _RECORD_PATH_TAIL_RE.sub('', _SOURCES_LIST_NOTE_RE.sub('', m.group(0))), body)
    body, comments = _strip_comments(body)
    body, embeds = _strip_embeds(body)
    return body, embeds, comments


def _convert_heading(line: str) -> str | None:
    """Markdown heading → WikiTree heading. The H1 (page title) is dropped
    (the wiki page title already carries the name). Returns None to drop the line."""
    m = re.match(r'^(#{1,6})\s+(.*)$', line)
    if not m:
        return line
    level = len(m.group(1))
    text = m.group(2).strip()
    if level == 1:
        return None
    eq = '=' * level
    return f'{eq} {text} {eq}'


def _render_tokens(
    conn: sqlite3.Connection, text: str, used_sources: list[str], person_cache: dict,
    places: SharedPlaceNames | None = None,
) -> str:
    """Render all citation tokens in `text` left to right.

    `[[S-id]]` → self-closing ref (and registered in `used_sources`); `[[P-id]]` →
    a WikiTree link, folded onto a preceding "Name " when the prose already
    names the person (so "Margaret A. Cole [[P-id]]" doesn't render the name
    twice); `[[L-id]]` → place name, or for a restricted place the name of
    the nearest place above it that is not, or nothing (SPEC §15); anything
    else → the display id.

    When the human wrote the display *inside* the token (`[[P-id|Margaret Cole]]`),
    that display is explicit - use it as the link text and suppress the
    preceding-name folding (the fold exists only to avoid printing an
    already-present name twice, which doesn't apply when the name is in-token).
    Both bracket forms and the legacy single-bracket `[P-id]` flow through here."""
    out: list[str] = []
    pos = 0
    claim_source = claim_source_lookup(conn)
    for pid_raw, display, _fragment, (start, end), named in extract_link_tokens(text):
        out.append(text[pos:start])
        pos = end
        pid = normalize_id(pid_raw)
        kind = id_type_of(pid)
        if kind in ('C', 'S'):
            # A claim link cites the source that holds the claim (SPEC §8.7);
            # a source merged into another is the one that was kept (SPEC §9).
            sid = token_source_id(pid, named, claim_source)
            if sid:
                pid, kind = sid, 'S'
        if kind == 'S':
            if pid not in used_sources:
                used_sources.append(pid)
            out.append(f'<ref name="{fmt_id_display(pid)}"/>')
        elif kind == 'P':
            name, forms, wikitree_id, living = _person_info(conn, pid, person_cache)
            if living in ('true', 'unknown'):
                # Privacy: strip a preceding prose name; never emit the in-token
                # display name either (it is simply not appended).
                redacted = _redact_living_name(''.join(out), forms) if forms else None
                if redacted is not None:
                    out = [redacted]
                out.append('[living person]')
            elif display:
                # Explicit in-token display: use it as the link text, no folding.
                out.append(_person_token_form(pid, display, wikitree_id))
            else:
                folded = _fold_preceding_name(''.join(out), forms, wikitree_id) if forms else None
                if folded is not None:
                    out = [folded]
                else:
                    out.append(_person_token_form(pid, name, wikitree_id))
        elif kind == 'L':
            if places is None:
                places = export_place_names(conn)
            shown = places.shown(None, pid)[1]
            if shown != pid:
                # A link to a private address is the tools' reference: its
                # town, never the words typed for it.
                if shown is None:
                    continue
                pid, display = shown, None
            if display:
                out.append(display)
            else:
                row = conn.execute('SELECT name FROM places WHERE id = ?', (pid,)).fetchone()
                out.append(row['name'] if row and row['name'] else fmt_id_display(pid))
        elif kind == 'E':
            # Normally gone already (`unlink_event_links`); never the code.
            words = (display or '').strip()
            out.append('' if id_type_of(words) else words)
        else:
            out.append(display or fmt_id_display(pid))
    out.append(text[pos:])
    # Collapse runs of spaces left where a redundant cross-ref token was dropped.
    return re.sub(r' {2,}', ' ', ''.join(out))


def _split_sentences(text: str) -> list[str]:
    """Prose as its sentences (`_lib.sentence_spans`), at least one."""
    return [text[a:b].strip() for a, b in sentence_spans(text)] or ['']


def _transform_line(
    conn: sqlite3.Connection, line: str, spacetime: dict[str, tuple[str, str]],
    used_sources: list[str], person_cache: dict,
    places: SharedPlaceNames | None = None,
) -> str:
    """Transform one prose line: spacetime-wrap qualifying sentences, then render tokens."""
    # WikiTree never carries events (SPEC §21a invariant 4): a biography's
    # "[[e-…|the Fairview wedding]]" goes out as the words the owner typed,
    # never the event's own title or code, and a bare event link not at all.
    line = unlink_event_links(line)
    out_sentences: list[str] = []
    for sentence in _split_sentences(line):
        sids = cited_source_ids(sentence, claim_source_lookup(conn))
        rendered = _render_tokens(conn, sentence, used_sources, person_cache, places)
        if len(sids) == 1 and sids[0] in spacetime:
            loc, date = spacetime[sids[0]]
            # Only annotate when the claim's year actually appears in the sentence.
            # A source can be cited in several sentences while contributing one
            # dated+placed claim; without this guard the (e.g. marriage) date
            # would be stamped onto an unrelated (e.g. birth) sentence that
            # merely shares the citation.
            year = date[:4]
            if year and year in sentence:
                loc_attr = loc.replace('"', '&quot;')
                rendered = (
                    f'<span class="spacetime" data-loc="{loc_attr}" data-date="{date}">'
                    f'{rendered}</span>'
                )
        out_sentences.append(rendered)
    return ' '.join(out_sentences)


def _claim_attr(conn: sqlite3.Connection, claim: sqlite3.Row, attr: str,
                places: SharedPlaceNames | None = None) -> str:
    """One field of a claim for an infobox template. A claim at a restricted
    place gives the nearest place above it that is not (SPEC §15)."""
    if attr == 'date':
        return claim['date_edtf'] or ''
    if attr == 'value':
        return claim['value'] or ''
    if attr == 'place':
        places = places if places is not None else export_place_names(conn)
        place_text, place_id = places.shown(claim['place_text'], claim['place_id'])
        if place_text:
            return place_text
        if place_id:
            row = conn.execute('SELECT name FROM places WHERE id = ?', (place_id,)).fetchone()
            return (row['name'] or '') if row else ''
    return ''


def _render_templates(
    conn: sqlite3.Connection, archive_root: Path, pid: str, templates: dict,
    privacy: ExportPrivacy | None = None, places: SharedPlaceNames | None = None,
) -> list[str]:
    """Render infobox templates for the subject from the claim-type hooks file.

    Judged by who each claim names (`_claim_verdict`, the shared rule the
    site and GEDCOM read): a claim about a living or possibly-living person,
    or naming a record-restricted one, is skipped; a claim about the
    deceased subject that also names a living godparent or witness is kept
    with its `value` text left out, since that wording usually names him. A
    template field can carry a claim's value/place text, and this generated
    surface is never seen by the body-prose privacy scans.

    Negated claims are excluded (COALESCE(c.negated, 0) = 0), same as
    `_spacetime_index`: an infobox template ({{Birth|place=...}}) is a
    structured machine-fact, so a negated claim - "not born in Topeka" -
    would emit the positive field the claim denies.

    So is a VITAL claim that is a record of somebody else the claim also names
    (`_lib.claim_is_own_vital`, #126). Same argument one step further along: a
    birth certificate names the baby AND both parents, and {{Birth|place=...}}
    published on the mother's profile asserts her birthplace, in a field
    another site will read as data. Only birth/death/marriage/baptism/burial
    are scoped - a `residence` or `census` claim naming a household is about
    everyone in it, which is the whole point of listing them.

    What is private is read once through `_lib.export_privacy` (`privacy`,
    read here when the caller has none), the reader `fha gedcom` uses, so
    the infobox and the GEDCOM file agree (#438): a claim marked
    `restricted:`, and a claim from a source whose record file says
    `restricted:` (any value) or cannot be read, are both left out.
    """
    if not templates:
        return []
    if privacy is None:
        privacy = export_privacy(conn, archive_root)
    rows = conn.execute(
        """
        SELECT c.id, c.source_id, c.type, c.subtype, c.date_edtf, c.place_id, c.place_text, c.value
        FROM claim_persons cp
        JOIN claims c ON cp.claim_id = c.id
        JOIN sources s ON s.id = c.source_id
        WHERE cp.person_id = ? AND c.status = 'accepted'
          AND COALESCE(c.negated, 0) = 0
          AND COALESCE(s.restricted, 0) = 0
          AND COALESCE(s.source_type, '') != 'dna'
          AND COALESCE(s.publication_ok, 1) != 0
        ORDER BY cp.rowid
        """,
        (pid,),
    ).fetchall()
    own_vital: dict[str, list[str] | None] = {}
    rows = [r for r in rows
            if r['type'] not in VITAL_TYPES
            or claim_is_own_vital(conn, pid, r['id'], r['type'], own_vital)]
    rows = [r for r in rows if not _claim_restricted(r, privacy)]
    carried = living_carried_to_survivors(conn)
    verdicts = {r['id']: _claim_verdict(conn, privacy, r['id'], r['type'], carried) for r in rows}
    rows = [r for r in rows if verdicts[r['id']] != CLAIM_WITHHELD]
    words = export_line_words(conn, archive_root, privacy)
    out: list[str] = []
    for c in rows:
        spec = templates.get(c['type'])
        if not isinstance(spec, dict):
            continue
        name = spec.get('template')
        if not name:
            continue
        fields = spec.get('fields') or {}
        parts = [str(name)]
        if isinstance(fields, dict):
            for wt_field, claim_attr in fields.items():
                if str(claim_attr) == 'value' and verdicts[c['id']] == CLAIM_UNWORDED:
                    continue
                if places is None:
                    places = export_place_names(conn)
                val = _claim_attr(conn, c, str(claim_attr), places)
                if str(claim_attr) == 'value':
                    val = words(val)     # it may link someone the claim does not list
                if val:
                    parts.append(f'{wt_field}={val}')
        rendered = '{{' + '|'.join(parts) + '}}'
        if rendered not in out:
            out.append(rendered)
    return out


def _claim_restricted(row: sqlite3.Row, privacy: ExportPrivacy) -> bool:
    """Whether one claim row (`id`, `source_id`) is private by its own
    `restricted:` marker or its source's, as `fha gedcom` judges it: the
    sets `_lib.export_privacy` read (#438). The index's own restricted=1,
    DNA and `publication_ok: false` sources are the SQL filters' job."""
    return (normalize_id(str(row['id'])) in privacy.restricted_claims
            or (bool(row['source_id']) and row['source_id'] in privacy.restricted_sources))


def _claim_verdict(
    conn: sqlite3.Connection, privacy: ExportPrivacy, claim_id: str, claim_type: str | None,
    carried=None,
) -> str:
    """What WikiTree may do with one claim, by who it names: the shared
    rule (`_lib.claim_people_verdict`, SPEC §21) with WikiTree's own
    readers. Living means `person_is_living` (living or unknown, merges
    followed), or a number with no record; restricted means anyone on a named person's merge chain is in
    `privacy.restricted_persons` - a record-file `restricted` marker (any
    value, including by-request), or a record that could not be read to
    check (fail closed) - the set `fha gedcom` reads (#438).

    This guards generated surfaces the body-prose privacy scans never see
    (Research Notes items, infobox templates): there the right posture is a
    silent withhold, not a refusal naming the person - these are optional
    generated items, not authored prose the human must clean up.

    `carried` is as for `person_is_living`: read once by a caller with many claims.
    """
    # Merges followed (#237): a claim naming an old merged id names the
    # survivor, so the survivor's marker withholds it. `export_privacy`
    # already counts a survivor a restricted record was merged into.
    return indexed_claim_verdict(
        conn, claim_id, claim_type,
        withheld=lambda pid: (person_is_living(conn, pid, carried=carried)
                              or not person_merge_chain(conn, pid)),
        restricted=lambda pid: any(r['id'] in privacy.restricted_persons
                                   for r in person_merge_chain(conn, pid)))


def _research_notes_lines(
    conn: sqlite3.Connection, archive_root: Path, pid: str,
    privacy: ExportPrivacy | None = None,
) -> list[str]:
    """Recast the subject's parked claims (`suggested` with a reviewed:
    date, SPEC §8.1) as open research
    questions for WikiTree collaborators (owner decision 2026-07-22).

    WikiTree's convention keeps uncertain or conflicting information in a
    Research Notes section, and the point of exporting there is
    collaboration - so a claim the archive has looked at but cannot settle
    (the parked verdict, SPEC §8.1) goes out as a question another
    researcher can pick up, never as fact. The facts elsewhere in the
    export stay accepted-only.

    Privacy mirrors `_render_templates`' source guards (restricted, by any
    value / DNA / publication_ok:false withhold the item entirely - the
    claim's wording likely derives from the withheld source), plus: a restricted claim
    never exports, and only a claim naming nobody withheld exports
    (`_claim_verdict` says `CLAIM_SHOWN`). A claim naming any living or
    possibly-living person is withheld, even one the site keeps without
    its wording: the subject is already confirmed deceased by the export's
    refusal gate, but this item IS the claim's wording and its source's
    title, which name the others. A claim naming a person whose RECORD
    carries a restricted marker, deceased by-request people included, is
    withheld too (the body-prose restricted scans never see these
    generated items, so the guard lives here). Sources are named in plain text, not via the
    <ref> machinery - that stays reserved for cited facts.
    """
    rows = conn.execute(
        f"""
        SELECT DISTINCT c.id, c.source_id, c.type, c.value, c.date_edtf, c.date_min, s.title AS source_title
        FROM claim_persons cp
        JOIN claims c ON cp.claim_id = c.id
        LEFT JOIN sources s ON s.id = c.source_id
        WHERE cp.person_id = ? AND {PARKED_CLAIM_SQL}
          AND COALESCE(s.restricted, 0) = 0
          AND COALESCE(s.source_type, '') != 'dna'
          AND COALESCE(s.publication_ok, 1) != 0
        ORDER BY {claim_date_order_sql('c')}
        """,
        (pid,),
    ).fetchall()
    if privacy is None:
        privacy = export_privacy(conn, archive_root)
    rows = [r for r in rows if not _claim_restricted(r, privacy)]
    # A claim naming anyone living or restricted is withheld, merges
    # followed: a claim written with a merged duplicate's old id names the
    # survivor (#237).
    carried = living_carried_to_survivors(conn)
    rows = [r for r in rows
            if _claim_verdict(conn, privacy, r['id'], r['type'], carried) == CLAIM_SHOWN]
    items: list[str] = []
    words = export_line_words(conn, archive_root, privacy)
    for r in rows:
        value = words(r['value'])
        if not value:
            continue      # only a note to himself: nothing to ask
        line = f"* Unconfirmed: {value}"
        if r['date_edtf']:
            line += f" ({r['date_edtf']})"
        if title := words(r['source_title']):
            line += f' - noted in "{title}"'
        line += '. Not yet verified - corroboration welcome.'
        items.append(line)
    return items


def _split_by_decode_failure(archive_root: Path, rows, undecodable: list) -> tuple[list, list]:
    """Split flagged rows into (could not be decoded, everything else).

    The scans fail closed on both, and rightly - but the two need different
    sentences. A record that says `restricted:` asks the human to remove or
    rewrite a reference; a record that is merely saved in another codepage has
    nothing to remove, and telling them to remove it hands them a refusal they
    can never clear. Membership is by path against the run's shared
    `undecodable` list, so nothing is read a second time to ask.

    Only the DECODE failure is split out. A record that decoded and then would
    not parse stays with the restricted rows and keeps their sentence, as it
    always has: its defect is inside the file, where the human is being sent
    anyway, and `fha lint` names the parse error. Widening this to a third
    cause is a separate change to these scans' return contract, not part of
    #68.
    """
    paths = set(undecodable)
    cannot_read = [r for r in rows if r['path'] and (archive_root / r['path']) in paths]
    ids = {r['id'] for r in cannot_read}
    return cannot_read, [r for r in rows if r['id'] not in ids]


def _wikitree_payload(archive_root: Path, pid: str) -> dict:
    """
    Render the WikiTree-dialect markup for one curated person. Returns:
      {'status': 'ok'|'not-found'|'not-curated'|'living-subject'|'restricted-subject'|
       'unreadable-subject'|'restricted-sources'|'restricted-people'|'restricted-names'|
       'living-people'|'broken-draft-marker'|'no-index'|'bad-args',
       'text': str|None, 'messages': [str, ...]}

    Three of those statuses name the SCAN that refused, not the marker value
    it found, because a record this export cannot read is refused by the same
    scan and for the same reason as a restricted one (fail closed, AGENTS.md
    privacy rule): 'unreadable-subject' is the subject's own record unreadable
    OR not valid UTF-8; 'restricted-sources' / 'restricted-people' likewise
    cover a cited source or linked person that may not be published or could
    not be read to tell. The `messages` say which of those actually happened -
    and must, since "remove the restriction" is not a fix a human can apply to
    a file whose only defect is its encoding.
    """
    if not is_valid_id(pid) or id_type_of(pid) != 'P':
        return {'status': 'bad-args', 'text': None,
                'messages': [f'ERROR: {pid!r} is not a valid p-id. p-ids look like p-2b3c4d5e6f.']}

    conn = open_index_db(archive_root, _REQUIRED_TABLES, strict=True)
    if conn is None:
        return {'status': 'no-index', 'text': None, 'messages': []}

    try:
        person = conn.execute(
            'SELECT id, name, tier, living, path, status FROM persons WHERE id = ?', (pid,)
        ).fetchone()
        if person is None:
            return {'status': 'not-found', 'text': None, 'messages': []}
        if person['status'] == 'merged':
            return {'status': 'merged', 'text': None,
                    'messages': [f'{fmt_id_display(pid)} is a merged record - export the active identity instead.']}
        if person['tier'] != 'curated':
            return {'status': 'not-curated', 'text': None,
                    'messages': [f'{fmt_id_display(pid)} is not curated - wikitree exports curated profiles only.']}
        # person_is_living follows the merge both ways (#304 review): a
        # record merged into this one that says `living: true` counts too.
        if person['living'] in ('true', 'unknown') or person_is_living(conn, pid):
            return {'status': 'living-subject', 'text': None,
                    'messages': [
                        f'{fmt_id_display(pid)} has living={person["living"]}; '
                        'wikitree refuses living/unknown subjects (external-facing output).'
                        if person['living'] in ('true', 'unknown') else
                        carried_living_message(conn, pid, 'wikitree refuses living subjects (external-facing output)')
                    ]}

        # The subject's own restriction marker lives in this record, not the
        # index. read_record does not raise on a malformed record - it returns
        # parse_errors with empty/partial meta, which would slip a `restricted:`
        # (or a whole record) past every check below and publish it. Refuse
        # before any privacy scan runs: a subject whose record we cannot read is
        # assumed private (AGENTS.md privacy rule, fail closed).
        #
        # A record whose BYTES are not UTF-8 (#68's residual gap) is the same
        # "cannot confirm the privacy markers" case, not a different one - so
        # it gets the on_decode_error channel (see `_lib.read_record`'s
        # docstring) rather than letting the bare read raise, and the same
        # 'unreadable-subject' refusal, worded for the actual cause instead of
        # a parse error.
        #
        # ONE recorder serves this read and the two privacy scans below, the
        # shape `fha index`'s build uses: every record this export opens
        # reports through the same list, so the refusal that fires can say
        # which file could not be read no matter which read found it.
        undecodable: list[Path] = []
        note_undecodable = undecodable_file_recorder(undecodable)
        rec = read_record(archive_root / person['path'],
                          on_decode_error=note_undecodable)
        if rec['undecodable']:
            return {'status': 'unreadable-subject', 'text': None,
                    'messages': [
                        f"{fmt_id_display(pid)}'s record ({person['path']}) is not saved as "
                        'UTF-8 text, so WikiTree could not read the `restricted:` marker '
                        'that decides whether this profile may be published at all, and '
                        f'will not publish from a record it could not read. {_NOT_UTF8_ADVICE}'
                    ]}
        if rec['parse_errors']:
            detail = '; '.join(msg for _, msg in rec['parse_errors'])
            return {'status': 'unreadable-subject', 'text': None,
                    'messages': [
                        f"{fmt_id_display(pid)}'s record ({person['path']}) could not be "
                        f'fully read ({detail}); WikiTree will not publish from a record whose '
                        'privacy markers may be unreadable. Fix the record - run '
                        '`fha lint` to pinpoint the parse error - then export again.'
                    ]}
        # The two shapes `parse_errors` never reports (#267 review): no
        # frontmatter block at all, or one that is not a block of fields.
        # Both read as "no restricted: marker", so they get the same refusal.
        _subject_marker, subject_trouble = read_restriction_marker(
            archive_root / person['path'])
        if subject_trouble is not None:
            return {'status': 'unreadable-subject', 'text': None,
                    'messages': [
                        f"{fmt_id_display(pid)}'s record ({person['path']}) could not be "
                        f'read for its privacy marker ({subject_trouble}); WikiTree will not '
                        'publish from a record that cannot say whether it is private. Fix '
                        'the record - run `fha lint` to see what is wrong - then export again.'
                    ]}
        # Unaccepted AI-DRAFT prose is not-yet-content: exclude it BEFORE the
        # privacy scans, so a citation or link that lives only inside a draft
        # cannot refuse the export of the accepted remainder, and no draft
        # text or marker ever reaches the wiki markup. This is a silent
        # exclusion, not a refusal - a draft is a normal in-progress state,
        # not a privacy defect the human must clean up first. A DAMAGED
        # marker is the one exception: the stripper can no longer tell draft
        # from accepted prose, so the export refuses (fail closed) rather
        # than risk shipping unaccepted text - same refusal family as the
        # privacy scans below.
        #
        # A `<!-- private -->` fence is withheld in the same pass. The
        # profile template tells the genealogist a fenced note stays "out of
        # a shared copy", and a public wiki is the most shared copy there is
        # - a hunch about a living cousin he fenced off must never be
        # published. `withhold_private_and_drafts` resolves the fence over
        # the WHOLE body (an opener above a heading still covers the text
        # below it) and computes both exclusions from the original text, so
        # neither erases what the other needs: a draft cut back to its
        # heading cannot strand fenced text, and a fence around a draft's
        # last paragraph cannot hide the marker that withholds the rest of
        # the draft (round-1 review of #305). Fenced text is not going out,
        # so like a draft it is gone before the privacy scans and cannot
        # refuse the export. One constraint on the order: the older Research Notes
        # scaffold placeholder embeds a `<!-- private -->` EXAMPLE, so
        # unfilled sections are cut from the untouched body first - after
        # the fence pass the placeholder no longer matches, and the rest of
        # the template's instructions would be published.
        # The generated summary region (SPEC §16) restates claims the
        # infobox templates below already carry, unfiltered: never exported.
        body = strip_generated_region(rec['body'], SUMMARY_REGION)
        # The Sources list names each source's event (`fha views
        # sources-index`); WikiTree ignores events (SPEC §21a), and a
        # restricted wedding's title must not reach the public page.
        body = strip_source_event_notes(body)
        body = strip_unfilled_person_sections(body)
        body, draft_problem = withhold_private_and_drafts(body, drop_private=True)
        if draft_problem:
            return {'status': 'broken-draft-marker', 'text': None,
                    'messages': [
                        f'A draft marker in {person["path"]} is damaged ({draft_problem}). '
                        'Fix the marker - usually by adding the missing "-->" - or remove '
                        'the draft text, then run the export again.'
                    ]}
        # After the drafts and the private notes are gone, so what it reports
        # is what the page would have shown; before the scans, as they are.
        body, left_out, comments = _strip_archive_only_lines(body)
        # #125: a §16 section nobody has written yet still holds the record
        # template's own authoring instructions ("Write their story in plain
        # sentences...") - scaffolding for the archive owner, addressed to
        # him, and meaningless on a public wiki profile where it reads as
        # what the family had to say about this person. Cut those sections
        # out entirely, exactly as `fha site` omits them from a page.
        # Placed here, right after the draft exclusion and BEFORE the privacy
        # scans below, for the same reason that exclusion is: text that will
        # not be published must not be able to refuse the export of the text
        # that will. It also runs after the stripper on purpose - a section
        # holding nothing but an unaccepted draft is empty once that draft is
        # gone, and an empty `== Biography ==` heading is scaffolding too.
        # (Likewise a section that held nothing but fenced private prose.)
        body = strip_unfilled_person_sections(body)

        # A restricted subject (any value, including by-request) is refused
        # outright - WikiTree is public-facing, no opt-in (SPEC §21).
        if _is_restricted_value(rec['meta'].get('restricted')):
            return {'status': 'restricted-subject', 'text': None,
                    'messages': [
                        f'{fmt_id_display(pid)} is restricted; WikiTree is public-facing and '
                        'has no opt-in. Remove the restriction or export a different person.'
                    ]}
        merged_hit = _merged_record_flagged(conn, archive_root, pid,
                                            on_decode_error=note_undecodable)
        if merged_hit is not None:
            return {'status': 'restricted-subject', 'text': None,
                    'messages': [
                        f'{fmt_id_display(merged_hit["id"])} ({merged_hit["path"]}) was merged into '
                        f'{fmt_id_display(pid)} and is restricted (or could not be read to '
                        'check), and its records now count for this person - so WikiTree, '
                        'which is public-facing with no opt-in, will not publish them. If the '
                        'restriction no longer applies, remove it from that record, run '
                        '`fha index`, then export again.'
                    ]}

        restricted_refs = _restricted_source_refs(conn, archive_root, body,
                                                  on_decode_error=note_undecodable)
        if restricted_refs:
            # Same refusal, two causes, two sentences (#68): a source that is
            # restricted, and one whose bytes would not decode. Both are still
            # refused - only the wording changes, because "remove or rewrite
            # the citation" is not a fix for an encoding.
            cannot_read, still_restricted = _split_by_decode_failure(
                archive_root, restricted_refs, undecodable)
            messages: list[str] = []
            if still_restricted:
                items = ', '.join(
                    f'{fmt_id_display(r["id"])} ({r["title"] or "untitled"})'
                    for r in still_restricted
                )
                messages.append(
                    'WikiTree output is public-facing; remove or rewrite citations '
                    f'to restricted/DNA sources before export: {items}.')
            if cannot_read:
                items = ', '.join(
                    f'{fmt_id_display(r["id"])} ({r["path"]})' for r in cannot_read)
                messages.append(
                    'WikiTree will not publish a profile citing a source record it '
                    f'could not read: {items} - not saved as UTF-8 text, so the '
                    '`restricted:` and `publication_ok:` markers that decide whether a '
                    f'source may appear in public output could not be checked. {_NOT_UTF8_ADVICE}')
            return {'status': 'restricted-sources', 'text': None, 'messages': messages}

        # A restricted PERSON linked in the prose can't be published either;
        # fail closed with the offending P-ids named for cleanup (same posture
        # as restricted sources), rather than silently dropping the link.
        restricted_people = _restricted_person_refs(conn, archive_root, body,
                                                    on_decode_error=note_undecodable)
        if restricted_people:
            # Two causes, two sentences - as for the sources above.
            cannot_read, still_restricted = _split_by_decode_failure(
                archive_root, restricted_people, undecodable)
            messages = []
            # A record flagged only because its marker could not be read is
            # not "restricted": say why, so the fix is the file, not the link.
            unreadable_people = []
            for r in still_restricted:
                _value, trouble = read_restriction_marker(
                    archive_root / r['path'], missing_ok=True) if r.get('path') else (None, None)
                if trouble is not None:
                    unreadable_people.append((r, trouble))
            unreadable_ids = {r['id'] for r, _t in unreadable_people}
            still_restricted = [r for r in still_restricted if r['id'] not in unreadable_ids]
            for r, trouble in unreadable_people:
                messages.append(
                    f'WikiTree will not publish a profile linking {fmt_id_display(r["id"])}: '
                    f'their record ({r["path"]}) could not be read for its privacy marker '
                    f'({trouble}), so there is no way to tell whether they asked to be left '
                    'out. Repair that file - put back its `---` lines and fields, or fix '
                    'the YAML `fha lint` points at - run `fha index`, then export again.')
            if still_restricted:
                items = ', '.join(
                    f'{fmt_id_display(r["id"])} ({r["name"] or "unnamed"}'
                    + (f' - the restriction is on {fmt_id_display(r["carrier"])}, a record '
                       'merged into them' if r.get('carrier') else '')
                    + ')'
                    for r in still_restricted
                )
                messages.append(
                    'WikiTree output is public-facing; remove or rewrite links '
                    f'to restricted people before export: {items}.')
            if cannot_read:
                items = ', '.join(
                    f'{fmt_id_display(r["id"])} ({r["path"]})' for r in cannot_read)
                messages.append(
                    'WikiTree will not publish a profile linking a person record it '
                    f'could not read: {items} - not saved as UTF-8 text, so the '
                    '`restricted:` marker that decides whether a person may appear in '
                    f'public output could not be checked. {_NOT_UTF8_ADVICE}')
            return {'status': 'restricted-people', 'text': None, 'messages': messages}

        # A restricted NAME variant (deadname, SPEC §18) written as a name-style
        # wikilink renders verbatim and would publish the deadname even when the
        # person is not themselves restricted. Fail closed, same posture as above.
        restricted_names = _restricted_name_refs(conn, archive_root, body)
        if restricted_names:
            items = ', '.join(f'"{name}" ({pid_disp})' for pid_disp, name in restricted_names)
            return {'status': 'restricted-names', 'text': None,
                    'messages': [
                        'WikiTree output is public-facing; remove or rewrite the '
                        f'restricted (deadname) name links before export: {items}.'
                    ]}

        # A LIVING (or unknown - treated as living) person written as a
        # name-style wikilink would render as literal text naming them; the
        # [living person] redaction only guards ID tokens. Fail closed with
        # the fix named, the same posture as the restricted name-link scans.
        living_refs = _living_person_refs(conn, body)
        merge_notes = _broken_merge_notes(conn, body)
        if living_refs:
            items = ', '.join(
                f'{r["name"] or "unnamed"} ({fmt_id_display(r["id"])})' for r in living_refs
            )
            return {'status': 'living-people', 'text': None,
                    'messages': [
                        'WikiTree output is public-facing and never names living '
                        f'(or possibly living) people; these name-links would: {items}. '
                        'Remove each reference, or pin it to its [[P-id]] token so '
                        'it renders as [living person].'
                    ] + merge_notes}
        # What is private for the generated items (place/date spans, infobox,
        # Research Notes) is read once through the reader `fha gedcom` uses,
        # so a WikiTree page and a GEDCOM file agree about it (#438).
        privacy = export_privacy(conn, archive_root)
        places = export_place_names(conn)
        spacetime = _spacetime_index(conn, pid, privacy, places)
        templates = _load_templates()

        used_sources: list[str] = []
        person_cache: dict = {}
        body_lines: list[str] = []
        todo_lines: list[str] = []
        for raw in body.splitlines():
            if _PLACEHOLDER_RE.match(raw):
                continue
            if _TODO_MARKER_RE.search(raw):
                todo_lines.append(_short(_BARE_LINE_RE.sub('', raw, count=1).strip()))
                continue
            if raw.lstrip().startswith('#'):
                converted = _convert_heading(raw)
                if converted is None:
                    continue
                body_lines.append(converted)
                continue
            if not raw.strip():
                body_lines.append('')
                continue
            # rstrip: a dropped trailing cross-ref token ("… · Calvin [P-id]")
            # can leave a stray space at end of line.
            body_lines.append(_transform_line(conn, raw, spacetime, used_sources, person_cache,
                                              places).rstrip())

        # Reference definitions, in first-use order, for the sources actually cited.
        ref_defs: list[str] = []
        line_words = export_line_words(conn, archive_root, privacy)
        if used_sources:
            placeholders = ','.join('?' * len(used_sources))
            src_rows = {
                r['id']: r for r in conn.execute(
                    f'SELECT id, title, path FROM sources WHERE id IN ({placeholders})',
                    used_sources,
                ).fetchall()
            }
            for sid in used_sources:
                row = src_rows.get(sid)
                fid = fmt_id_display(sid)
                if row is None:
                    ref_defs.append(f'<ref name="{fid}">{fid} (source record not found)</ref>')
                    continue
                citation = _source_reference(archive_root, row, line_words)
                ref_defs.append(f'<ref name="{fid}">{citation}</ref>')

        template_lines = _render_templates(conn, archive_root, pid, templates, privacy, places)

        out: list[str] = []
        out.append('<div name="references" style="display: none">')
        out.extend(ref_defs)
        out.append('</div>')
        out.append('')
        if template_lines:
            out.extend(template_lines)
            out.append('')

        # Trim leading/trailing blank lines from the transformed body.
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        out.extend(body_lines)

        # Parked claims go out as open questions in Research
        # Notes - WikiTree's home for uncertain information - so collaborators
        # can pick them up (owner decision 2026-07-22). If the profile already
        # carries a human-authored '## Research Notes' (exported by
        # _convert_heading as '== Research Notes =='), the questions append to
        # the END of that section rather than minting a duplicate heading -
        # the same dedup discipline the Sources check below applies.
        research_items = _research_notes_lines(conn, archive_root, pid, privacy)
        if research_items:
            intro = ('These are open questions from the family archive - looked at, '
                     'not yet settled. If you can confirm or refute one, please do:')
            rn_re = re.compile(r'^==\s*Research Notes\s*==\s*$')
            existing = next((i for i, ln in enumerate(out) if rn_re.match(ln)), None)
            if existing is not None:
                section_end = next(
                    (i for i in range(existing + 1, len(out)) if out[i].startswith('== ')),
                    len(out))
                out[section_end:section_end] = ['', intro] + research_items
            else:
                # Mint the section BEFORE a profile-authored '== Sources =='
                # when one exists - Research Notes must precede Sources so the
                # trailing <references/> anchor stays attached to the Sources
                # heading (WikiTree renders the footnote block wherever that
                # anchor sits). No authored Sources -> append; the payload
                # code below then mints '== Sources ==' + <references/> after.
                block = ['', '== Research Notes ==', intro] + research_items
                src_re = re.compile(r'^==\s*Sources\s*==\s*$')
                src_at = next((i for i, ln in enumerate(out) if src_re.match(ln)), None)
                if src_at is not None:
                    out[src_at:src_at] = block + ['']
                else:
                    out.extend(block)

        # Sources section ends with <references/> (the dialect's render anchor).
        if not any(re.match(r'^==\s*Sources\s*==', ln) for ln in body_lines):
            out.append('')
            out.append('== Sources ==')
        out.append('<references/>')

        text = '\n'.join(out) + '\n'
        messages = list(merge_notes)
        if left_out:
            messages.append(
                'Left out, because WikiTree cannot show what is kept in your archive: '
                + ', '.join(left_out) + '. Add a picture on WikiTree itself if you want it there.')
        if comments:
            messages.append(
                'Left out, because they are comments (<!-- ... -->), which only you see: '
                + ' | '.join(comments) + '.')
        if todo_lines:
            messages.append(
                'Left out, because you marked them (TODO: ...) as not finished: '
                + ' | '.join(todo_lines) + '. Settle the note and take the mark off to publish them.')
        if not used_sources:
            messages.append('Note: the profile body cites no sources - references block is empty.')
        return {'status': 'ok', 'text': text, 'messages': messages}
    finally:
        conn.close()


def run_wikitree(archive_root: Path, pid: str) -> Result:
    """Render the WikiTree markup for one curated person; return a Result.

    `data` is the {'status', 'text', 'messages'} payload `_wikitree_payload`
    computes; Result exposes dict-style access (_lib.py), so callers keep reading
    `result['text']` / `result['status']` unchanged.  Producing the markup is
    pure (the `_cmd` layer prints/writes it), so `changed` stays empty.
    """
    payload = _wikitree_payload(archive_root, pid)
    status = payload['status']
    # Mirror _cmd_wikitree's per-status exit codes so headless callers returning
    # Result.exit_code see a refused export as a failure, not a clean 0.
    if status == 'ok':
        exit_code = EXIT_WARNINGS if payload.get('messages') else EXIT_CLEAN
    elif status in ('not-found', 'not-curated'):
        exit_code = EXIT_WARNINGS
    else:  # bad-args, no-index, merged, living-subject, restricted-subject,
           # unreadable-subject, restricted-sources, restricted-people,
           # restricted-names, living-people, broken-draft-marker
        exit_code = EXIT_FAILURE
    return Result(ok=(status == 'ok'), exit_code=exit_code, data=payload)


# ── CLI ──────────────────────────────────────────────────────────────────────────

def _cmd_wikitree(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    pid = normalize_id(getattr(args, 'person_id', '') or '')
    if not pid:
        print('ERROR: a P-id argument is required.', file=sys.stderr)
        return EXIT_FAILURE

    result = run_wikitree(archive_root, pid)
    for m in result['messages']:
        print(m, file=sys.stderr)

    status = result['status']
    if status == 'bad-args':
        return EXIT_FAILURE
    if status == 'no-index':
        return EXIT_FAILURE
    if status == 'merged':
        return EXIT_FAILURE
    if status == 'living-subject':
        return EXIT_FAILURE
    if status == 'restricted-subject':
        return EXIT_FAILURE
    if status == 'unreadable-subject':
        return EXIT_FAILURE
    if status == 'restricted-sources':
        return EXIT_FAILURE
    if status == 'restricted-people':
        return EXIT_FAILURE
    if status == 'restricted-names':
        return EXIT_FAILURE
    if status == 'living-people':
        return EXIT_FAILURE
    if status == 'broken-draft-marker':
        return EXIT_FAILURE
    if status == 'not-found':
        print(f'{fmt_id_display(pid)}: not found in index.', file=sys.stderr)
        return EXIT_WARNINGS
    if status == 'not-curated':
        return EXIT_WARNINGS

    out = getattr(args, 'out', None)
    if out:
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = Path.cwd() / out_path
        try:
            out_path.write_text(result['text'], encoding='utf-8')
        except OSError as e:
            print(f'ERROR: could not write {out_path}: {e}', file=sys.stderr)
            return EXIT_FAILURE
        print(f'WikiTree markup written: {out_path}')
    else:
        sys.stdout.write(result['text'])

    return EXIT_WARNINGS if result['messages'] else EXIT_CLEAN


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Render a person's profile into WikiTree's markup for a family-tree wiki.

  fha wikitree <p-id>              Print the WikiTree-dialect profile
  fha wikitree <p-id> --out FILE   Write it to a file

Turns a curated person's profile prose and its citations into the wiki markup
WikiTree expects. Privacy rules are enforced: restricted material is withheld."""


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    p = subs.add_parser(
        'wikitree',
        help='Render a curated profile to the WikiTree dialect (refs, spacetime spans, links).',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('person_id', metavar='p-id', help='Curated person to export.')
    p.add_argument('--out', metavar='FILE', help='Write to FILE (default: stdout).')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.set_defaults(func=_cmd_wikitree)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha wikitree', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('person_id', metavar='p-id', help='Curated person to export.')
    parser.add_argument('--out', metavar='FILE', help='Write to FILE (default: stdout).')
    parser.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    parser.set_defaults(func=_cmd_wikitree)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
