#!/usr/bin/env python3
"""
report.py - fha report: the session report (research feed).

  fha report [--full] [--section NAME]

The "login screen": refreshes the index/photo cache, reads the last whole
check (or runs one when that takes only seconds), diffs the
result against the last session's snapshot, and assembles a markdown research
feed - discoveries first, chores second (TOOLING §15a).  Consumed almost
entirely through the `/today` skill, which narrates this output and offers to
start the top item.

ARCHITECTURE OVERVIEW
----------------------
`fha report` is the one tool in the suite explicitly designed to call other
tools' logic directly rather than treat them as black boxes ("call tool logic directly,
not subprocess").  It imports `index`, `lint`,
`photoindex`, and `cooccur` as modules and calls their `run_*`/`refresh_index`/
`whole_check` entry points in-process.  Every other tool in this suite
follows the "tools never import other tools" rule; report is the orchestrator
that sits above that rule, not an exception to be copied elsewhere.

Refresh sequence (TOOLING §15a step 1-3), run on every invocation regardless
of `--full`/`--section` (the report's own freshness, not its diffing baseline):
  1. `index.refresh_index(...)` - re-reads the records changed since the
     index last read them, or rebuilds it whole when only that can be
     trusted or a rebuild would print a warning (the archive notes)
  2. `photoindex.run_scan(..., full=False)` - incremental photo metadata
     refresh; runs *after* the index rebuild because it derives face-tag/
     name-variant matches from `.cache/index.sqlite` and should see this
     session's fresh data, not last session's. Wrapped in try/except so an
     exiftool failure degrades Section 6 only, not the whole report.
  3. what the last whole check found (`last_check.kept_for_today`), with what
     it said about records changed since left out. `lint.whole_check(...)`
     runs instead when `--live` asks, when no check is kept, and when the last
     one took only seconds.

SNAPSHOT
--------
`.cache/last_report.json` is intentionally a superset of the minimal example
in TOOLING §15a: alongside `source_ids`/`person_ids`/`claim_statuses`
it also stores per-claim status, claim_links, relationship edges, the W101
vitals-gap person set, and per-question status - the extra bookkeeping a
"what changed since last time" diff needs that aggregate counts alone cannot
answer (e.g. "did parked claim C-x move to accepted" requires
knowing C-x's *prior* status, not just a prior total).  `--full` ignores this
snapshot (treats `prev` as empty) but still writes a fresh one afterward.

Writing `notes/discoveries.md` and confirming/dismissing `fha cooccur`
candidates both require human confirmation (TOOLING §15a) - that interactive
loop is owned by the today skill's reaction flow (mirrors `fha cooccur`'s
read-only tombstone discipline); this tool only ever proposes and prints.

CODE MAP
--------
  Constants
    SECTIONS                   - (key, number-label, title) in display order

  Snapshot
    _load_snapshot / _write_snapshot  - .cache/last_report.json read/write
    (parse_questions            - questions.md + research files -> {file :: heading: {...}} -
                                 lives in _lib, shared with site.py, issue #117)
    _vitals_gap_pids            - W101 findings -> sorted P-id list
    _build_snapshot             - current-state snapshot dict from the just-refreshed index

  Section builders (one per TOOLING §15a section; each returns list[str] lines)
    _section_discoveries         - §0: claim status flips, new corroborations,
                                    newly-answered questions, vitals gaps closed,
                                    newly confirmed relationship edges
    _section_on_this_day         - §0b: family events falling today and the six
                                    days after (the shared calendar engine)
    _section_review_queue        - §1: W102 backlog, grouped by source
    _section_second_look         - §1b: parked (reviewed suggested) + accepted-low-confidence
                                    claims, counts + oldest few
    _section_new_since_last      - §2: source/claim/person id set diff vs snapshot
    _section_vitals_gaps         - §3: W101 findings, formatted
    _section_contradictions      - §4: E009 findings, formatted
    _section_possible_duplicates - §4b: people who look like one person entered
                                    twice (`_lib.possible_duplicate_people`)
    _section_search_log          - §5: search_log lookups for current leads
    _section_answerable_questions - §5b: open questions with a closeable gap
    _section_needs_details       - §1c: sources filed from a bare file, not described yet
    _section_records_to_get      - §5c: index-only sources whose original is
                                    still to get (their `original:`), by
                                    repository, then what notes/records-to-get.md
                                    lists open and waiting
    _section_questions_to_ask    - §5d: open questions with an `ask:` line,
                                    by who to ask, high priority first
    _live_alias, _is_missing_key - reconcile's 'MISSING:' catalog key, read/tested
    _photo_scan_notes            - §6: what this session's photo scan could NOT see
    _section_photo_triage        - §6: photoindex.run_triage embed
    _fetch_place_candidates       - the one places.run_candidates() call per
                                    report run, shared by both consumers below
                                    (Codex review, PR #142 finding 2 - a
                                    second independent fetch re-ran the whole
                                    GPS photo-cluster pass and doubled any
                                    stale-photo-index warning)
    _place_text_group_line       - one place-text cluster's report line;
                                    recommends `--into <L-id>` instead of
                                    minting via `--name` when the cluster's
                                    label already matches a registered place
                                    (Codex review, PR #142 finding 1); names
                                    a duplicate-name registry clash instead
                                    of recommending a mint through it when
                                    the match was ambiguous (Codex review,
                                    PR #142 follow-up finding 2 - real
                                    `ambiguous_ids` off the match, never
                                    guessed)
    _section_place_candidates    - §6b: renders `_fetch_place_candidates`'s
                                    result, each place-text cluster line
                                    carrying its own `fha confirm place`
                                    command (issue #79)
    _place_text_escalations      - oversized (20+ claim) place-text clusters,
                                    promoted above every section (issue #79
                                    point 2) - same clusters §6b lists, never
                                    re-derived; reads `_fetch_place_
                                    candidates`'s shared result, never its own
    _section_hypotheses          - §7: open working answers + draft-queue backlog
    _section_loose_ends          - §3b: where each line of the tree stops, people
                                    not tied to it, same-surname strangers
    _section_promotion_candidates - §7b: direct-line stubs + claim-heavy stubs
                                    (the fha person promote surface; stateless)
    _section_possible_connections - §8: cooccur.run_cooccur top candidates

  Rendering / orchestration
    _person_label                - 'Name [P-xxxx]' display helper
    _render_report                - assemble ordered markdown from section bodies
    run_report                    - top-level: refresh, diff, render, persist

  CLI
    register, _cmd_report, _standalone_main
"""

from __future__ import annotations

import argparse
import calendar as _stdcal
import datetime
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    files_newer_than_index,
    person_body_facts,
    record_path_manifest,
    token_source_id,
    claim_date_order_sql,
    humanize_edtf,
    is_valid_edtf,
    PARKED_CLAIM_SQL as _PARKED_SQL,
    claim_role_pairs,
    parentage_parties,
    relationship_claim_parties,
    spouse_parties,
    SOCIAL_PARENT_SUBTYPES,
    format_date_spread,
    configure_utf8_stdout,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    ahnentafel_path_words,
    build_ahnentafel_map,
    claim_is_own_vital,
    completeness_context,
    CONNECTION_MAX_NAMED,
    connected_groups,
    connection_graph,
    connection_path,
    suggest_birth_range,
    _own_vital_claims,
    person_name_key,
    is_placeholder_name,
    claim_source_lookup,
    completeness_context,
    load_not_same_person,
    event_candidates,
    load_not_events,
    possible_duplicate_people,
    calendar_years_ago_phrase,
    family_calendar_week,
    FhaConfigError,
    Result,
    fmt_id_display,
    load_fha_yaml,
    load_repositories,
    match_place_text_to_registry,
    match_repository,
    RECORDS_TO_GET_REL,
    read_records_to_get,
    repository_labels,
    normalize_id,
    optional_scalar,
    id_type_of,
    open_index_db,
    index_pending_note,
    index_put_right_text,
    index_rebuild_reminder,
    index_rounds,
    note_index_rounds,
    parse_questions,
    question_priority,
    question_state,
    strip_link_wrapper,
    photoindex_status,
    prepare_place_registry,
    read_places_registry,
    read_record,
    is_working_copy,
    resolve_root_arg,
    resolve_root_generation,
    root_generation_seed_position,
    shell_quote,
    fha_launcher,
)
from _lib import add_no_wait_argument, heavy_command  # one long run at a time

import cooccur
import index
import last_check
import lint
import photoindex

configure_utf8_stdout()

# ── Section registry ─────────────────────────────────────────────────────────

SECTIONS: list[tuple[str, str, str]] = [
    ('discoveries', '0', 'Discoveries since last session'),
    ('on-this-day', '0b', 'This week in the family'),
    ('review-queue', '1', 'Review queue'),
    ('second-look', '1b', 'Worth a second look'),
    ('needs-details', '1c', 'Sources needing details'),
    ('new-since-last', '2', 'New since last session'),
    ('vitals-gaps', '3', 'Vitals gaps'),
    ('loose-ends', '3b', 'Loose ends in the tree'),
    ('contradictions', '4', 'Contradictions'),
    ('possible-duplicates', '4b', 'Possible duplicate people'),
    ('search-log', '5', 'Search-log awareness'),
    ('answerable-questions', '5b', 'Answerable questions'),
    ('records-to-get', '5c', 'Records to get'),
    ('questions-to-ask', '5d', 'Questions to ask'),
    ('photo-triage', '6', 'Photo processing triage'),
    ('place-candidates', '6b', 'Place candidates'),
    ('event-candidates', '6c', 'Event candidates'),
    ('hypotheses', '7', 'Working answers & draft queues'),
    ('promotion-candidates', '7b', 'Promotion candidates'),
    ('possible-connections', '8', 'Possible connections'),
]
# Printed only when there is something in it, or when asked for by name.
_ONLY_WHEN_FILLED = frozenset({'needs-details'})
_SECTION_KEYS = {key for key, _num, _title in SECTIONS}

_SEARCH_LOG_HORIZON_DAYS = 18 * 30   # TOOLING §15a §5 default re-run horizon
_CAPTURE_RECENCY_DAYS = 30   # how long an unreconciled `fha capture` stays called out here


# ── Snapshot ──────────────────────────────────────────────────────────────────

def _load_snapshot(archive_root: Path) -> dict:
    """Read .cache/last_report.json. Missing/corrupt file -> empty dict (no prior baseline)."""
    path = archive_root / '.cache' / 'last_report.json'
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_snapshot(archive_root: Path, snapshot: dict) -> None:
    path = archive_root / '.cache' / 'last_report.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding='utf-8')


# The `## Q:` block grammar (heading/status/refs regexes) and the two parse
# functions that used to live here (`_parse_question_blocks`/`_parse_questions`)
# moved to `_lib.py` as `parse_question_blocks`/`parse_questions` (issue #117):
# `fha site` needed the same parse to surface a person's open questions on
# their page, and `site.py` cannot import `report.py` (tools never import
# tools - this module is the documented exception, not a precedent to copy).
# Imported above; every call site below kept its old behavior unchanged.


def _vitals_gap_pids(findings: list) -> list[str]:
    """W101 findings -> sorted P-id list."""
    return sorted({f.record_id for f in findings if f.code == 'W101'})


# The way `_build_snapshot` writes a claim's fingerprint. Bump it whenever
# that changes, so the next run treats the saved snapshot's fingerprints as
# a baseline instead of reporting every claim as changed. 2: participants
# serialized as JSON, every role a person carries (#266). 3: no `asset`
# (SPEC 2.1 retired the claim field; index schema 13 drops the column).
# 4: a retired `needs-review` claim is read as `suggested` (SPEC 2.1 §8.1).
CLAIM_FINGERPRINT_VERSION = 4


def _build_snapshot(conn, archive_root: Path, findings: list) -> dict:
    """Current-state snapshot dict, built right after the refresh sequence.

    `findings` is everything the last whole check found, with what this
    report leaves out because the record has changed since. A gap left out is
    not known to be closed: only the next whole check can say so, and only
    then does the snapshot let it go and section 0 call it news."""
    source_ids = sorted(r[0] for r in conn.execute('SELECT id FROM sources'))
    person_ids = sorted(r[0] for r in conn.execute('SELECT id FROM persons'))
    source_fingerprints = {
        r['id']: '|'.join(
            str(r[k] or '') for k in ('title', 'source_type', 'restricted', 'path')
        )
        for r in conn.execute('SELECT id, title, source_type, restricted, path FROM sources')
    }
    person_fingerprints = {
        r['id']: '|'.join(
            str(r[k] or '') for k in (
                'name', 'surname', 'sex', 'living', 'tier', 'status',
                'no_known_marriages', 'no_known_children',
            )
        )
        for r in conn.execute(
            '''
            SELECT id, name, surname, sex, living, tier, status,
                   no_known_marriages, no_known_children
            FROM persons
            '''
        )
    }
    claim_status_by_id = {r[0]: r[1] for r in conn.execute('SELECT id, status FROM claims')}
    # Parked claims: looked at, not settled - `suggested` with a `reviewed:`
    # date (SPEC §8.1). Kept so section 0 can tell "a parked claim was finally
    # accepted" apart from an ordinary first-time review.
    parked_claim_ids = sorted(r[0] for r in conn.execute(
        f'SELECT id FROM claims c WHERE {_PARKED_SQL}'))
    # claim_persons participants (person + role) are part of a claim's identity
    # too -- reattaching a claim to a different person/role is a real change
    # even though every scalar claim field stays the same, so it must flow
    # into the fingerprint or section 2 ("changed since last session") misses it.
    # Each participant is a [person, position, roles] triple serialized as
    # JSON, not `:`/`,`-joined text: the role column holds every role a
    # person carries (#266), and a role word is free text that can itself
    # hold a comma or colon, so a plain join could read two different
    # participant lists as the same string.
    claim_persons_by_claim: dict[str, list[list]] = {}
    for r in conn.execute(
        'SELECT claim_id, person_id, position, role FROM claim_persons ORDER BY claim_id, position'
    ):
        claim_persons_by_claim.setdefault(r['claim_id'], []).append(
            [r['person_id'], r['position'],
             [role for _pid, role in claim_role_pairs([(r['person_id'], r['role'])]) if role]]
        )
    claim_fingerprints = {
        r['id']: '|'.join(
            str(r[k] or '')
            for k in (
                'source_id', 'type', 'subtype', 'date_edtf', 'place_id', 'place_text',
                'value', 'status', 'reviewed', 'confidence', 'information', 'evidence',
                'anchor', 'hypothesis', 'negated', 'notes',
            )
        ) + '|persons=' + json.dumps(claim_persons_by_claim.get(r['id'], []))
        for r in conn.execute(
            '''
            SELECT id, source_id, type, subtype, date_edtf, place_id, place_text,
                   value, status, reviewed, confidence, information, evidence,
                   anchor, hypothesis, negated, notes
            FROM claims
            '''
        )
    }
    claim_statuses = {
        status: sum(1 for s in claim_status_by_id.values() if s == status)
        for status in ('accepted', 'suggested')
    }
    claim_links = sorted(
        [r[0], r[1], r[2]] for r in conn.execute('SELECT claim_id, rel, target_id FROM claim_links')
    )
    relationships = sorted(
        {tuple(r) for r in conn.execute('SELECT person_id, rel, other_id FROM relationships')}
    )
    questions = parse_questions(archive_root)
    # E009 contradiction messages, so a resolution that adds an open question
    # (refs both claim-ids, no claim_links change) without changing claim
    # status still shows up as "resolved" in section 0 -- a pure claim_links
    # diff alone never catches that case, since claim_links never changed.
    e009_messages = sorted(f.message for f in findings if f.code == 'E009')

    return {
        'generated': datetime.date.today().isoformat(),
        'source_ids': source_ids,
        'person_ids': person_ids,
        'source_fingerprints': source_fingerprints,
        'person_fingerprints': person_fingerprints,
        'claim_ids': sorted(claim_status_by_id),
        'claim_statuses': claim_statuses,
        'claim_status_by_id': claim_status_by_id,
        'parked_claim_ids': parked_claim_ids,
        'claim_fingerprints': claim_fingerprints,
        'claim_fingerprint_version': CLAIM_FINGERPRINT_VERSION,
        'claim_links': claim_links,
        'relationships': [list(t) for t in relationships],
        'vitals_gap_person_ids': _vitals_gap_pids(findings),
        'question_status_by_heading': {h: info['status'] for h, info in questions.items()},
        'e009_messages': e009_messages,
    }


# ── Formatting helper ─────────────────────────────────────────────────────────

def _person_label(conn, pid: str) -> str:
    row = conn.execute('SELECT name FROM persons WHERE id=?', (pid,)).fetchone()
    name = row[0] if row else pid
    return f'{name} [{fmt_id_display(pid)}]'


# ── Section 0: Discoveries since last session ────────────────────────────────

def _section_discoveries(conn, prev: dict, current: dict,
                         not_checked: str = '') -> list[str]:
    """What was settled since the last report. `not_checked` is added to
    "none" when records have changed since the kept check: a gap or a
    contradiction settled in one of them is news only after the next."""
    lines: list[str] = []

    prev_claim_status = prev.get('claim_status_by_id', {})
    prev_parked = set(prev.get('parked_claim_ids', []))
    newly_accepted = sorted(
        cid for cid, status in current['claim_status_by_id'].items()
        if status == 'accepted' and cid in prev_parked
    )
    if newly_accepted:
        lines.append('**Parked claims now accepted:**')
        for cid in newly_accepted:
            row = conn.execute(
                'SELECT source_id, type, value FROM claims WHERE id=?', (cid,)
            ).fetchone()
            if row:
                lines.append(
                    f"- {fmt_id_display(cid)} ({row['type']}: {row['value']}) "
                    f"- [{fmt_id_display(row['source_id'])}]"
                )

    prev_links = {tuple(x) for x in prev.get('claim_links', [])}
    cur_links = {tuple(x) for x in current['claim_links']}
    new_corrob = sorted(t for t in (cur_links - prev_links) if t[1] == 'corroborates')
    if new_corrob:
        lines.append('**New corroboration links:**')
        for cid, _rel, target in new_corrob:
            lines.append(f'- {fmt_id_display(cid)} corroborates {fmt_id_display(target)}')

    prev_q = prev.get('question_status_by_heading', {})
    cur_q = current['question_status_by_heading']

    def _q_prev_status(key: str) -> str:
        # Keys are '{file} :: {heading}' (see parse_questions); a snapshot
        # written before the namespacing keyed by bare heading, so fall back
        # to it - otherwise every already-answered question would re-announce
        # as "newly answered" once after a tools update.
        return prev_q.get(key) or prev_q.get(key.split(' :: ', 1)[-1], '')

    newly_answered = sorted(
        h for h, status in cur_q.items()
        # `answered` and `resolved` are one state (SPEC §17b), so either
        # counts, and rewording one to the other is not news.
        if question_state(status) == 'answered'
        and question_state(_q_prev_status(h)) != 'answered'
    )
    if newly_answered:
        # Display the plain heading; when the same heading text exists in more
        # than one file (the case the namespaced keys preserve), append the
        # file so the two lines stay tellable-apart.
        heading_counts: dict[str, int] = {}
        for k in cur_q:
            plain = k.split(' :: ', 1)[-1]
            heading_counts[plain] = heading_counts.get(plain, 0) + 1
        lines.append('**Questions newly answered:**')
        for h in newly_answered:
            plain = h.split(' :: ', 1)[-1]
            label = plain if heading_counts.get(plain, 1) == 1 else f'{plain} ({h.split(" :: ", 1)[0]})'
            lines.append(f'- {label} - {cur_q[h]}')

    prev_gaps = set(prev.get('vitals_gap_person_ids', []))
    cur_gaps = set(current['vitals_gap_person_ids'])
    newly_complete = sorted(prev_gaps - cur_gaps)
    if newly_complete:
        lines.append('**Profiles newly vital-complete:**')
        for pid in newly_complete:
            lines.append(f'- {_person_label(conn, pid)}')

    prev_rels = {tuple(x) for x in prev.get('relationships', [])}
    cur_rels = {tuple(x) for x in current['relationships']}
    seen_pairs: set[tuple[str, str, str]] = set()
    confirmed: list[tuple[str, str, str]] = []
    for a, rel, b in sorted(cur_rels - prev_rels):
        key = tuple(sorted((a, b))) + (rel,)
        if key in seen_pairs:
            continue
        seen_pairs.add(key)
        confirmed.append((a, rel, b))
    if confirmed:
        lines.append('**Confirmed connections:**')
        for a, rel, b in confirmed:
            lines.append(f'- {_person_label(conn, a)} - {rel} - {_person_label(conn, b)}')

    # Contradictions (E009) that no longer fire this session.  A resolution
    # logged as a new open question referencing both claim-ids (rather than a
    # claim_links/status change) wouldn't otherwise surface anywhere above.
    prev_e009 = set(prev.get('e009_messages', []))
    cur_e009 = set(current.get('e009_messages', []))
    resolved_e009 = sorted(prev_e009 - cur_e009)
    if resolved_e009:
        lines.append('**Contradictions resolved (no longer flagged):**')
        for msg in resolved_e009:
            lines.append(f'- {msg}')

    return lines or ['No discoveries since last session.' + not_checked]


# ── Section 0b: This week in the family ──────────────────────────────────────

_ON_THIS_DAY_SHOWN = 10   # a briefing line, not the whole calendar


def _on_this_day_line(ev: dict) -> str:
    """One plain line for one calendar event: "14 June 1880 - Born: Thomas
    Hartley [[p-...]], Fairview - 146 years ago".

    The report is the owner's private view, so living people are named like
    anyone else; a shared front door applies SPEC §19 itself (TOOLING §7b).
    The years-ago wording matches `fha calendar`, so the two views of the
    same day read the same."""
    when = f"{ev['day']} {_stdcal.month_name[ev['month']]} {ev['year']}"
    names = [f"{p['name'] or fmt_id_display(p['id'])} [[{fmt_id_display(p['id'])}]]"
             for p in ev['people']]
    people = names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]
    place = f", {ev['place']}" if ev['place'] else ''
    return f"- {when} - {ev['word']}: {people}{place} - {calendar_years_ago_phrase(ev['years_ago'])}"


def _section_on_this_day(conn, today: datetime.date) -> list[str]:
    """Family events falling on `today` and the six days after it.

    Reads `_lib.family_calendar_week` (over `family_calendar_events`, the
    engine behind `fha calendar --week`), the same week the workbench home
    page shows, so none of them can disagree about a day. Accepted claims
    only: the briefing narrates these as family facts, and an unreviewed
    suggestion must not be spoken as one. The week's New Year rollover and
    its day-precision rule are the helper's."""
    events = family_calendar_week(conn, today, statuses=('accepted',))
    last = today + datetime.timedelta(days=6)
    if not events:
        return [f'No family events on file for {today.day} '
                f'{_stdcal.month_name[today.month]} to {last.day} '
                f'{_stdcal.month_name[last.month]} (only dates recorded to the day '
                'can be placed on a calendar).']
    lines = [_on_this_day_line(ev) for ev in events[:_ON_THIS_DAY_SHOWN]]
    more = len(events) - _ON_THIS_DAY_SHOWN
    if more > 0:
        lines.append(f'- and {more} more - `fha calendar --week`')
    return lines


# ── Section 1: Review queue (W102) ────────────────────────────────────────────

def _section_review_queue(conn) -> list[str]:
    sources = conn.execute(
        f'''
        SELECT s.id AS sid, s.title, MIN(c.date_min) AS oldest
        FROM claims c JOIN sources s ON s.id = c.source_id
        WHERE c.status = 'suggested' AND NOT {_PARKED_SQL}
        GROUP BY s.id
        ORDER BY oldest ASC, s.id ASC
        '''
    ).fetchall()
    if not sources:
        return ['No suggested claims awaiting review.']

    lines: list[str] = []
    for row in sources:
        claims = conn.execute(
            "SELECT id, type, value FROM claims c WHERE source_id=? AND status='suggested' "
            f'AND NOT {_PARKED_SQL} ORDER BY ' + claim_date_order_sql(''),
            (row['sid'],),
        ).fetchall()
        lines.append(
            f"- {row['title']} [{fmt_id_display(row['sid'])}] - {len(claims)} suggested claim(s)"
        )
        for c in claims:
            lines.append(f"    - {fmt_id_display(c['id'])} {c['type']}: {c['value']}")
    return lines


# ── Section 1b: Worth a second look ──────────────────────────────────────────

_SECOND_LOOK_SHOWN = 3   # oldest few per bucket - a briefing, not a backlog dump


def _second_look_person(conn, cid: str) -> str:
    row = conn.execute(
        'SELECT person_id FROM claim_persons WHERE claim_id = ? ORDER BY position LIMIT 1',
        (cid,)).fetchone()
    return _person_label(conn, row['person_id']) if row else '(no person linked)'


def _section_second_look(conn) -> list[str]:
    """Claims worth revisiting someday, in two buckets (owner decision
    2026-07-22): parked claims (looked at, could not settle - still
    `suggested`, with a reviewed: date saying when, SPEC §8.1) and accepted
    claims with low confidence (built on, but ripe for superseding when a
    better record turns up - SPEC §8.5 keeps status and confidence
    orthogonal). Counts plus the oldest few only, honoring the report's
    no-flood rule (§15a) - ranking the full set into concrete leads is
    research-next's job, and none of this is a defect list (§14a
    alarm-blindness: these are leads, not errors).
    """
    lines: list[str] = []

    parked = conn.execute(
        f"SELECT id, type, value, reviewed FROM claims c WHERE {_PARKED_SQL} "
        "ORDER BY CASE WHEN reviewed IS NULL OR reviewed = '' THEN 1 ELSE 0 END, reviewed ASC, id ASC",
    ).fetchall()
    if parked:
        lines.append(
            f'**Parked ({len(parked)}):** looked at, not settled yet - '
            'these resurface when a new source corroborates or contradicts them.'
        )
        for c in parked[:_SECOND_LOOK_SHOWN]:
            when = f"parked {c['reviewed']}" if c['reviewed'] else 'no review date'
            lines.append(
                f"- {_second_look_person(conn, c['id'])}: {c['type']}: {c['value']} ({when})")
        if len(parked) > _SECOND_LOOK_SHOWN:
            lines.append(f'- … and {len(parked) - _SECOND_LOOK_SHOWN} more')

    thin = conn.execute(
        "SELECT id, type, value, reviewed FROM claims "
        "WHERE status = 'accepted' AND confidence = 'low' "
        "ORDER BY CASE WHEN reviewed IS NULL OR reviewed = '' THEN 1 ELSE 0 END, reviewed ASC, id ASC",
    ).fetchall()
    if thin:
        lines.append(
            f'**Accepted on thin evidence ({len(thin)}):** low-confidence facts you are '
            'building on - each is a lead for corroboration, and a better record would '
            'supersede it.'
        )
        for c in thin[:_SECOND_LOOK_SHOWN]:
            lines.append(
                f"- {_second_look_person(conn, c['id'])}: {c['type']}: {c['value']}")
        if len(thin) > _SECOND_LOOK_SHOWN:
            lines.append(f'- … and {len(thin) - _SECOND_LOOK_SHOWN} more')

    return lines or ['Nothing waiting on a second look.']


# ── Section 2: New since last session ────────────────────────────────────────

def _section_new_since_last(prev: dict, current: dict) -> list[str]:
    new_sources = sorted(set(current['source_ids']) - set(prev.get('source_ids', [])))
    new_persons = sorted(set(current['person_ids']) - set(prev.get('person_ids', [])))
    new_claims = sorted(set(current['claim_ids']) - set(prev.get('claim_ids', [])))
    prev_claim_fingerprints = prev.get('claim_fingerprints', {})
    if prev.get('claim_fingerprint_version') != current.get('claim_fingerprint_version'):
        # Fingerprints written another way are not comparable: every claim
        # would read as "changed" on the first run after an upgrade (#266
        # review P2-4). This run is the new baseline; nothing is reported.
        prev_claim_fingerprints = {}
    changed_claims = sorted(
        cid for cid, fingerprint in current['claim_fingerprints'].items()
        if cid in prev_claim_fingerprints and prev_claim_fingerprints[cid] != fingerprint
    )
    prev_source_fingerprints = prev.get('source_fingerprints', {})
    changed_sources = sorted(
        sid for sid, fingerprint in current['source_fingerprints'].items()
        if sid in prev_source_fingerprints and prev_source_fingerprints[sid] != fingerprint
    )
    prev_person_fingerprints = prev.get('person_fingerprints', {})
    changed_persons = sorted(
        pid for pid, fingerprint in current['person_fingerprints'].items()
        if pid in prev_person_fingerprints and prev_person_fingerprints[pid] != fingerprint
    )
    if (
        not new_sources and not new_persons and not new_claims and not changed_claims
        and not changed_sources and not changed_persons
    ):
        return ['No new sources or persons since last session.']

    lines: list[str] = []
    if new_sources:
        lines.append(
            f'**New sources ({len(new_sources)}):** '
            + ', '.join(fmt_id_display(s) for s in new_sources)
        )
    if new_persons:
        lines.append(
            f'**New persons ({len(new_persons)}):** '
            + ', '.join(fmt_id_display(p) for p in new_persons)
        )
    if new_claims:
        lines.append(
            f'**New claims ({len(new_claims)}):** '
            + ', '.join(fmt_id_display(c) for c in new_claims)
        )
    if changed_claims:
        lines.append(
            f'**Changed claims ({len(changed_claims)}):** '
            + ', '.join(fmt_id_display(c) for c in changed_claims)
        )
    if changed_sources:
        lines.append(
            f'**Changed sources ({len(changed_sources)}):** '
            + ', '.join(fmt_id_display(s) for s in changed_sources)
        )
    if changed_persons:
        lines.append(
            f'**Changed persons ({len(changed_persons)}):** '
            + ', '.join(fmt_id_display(p) for p in changed_persons)
        )
    return lines


# ── Section 3 / 4: Vitals gaps (W101) / Contradictions (E009) ────────────────

_NOT_CHECKED_YET = 'Records changed since then are not checked yet.'


def _lines_of_code(check: last_check.LastCheck, code: str, none_text: str) -> list[str]:
    """The check's findings with this code, one line each. What a kept check
    said about records changed since is counted, never shown: it may be
    settled, and "none" would be a promise nobody checked."""
    lines = [f'- {m}' for m in sorted(f.message for f in check.findings if f.code == code)]
    left_out = sum(1 for f in check.left_out if f.code == code)
    if left_out:
        lines.append(f'{left_out} left out: what they are about has changed since the last '
                     'whole check, so they may be settled. The next `fha lint` says.')
    if check.changed:   # one of those may have a new one
        none_text = f'None at the last whole check. {_NOT_CHECKED_YET}'
    return lines or [none_text]


def _section_vitals_gaps(check: last_check.LastCheck) -> list[str]:
    """Lint W101, which is raised for curated people only."""
    return _lines_of_code(check, 'W101', 'No vitals gaps for curated persons.')


def _section_contradictions(check: last_check.LastCheck) -> list[str]:
    return _lines_of_code(check, 'E009', 'No unresolved contradictions.')


# ── Section 5: Search-log awareness ───────────────────────────────────────────


# ── Section 4b: Possible duplicate people ────────────────────────────────────

_DUPLICATES_SHOWN = 10


def _section_possible_duplicates(duplicates: dict) -> list[str]:
    """After an import the same grandmother can be in the tree twice. This
    names the pairs that look like it, says why in words, and gives the ways
    forward: see the two side by side (`fha compare`), ask the
    merge-identities skill "are these the same person?", or record that they
    are two people so the report stops asking. Nothing here merges or writes.
    Points stay internal: a line says "strong" or "worth a look", never a
    score.

    The report is his private view (TOOLING §15a), so living people are
    named; only each person's main `name:` is printed, never another name
    that may be one he marked restricted."""
    pairs = duplicates['pairs']
    hidden = duplicates['dismissed_hidden']
    lines: list[str] = []
    if pairs:
        noun = 'possible duplicate' if len(pairs) == 1 else 'possible duplicates'
        each = 'This pair looks' if len(pairs) == 1 else 'Each pair looks'
        lines.append(f'**{len(pairs)} {noun}.** {each} like one person entered twice. '
                     'Nothing is merged unless you decide to.')
        for p in pairs[:_DUPLICATES_SHOWN]:
            a, b = fmt_id_display(p['person_a']), fmt_id_display(p['person_b'])
            lines.append(
                f"- {p['name_a']} [{a}] and {p['name_b']} [{b}] ({p['strength']}): "
                f"{', '.join(p['reasons'])}. To see them side by side: "
                f'`{fha_launcher()} compare {a} {b}`, or ask "are these the same '
                'person?". If they are two people: '
                f'`{fha_launcher()} confirm dismiss {a} {b} --not-same-person`')
        if len(pairs) > _DUPLICATES_SHOWN:
            lines.append(f'- … and {len(pairs) - _DUPLICATES_SHOWN} more; they come up '
                         'here as you settle these.')
    else:
        lines.append('No possible duplicate people found.')
    if hidden:
        what = ('1 pair you said are two different people is'
                if hidden == 1 else
                f'{hidden} pairs you said are two different people are')
        lines.append(f'({what} not shown. `{fha_launcher()} confirm undismiss --list` '
                     'lists them.)')
    # A widower's two wives of one name look alike, but one died before the
    # other married him: the report says it is keeping quiet about such a
    # pair rather than inviting a merge that would make an impossible person.
    impossible = duplicates.get('impossible_hidden', 0)
    if impossible:
        what = ('1 more pair has' if impossible == 1 else f'{impossible} more pairs have')
        shown = 'It is' if impossible == 1 else 'They are'
        lines.append(f'({what} the same name but cannot be one person: merging them '
                     'would give one person dates that cannot all be true, such as a '
                     f'birth after a death. {shown} not shown.)')
    return lines


def _years_label(years) -> str:
    """A research-log `years:` value for a line: `1880/1890` reads `1880-1890`,
    a single year reads as itself, other EDTF reads in plain words (`188X` is
    `1880s`), and a value the date helpers can't read is shown as written and
    flagged, so a typo is seen rather than silently trusted or dropped."""
    text = str(years or '').strip()
    if not text:
        return ''
    if is_valid_edtf(text):
        m = re.fullmatch(r'(\d{4})/(\d{4})', text)
        if m:
            return f'{m.group(1)}-{m.group(2)}'
        return humanize_edtf(text)
    return f'{text}, check the years'


def _section_search_log(conn, current: dict, not_checked: str = '') -> list[str]:
    """
    Annotate leads from the other sections with prior search_log activity,
    then call out recent `fha capture` pages that aren't tied to any lead.

    Leads = persons with a vitals gap, a suggested-claim backlog (review
    queue), or a contradiction - the same person sets the other sections
    already surfaced, gathered here rather than threading lead lists between
    section functions.

    Capture rows always carry `person_id IS NULL` (TOOLING §13b: a stub
    hasn't been reconciled to a person yet), so they can never match a lead
    above by construction. Without a separate call-out they'd be invisible
    here even though they're sitting durably in search_log - listing the
    recent ones (capped to a short window so this doesn't grow into a
    permanent unread backlog) at least keeps them in view until `fha
    process` resolves the stub into a real record.

    Somebody whose gap the kept check left out is still a lead: logging a
    search saves their record, and the search must show all the same.
    `not_checked` is added to "none", as in `_section_discoveries`: a gap that
    is new in a record changed since the check is no lead here yet.
    """
    lead_pids: set[str] = set(current['vitals_gap_person_ids'])
    lead_pids.update(
        row[0] for row in conn.execute(
            "SELECT DISTINCT cp.person_id FROM claim_persons cp "
            "JOIN claims c ON c.id = cp.claim_id WHERE c.status = 'suggested'"
        )
    )
    lead_pids.update(
        row[0] for row in conn.execute(
            "SELECT cp.person_id FROM claim_links cl "
            "JOIN claim_persons cp ON cp.claim_id = cl.claim_id WHERE cl.rel = 'contradicts'"
        )
    )

    lines: list[str] = []
    if lead_pids:
        horizon = datetime.date.today() - datetime.timedelta(days=_SEARCH_LOG_HORIZON_DAYS)
        for pid in sorted(lead_pids):
            rows = conn.execute(
                'SELECT date, collection, repository, years, result FROM search_log WHERE person_id=? ORDER BY date DESC',
                (pid,),
            ).fetchall()
            if not rows:
                continue
            label = _person_label(conn, pid)
            for row in rows:
                try:
                    stale = datetime.date.fromisoformat(row['date']) < horizon
                except (TypeError, ValueError):
                    stale = False
                raw_result = str(row['result'] or '').strip()
                result = raw_result.lower()
                # The leading word decides, whatever follows it: he writes
                # "unavailable (closed)" as often as "Unavailable: closed".
                word = re.match(r'[a-z]+', result)
                kind = word.group(0) if word else ''
                nil_result = (
                    result in {'nil', 'none', 'no results', 'not found', 'negative'}
                    or kind == 'nil'
                )
                if kind == 'unavailable':
                    # Could not be searched at all: still to do, never a nil
                    # and never "already searched" (SPEC §17c).
                    why = raw_result[len(kind):].strip(' \t\r\n:,;-')
                    if why.startswith('(') and why.endswith(')') and ')' not in why[1:-1]:
                        why = why[1:-1].strip()
                    note = f"could not be searched {row['date']}" + (f': {why}' if why else '')
                elif kind in ('requested', 'request'):
                    note = f"asked {row['date']}, waiting for a reply"
                elif stale and nil_result:
                    note = 'worth re-running (stale nil search)'
                else:
                    note = f"already searched {row['date']}"
                collection = row['collection'] or row['repository'] or '(unspecified collection)'
                years = _years_label(row['years'])
                scope = f' ({years})' if years else ''
                lines.append(f'- {label}, {collection}{scope}: {note}')

    recency = datetime.date.today() - datetime.timedelta(days=_CAPTURE_RECENCY_DAYS)
    # notes/research-log.md entries are also person_id IS NULL (general/locality
    # searches aren't person-scoped) but aren't inbox captures - `fha capture`
    # is the only writer that stamps result `staged {path}` (capture.py:768),
    # so that prefix is what actually distinguishes a capture row here.
    captured = conn.execute(
        "SELECT date, question, repository, collection FROM search_log "
        "WHERE person_id IS NULL AND result LIKE 'staged %' ORDER BY date DESC LIMIT 20"
    ).fetchall()
    capture_lines = []
    for row in captured:
        try:
            recent = datetime.date.fromisoformat(row['date']) >= recency
        except (TypeError, ValueError):
            recent = False
        if not recent:
            continue
        collection = row['collection'] or row['repository'] or '(unspecified collection)'
        capture_lines.append(f"- {row['date']} - {collection}: {row['question']}")
    if capture_lines:
        if lines:
            lines.append('')
        lines.append('Recently captured (not yet linked to a person):')
        lines.extend(capture_lines)

    return lines or ['No matching search-log entries for current leads.' + not_checked]


# ── Section 5b: Answerable questions ──────────────────────────────────────────

# Vitals-gap closure (the P-id branch below) only makes sense for a question
# that is actually *about* birth/marriage/death - a question referencing the
# same person but asking about something else entirely (immigration date,
# residence, parentage, an alias) must not be proposed-closed just because
# that person's vitals later filled in.  Keyed on the same vocabulary as the
# `needed` vitals set so a match always lines up with what was just verified.
_VITALS_QUESTION_KEYWORDS = {
    'birth': ('born', 'birth', 'baptism', 'baptized', 'christened'),
    'marriage': ('marry', 'marri', 'wed', 'spouse', 'husband', 'wife'),
    'death': ('died', 'death', 'buried', 'burial', 'death certificate'),
}
# Generic vitals-completeness phrasing ("fully documented", "vitals gap")
# doesn't name a specific vital but is still clearly about the same closure
# this section proposes, unlike a question about immigration, residence, or
# parentage that merely happens to reference the person.
_VITALS_GENERIC_KEYWORDS = ('fully documented', 'vitals', 'vital record', 'documented?')


def _question_vitals_subset(heading: str, block: str, needed: set[str]) -> set[str]:
    """
    Return the subset of `needed` that the question text specifically names.

    If the question uses generic vitals-completeness phrasing ("fully
    documented", "vitals gap") rather than naming a specific vital, the
    question is genuinely about the full `needed` set, so the full set is
    returned in that case. Otherwise only the specifically-named vital(s)
    come back - a question that only asks "When was X born?" must not wait
    on an unrelated marriage/death gap before a closure is proposed.
    """
    text = f'{heading}\n{block}'.lower()
    if any(kw in text for kw in _VITALS_GENERIC_KEYWORDS):
        return set(needed)
    return {
        vital for vital in needed
        if any(kw in text for kw in _VITALS_QUESTION_KEYWORDS.get(vital, ()))
    }


def _section_answerable_questions(conn, archive_root: Path) -> list[str]:
    """
    Open questions whose referenced gap now has an accepted claim, or whose
    referenced C-id changed status - proposed only, never executed (TOOLING
    §15a: closing requires human confirmation).
    """
    questions = parse_questions(archive_root)
    open_qs = {h: info for h, info in questions.items() if question_state(info['status']) == 'open'}
    if not open_qs:
        return ['No open questions.']

    # When the same heading text is open in more than one file, suffix the
    # file so the proposal lines stay tellable-apart (headings recur across
    # research sheets once questions number in the hundreds).
    heading_counts: dict[str, int] = {}
    for info in open_qs.values():
        heading_counts[info['heading']] = heading_counts.get(info['heading'], 0) + 1

    lines: list[str] = []
    for _key, info in sorted(open_qs.items()):
        heading = info['heading']
        if heading_counts[heading] > 1:
            heading = f"{heading} ({info['file']})"
        proposal = None
        for cid in (r for r in info['refs'] if r.startswith('c-')):
            row = conn.execute('SELECT status, source_id FROM claims WHERE id=?', (cid,)).fetchone()
            if row and row['status'] == 'accepted':
                proposal = (
                    f'propose: answered [{fmt_id_display(row["source_id"])}] '
                    f'(claim {fmt_id_display(cid)} now accepted)'
                )
                break
        if not proposal:
            for pid in (r for r in info['refs'] if r.startswith('p-')):
                accepted_claims = conn.execute(
                    "SELECT c.id, c.type, c.negated FROM claims c "
                    "JOIN claim_persons cp ON cp.claim_id = c.id "
                    "WHERE cp.person_id=? AND c.status='accepted'",
                    (pid,),
                ).fetchall()
                # Only a claim that actually casts pid as the record's own
                # SUBJECT (child on a birth, spouse on a marriage - see
                # claim_is_own_vital) counts toward pid's own vitals; a claim
                # naming pid merely as a parent/witness/informant on someone
                # ELSE's record must not read as pid's own vital being covered
                # (the false-negative twin of #126, same root cause as #136).
                vital_cache: dict[str, list[str] | None] = {}
                own_claims = [
                    r for r in accepted_claims
                    if claim_is_own_vital(conn, pid, r['id'], r['type'], vital_cache)
                ]
                claim_types = {r['type'] for r in own_claims}
                negated_marriage = any(
                    r['type'] == 'marriage' and r['negated'] in (1, True, 'true')
                    for r in own_claims
                )
                person_row = conn.execute(
                    'SELECT living, no_known_marriages FROM persons WHERE id=?', (pid,)
                ).fetchone()

                # Mirror lint.py's W101 vitals-gap rule exactly (lint.py
                # "W101: vitals gaps for curated people") so this section never
                # proposes a closure lint itself wouldn't consider complete.
                needed = {'birth'}
                no_known_marriages = bool(person_row) and person_row['no_known_marriages'] in (1, True, 'true')
                if not no_known_marriages and not negated_marriage:
                    needed.add('marriage')
                living = str(person_row['living']) if person_row else 'unknown'
                if living not in ('true', 'unknown'):
                    needed.add('death')
                mentioned = _question_vitals_subset(heading, info['block'], needed)
                if mentioned and mentioned.issubset(claim_types):
                    proposal = (
                        f'propose: review - {_person_label(conn, pid)} now has accepted '
                        f'{", ".join(sorted(mentioned))} claim(s)'
                    )
                    break
        if proposal:
            lines.append(f'- {heading}: {proposal} (human confirmation required)')

    return lines or ['No open question currently has a closing proposal.']


# ── Section 1c: Sources needing details (SPEC §14 `needs_info:`) ──────────────

def _title_or_blank(archive_root: Path, title: str, path: str) -> str:
    """A source's title from the index, which writes an empty `title:` as the
    word None. A title that says None is therefore looked up in its record."""
    title = title.strip()
    if title != 'None':
        return title
    meta = read_record(archive_root / path, on_decode_error=lambda _p: None)['meta']
    return optional_scalar(meta.get('title')) or ''


def _section_needs_details(conn, archive_root: Path) -> list[str]:
    """Photos and PDFs filed from a bare file and not described yet: the same
    list `fha lint` prints, or nothing. Read from the index the report has
    just brought up to date, so a source described a minute ago is off it."""
    lines = []
    for sid, title, path, listed, why in conn.execute(
            'SELECT id, title, path, files, needs_info FROM sources '
            'WHERE needs_info IS NOT NULL'):
        files = [str(f['file']) for f in json.loads(listed or '[]')
                 if isinstance(f, dict) and f.get('file')]
        lines.append(lint.needs_details_line(
            _title_or_blank(archive_root, title, path), sid, files, why))
    lines = [f'- {line}' for line in sorted(lines, key=str.casefold)]
    return [*lines, '', lint.NEEDS_DETAILS_HINT] if lines else []


# ── Section 5c: Records to get (SPEC §17d, Appendix A.6) ──────────────────────

_RECORDS_TO_GET_PER_GROUP = 5   # sources shown under one repository before "and N more"
_RECORDS_TO_GET_GROUPS = 10     # repositories (and file headings) shown


def _section_records_to_get(conn, archive_root: Path) -> list[str]:
    """Everything that still has to be ordered, paid for or visited, by where
    it goes.

    For the owner: an index entry he filed ("Index only: no image") names an
    original held somewhere else. Its source's `original:` says where, so
    this part of the list is read from the index the report has just brought
    up to date, never from a kept check, and never goes stale: the source
    drops off once `original:` carries
    `obtained:`. Grouped by the repository as he wrote it; a repository the
    shipped list (`fha repositories`) names exactly gets that list's cost and
    access labels, marked "(check this)" like every repository line. Then the
    hand-kept `notes/records-to-get.md` (books, subscription pages, letters
    sent), counted by heading: what is still to get and what is asked for and
    waiting. Read-only. The owner's private view, so living people are named."""
    waiting: dict[str, list[tuple[str, str, dict]]] = {}
    shown_name: dict[str, str] = {}
    for sid, title, path, original in conn.execute(
            'SELECT id, title, path, original FROM sources '
            'WHERE original IS NOT NULL ORDER BY id'):
        info = json.loads(original)
        if info['obtained']:
            continue
        key = ' '.join(info['repository'].lower().split())
        shown_name.setdefault(key, info['repository'])
        waiting.setdefault(key, []).append(
            (sid, _title_or_blank(archive_root, title, path), info))

    lines: list[str] = []
    if waiting:
        catalog = load_repositories()
        total = sum(len(v) for v in waiting.values())
        lines.append(f'**{total} record(s) held here only as an index or a copy, with the '
                     'original still to get** (from each source\'s `original:`):')
        groups = sorted(waiting.items(), key=lambda kv: (-len(kv[1]), shown_name[kv[0]].lower()))
        for key, items in groups[:_RECORDS_TO_GET_GROUPS]:
            head = f'- **{shown_name[key]}**: {len(items)}'
            row = match_repository(shown_name[key], catalog)
            if row is not None:
                cost, reach = repository_labels(row)
                head += f' ({cost}; {reach}; check this)'
            lines.append(head)
            for sid, title, info in items[:_RECORDS_TO_GET_PER_GROUP]:
                title = title or fmt_id_display(sid)
                extra = '; '.join(x for x in (info['locator'], info['cost']) if x)
                lines.append(f'  - {title} [{fmt_id_display(sid)}]' + (f': {extra}' if extra else ''))
            if len(items) > _RECORDS_TO_GET_PER_GROUP:
                lines.append(f'  - … and {len(items) - _RECORDS_TO_GET_PER_GROUP} more')
        if len(groups) > _RECORDS_TO_GET_GROUPS:
            lines.append(f'- … and {len(groups) - _RECORDS_TO_GET_GROUPS} more place(s) to send to')

    try:
        entries = read_records_to_get(archive_root)
    except (OSError, UnicodeDecodeError):
        entries = None
        lines.append(f'`{RECORDS_TO_GET_REL}` could not be read; `fha lint` says why (W182).')
    if entries:
        open_ = [e for e in entries if e['state'] == 'open']
        asked = [e for e in entries if e['state'] == 'requested']
        done = [e for e in entries if e['state'] == 'done']
        lines.append(f'**Your list (`{RECORDS_TO_GET_REL}`):** {len(open_)} to get, '
                     f'{len(asked)} asked for and waiting, {len(done)} arrived.')
        by_group: dict[str, list[int]] = {}
        for e in open_ + asked:
            counts = by_group.setdefault(e['group'] or '(no heading)', [0, 0])
            counts[0 if e['state'] == 'open' else 1] += 1
        ranked = sorted(by_group.items(), key=lambda kv: (-sum(kv[1]), kv[0].lower()))
        for group, (n_open, n_asked) in ranked[:_RECORDS_TO_GET_GROUPS]:
            parts = []
            if n_open:
                parts.append(f'{n_open} to get')
            if n_asked:
                oldest = min(e['requested'] for e in asked if (e['group'] or '(no heading)') == group)
                parts.append(f'{n_asked} waiting (asked {oldest})')
            lines.append(f'- {group}: {", ".join(parts)}')
        if len(ranked) > _RECORDS_TO_GET_GROUPS:
            lines.append(f'- … and {len(ranked) - _RECORDS_TO_GET_GROUPS} more heading(s)')
        bad = sum(1 for e in entries if e['problems'])
        if bad:
            lines.append(f'{bad} line(s) of the list could not be read as written; '
                         '`fha lint` names each one (W182).')
    if lines:
        lines.append('Ask "what should I order next?" for a batch for one office.')
    return lines or [
        'Nothing to order: no source names an `original:` still to get, and '
        f'`{RECORDS_TO_GET_REL}` lists nothing open.']


# ── Section 5d: Questions to ask (SPEC §17b `ask:` / `priority:`) ─────────────

_PRIORITY_ORDER = {'high': 0, 'normal': 1, 'low': 2}


def _section_questions_to_ask(conn, archive_root: Path) -> list[str]:
    """Before a call or visit, the open questions a relative could answer.

    For the owner: he writes `- ask: Aunt Rose` under a question someone living
    could settle, and `- priority: high` (or `low`) on the ones that matter
    more (or less). This lists every open question that has an `ask:` line,
    one group per person to ask, the `high` ones first, then `normal` (or no
    line), then `low`, so "what should I ask Aunt Rose on Sunday?" is one
    look. Questions with no `ask:` are research questions and are left out.

    Read through `_lib.parse_questions`, the same reader the rest of the
    report and the site use, so a question in a person's research file is
    found as surely as one in notes/questions.md. Who to ask is grouped as
    written, folded for case and spacing; a person ID (bare or `[[p-…|…]]`)
    groups by the ID and shows the person's name. A name and that person's
    ID stay two groups: telling that "Aunt Rose" is p-… would be a guess.
    A `priority:` word the tools do not know is listed as normal (lint W190
    names it). The owner's private view, so living people are named; the
    shared site never shows either line (SPEC §17b).
    """
    questions = parse_questions(archive_root)
    groups: dict[str, dict] = {}
    for _key, info in sorted(questions.items()):
        ask = ' '.join((info.get('ask') or '').split())
        if not ask or question_state(info['status']) != 'open':
            continue
        plain = ' '.join(strip_link_wrapper(ask).split()) or ask
        if id_type_of(plain) == 'P':
            key = normalize_id(plain)
            label = _person_label(conn, key)
        else:
            key, label = plain.casefold(), plain
        group = groups.setdefault(key, {'label': label, 'items': []})
        priority = question_priority(info.get('priority', '')) or 'normal'
        group['items'].append((_PRIORITY_ORDER[priority], priority, info))

    if not groups:
        return ['No open question names someone to ask. When a living relative could '
                'answer one, add a line such as `- ask: Aunt Rose` under its `refs:` '
                'line (and `- priority: high` if it matters most).']

    lines: list[str] = []
    for group in sorted(groups.values(), key=lambda g: g['label'].casefold()):
        lines.append(f"**{group['label']}** ({len(group['items'])}):")
        for _rank, priority, info in sorted(group['items'], key=lambda item: item[0]):
            tag = '' if priority == 'normal' else f'{priority} priority, '
            lines.append(f"- {info['heading']} ({tag}in `{info['file']}`)")
    return lines


# ── Section 6: Photo processing triage ────────────────────────────────────────

# `fha photoindex reconcile` keeps a vanished photo's catalog row under the
# synthetic key 'MISSING:' + its last known path, so the caption and dates it
# carried outlive the file. photoindex.py owns the rule; restated here (report
# only ever displays these paths, never opens them) so a suggestion the human
# is meant to type is never built from a path that does not exist.
_MISSING_PREFIX = 'MISSING:'


def _live_alias(path: str) -> str:
    """The path a cached photo key names, with any 'MISSING:' prefix off."""
    return path[len(_MISSING_PREFIX):] if path.startswith(_MISSING_PREFIX) else path


def _is_missing_key(path: str) -> bool:
    """True when a cached photo path is reconcile's synthetic missing-file key."""
    return path.startswith(_MISSING_PREFIX)


def _photo_scan_notes(data: dict) -> list[str]:
    """Turn one `photoindex.run_scan` payload into the §6 'what it could not see' lines.

    Section 6 is where the human reliably looks, so everything the scan
    reported as unseen has to arrive here - not only on the standalone
    command's stderr, which a session-start `fha report` never shows him. Each
    note names the thing, says what was NOT thrown away, and gives the one
    command to run afterwards.

    Three separate conditions, deliberately three separate notes: a file
    exiftool could not read, a photo folder that would not list, and a folder
    of source records that would not list are different faults with different
    fixes, and folding them into one line would send him to the wrong one.
    Every key is read defensively - an older `.cache` payload or a partially
    populated summary must degrade to fewer notes, never to a KeyError inside
    the session-start feed.
    """
    notes: list[str] = []

    # A folder the walk could not open. First, because it is the one whose
    # consequence (rows kept rather than swept) is the least obvious.
    dirs = data.get('unreadable_dirs') or []
    if dirs:
        shown = ', '.join(dirs[:5])
        if len(dirs) > 5:
            shown += f' and {len(dirs) - 5} more'
        held = int(data.get('held_unreadable') or 0)
        kept = (
            f'The {held} photo(s) already catalogued from there were kept, not '
            'treated as deleted'
            if held else
            'Nothing was removed from the catalog for them'
        )
        notes.append(
            f'{len(dirs)} photo folder(s) could not be opened, so this scan did '
            f'not see what is inside them: {shown}. {kept}, and the photo '
            'catalog stays marked out of date. This is usually a folder whose '
            'permissions changed, or a drive or network share that is not '
            'connected - reconnect it (or restore your access), then run '
            '`fha photoindex` again'
        )

    # A folder of source RECORDS the scan could not read: the photos are all
    # there, but the archive's own statement of who is in them was unreadable.
    record_dirs = data.get('unreadable_record_dirs') or []
    if record_dirs:
        shown = ', '.join(record_dirs[:5])
        if len(record_dirs) > 5:
            shown += f' and {len(record_dirs) - 5} more'
        notes.append(
            f'{len(record_dirs)} folder(s) of source records could not be opened, '
            f'so this scan could not check which people your sources say are in '
            f'each photo: {shown}. The people already recorded for those photos '
            'were left exactly as they were, and the photo catalog stays marked '
            'out of date. Restore your access to the folder (or reconnect the '
            'drive it is on), then run `fha photoindex` again'
        )

    # A file exiftool could not read (#34) - skipped, prior row kept.
    n_unreadable = int(data.get('unreadable') or 0)
    if n_unreadable:
        sample = ', '.join(data.get('unreadable_sample') or [])
        note = (
            f'{n_unreadable} photo file(s) could not be read by exiftool and were '
            f'skipped (any prior catalog entry kept): {sample}'
        )
        # Those files never reached the catalog, so run_scan deliberately
        # holds the catalog's date back until they can be read - which is
        # why `fha find` will keep calling the photo index out of date.
        # Unexplained, that reads as a second, separate fault the human
        # cannot clear, so the report says it here, where he is looking.
        n_unindexed = int(data.get('unreadable_unindexed') or 0)
        if n_unindexed:
            note += (
                f'. The photo catalog stays marked out of date until those '
                f'{n_unindexed} file(s) can be read - close anything holding them '
                'open (or restore them from backup if they are damaged), then run '
                '`fha photoindex` again'
            )
        notes.append(note)

    return notes


def _section_photo_triage(
    archive_root: Path, fha_config: dict, scan_error: str | None = None,
    scan_notes: list[str] | None = None, photo_status: str | None = None,
) -> list[str]:
    if is_working_copy(archive_root):
        return [
            'Photo triage is paused in working-copy mode because the photo files '
            'are on the main machine. Run `fha photoindex` on the main archive, '
            'or copy an existing .cache/photos.sqlite here for read-only photo queries.'
        ]
    # The scan's notes/error are prepended before the index verdict, not
    # after: when this session's scan could not read some files (or failed
    # outright), that is very often WHY the catalog below is missing or out
    # of date, and printing the verdict alone would send the human to
    # re-run the command that just told him.
    #
    # A `scan_error` used to short-circuit here, returning a bare "results
    # below may be stale" message and never actually calling run_triage() -
    # discarding the triage candidates it promised were coming (audit
    # finding: the same data-dropping-fallback shape already fixed once in
    # site.py's file-entry notes). `run_triage()` reads the PERSISTED
    # `.cache/photos.sqlite`, independent of whether THIS session's live
    # rescan (`photoindex.run_scan`, the source of `scan_error`) succeeded -
    # it degrades to its own 'absent'/'unreadable' status rather than
    # raising, so it is always safe to call. The caveat now composes onto
    # the real (if session-stale) results instead of replacing them.
    lines = [f'Note: {n}' for n in (scan_notes or [])]
    if scan_error:
        lines.append(
            f'Note: photo scan failed this session ({scan_error}) - triage '
            'results below may be stale; run `fha photoindex` once the issue is fixed.'
        )
    result = photoindex.run_triage(archive_root, fha_config, top=10, status=photo_status)
    if result['status'] in ('absent', 'unreadable', 'old-schema'):
        state = 'out of date' if result['status'] == 'old-schema' else result['status']
        return lines + [
            f'Photo index {state} - run `fha photoindex` to enable triage.'
        ]

    candidates = result['candidates']
    if not candidates:
        return lines + ['No unprocessed photo groups found.']

    for c in candidates:
        signals = ', '.join(c['signals']) if c['signals'] else 'no signals'
        # A group is named by whichever file the last scan picked as its
        # primary, and `fha photoindex reconcile` re-keys a vanished file
        # 'MISSING:' + its old path without choosing a new primary. Sending
        # the human to `fha process MISSING:photos/…` would be a dead end
        # twice over: that is not a path, and the file it names is not there.
        if _is_missing_key(c['path']):
            lines.append(
                f"- {_live_alias(c['path'])}  score={c['score']:+d}  [{signals}] - "
                'this photo is in the catalog but not on disk. Put it back, then run '
                '`fha photoindex reconcile --with-exif` before processing it.'
            )
            continue
        # `c['path']` is a real on-disk filename, not a controlled value - it
        # can carry a space ("Family Reunion 1962.jpg") or worse, so it needs
        # the same shell-safe quoting as §6b's `fha confirm place` command
        # (see that section's docstring); unquoted, the shell would split it
        # into multiple arguments and `fha process` would see a path that
        # does not exist.
        lines.append(
            f"- {c['path']}  score={c['score']:+d}  [{signals}] - "
            f"suggested: {fha_launcher()} process {shell_quote(c['path'])}"
        )
    return lines


# ── Section 6b: Place candidates ──────────────────────────────────────────────

def _place_text_group_line(
    archive_root: Path,
    g: dict,
    match: dict | None = None,
    registry: tuple[list[dict], str | None] | None = None,
) -> str:
    """
    One place-text cluster's report line: label, claim count, date spread,
    and the exact `fha confirm place` command that clears it (issue #79
    point 1) - every claim id in `g['claim_ids']`, not a sample, so running
    the line once clears the whole cluster. Extracted so `_section_place_
    candidates` (§6b's own listing) and `_place_text_escalations` (the
    oversight-threshold notice, issue #79 point 2) render the identical line
    for the identical cluster - the two can never disagree about what a
    cluster is called or what command resolves it.

    Before recommending a mint, checks the cluster's label against the
    ALREADY-registered places (`_lib.match_place_text_to_registry`, the same
    exact/near normalization - `place_text_cluster_key`/`normalize_place_text`
    - the claim-write-time resolver from issue #79 point 3 uses). A cluster
    can legitimately still be unlinked even though its place IS registered:
    point 3's auto-attach only runs at claim-write time and only on an
    'exact' match, so (a) any claim drafted before that landed, and (b) any
    'near' match (word order/abbreviation - point 3 deliberately never
    auto-attaches those), both stay sitting on bare `place_text` forever. A
    banner or listing that always suggests `--name` in that state walks the
    human straight into minting a duplicate `L-id` for a place that already
    has one (Codex review, PR #142 finding 1) - so a match here recommends
    `fha confirm place ... --into <existing L-id>` instead, and `--name` is
    offered only once no registered place matches at all.

    A `tier: None` result also covers a SECOND, distinct situation that
    `match_place_text_to_registry` deliberately collapses to the same tier:
    the cluster's label ties between two or more already-registered
    place_ids (a PL002 duplicate-name registry problem in its own right).
    Falling through to the `--name` mint recommendation there would invite
    the human to create a THIRD, duplicate place_id instead of resolving the
    clash (Codex review, PR #142 finding 2 follow-up) - so this checks
    `match['ambiguous_ids']` (the real tied ids the match reported, never
    guessed at here) and names the clash plus `fha places lint` as the way
    to see it, instead. `--name` is now offered only once BOTH `tier` is
    `None` AND `ambiguous_ids` is empty - i.e. truly no registered place
    matches at all, ambiguous or otherwise.

    `match` lets a caller that already looked the cluster's label up pass
    that result in, instead of this function repeating the same registry
    read a second time - `run_report`'s escalation-banner renderer does
    exactly that (see `_place_text_escalations`'s docstring and the finding-1
    fix in `_render_report`), since it also needs to know whether any
    escalated cluster already has a registry match to word its own banner
    accurately. Omitted (the §6b listing's own call), it is looked up here
    exactly as before - except that lookup now also honors `registry` below,
    so "omitted" no longer means "re-reads the file from disk every time".

    `registry` is `_lib.read_places_registry(archive_root)`'s own `(rows,
    error)` result, forwarded straight through to `match_place_text_to_
    registry` when this function does its own lookup (`match is None`).
    Every caller here loops over multiple clusters in one report run - §6b's
    listing over every unlinked cluster, the escalation banner over every
    oversized one - so without this, each cluster's line silently re-read
    and re-parsed the whole `places/places.yaml` registry from scratch, a
    file read plus a full-registry scan repeated once per cluster instead of
    once for the whole report (issue #166 finding 2). Both call sites now
    read the registry exactly once, before their loop, and pass the same
    parsed rows to every line. Omitted, this function falls back to reading
    it fresh (a caller that only ever renders one line pays no extra cost
    either way).
    """
    spread = format_date_spread(g['date_min'], g['date_max'])
    name = g['label']
    ids = ' '.join(fmt_id_display(cid) for cid in g['claim_ids'])
    if match is None:
        match = match_place_text_to_registry(archive_root, name, registry=registry)
    if match['tier'] and match['place_id']:
        tier_word = 'matches' if match['tier'] == 'exact' else 'near-matches'
        return (
            f"{name} - {g['claim_count']} claim(s), {spread} - "
            f"{tier_word} the already-registered {match['name']!r} "
            f"({match['place_id']}) - link with "
            f"`fha confirm place {ids} --into={match['place_id']}`"
        )
    ambiguous_ids = match.get('ambiguous_ids')
    if ambiguous_ids:
        # Every OTHER branch here ends with a command that is ready to paste
        # into a shell exactly as printed (issue #79 point 1's whole point:
        # this section names a problem AND a fix, not just the problem). The
        # old text here broke that - `--into=<one of the above>` is not a
        # real L-id, it's the literal placeholder string, and `<`/`>` are
        # shell redirection operators, so pasting it verbatim doesn't even
        # reach `fha` before the shell chokes on it (issue #166 finding 1).
        # `ambiguous_ids` already names the real, specific candidate L-ids
        # match_place_text_to_registry refused to guess between - so this
        # spells out one COMPLETE, real command per candidate instead of one
        # broken command with a fill-in-the-blank the human was never told
        # how to fill in. `fha places lint` stays as the pointer to the
        # underlying PL002 duplicate-name clash itself, for a human who
        # would rather fix the registry than pick a side.
        #
        # Capped at 5 spelled-out commands (adversarial review, round 4
        # audit): each one repeats the full claim-id list, so an oversized
        # cluster (many claims) times a wide clash (many same-named
        # registry places - a plausible shape for a large archive with
        # recurring town names) grows the line unreadably, unlike every
        # OTHER multi-item listing in this file (`shown = ', '.join(x[:5]);
        # if len(x) > 5: shown += f' and {len(x)-5} more'`, used just above
        # for unreadable-folder listings). Past 5, the remaining candidates
        # are still named (so nothing is hidden), just not spelled out as
        # individual commands - `fha places lint` is the pointer for
        # resolving the clash itself either way.
        shown_ids = ambiguous_ids[:5]
        commands = '; '.join(
            f'`{fha_launcher()} confirm place {ids} --into={pid}`' for pid in shown_ids
        )
        if len(ambiguous_ids) > 5:
            commands += f', or one of {len(ambiguous_ids) - 5} more (see `fha places lint`)'
        return (
            f"{name} - {g['claim_count']} claim(s), {spread} - "
            f"matches MULTIPLE registered places ({', '.join(ambiguous_ids)}) - "
            f"pick the one that's actually meant: {commands}, "
            'or run `fha places lint` to see the clash'
        )
    return (
        f"{name} - {g['claim_count']} claim(s), {spread} - "
        f'register with `{fha_launcher()} confirm place {ids} --name={shell_quote(name)}`'
    )


def _place_bulk_lines(matches: list[dict]) -> list[str]:
    """The commands that settle every listed place-text cluster at once,
    ahead of the one-cluster commands: `fha places link` for clusters whose
    text already fits a registered place, and `fha places candidates
    --register` for clusters no registered place answers to. Each previews
    before it writes. `matches` is one registry match per cluster
    (`match_place_text_to_registry`); a cluster that fits several places
    needs the human and is left to its own line."""
    lines: list[str] = []
    if any(m.get('tier') == 'exact' for m in matches):
        lines.append('To link every cluster that fits a registered place in one go: '
                     '`fha places link` (it lists what it would link; add `--apply` to write it)')
    if any(not m.get('tier') and not m.get('ambiguous_ids') for m in matches):
        lines.append('To register a place for every cluster with none in one go: '
                     '`fha places candidates --register` (one list, one yes)')
    return lines


def _fetch_place_candidates(
    archive_root: Path, fha_config: dict, photo_status: str | None = None,
) -> tuple[dict | None, str | None]:
    """
    The one `places.run_candidates()` call a report run makes (TOOLING
    §10), shared by both `_section_place_candidates` (§6b's own listing)
    and `_place_text_escalations` (the oversight-threshold banner, issue #79
    point 2).

    Before this existed, the two called `run_candidates()` independently -
    on every report run with escalations enabled, that meant `_gps_clusters`'
    full photo-index read and greedy-clustering pass ran TWICE for no reason
    (the escalation feature only ever needs the place-text half), and any
    stale-photo-index warning printed twice in the same report (Codex
    review, PR #142 finding 2). One fetch, passed to both, fixes both.

    Returns `(candidates_data, error_line)`: on success, `candidates_data`
    is `run_candidates()`'s `.data` dict (`place_text_groups`/`gps_clusters`/
    the legacy flat `groups`) and `error_line` is `None`; on a degraded
    tools install, `candidates_data` is `None` and `error_line` is the exact
    message §6b prints for that failure. The import/attribute guards stay in
    place as a defensive fallback rather than a hard dependency - every
    other optional embed in this file (photoindex, cooccur) degrades the
    same way instead of raising.
    """
    try:
        import places as _places_tool   # noqa: PLC0415 - optional embed, see docstring
    except ImportError:
        return None, ('`fha places` could not be loaded (tools/places.py missing or damaged) - '
                       'section skipped. Run `fha update-tools` to restore it.')
    try:
        result = _places_tool.run_candidates(archive_root, fha_config, photo_status=photo_status)
    except AttributeError:
        return None, ('`fha places` is out of date (no candidates engine) - section skipped. '
                       'Run `fha update-tools` to refresh the tools.')
    return result.data, None


def _section_place_candidates(
    archive_root: Path,
    candidates: dict | None,
    error: str | None,
    places_registry: tuple[list[dict], str | None] | None = None,
    prepared: list[dict] | None = None,
) -> list[str]:
    """
    Renders `_fetch_place_candidates`'s result.

    Issue #79 point 1: every place-text cluster line now grows a ready-to-run
    `fha confirm place` command instead of just describing the cluster - this
    section was the one place in the report that named a problem and stopped,
    unlike its siblings (§7b's `fha person promote`, §8's confirm/dismiss
    affordances). The claim ids and the proposed name come straight off
    `place_text_groups` - the same majority-vote `label` and `claim_ids` that
    `fha places candidates` itself prints - reused rather than re-derived, so
    this line can never disagree with what running that command by hand would
    show. Every claim id in the cluster goes into the command (not a sample),
    so copying the line clears the whole cluster in one run instead of
    leaving a shrunken candidate to surface again next session.

    GPS clusters keep their plain descriptive line: they are photo groups,
    not claims, so there is nothing for `fha confirm place` to relink - a
    fabricated verb for them would be the claim-write-time-resolution/
    first-run-flow work issue #79 explicitly defers (point 4), not this
    one. (Point 2, escalation on threshold, is `_place_text_escalations`
    below - no longer deferred.)

    `label` is a claim's free-text `place_text`, not a controlled value like
    §7b's person id or a claim/place id elsewhere in this file, so it can
    legitimately contain a `"`, a leading `-`, or a literal space. Splicing
    it into `--name "{label}"` breaks the printed command's quoting (or
    worse, is unsafe to paste into a shell) exactly when the record text is
    quoting something itself, e.g. a place named off a deed as `The "Old
    Manse"`. `--name=` plus `_lib.shell_quote` keeps
    the value a single argv token no matter its contents - including a
    leading `-` that would otherwise make argparse mistake the value for
    another flag - on POSIX and on Windows alike (see `shell_quote`'s own
    docstring: a plain double-quote wrap is not enough there, per the
    `claim.py`/issue #54 precedent of this exact bug shape).

    `places_registry` is `_lib.read_places_registry(archive_root)`'s own
    `(rows, error)` result, read ONCE by `run_report` and forwarded here so
    every cluster's `_place_text_group_line` call reuses the same parsed
    rows instead of each one re-reading and re-parsing `places/places.yaml`
    off disk (issue #166 finding 2 - this loop runs once per unlinked
    place-text cluster, so without this a report with N clusters read the
    registry file N times for no reason a human running `fha report` would
    ever see, only feel as a report that is slower the larger the archive
    gets). Omitted (a caller exercising this section on its own, e.g. a
    test), each line falls back to reading the registry itself, same as
    before this existed.
    """
    if error:
        return [error]

    place_text_groups = candidates.get('place_text_groups')
    gps_clusters = candidates.get('gps_clusters')
    if place_text_groups is None and gps_clusters is None:
        # A places.py old enough to predate the structured keys (only the
        # flat pre-formatted `groups` list existed before) - same
        # degrade-not-crash posture as the error guard above: an out-of-date
        # tool loses the call-to-action line instead of crashing the report.
        groups = candidates.get('groups') or []
        if not groups:
            return ['No recurring unlinked place-text or GPS clusters found.']
        return [f"- {g}" for g in groups]

    place_text_groups = place_text_groups or []
    gps_clusters = gps_clusters or []
    if not place_text_groups and not gps_clusters:
        return ['No recurring unlinked place-text or GPS clusters found.']

    if places_registry is None:
        places_registry = read_places_registry(archive_root)
    if prepared is None:
        prepared = prepare_place_registry(places_registry[0])
    matches = [match_place_text_to_registry(archive_root, g['label'], registry=places_registry,
                                            prepared=prepared)
               for g in place_text_groups]
    lines: list[str] = [f'- {line}' for line in _place_bulk_lines(matches)]
    for g, m in zip(place_text_groups, matches):
        lines.append(
            f'- {_place_text_group_line(archive_root, g, registry=places_registry, match=m)}')
    for c in gps_clusters:
        lines.append(
            f"- GPS cluster near {c['lat']:.4f},{c['lon']:.4f} - "
            f"{c['photo_count']} photo(s), no known place nearby"
        )
    return lines


# ── Escalation: oversized place-text clusters (issue #79 point 2) ────────────

_PLACE_ESCALATION_THRESHOLD = 20
# The issue's own suggested cutoff (#79: "a cluster with 20+ claims is not a
# candidate, it is an oversight"). No other claims-per-cluster threshold
# exists in this codebase to weigh it against - `_PROMOTION_DEFAULT_THRESHOLD`
# (5) is the nearest analog but counts accepted claims piling up on ONE stub
# PERSON, a different scale of signal than claims sharing one unlinked place
# text across possibly many people - so the issue's own number stands; a
# human reviewer can always tune it in review.


def _place_text_escalations(candidates: dict | None) -> list[dict]:
    """
    §6b place-text clusters (`_fetch_place_candidates`'s `place_text_groups`)
    that have reached oversight scale.

    Issue #79's motivating case was a 13-month-old archive with 359 of 762
    claims (47%) carrying `place_text` and ZERO registered places - #6b lists
    every recurring cluster as a "maybe register this" candidate, but a
    cluster this large was never a judgment call competing for attention
    with the rest of that list; it is a standing gap someone already meant
    to close. This reads the exact same `place_text_groups` §6b lists from
    (never re-derives cluster membership - same discipline as the point-1
    fix, #79/#100) and narrows to the ones at or past
    `_PLACE_ESCALATION_THRESHOLD`, so an escalation can never name a cluster
    §6b itself would not also list.

    Takes `_fetch_place_candidates`'s already-computed result rather than
    calling `places.run_candidates()` itself (that used to be a second,
    independent fetch - Codex review, PR #142 finding 2) - degrades to `[]`
    when `candidates` is `None` (the same tools-degraded states §6b already
    explains via its own `error` line, so this bonus call-out does not
    repeat that explanation a second time in different words at the top of
    the report).
    """
    if not candidates:
        return []
    groups = candidates.get('place_text_groups') or []
    return [g for g in groups if g['claim_count'] >= _PLACE_ESCALATION_THRESHOLD]


# ── Section 7: Working answers & draft queues ──────────────────────────────

def _body_facts(archive_root: Path, row, newer: set[str] | None) -> tuple[int, str]:
    """`_lib.person_body_facts` of one profile: from its index row, or from the
    file when it is among the `newer` ones (None: every one is read)."""
    if (newer is not None and row['body_cites'] is not None
            and Path(row['path']).as_posix() not in newer):
        return row['draft_waiting'], row['body_cites']
    return person_body_facts(read_record(archive_root / row['path'],
                                         on_decode_error=lambda _p: None)['body'])


def _person_has_draft_queue_backlog(conn, archive_root: Path, person_id: str,
                                    newer: set[str] | None = None) -> bool:
    """
    True if `person_id` has ≥1 accepted-claim source not cited in their
    profile body - computed live from the index, mirroring exactly what
    `views.py`'s `_generate_draft_queue` does (accepted_sids - cited_sids),
    rather than reading the generated draft-queue file. The generated file
    can lag behind the index (claim just accepted, `fha views draft-queue`
    not yet re-run), which would make this section silently stale.
    """
    row = conn.execute(
        'SELECT path, draft_waiting, body_cites FROM persons WHERE id=?',
        (person_id,),
    ).fetchone()
    if not row:
        return False
    # A claim link counts as the source holding the claim.
    lookup = claim_source_lookup(conn)
    cited_sids = {token_source_id(tid, named, lookup)
                  for tid, named in json.loads(_body_facts(archive_root, row, newer)[1])}
    accepted_sids = {
        normalize_id(r[0]) for r in conn.execute(
            "SELECT DISTINCT c.source_id FROM claim_persons cp "
            "JOIN claims c ON c.id = cp.claim_id "
            "WHERE cp.person_id=? AND c.status='accepted'",
            (person_id,),
        )
    }
    return bool(accepted_sids - cited_sids)


_DRAFTS_SHOWN = 5   # the closest few; a briefing, not a backlog dump


def _waiting_draft_biographies(conn, archive_root: Path, pid_to_pos: dict[str, int],
                               newer: set[str] | None = None) -> list[str]:
    """P-ids whose `## Biography` holds an AI-DRAFT the owner has not
    accepted (the site leaves it off the page until `fha confirm draft`),
    closest to the home person first: the direct line by Ahnentafel number,
    then everyone else by name. Asked of the index, and of the file itself for
    one saved since (`_body_facts`), so a draft written a minute ago counts."""
    waiting: list[tuple[int, str, str]] = []
    for row in conn.execute('SELECT id, name, path, status, draft_waiting, body_cites '
                            'FROM persons'):
        if str(row['status'] or '').lower() == 'merged' or not row['path']:
            continue
        if _body_facts(archive_root, row, newer)[0]:
            pid = row['id']
            waiting.append((pid_to_pos.get(pid, 1 << 30), (row['name'] or '').casefold(), pid))
    return [pid for _pos, _name, pid in sorted(waiting)]


def _section_hypotheses(conn, archive_root: Path,
                        direct_line: tuple | None = None) -> list[str]:
    lines: list[str] = []

    # Open working answers (SPEC §17a): question entries with a guess whose
    # question is still open, counted for every person the question is about.
    # `question_state` decides "open" here exactly as everywhere else, so
    # `open - narrowed to the 1850s` counts.
    counts: dict[str, set[str]] = {}
    for row in conn.execute(
        "SELECT h.id, h.status, hp.person_id FROM hypotheses h "
        "JOIN hypothesis_persons hp ON hp.hypothesis_id = h.id"
    ):
        if question_state(row['status'] or '') == 'open':
            counts.setdefault(row['person_id'], set()).add(row['id'])
    open_hyps = [{'person_id': pid, 'n': len(ids)} for pid, ids in sorted(counts.items())]
    if open_hyps:
        lines.append('**Open working answers (guesses not yet proved):**')
        for row in open_hyps:
            n = row['n']
            lines.append(f"- {_person_label(conn, row['person_id'])} - "
                         f"{n} open working answer{'s' if n != 1 else ''}")
    else:
        lines.append('No open working answers.')

    newer = files_newer_than_index(archive_root, conn, record_path_manifest(archive_root))
    curated_pids = [
        r[0] for r in conn.execute("SELECT id FROM persons WHERE tier='curated'")
    ]
    backlog_pids = {
        pid for pid in curated_pids
        if _person_has_draft_queue_backlog(conn, archive_root, pid, newer)
    }

    if backlog_pids:
        lines.append('**Draft-queue backlog:**')
        for pid in sorted(backlog_pids):
            lines.append(f'- {_person_label(conn, pid)} has uncited accepted claims pending')
    else:
        lines.append('No draft-queue backlog.')

    # Drafted biographies the owner has not accepted (#839). Said nothing of
    # when there are none: the line is a lead, not a status.
    pid_to_pos = direct_line[0] if direct_line else {}
    drafts = _waiting_draft_biographies(conn, archive_root, pid_to_pos, newer)
    if drafts:
        lines.append(f'**Drafted biographies waiting for review ({len(drafts)}):** '
                     'left off the site until accepted with `fha confirm draft <p-id>`.')
        for pid in drafts[:_DRAFTS_SHOWN]:
            lines.append(f'- {_person_label(conn, pid)}')
        if len(drafts) > _DRAFTS_SHOWN:
            lines.append(f'- … and {len(drafts) - _DRAFTS_SHOWN} more')

    return lines


# ── Section 3b: Loose ends in the tree ────────────────────────────────────────

_LOOSE_SHOWN = 5   # top few per bucket - leads for a briefing, not a backlog dump


def _loose_birth_phrase(ctx: dict, pid: str) -> str:
    """` (born 1815)`, ` (born about 1810)` or, when accepted birth claims
    differ, ` (records give 1871; 1881)`; '' when none carries a date.

    Each date is shown as the record wrote it (humanized, so 'about' and
    'unconfirmed' survive): never a midpoint, and never the widened year
    bounds the index keeps for sorting."""
    dates = sorted({humanize_edtf(c['date'])
                    for _cid, c in _own_vital_claims(ctx, pid, ('accepted',), ('birth',))
                    if c['date']})
    if not dates:
        return ''
    if len(dates) == 1:
        return f' (born {dates[0]})'
    return f' (records give {"; ".join(dates)})'


def _genetic_parent_sexes(conn, pid: str) -> list[str]:
    """Sex ('M', 'F' or 'U') of each recorded genetic parent of `pid`, from the
    accepted parent edges - the same edges `build_ahnentafel_map` climbs, but
    counting people, not numbering slots, so a shared ancestor (cousins who
    married) still counts as a parent of both."""
    social = sorted(SOCIAL_PARENT_SUBTYPES)
    rows = conn.execute(
        f"""SELECT DISTINCT r.other_id, p.sex FROM relationships r
            JOIN persons p ON r.other_id = p.id
            LEFT JOIN claims c ON r.claim_id = c.id
            WHERE r.person_id = ? AND r.rel = 'parent'
              AND COALESCE(LOWER(c.subtype), '') NOT IN ({','.join('?' * len(social))})""",
        (pid, *social)).fetchall()
    return [str(r[1] or 'U').upper() for r in rows]


def _path_is_guessed(pos: int, root_position: int, pos_to_pid: dict[int, str],
                     persons: dict) -> bool:
    """True when someone on the line from the root down to `pos` has no
    recorded sex (or a sex that disagrees with the slot): the numbering gave
    them a father/mother slot by default, so the words are a guess."""
    while pos > root_position:
        person = persons.get(pos_to_pid.get(pos, ''))
        sex = str((person or {}).get('sex') or '').upper()
        if sex != ('F' if pos % 2 else 'M'):
            return True
        pos //= 2
    return False


def _unconnected_waiting(conn, unconnected: set[str]) -> int:
    """How many unconnected people are a real party to a still-`suggested`
    family-tie claim (relationship, birth or marriage): accepting it would tie
    them to someone. A witness or informant named on the claim is not a party,
    and a negated claim creates no tie, so neither counts (the same party rules
    the index uses when it derives the tree)."""
    waiting: set[str] = set()
    claims = conn.execute(
        "SELECT id, type, subtype FROM claims c WHERE c.status = 'suggested' "
        "AND COALESCE(c.negated, 0) = 0 "
        f"AND NOT {_PARKED_SQL} "
        "AND c.type IN ('relationship', 'birth', 'marriage')").fetchall()
    for cid, ctype, subtype in claims:
        pairs = claim_role_pairs(conn.execute(
            'SELECT person_id, role FROM claim_persons WHERE claim_id=? '
            'ORDER BY position', (cid,)))
        party_groups: list[list[str]] = []
        if ctype == 'relationship':
            for kind, parties in relationship_claim_parties(pairs, subtype):
                if kind == 'parentage':
                    party_groups.append(list(parties[0]) + list(parties[1]))
                elif kind in ('spouse', 'social'):
                    party_groups.append(list(parties))
                else:
                    party_groups.append([x for t in parties for x in (t[0], t[2])])
        elif ctype == 'birth':
            children, parents = parentage_parties(pairs)
            party_groups.append(list(children) + list(parents))
        else:
            party_groups.append(list(spouse_parties(pairs)))
        for group in party_groups:
            names = {normalize_id(str(p)) for p in group}
            if len(names) >= 2:
                waiting.update(p for p in names if p in unconnected)
    return len(waiting)


def _birth_span_words(event: str, lo: int | None, hi: int, plural: bool = False,
                      about: str | None = None) -> str:
    """When one relative (or a group) was born or baptised, as the end of a
    sentence: 'was born in 1840', 'was born about 1840', 'was born in 1840
    (uncertain)', 'was born between 1838 and 1842', 'was baptised in 1840'.
    A range stays a range so a vague date never reads as an exact one."""
    verb = 'were' if plural else 'was'
    if event == 'birth' and about is not None and not plural:
        return f'{verb} born {about}'
    if event == 'birth':
        if lo == hi:
            return f'{verb} born in {hi}'
        return (f'{verb} born {lo} to {hi}' if plural
                else f'{verb} born between {lo} and {hi}')
    if event == 'baptism' and not plural:
        return f'{verb} baptised in {hi}'
    if lo is None:
        return f'{verb} born or baptised by {hi}'
    return f'{verb} born or baptised {lo} to {hi}'


def _birth_basis_clauses(basis: list[dict], sex: str, persons: dict) -> list[str]:
    """The relatives a birth suggestion rests on, in a family's words: ['her
    husband was born in 1840', 'her eldest child in 1871']. A clause drops
    'was born' when the one before it carries it. With two spouses each is
    named, so the line never reads 'her husband ... and her husband ...'."""
    poss = {'F': 'her', 'M': 'his'}.get(sex, 'their')
    subject = {'F': 'she', 'M': 'he'}.get(sex, 'they')
    order = {'spouse': 0, 'mother': 1, 'father': 1, 'parent': 1, 'child': 2,
             'siblings': 3, 'record': 4}
    spouses = sum(1 for b in basis if b['kind'] == 'spouse')

    def rel_sex(rid: str) -> str:
        return str(persons[rid].get('sex') or '').upper()

    clauses: list[str] = []
    prev_birth = False
    for b in sorted(basis, key=lambda b: order[b['kind']]):
        kind, lo, hi, event = b['kind'], b['year'], b['year_to'], b['event']
        if kind == 'record':
            clauses.append(f"{subject} {'is' if sex in ('F', 'M') else 'are'} "
                           f'in a record from {hi}')
            prev_birth = False
            continue
        plural = False
        if kind == 'siblings':
            if len(b['relative']) == 1:
                who = f"{poss} {({'M': 'brother', 'F': 'sister'}).get(rel_sex(b['relative'][0]), 'brother or sister')}"
            else:
                who, plural = f'{poss} brothers and sisters', True
        elif kind == 'spouse':
            noun = {'M': 'husband', 'F': 'wife'}.get(rel_sex(b['relative']), 'spouse')
            who = f'{poss} {noun}'
            if spouses > 1:
                who += f" {persons[b['relative']].get('name') or b['relative']}"
        elif kind == 'child':
            who = f'{poss} eldest child'
        else:
            who = f'{poss} {kind}'
        words = _birth_span_words(event, lo, hi, plural, b.get('about'))
        if prev_birth and event == 'birth' and not plural:
            words = words.replace('was born ', '', 1)
        clauses.append(f'{who} {words}')
        prev_birth = event == 'birth' and not plural
    return clauses


def _birth_suggestion_lines(conn, ctx: dict, pid_to_pos: dict, label) -> list[str]:
    """Bucket (d) of section 3b: people with no birth date at all, where
    relatives' accepted birth years point to a likely range, with the one
    command that notes it. A suggestion, not a source; never for someone who
    could be alive (see `_lib.suggest_birth_range`)."""
    found = []
    for pid in ctx['persons']:
        got = suggest_birth_range(ctx, conn, pid)
        if got:
            found.append(got)
    if not found:
        return []
    persons = ctx['persons']
    found.sort(key=lambda g: (g['person'] not in pid_to_pos,
                              pid_to_pos.get(g['person'], 0), g['hi'] - g['lo'],
                              persons[g['person']]['name'].lower(), g['person']))
    lines = [f'**Birth years the family suggests ({len(found)}):** people with no birth '
             'date, where relatives\' dates point to a likely range. A suggestion, not '
             'a source.']
    for g in found[:_LOOSE_SHOWN]:
        pid = g['person']
        sex = str(persons[pid].get('sex') or '').upper()
        subject = {'F': 'she was', 'M': 'he was'}.get(sex, 'they were')
        clauses = _birth_basis_clauses(g['basis'], sex, persons)
        reasons = (clauses[0] if len(clauses) == 1 else
                   ', '.join(clauses[:-1]) + (',' if len(clauses) > 2 else '')
                   + ' and ' + clauses[-1])
        lines.append(
            f'- {label(pid)}: {reasons}, so {subject} probably born between '
            f"{g['lo']} and {g['hi']}. To note that as a starting guess: "
            f'`fha person estimate {fmt_id_display(pid)} --birth {g["edtf"]}`')
    if len(found) > _LOOSE_SHOWN:
        lines.append(f'- … and {len(found) - _LOOSE_SHOWN} more')
    return lines


def _people_words(n: int) -> str:
    return '1 person' if n == 1 else f'{n} people'


def _shared_record_lines(graph, groups: list[set[str]], main: set[str],
                         accepted_count, label) -> list[str]:
    """Bucket (b), first half: the groups with no tie to the family that a
    record still joins to it (`_lib.connection_path`), each with the record
    that reaches the family. Groups come largest first, as
    `connected_groups` orders them; a chain that runs through other
    records first says how many steps it takes."""
    def name(pid: str) -> str:
        return graph.kin.people.get(pid, {}).get('name') or pid

    def step_words(step: dict, lead: str, single: bool) -> str:
        who = ('' if single and step['from'] == lead
               else f"{name(step['from'])} is ")
        return (f"{who}named with {name(step['to'])} in "
                f"{graph.sources[step['source']]['title']} "
                f"[{fmt_id_display(step['source'])}]")

    lines = [f'**Shares a record with the family ({_people_words(sum(map(len, groups)))}):** '
             'no tie is recorded, but a record names them, or someone named with them, '
             'with someone in the family.']
    for g in groups[:_LOOSE_SHOWN]:
        lead = max(sorted(g), key=accepted_count)
        found = connection_path(graph, g, main)
        first, last = found['path'][0], found['path'][-1]
        # A longer chain starts from the group's own record, so the line
        # never names only a record that does not name them.
        words = step_words(first, lead, len(g) == 1)
        if found['steps'] > 1:
            words += (f"; {step_words(last, lead, False)} "
                      f"({found['steps']} steps from the family)")
        who = label(lead) if len(g) == 1 else f'A group of {len(g)} around {label(lead)}'
        lines.append(f'- {who}: {words}')
    if len(groups) > _LOOSE_SHOWN:
        lines.append(f'- … and {len(groups) - _LOOSE_SHOWN} more')
    return lines


def _touches_nobody_lines(groups: list[set[str]], accepted_count, label) -> list[str]:
    """Bucket (b), second half: the groups no tie and no shared record joins
    to the family. Groups of two or more largest first, then the people on
    their own, most mentioned first."""
    multi = [g for g in groups if len(g) >= 2]
    singles = sorted((pid for g in groups if len(g) == 1 for pid in g),
                     key=lambda p: (-accepted_count(p), p))
    lines = [f'**Touches nobody in the family ({_people_words(sum(map(len, groups)))}):** '
             'no tie and no shared record joins them to it. A record naming more than '
             f'{CONNECTION_MAX_NAMED} people is not counted as shared.']
    for g in multi[:_LOOSE_SHOWN]:
        lead = max(sorted(g), key=accepted_count)
        lines.append(f'- A group of {len(g)} around {label(lead)} '
                     f'({accepted_count(lead)} accepted facts)')
    if len(multi) > _LOOSE_SHOWN:
        lines.append(f'- … and {len(multi) - _LOOSE_SHOWN} more groups')
    if singles:
        named = [p for p in singles if accepted_count(p)][:_LOOSE_SHOWN]
        text = f'- {_people_words(len(singles))} on their own'
        if named:
            text += ', most mentioned first: ' + ', '.join(
                f'{label(p)} ({accepted_count(p)} facts)' for p in named)
            if len(singles) > len(named):
                text += f', and {len(singles) - len(named)} more'
        lines.append(text)
    return lines


def _section_loose_ends(conn, direct_line: tuple, ctx: dict) -> list[str]:
    """Where each line of the tree stops, who is not tied to it, and which of
    those share a surname with it (TOOLING §15a, section 3b).

    Leads, never defects: computed fresh every run, counts plus the top few
    per bucket, nothing written (SPEC §17b - a gap a tool can compute is not
    written down as a question).
    """
    pid_to_pos, root_pid, root_position, root_problems = direct_line
    persons = ctx['persons']          # merged tombstones already left out
    people = set(persons)

    def label(pid: str) -> str:
        return f'{persons[pid]["name"]} [{fmt_id_display(pid)}]'

    def accepted_count(pid: str) -> int:
        return sum(1 for cid in ctx['person_claims'].get(pid, ())
                   if ctx['claims'].get(cid, {}).get('status') == 'accepted')

    lines: list[str] = []
    root_name = persons[root_pid]['name'] if root_pid in persons else None

    # (a) End of the line.
    if root_problems:
        for problem in root_problems:
            lines.append(f"({problem} The ends of the tree's lines are skipped until "
                         'it is fixed.)')
    elif root_name is None:
        lines.append('Set root_person in fha.yaml to see where each line of the tree ends.')
    elif len(pid_to_pos) <= 1:
        lines.append(f'No parents are recorded for {root_name} yet, so the tree has '
                     'no lines to follow.')
    else:
        parent_sexes = {pid: _genetic_parent_sexes(conn, pid)
                        for pid in pid_to_pos if pid in persons}
        ends = sorted(
            (pos, pid) for pid, pos in pid_to_pos.items()
            if pos > root_position and pid in persons
            and len(parent_sexes[pid]) < 2)
        pos_to_pid = {pos: pid for pid, pos in pid_to_pos.items()}
        if ends:
            lines.append(
                f'**End of the line ({len(ends)}):** the earliest ancestor on record on '
                'each line. These are where research can go back further.')
            for pos, pid in ends[:_LOOSE_SHOWN]:
                known = parent_sexes[pid]
                if not known:
                    gap = 'No parents recorded.'
                else:
                    pron = {'F': 'Her', 'M': 'His'}.get(
                        str(persons[pid].get('sex') or '').upper(), 'Their')
                    word = {'M': 'mother', 'F': 'father'}.get(known[0], 'other parent')
                    gap = f'{pron} {word} is not recorded yet.'
                path = f"{root_name}'s {ahnentafel_path_words(pos, root_position)}"
                if _path_is_guessed(pos, root_position, pos_to_pid, persons):
                    path = (f'probably {path} (someone on this line has no sex '
                            'recorded, so father or mother is a guess)')
                lines.append(
                    f'- {label(pid)}{_loose_birth_phrase(ctx, pid)}: number {pos}, '
                    f'{path}. {gap}')
            if len(ends) > _LOOSE_SHOWN:
                lines.append(f'- … and {len(ends) - _LOOSE_SHOWN} more')

    # (b) Not connected to the tree.
    components = connected_groups(conn, people)
    main: set[str] = set()
    if components:
        main = next((g for g in components if root_pid in g), components[0])
    unconnected = people - main
    main_words = (f"{root_name}'s family" if root_name and root_pid in main
                  else f'the largest connected family group ({_people_words(len(main))})')
    if unconnected:
        lines.append(
            f'**Not connected to the tree ({_people_words(len(unconnected))}):** no recorded tie '
            f'links them to {main_words}. After an import this is normal until the '
            'family ties are reviewed.')
        graph = connection_graph(conn)
        reached = next((g for g in connected_groups(conn, people, graph=graph)
                        if g & main), set())
        sharing = [g for g in components if g is not main and g <= reached]
        apart = [g for g in components if g is not main and not g <= reached]
        if sharing:
            lines.extend(_shared_record_lines(graph, sharing, main, accepted_count, label))
        if apart:
            lines.extend(_touches_nobody_lines(apart, accepted_count, label))
        waiting = _unconnected_waiting(conn, unconnected)
        if waiting:
            lines.append(
                f'- {waiting} of these {len(unconnected)} are named on family ties still '
                'waiting in the review queue (section 1). Reviewing those usually '
                'connects them.')
    elif people and root_name is not None:
        lines.append(f"Everyone is connected to {root_name}'s family.")

    # (c) Same surname, not connected.
    surname = {r[0]: str(r[1] or '').strip()
               for r in conn.execute('SELECT id, surname FROM persons') if r[0] in people}

    def surname_key(pid: str) -> str:
        return '' if is_placeholder_name(surname[pid]) else person_name_key(surname[pid])

    tree_keys = {surname_key(p) for p in main} - {''}
    by_key: dict[str, list[str]] = {}
    for pid in sorted(unconnected):
        key = surname_key(pid)
        if key in tree_keys:
            by_key.setdefault(key, []).append(pid)
    if by_key:
        ranked = sorted(by_key.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        lines.append(
            f'**Same surname, not connected ({len(ranked)} '
            f'surname{"s" if len(ranked) != 1 else ""}):** they share a surname with '
            'someone in the tree but have no recorded tie to it. Some may be family.')
        for key, pids in ranked[:_LOOSE_SHOWN]:
            spellings = [surname[p] for p in people if surname_key(p) == key]
            shown = max(sorted(set(spellings)), key=spellings.count)
            ordered = sorted(pids, key=lambda p: (-accepted_count(p), p))
            names = ', '.join(f'{label(p)}{_loose_birth_phrase(ctx, p)}'
                              for p in ordered[:_LOOSE_SHOWN])
            more = len(ordered) - _LOOSE_SHOWN
            plural = shown if shown.endswith('s') else f'{shown}s'
            lines.append(f'- {len(pids)} {plural}: {names}'
                         + (f', and {more} more' if more > 0 else ''))
        if len(ranked) > _LOOSE_SHOWN:
            lines.append(f'- … and {len(ranked) - _LOOSE_SHOWN} more surnames')

    # (d) Birth years the family suggests.
    lines.extend(_birth_suggestion_lines(conn, ctx, pid_to_pos, label))

    return lines or [
        'No loose ends: every line has parents recorded as far as it goes, and '
        'everyone is connected.']


# ── Section 7b: Promotion candidates ──────────────────────────────────────────

_PROMOTION_SHOWN = 5   # top few per bucket - a briefing, not a backlog dump
_PROMOTION_DEFAULT_THRESHOLD = 5   # fha.yaml promotion.claims_threshold default


def _direct_line_positions(
    conn, fha_config: dict,
) -> tuple[dict[str, int], str | None, int, list[str]]:
    """The numbered direct line, worked out once per report:
    `(pid -> Ahnentafel position, root p-id, root's position, problems)`.

    Sections 3b and 7b both follow the same line from `root_person`, so the
    walk happens once and each reads the result. The root is None when
    `root_person` is unset or matches no one; `problems` holds the plain
    sentence for a bad `root_generation` (each section adds its own ending),
    in which case the map is empty - a bad fha.yaml value never crashes a
    report, and is never silent either (#72).
    """
    root_person_raw = fha_config.get('root_person')
    if not root_person_raw:
        return {}, None, 1, []
    root_pid = normalize_id(str(root_person_raw))
    if not conn.execute('SELECT id FROM persons WHERE id=?', (root_pid,)).fetchone():
        return {}, None, 1, []
    try:
        root_generation = resolve_root_generation(fha_config)
    except FhaConfigError as e:
        return {}, root_pid, 1, [str(e)]
    root_position = root_generation_seed_position(root_generation)
    return (build_ahnentafel_map(conn, root_pid, root_position=root_position),
            root_pid, root_position, [])


def _stub_person_rows(conn) -> dict[str, dict]:
    """Every not-yet-curated person in the index: {P-id: {'name','pos'?}}.

    "Stub" here means what the promote machinery means: `tier` is not curated,
    OR the record still lives under people/stubs/ (a half promotion - tier
    flipped by hand but never filed). Merged tombstones are excluded: they
    resolve through merged_into and are never promoted.
    """
    out: dict[str, dict] = {}
    for r in conn.execute('SELECT id, name, tier, status, path FROM persons'):
        if str(r['status'] or '').lower() == 'merged':
            continue
        parts = (r['path'] or '').replace('\\', '/').split('/')
        in_stubs = len(parts) >= 3 and parts[0] == 'people' and parts[1].lower() == 'stubs'
        if str(r['tier'] or 'stub').lower() != 'curated' or in_stubs:
            out[r['id']] = {'name': r['name'] or fmt_id_display(r['id'])}
    return out


def _section_promotion_candidates(conn, fha_config: dict,
                                  direct_line: tuple | None = None) -> list[str]:
    """Stubs that have earned a real page - the report side of the promotion
    surface (`fha person promote` / `fha views brackets --fix-promote`).

    Two buckets, both stateless (computed live from the index, no snapshot):
      (a) the W119 set - direct-line ancestors (derived Ahnentafel position
          >= 2, via the shared `_lib.build_ahnentafel_map` over accepted
          relationship claims from `root_person`, exactly how brackets
          computes it - seeded at `root_person`'s fha.yaml `root_generation`
          position, #72) whose record is still a stub; closest generations
          first, each offering the promote verb;
      (b) any stub whose accepted-claim count has reached the threshold -
          the "Frank keeps turning up" signal that a person has earned
          curation regardless of line. The threshold reads from fha.yaml's
          `promotion:` block, key `claims_threshold`, DEFAULT 5:

              promotion:
                claims_threshold: 5

          A non-numeric value falls back to the default with a plain note.
          A non-direct claim-heavy stub is now offered the verb too (#80):
          `fha person promote <P-id> --into connections/` (SPEC §12.3), files
          them flat with no numbering - rather than the old dead-end note.

    Leads, never defects (§14a alarm-blindness): counts plus the top few,
    no flood, and nothing here writes or proposes an automatic write -
    promotion is always the human's explicit act.
    """
    # Shape-aware read: `promotion:` may legitimately be absent, a mapping
    # (the documented form), or - in a loosely hand-edited fha.yaml - a bare
    # scalar. A non-mapping must never crash the report; a numeric scalar is
    # leniently read as the threshold itself, anything else falls back with
    # the plain note below.
    promo = fha_config.get('promotion')
    if isinstance(promo, dict):
        raw_threshold = promo.get('claims_threshold', _PROMOTION_DEFAULT_THRESHOLD)
    elif promo is None:
        raw_threshold = _PROMOTION_DEFAULT_THRESHOLD
    else:
        raw_threshold = promo
    lines: list[str] = []
    try:
        threshold = int(raw_threshold)
    except (TypeError, ValueError):
        threshold = _PROMOTION_DEFAULT_THRESHOLD
        lines.append(
            f'(promotion.claims_threshold in fha.yaml is {raw_threshold!r}, not a '
            f'number - using the default {_PROMOTION_DEFAULT_THRESHOLD}.)')

    stubs = _stub_person_rows(conn)
    accepted_counts = {
        r['person_id']: r['n'] for r in conn.execute(
            "SELECT cp.person_id AS person_id, COUNT(DISTINCT c.id) AS n "
            "FROM claim_persons cp JOIN claims c ON c.id = cp.claim_id "
            "WHERE c.status = 'accepted' GROUP BY cp.person_id"
        )
    }

    # Bucket (a): direct-line stubs, closest generations first.
    if direct_line is None:
        direct_line = _direct_line_positions(conn, fha_config)
    pid_to_pos, _root_pid, _root_position, root_problems = direct_line
    for problem in root_problems:
        lines.append(f'({problem} Direct-line stub leads are skipped until it is fixed.)')
    direct = sorted(
        ((pid, pos) for pid, pos in pid_to_pos.items()
         if pos >= 2 and pid in stubs),
        key=lambda kv: kv[1])
    if direct:
        lines.append(
            f'**Direct-line ancestors still filed as stubs ({len(direct)}):** '
            'each has a place in the numbered folders waiting for them.')
        for pid, pos in direct[:_PROMOTION_SHOWN]:
            n = accepted_counts.get(pid, 0)
            claims_note = f', {n} accepted claim(s)' if n else ''
            lines.append(
                f'- {_person_label(conn, pid)} - Ahnentafel {pos}{claims_note} - '
                f'promote with `fha person promote {fmt_id_display(pid)}`')
        if len(direct) > _PROMOTION_SHOWN:
            lines.append(f'- … and {len(direct) - _PROMOTION_SHOWN} more '
                         '(`fha views brackets --fix-promote` previews the whole batch)')

    # Bucket (b): claim-heavy stubs beyond bucket (a).
    direct_pids = {pid for pid, _pos in direct}
    heavy = sorted(
        ((pid, n) for pid, n in accepted_counts.items()
         if n >= threshold and pid in stubs and pid not in direct_pids),
        key=lambda kv: (-kv[1], kv[0]))
    if heavy:
        lines.append(
            f'**Stubs that keep turning up ({len(heavy)} with {threshold}+ '
            'accepted claims):** no curated page yet, but the evidence is piling up.')
        for pid, n in heavy[:_PROMOTION_SHOWN]:
            # Direct-line stubs were routed to bucket (a) above, so everyone
            # here is off the line (or the line is underivable - no
            # root_person, in which case the command below still names the
            # right verb; `fha person promote` gives its own plain refusal
            # if root_person needs fixing first). #80: offer the verb.
            lines.append(f'- {_person_label(conn, pid)} has {n} accepted claims '
                         'and no curated profile - promote with '
                         f'`fha person promote {fmt_id_display(pid)} --into '
                         'connections/` (SPEC §12.3)')
        if len(heavy) > _PROMOTION_SHOWN:
            lines.append(f'- … and {len(heavy) - _PROMOTION_SHOWN} more')

    return lines or [
        'No promotion candidates - no direct-line ancestor is still a stub, '
        f'and no stub has {threshold} or more accepted claims.']


# ── Section 6c: Event candidates (TOOLING §3e) ────────────────────────────────

_EVENT_CANDIDATES_SHOWN = 10


def _event_candidate_rows(conn, archive_root: Path) -> list[dict]:
    """The candidates `_lib.event_candidates` finds, less the ones the owner
    set aside with `fha confirm event --dismiss`."""
    return event_candidates(conn, dismissed=load_not_events(archive_root))


def _section_event_candidates(conn, archive_root: Path) -> list[str]:
    """Weddings, funerals and reunions the records already point at, each
    offered as one event record with its story told once.

    A lead, never a defect: nothing is written until the owner runs the
    printed `fha confirm event` line with his own title and the people the
    event belongs to (those decide who may see it on a shared site, so the
    command never guesses them). The owner's private view, so living people
    are named."""
    try:
        rows = _event_candidate_rows(conn, archive_root)
    except Exception:   # noqa: BLE001 - a lead section must not take the report down
        rows = []
    if not rows:
        return ['No event candidates: no day where two sources name the same three '
                'people, and no event claim naming three or more, outside an event record.']
    launcher = fha_launcher()

    def source_title(sid: str) -> str:
        row = conn.execute('SELECT title FROM sources WHERE id = ?', (sid,)).fetchone()
        return (row[0] if row and row[0] else fmt_id_display(sid))

    lines = [f'**{len(rows)} happening(s) the records point at** - each could be one '
             'event record with its story told once:']
    for cand in rows[:_EVENT_CANDIDATES_SHOWN]:
        key = cand['key']
        people = ', '.join(_person_label(conn, p) for p in cand['people'][:6])
        if len(cand['people']) > 6:
            people += f' and {len(cand["people"]) - 6} more'
        sources = '; '.join(source_title(s) for s in cand['sources'][:4])
        if cand['basis'] == 'day':
            head = (f'{humanize_edtf(cand["date"])}: {len(cand["sources"])} sources '
                    f'({sources}) name {people}')
        else:
            when = f', {humanize_edtf(cand["date"])}' if cand['date'] else ''
            what = cand['subtype'] or 'event'
            head = f'{what} ({fmt_id_display(key)}{when}, in {sources}) names {people}'
        title = shell_quote(cand['value']) if cand['value'] else 'TITLE'
        kind = f' --kind {shell_quote(cand["subtype"])}' if cand['subtype'] else ' --kind KIND'
        lines.append(f'- {head}')
        lines.append(f'  make it one record: `{launcher} confirm event {key} --title {title}'
                     f'{kind} --subjects P-IDS|none` (whose event it is, or none for a '
                     'group event)')
        more = cand.get('other_groups') or 0
        if more:
            lines.append(f'  {more} other group(s) of people that day come next, once this '
                         'one has its record; setting the day aside sets them aside too')
        lines.append(f'  not one event: `{launcher} confirm event {key} --dismiss`')
    if len(rows) > _EVENT_CANDIDATES_SHOWN:
        lines.append(f'- … and {len(rows) - _EVENT_CANDIDATES_SHOWN} more')
    return lines


# ── Section 8: Possible connections (fha cooccur) ─────────────────────────────

def _section_possible_connections(archive_root: Path) -> list[str]:
    result = cooccur.run_cooccur(archive_root, threshold=2)
    if result['status'] != 'ok':
        return ['`fha cooccur` could not run - check .cache/index.sqlite.']

    lines: list[str] = []

    if result['migrated_legacy_dismissed']:
        # The one write `fha cooccur` (and so this report) can make on its
        # own (#48) - a housekeeping carry-forward of a human's earlier
        # decision, not a new one. Named here so a `today`-skill run never
        # narrates it as silent: the report promises no write without the
        # human seeing it, and this is the one exception that needs no
        # confirmation but still needs to be seen.
        lines.append(
            "_Moved this archive's earlier dismissed-pairs file from "
            '`.cache/cooccur_dismissed.json` to its durable home '
            '(`notes/cooccur_dismissed.json`) - a one-time housekeeping '
            'move, nothing to do on your end._'
        )

    pairs = result['person_pairs'][:10]
    if pairs:
        lines.append('**Person co-occurrence:**')
        for c in pairs:
            lines.append(
                f"- {c['name_a']} [{fmt_id_display(c['person_a'])}] <-> "
                f"{c['name_b']} [{fmt_id_display(c['person_b'])}] "
                f"- {c['source_count']} source(s)  [confirm] [dismiss]"
            )

    place_pairs = result['place_pairs'][:10]
    if place_pairs:
        lines.append('**Shared-place co-occurrence:**')
        for c in place_pairs:
            lines.append(
                f"- {c['name_a']} [{fmt_id_display(c['person_a'])}] <-> "
                f"{c['name_b']} [{fmt_id_display(c['person_b'])}] "
                f"@ {c['place_label']}  [confirm] [dismiss]"
            )

    org_groups = result['org_groups'][:10]
    if org_groups:
        lines.append('**Org/entity recurrence:**')
        for g in org_groups:
            lines.append(
                f"- {g['label']} [{g['category']}] - "
                f"{g['person_count']} people, {g['source_count']} sources"
            )

    return lines or ['No candidate connections found.']


# ── Rendering / orchestration ──────────────────────────────────────────────────

def _render_report(
    generated: str,
    bodies: dict[str, list[str]],
    section_filter: str | None,
    archive_notes: list[str] | None = None,
    place_escalation_lines: list[str] | None = None,
    place_escalation_matches: list[dict] | None = None,
    check_note: str = '',
    documents_note: str = '',
    put_right_note: str = '',
    closing_note: str = '',
) -> str:
    """Assemble the report markdown: title, archive notes (when any), sections.

    `check_note` says how old the kept check is (`last_check.describe`); empty
    when the check ran for this report. It stands first, on filtered runs too:
    it is what the rest is to be read by. `documents_note` says when the
    document folders were last looked through, when that was not for this
    report, or that the nightly job has not done it lately, and stands under it, then `put_right_note`: how many files the
    nightly job put right in the index, said once. `closing_note` is the last line: that the
    index has not been rebuilt in full for long (`index_rebuild_reminder`), or
    that the helper is on and does not get its work done (`helper.trouble`).

    `archive_notes` are the refresh's own warnings (build_index's
    malformed-coords messages, an orphaning `roots:` change, and a record
    folder the rebuild could not open) - things the refresh skipped over. The
    last of those is why they matter most: while a folder stays shut the index
    reads stale forever, and without the reason printed here the human would
    be sent round the `fha index` loop with nothing to fix. They render right
    under the title, before any section,
    because the report IS the session-start path: a warning that only exists
    on the discarded Result is invisible exactly where the human looks first
    (round-2 finding 16). They print on section-filtered runs too - narrowing
    the view should never hide that a line of the archive was skipped.

    `place_escalation_lines` (issue #79 point 2, `_place_text_escalations`)
    are §6b place-text clusters that crossed the oversight-scale threshold -
    already rendered by `_place_text_group_line` (the caller does this, not
    here, because that render needs `archive_root` for the registry-match
    check finding 1 added, and this function stays archive-agnostic) - shown
    at the same above-every-section position as `archive_notes` and for the
    same reason: a cluster this large is not one more candidate that can
    afford to lose the "what should I do this session" contest by sitting
    quietly at position 10 of 13. Also printed on section-filtered runs,
    matching `archive_notes`' own rule - and the full cluster is still
    listed at its normal spot in §6b below, so nothing here shrinks that
    section's own listing.

    `place_escalation_matches` is `run_report`'s parallel list of each of
    those same clusters' `_lib.match_place_text_to_registry` result (the
    exact dicts `_place_text_group_line` used to decide `--into` vs
    `--name` for its own bullet) - here purely to word the banner's HEADING
    accurately. Before this existed the heading unconditionally said "no
    place registered", even for a cluster whose bullet, right below it,
    was busy recommending `--into <existing L-id>` because the label DOES
    match something already registered - self-contradictory, and a human
    skimming only the bold heading would still walk away minting a
    duplicate (Codex review, PR #142 finding 1). Bucketed by tier: any
    cluster with a real `tier` already has a registered place waiting to be
    linked; a `tier: None` cluster with `ambiguous_ids` matches more than
    one registered place and needs a human pick, not a mint; only a
    `tier: None` cluster with no `ambiguous_ids` either is a genuine miss.
    All-miss keeps the original "no place registered" wording (still
    accurate there); all-registered says so instead; anything mixed - or
    `None` (an older/direct caller that has not looked matches up) - falls
    back to a phrasing that is true of every cluster in the list either way,
    "not yet linked to a place", rather than asserting a state some of the
    clusters do not share.

    When `section_filter` narrows the view to something other than
    `place-candidates`, §6b itself is omitted from what actually prints, so
    pointing the banner at "the Place candidates section below" would name
    content the human cannot see in this run (Codex review, PR #142
    finding 3) - the banner instead names the exact follow-up command,
    `fha report --section place-candidates`."""
    lines = [f'# fha report - {generated}', '']
    if check_note:
        lines += [check_note, '']
    if documents_note:
        lines += [documents_note, '']
    if put_right_note:
        lines += [put_right_note, '']
    if archive_notes:
        lines.append('**Archive notes from this refresh:**')
        lines.extend(f'- {note}' for note in archive_notes)
        lines.append('')
    if place_escalation_lines:
        if section_filter and section_filter != 'place-candidates':
            pointer = 'run `fha report --section place-candidates` to see every cluster'
        else:
            pointer = 'see the Place candidates section below for every cluster'
        matches = place_escalation_matches or []
        if matches and len(matches) == len(place_escalation_lines):
            registered = sum(1 for m in matches if m.get('tier'))
            ambiguous = sum(
                1 for m in matches if not m.get('tier') and m.get('ambiguous_ids'))
            genuine_miss = len(matches) - registered - ambiguous
            if registered == len(matches):
                state_phrase = 'already registered but not yet linked'
            elif ambiguous == len(matches):
                state_phrase = 'ambiguous - each matches multiple registered places'
            elif genuine_miss == len(matches):
                state_phrase = 'no place registered'
            else:
                state_phrase = 'not yet linked to a place'
        else:
            state_phrase = 'no place registered'
        lines.append(
            f'**{len(place_escalation_lines)} place-text cluster(s) past the '
            f'{_PLACE_ESCALATION_THRESHOLD}-claim oversight threshold, {state_phrase} '
            '- this is not a candidate to weigh, it is an oversight '
            f'to close ({pointer}):**'
        )
        lines.extend(f'- {line}' for line in place_escalation_lines)
        lines.extend(f'- {line}' for line in _place_bulk_lines(matches))
        lines.append('')
    for key, number, title in SECTIONS:
        if section_filter and key != section_filter:
            continue
        if key in _ONLY_WHEN_FILLED and not bodies.get(key) and not section_filter:
            continue
        lines.append(f'## {number}. {title}')
        lines.append('')
        lines.extend(bodies.get(key) or ['(none)' if key in _ONLY_WHEN_FILLED else '(no data)'])
        lines.append('')
    if closing_note:
        lines += ['---', '', closing_note]
    return '\n'.join(lines).rstrip() + '\n'


def run_report(
    archive_root: Path,
    fha_config: dict,
    full: bool = False,
    section: str | None = None,
    live: bool = False,
) -> Result:
    """
    Run the full refresh -> diff -> render -> persist pipeline.

    Returns a `Result` whose `data` carries the report as data and as text:
      - data['status']:   'ok' (kept for back-compat; subscriptable via Result).
      - data['markdown']: the text to print this run - only the requested
        section when `section` is given.
      - data['full_markdown']: the complete report (what the snapshot/cache hold).
      - data['sections']: the per-section structured bodies (key -> list[str]),
        so a consumer can read each section as data, not just parsed text.
        Also carries a `'place-escalations'` entry (same list[str] shape,
        the escalated clusters' own rendered lines) alongside the numbered
        sections - it is not one of `SECTIONS`/`_SECTION_KEYS`, so it is
        never itself a `--section` filter target or its own `## N.` heading;
        it exists here purely so a consumer reading `data['sections']` sees
        the same escalation the markdown banner shows.
      - data['place_escalations']: the escalated clusters as raw structured
        dicts (`label`, `claim_count`, `claim_ids`, `date_min`, `date_max` -
        `_place_text_escalations`' own return shape, never re-derived), so a
        workbench or other headless consumer can tell a 20-claim oversight
        escalation apart from an ordinary §6b candidate without reparsing
        Markdown (Codex review, PR #142 finding 4 - previously this state
        only ever reached `_render_report`'s Markdown output).
      - data['last_check']: when the whole check behind this report ended and
        whether it ran now (`last_check.LastCheck.as_dict`).
      - data['possible_duplicates']: §4b's pairs as raw dicts (`person_a`,
        `person_b`, `name_a`, `name_b`, `points`, `strength`, `reasons`:
        `_lib.possible_duplicate_people`'s own shape), for a headless consumer.
    The persisted snapshot and `.cache/report_{date}.md` always hold the complete
    report - `--section` narrows what's printed this run, not what's recorded -
    and both written files are listed in `result.changed`.  `result.exit_code`
    follows the check's findings shown here (0/1/2), and is never 0 when some
    were left out or a record changed since is not checked yet; the index rebuild's own warnings surface as the markdown's archive-notes block and as `result.messages`,
    never in the exit code.  `result['markdown']` etc. work because
    Result exposes dict-style read access into `data` (_lib.py).

    Raises ValueError for an unknown `section` name.
    """
    if section is not None and section not in _SECTION_KEYS:
        raise ValueError(
            f'unknown --section {section!r}; choose one of: ' + ', '.join(sorted(_SECTION_KEYS))
        )

    # Refresh sequence (TOOLING §15a steps 1-3) - always incremental for
    # photos/index regardless of report's own --full (which only controls
    # whether the snapshot diff baseline is used, not how fresh the caches are).
    #
    # The index refresh runs *before* photoindex.run_scan: run_scan derives
    # its face-tag/name-variant photo-person matches from the current
    # .cache/index.sqlite (via _load_face_tag_index), so scanning against the
    # not-yet-rebuilt index would use a stale person/face-tag snapshot for
    # this cycle. Rebuilding first means run_scan always sees this session's
    # fresh data. photoindex.py's own staleness handling (_index_is_fresh)
    # already tolerates an index that lags behind - it just preserves
    # existing weak matches rather than failing - so this ordering is safe
    # either way; it's strictly an improvement.
    #
    # The build's Result is kept, not discarded: its messages (malformed
    # place coords a hand-edit produced) would otherwise be invisible on
    # this session-start path - `fha report` is the one place the human
    # reliably looks (round-2 finding 16). Each message text already names
    # the file, the bad line, and the fix.
    #
    # `refresh_index` re-reads only the records changed since the index last
    # read them, and rebuilds everything when only that can be trusted or
    # when a rebuild would print a warning, so the index and the notes are
    # the ones a full rebuild gives (a rebuild took minutes on a big archive).
    # The document folders are left alone while the nightly job has looked
    # through them lately; `live` looks now.
    index_result = index.refresh_index(archive_root, fha_config, look=live)
    documents_seen = index_result.data.get('documents_seen')
    archive_notes = [m.text for m in index_result.messages]
    away = index_result.data.get('away')
    if away:
        archive_notes.append(index.away_text(archive_root, fha_config, away))
    # Records a quick update left for a full rebuild (#699): the answers
    # below may be out of date for them, so the report says so first.
    pending_note = index_pending_note(archive_root)
    if pending_note:
        archive_notes.insert(0, pending_note)
    photo_scan_error: str | None = None
    photo_scan_notes: list[str] = []
    try:
        scan = photoindex.run_scan(archive_root, fha_config, full=False)
        photo_scan_notes = _photo_scan_notes(scan.data or {})
    except (RuntimeError, OSError) as e:
        # `fha report` is the session-start feed across many sections
        # (0-5b/7/8); a photo-scan failure (e.g. exiftool missing or
        # erroring) must not take the whole report down. Section 6 reports
        # the failure instead of silently looking clean.
        photo_scan_error = str(e)
    # What the last whole check found, or a check run now: when he asks for one
    # (`live`), when none is kept, and when one takes only seconds.
    check = None if live else last_check.kept_for_today(archive_root)
    if check is None:
        _findings, _registry, check = lint.whole_check(archive_root, fha_config)

    conn = open_index_db(
        archive_root,
        (
            'persons', 'sources', 'claims', 'claim_persons', 'claim_links',
            'relationships', 'hypotheses', 'person_files', 'search_log',
            'places', 'person_variants', 'aliases', 'source_people', 'source_places',
            'event_claims',
        ),
    )
    if conn is None:
        raise RuntimeError('index could not be opened after refresh')

    try:
        prev = {} if full else _load_snapshot(archive_root)
        current = _build_snapshot(conn, archive_root, [*check.findings, *check.left_out])
        not_checked = (' Records changed since the last whole check are not checked yet.'
                       if check.changed else '')
        # One read of every person and claim, shared by §3b and §4b: on a big
        # imported tree it is the slow part, so the briefing does it once.
        ctx = completeness_context(conn)
        duplicates = possible_duplicate_people(
            conn, ctx, set(load_not_same_person(archive_root)))

        # Whether the photo catalog is current, asked once for the place
        # candidates and the photo triage: finding out walks every photo.
        photo_status = photoindex_status(archive_root, fha_config)[0]
        # One `places.run_candidates()` fetch, shared by §6b's own listing
        # and the oversight-threshold escalation below it never re-derives
        # (Codex review, PR #142 finding 2 - two independent fetches used to
        # run the whole GPS photo-cluster pass, and any stale-photo-index
        # warning, twice per report).
        place_candidates, place_candidates_error = _fetch_place_candidates(
            archive_root, fha_config, photo_status)
        # One `places/places.yaml` read, shared by every place-text cluster
        # line this report renders - §6b's own listing (every unlinked
        # cluster) and the escalation banner below it (the oversized ones) -
        # instead of each cluster's `match_place_text_to_registry` call
        # re-reading and re-parsing the same file from disk on its own
        # (issue #166 finding 2, same "one fetch, shared" discipline as
        # `_fetch_place_candidates` above it - Codex review, PR #142 finding
        # 2 - applied to the registry read this section also repeated once
        # per cluster).
        places_registry = read_places_registry(archive_root)
        places_prepared = prepare_place_registry(places_registry[0])

        # One walk of the direct line, read by §3b and §7b.
        direct_line = _direct_line_positions(conn, fha_config)

        bodies = {
            'discoveries': _section_discoveries(conn, prev, current, not_checked),
            'on-this-day': _section_on_this_day(conn, datetime.date.today()),
            'review-queue': _section_review_queue(conn),
            'second-look': _section_second_look(conn),
            'needs-details': _section_needs_details(conn, archive_root),
            'new-since-last': _section_new_since_last(prev, current),
            'vitals-gaps': _section_vitals_gaps(check),
            'loose-ends': _section_loose_ends(conn, direct_line, ctx),
            'contradictions': _section_contradictions(check),
            'possible-duplicates': _section_possible_duplicates(duplicates),
            'search-log': _section_search_log(conn, current, not_checked),
            'answerable-questions': _section_answerable_questions(conn, archive_root),
            'records-to-get': _section_records_to_get(conn, archive_root),
            'questions-to-ask': _section_questions_to_ask(conn, archive_root),
            'photo-triage': _section_photo_triage(
                archive_root, fha_config, photo_scan_error, photo_scan_notes, photo_status),
            'place-candidates': _section_place_candidates(
                archive_root, place_candidates, place_candidates_error, places_registry,
                places_prepared),
            'event-candidates': _section_event_candidates(conn, archive_root),
            'hypotheses': _section_hypotheses(conn, archive_root, direct_line),
            'promotion-candidates': _section_promotion_candidates(
                conn, fha_config, direct_line),
            'possible-connections': _section_possible_connections(archive_root),
        }

        place_escalations = _place_text_escalations(place_candidates)
        # Looked up once per escalated cluster (against `places_registry`,
        # read once above rather than per cluster - issue #166 finding 2)
        # and reused for both the rendered bullet (`_place_text_group_line`,
        # passed in below instead of letting it repeat this same lookup) and
        # the banner's own wording just below - the banner needs to know
        # whether ANY escalated cluster already matches a registered place
        # so it never again claims "no place registered" for one that does
        # (Codex review, PR #142 finding 1).
        place_escalation_matches = [
            match_place_text_to_registry(archive_root, g['label'], registry=places_registry,
                                         prepared=places_prepared)
            for g in place_escalations
        ]
        place_escalation_lines = [
            _place_text_group_line(archive_root, g, match=m)
            for g, m in zip(place_escalations, place_escalation_matches)
        ]
        # Not one of SECTIONS/_SECTION_KEYS (never a `--section` filter target
        # or its own `## N.` heading) - present purely so `data['sections']`
        # exposes the same escalation a headless consumer can already read as
        # raw dicts off `data['place_escalations']` below (Codex review,
        # PR #142 finding 4).
        bodies['place-escalations'] = place_escalation_lines or [
            'No place-text clusters past the oversight threshold.']

        generated = datetime.date.today().isoformat()
        check_note = '' if check.live else last_check.describe(check)
        documents_note = '' if documents_seen is None else (
            'Transcripts and attached files were last looked through '
            f'{last_check.when_text(documents_seen)}. To look again now: `fha report --live`.')
        # The daily look has stopped, or something stands in its way: without
        # this line nobody would know why the mornings are slow again.
        old_look = None if live or documents_seen else index.last_finished_look(archive_root)
        if old_look:
            documents_note = (
                'The daily look through the document folders last finished '
                f'{last_check.when_text(old_look)}, so this report looked through them itself, '
                'which takes longer. `fha helper` says whether the helper runs. '
                '`fha index --catch-up` finishes the look now, or names what stands in its way.')
        import helper
        closing_note = '\n\n'.join(filter(None, (index_rebuild_reminder(archive_root),
                                                 helper.trouble(archive_root))))
        put_right = index_rounds(archive_root).get('put_right', 0)
        put_right_note = index_put_right_text(put_right) if put_right else ''
        full_md = _render_report(generated, bodies, section_filter=None,
                                 check_note=check_note, documents_note=documents_note,
                                 put_right_note=put_right_note, closing_note=closing_note,
                                 archive_notes=archive_notes,
                                 place_escalation_lines=place_escalation_lines,
                                 place_escalation_matches=place_escalation_matches)
        printed_md = full_md if not section else _render_report(
            generated, bodies, section_filter=section, check_note=check_note,
            documents_note=documents_note, put_right_note=put_right_note,
            closing_note=closing_note,
            archive_notes=archive_notes,
            place_escalation_lines=place_escalation_lines,
            place_escalation_matches=place_escalation_matches)

        cache_dir = archive_root / '.cache'
        cache_dir.mkdir(parents=True, exist_ok=True)
        report_path = cache_dir / f'report_{generated}.md'
        report_path.write_text(full_md, encoding='utf-8')
        _write_snapshot(archive_root, current)
        if put_right:
            note_index_rounds(archive_root, put_right=0)
        snapshot_path = cache_dir / 'last_report.json'
    finally:
        conn.close()

    # Map the check's findings onto the tool suite's shared 0/1/2 exit-code
    # contract (TOOLING §1) instead of always reporting clean - an E-level
    # finding (duplicate IDs, malformed records, etc.) must surface as exit 2,
    # a W-level-only run as exit 1, same as `fha lint` itself would report.
    # The index rebuild's warnings (the archive-notes block) deliberately do
    # NOT move this code: report's documented exit contract is the lint
    # verdict, and its consumers (the `today` skill) read it as such - the
    # notes are printed, not exit-changing. Running `fha index` directly
    # still exits 1 on them, per §1's warnings contract.
    if any(f.severity == 'E' for f in check.findings):
        exit_code = EXIT_ERRORS
    # What is left out may still be wrong, and so may a record changed since,
    # so neither is a clean bill.
    elif check.left_out or check.changed or any(f.severity == 'W' for f in check.findings):
        exit_code = EXIT_WARNINGS
    else:
        exit_code = EXIT_CLEAN

    return Result(
        ok=(exit_code != EXIT_ERRORS),
        exit_code=exit_code,
        data={
            'status': 'ok',
            'markdown': printed_md,
            'full_markdown': full_md,
            'sections': bodies,
            'place_escalations': place_escalations,
            'possible_duplicates': duplicates['pairs'],
            'last_check': check.as_dict(),
        },
        # The index warnings also ride as structured messages for headless
        # consumers; the markdown embeds the same texts as the archive-notes
        # block, so a front door should render one surface or the other.
        messages=list(index_result.messages),
        changed=[str(report_path), str(snapshot_path)],
    )


# ── CLI ───────────────────────────────────────────────────────────────────────

# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Your session briefing: what's new and what to work on next.

  fha report                    The research feed (discoveries first, chores next)
  fha report --full             Everything, not just the highlights
  fha report --section NAME     Just one section
  fha report --live             Check every record and look through the document
                                folders now, however long it takes
  fha report --section questions-to-ask
                                Before a call or visit: your open questions,
                                by who to ask (their ask: line), high first

Refreshes the index and compares against last session. When checking every
record takes long, it shows what the last whole check (fha lint) found and says
when that was. Usually you'll hear this narrated by asking "what should I work
on?"."""


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'report',
        help='Generate the session research report (refresh, diff, render)',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')
    p.add_argument('--full', action='store_true', help='Ignore the snapshot baseline (everything looks new)')
    p.add_argument(
        '--section', metavar='NAME', choices=sorted(_SECTION_KEYS),
        help='Print only this section (still refreshes and records the full snapshot)',
    )
    p.add_argument('--live', action='store_true',
                   help='Check every record, and look through the document folders, now instead of '
                        'showing what the last whole check found')
    add_no_wait_argument(p)
    p.set_defaults(func=_cmd_report)


@heavy_command('fha report')
def _cmd_report(args: argparse.Namespace) -> int:
    # resolve_root_arg carries the archive guard: a typo'd --root used to
    # mint a .cache and print a healthy-empty report with exit 0 (round-2
    # finding 10). Refusal fires before the refresh writes anything.
    archive_root = resolve_root_arg(args, command='fha report')
    if archive_root is None:
        return EXIT_FAILURE

    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    try:
        result = run_report(
            archive_root, fha_config,
            full=getattr(args, 'full', False),
            section=getattr(args, 'section', None),
            live=getattr(args, 'live', False),
        )
    except (ValueError, RuntimeError) as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE

    print(result['markdown'])
    return result.exit_code


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha report',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--root', metavar='PATH')
    parser.add_argument('--full', action='store_true')
    parser.add_argument('--section', metavar='NAME', choices=sorted(_SECTION_KEYS))
    parser.add_argument('--live', action='store_true')
    add_no_wait_argument(parser)
    args = parser.parse_args(argv)
    return _cmd_report(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
