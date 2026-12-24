#!/usr/bin/env python3
"""
compare.py - fha compare: every record about one fact, side by side; or two
people, side by side.

  fha compare <p-id | "Full Name"> [--fact birth|death|marriage|parents|name|residence|<claim type>]
              [--accepted-only] [--include-rejected] [--json] [--root PATH]
  fha compare <p-id | "Full Name"> <p-id | "Full Name"> [the same options, less --fact]

When two records give a person two different birth years, the researcher
needs one table that puts them next to each other: what each says, when it was
written down, who told it, whether that person was there, and which of the
records are really copies of one another (TOOLING §7d). Without `--fact` it
lists the facts of that person whose records disagree, so he can pick one.

With two people it answers "is this the same Thomas?": names, dates, places,
relatives and shared records in two columns, what cannot both be true of one
person first. It never says which it is; that ruling is his.

A pure read over `.cache/index.sqlite` plus the frontmatter of the few sources
it shows; nothing is written (SPEC §17b: what a tool can compute is never
stored). Which claims belong to a person's own fact is `_lib.vital_subjects`,
so a son's birth never lands on his mother.

CODE MAP
--------
  _fact_claims        - the claims that are about this person's fact
  _rows               - claims -> numbered rows with every field the table shows
  _same_origin        - which rows are one origin (one source, copies of one record,
                        one record on two sites, someone's tree)
  _disagree           - do two rows' dates or places rule each other out
                        (_lib.same_fact_records_disagree, shared with the timeline and lint W174)
  _find_person        - the person an ID or a full name means, through a merge
  run_compare         - engine for one person: returns a Result
  _Pair, run_compare_pair - engine for two people (its own map heads that section)
  _cmd_compare        - render a Result as text or --json -> exit code
  _print_pair         - the two columns
  register / _run_compare / _standalone_main - CLI wiring
"""

from __future__ import annotations

import argparse
import difflib
import itertools
import json
import re
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    CLAIM_ROLE_SEP,
    EXIT_CLEAN,
    EXIT_ERRORS,
    EXIT_FAILURE,
    EXIT_WARNINGS,
    MARRIAGE_MIN_AGE,
    PLACES_AGREE,
    PLACES_DISAGREE,
    PLAUSIBLE_MAX_FATHER_AGE,
    PLAUSIBLE_MAX_LIFESPAN_YEARS,
    PLAUSIBLE_MAX_MOTHER_AGE,
    PLAUSIBLE_MIN_PARENT_AGE,
    FhaConfigError,
    Result,
    claim_about_fact,
    claim_dates_rule_out,
    claim_place_shown,
    claim_role_pairs,
    clean_role_word,
    completeness_context,
    configure_utf8_stdout,
    dates_are_two_events,
    edtf_bounds,
    fha_launcher,
    fmt_id_display,
    humanize_edtf,
    id_type_of,
    index_merge_survivors,
    is_genetic_parent_subtype,
    is_placeholder_name,
    is_valid_edtf,
    is_valid_id,
    joined_life_problems,
    load_fha_yaml,
    load_not_same_person,
    name_words,
    normalize_id,
    open_index_db,
    parentage_parties,
    person_alias_mirror,
    person_name_key,
    person_name_refusal,
    person_vital_window,
    persons_named,
    read_record,
    record_collection_group,
    record_collection_index,
    relationship_claim_parties,
    resolve_root_arg,
    role_meaning,
    fact_rules_out,
    PlaceReader,
    SURNAME_PARTICLES,
    same_record_subject,
    source_copy_groups,
    site_data_reader,
    source_record_subjects,
    source_dates_agree,
    source_site_collection,
    spouse_parties,
    strip_generational_suffix,
    # The possible-duplicate list's own tests and the family tree's own words,
    # so two people are told apart the same way everywhere.
    _as_written_word,
    _claim_year,
    _counted_claims,
    _duplicate_claim_dicts,
    _duplicate_name_forms,
    _duplicate_name_match,
    _EXACT_DATE_RE,
    _kin_lineal,
    _name_form,
    _own_vital_claims,
    _person_other_names,
    _POWER_TIE_OTHER_ROLE,
    _PROFILE_SITES,
    _vital_relation,
)

configure_utf8_stdout()

_REQUIRED_TABLES = ('persons', 'claims', 'claim_persons', 'claim_links', 'sources',
                    'source_people', 'aliases')

# --fact word -> the claim types it gathers.
_FACT_TYPES = {
    'birth': ('birth', 'baptism'),
    'death': ('death', 'burial'),
    'marriage': ('marriage',),
    'parents': ('relationship', 'birth', 'baptism'),
    'name': ('name',),
}
# The facts offered when none is named, in reading order.
_FACT_ORDER = ('birth', 'death', 'marriage', 'parents', 'name', 'residence')
_FACT_LABEL = {'birth': 'Birth', 'death': 'Death', 'marriage': 'Marriage',
               'parents': 'Parents', 'name': 'Name', 'residence': 'Residence'}

_INFORMATION_TEXT = {'primary': 'firsthand', 'secondary': 'secondhand'}
_EVIDENCE_TEXT = {'direct': 'It says it outright', 'indirect': 'It implies it',
                  'negative': 'It is a conclusion from absence'}
_ONE_ANSWER = ('birth', 'death', 'marriage')
_DEFAULT_STATUSES = ('accepted', 'suggested', 'disputed')
_UNDATED = ('0001-01-01', '9999-12-31')


def _year(iso: str | None) -> int | None:
    m = re.match(r'^(\d{4})', str(iso or ''))
    return int(m.group(1)) if m else None


def _dated(date_min, date_max) -> bool:
    return bool(date_min) and bool(date_max) and (date_min, date_max) != _UNDATED


def _closed(date_min, date_max) -> bool:
    """Both ends are real dates: neither is the index's open-ended stand-in."""
    return (bool(date_min) and bool(date_max)
            and date_min != _UNDATED[0] and date_max != _UNDATED[1])


def _fact_of_type(claim_type: str) -> str:
    for fact in ('birth', 'death', 'marriage', 'name'):
        if claim_type in _FACT_TYPES[fact]:
            return fact
    return claim_type


def _claim_people(conn, claim_id: str) -> list[tuple[str, str | None]]:
    rows = conn.execute(
        'SELECT person_id, role FROM claim_persons WHERE claim_id=? ORDER BY position',
        (claim_id,)).fetchall()
    return claim_role_pairs([(r[0], r[1]) for r in rows])


def _fact_claims(conn, pid: str, fact: str, statuses: tuple[str, ...]) -> list[dict]:
    types = _FACT_TYPES.get(fact, (fact,))
    marks = ','.join('?' * len(types))
    smarks = ','.join('?' * len(statuses))
    rows = conn.execute(
        f'SELECT c.* FROM claims c JOIN claim_persons cp ON cp.claim_id=c.id '
        f'WHERE cp.person_id=? AND c.type IN ({marks}) AND c.status IN ({smarks}) '
        f'GROUP BY c.id', (pid, *types, *statuses)).fetchall()
    out = []
    for r in rows:
        if claim_about_fact(pid, fact, r['type'], _claim_people(conn, r['id'])):
            out.append(dict(r))
    out.sort(key=lambda c: (c['date_min'] or '9999', c['source_id'], c['id']))
    return out


def _available_facts(conn, pid: str, statuses: tuple[str, ...]) -> list[str]:
    """Every fact this person has records for: the usual ones in reading order,
    then any other claim type they appear in (occupation, immigration, ...)."""
    smarks = ','.join('?' * len(statuses))
    types = [r[0] for r in conn.execute(
        f'SELECT DISTINCT c.type FROM claims c JOIN claim_persons cp ON cp.claim_id=c.id '
        f'WHERE cp.person_id=? AND c.status IN ({smarks}) ORDER BY c.type', (pid, *statuses))]
    candidates = list(_FACT_ORDER)
    for t in types:
        f = _fact_of_type(t)
        if f not in candidates:
            candidates.append(f)
    return [k for k in candidates if _fact_claims(conn, pid, k, statuses)]


def _recorded_after(src: dict, claim: dict) -> dict | None:
    """Years between the event and the record of it, as a range; None when
    either has no date."""
    # An open end ("before 1840", "after 1880") has no year to subtract.
    if not (_closed(src.get('date_min'), src.get('date_max'))
            and _closed(claim.get('date_min'), claim.get('date_max'))):
        return None
    s0, s1 = _year(src['date_min']), _year(src['date_max'])
    c0, c1 = _year(claim['date_min']), _year(claim['date_max'])
    if None in (s0, s1, c0, c1):
        return None
    return {'min': s0 - c1, 'max': s1 - c0}


def _after_text(span: dict | None) -> str:
    if span is None:
        return 'undated'
    mid = round((span['min'] + span['max']) / 2)
    if -1 <= mid <= 1:
        return 'at the time'
    return f'about {mid} years after' if mid > 0 else f'about {-mid} years before'


def _record_meta(archive_root: Path, row: dict) -> dict:
    try:
        return read_record(archive_root / row['path']).get('meta') or {}
    except Exception:  # an unreadable record just means no extra facts
        return {}


# "Oak Tree Cemetery" is a place, not a family tree: only a tree phrase counts.
_TREE_TITLE = re.compile(
    r'\b(?:family|ancestry|ancestor|descendant|pedigree|online|public|member|ancestral)\s+trees?\b'
    r'|\btrees?\s+(?:of|for)\b|\bpedigree\b', re.I)


def _is_someones_tree(meta: dict, title: str) -> bool:
    if str(meta.get('subtype') or '').lower() == 'gedcom':
        return True
    return (str(meta.get('source_type') or '').lower() == 'website'
            and bool(_TREE_TITLE.search(title)))


def _same_origin(rows: list[dict], sources: dict[str, dict], metas: dict[str, dict],
                 conn, archive_root: Path, fha_config: dict) -> None:
    """Fill `same_origin_as` (row numbers) and `origin_notes` on every row."""
    groups: list[tuple[str, set[int]]] = []
    by_source: dict[str, list[int]] = {}
    for r in rows:
        by_source.setdefault(r['source_id'], []).append(r['n'])
    for sid, ns in by_source.items():
        if len(ns) > 1:
            groups.append(('one source', set(ns)))
    # Copies of one record held in two offices, joined by `copy_of:` (SPEC
    # Appendix A.6): one informant, one day's words, one piece of evidence.
    copies: dict[str, set[int]] = {}
    groups_of = source_copy_groups(conn)
    for sid, ns in by_source.items():
        if sid in groups_of:
            copies.setdefault(groups_of[sid], set()).update(ns)
    for key in sorted(copies):
        members = copies[key]
        if len({rows[n - 1]['source_id'] for n in members}) > 1:
            groups.append(('copies of one record', members))
    trees = {r['n'] for r in rows if _is_someones_tree(metas[r['source_id']], sources[r['source_id']]['title'])}
    if len(trees) > 1:
        groups.append(("someone's tree", trees))
    # One record saved from two sites: W162's rule, on the sources shown here.
    index = record_collection_index()
    if index and len(by_source) > 1:
        info = {}
        for sid in by_source:
            meta = metas[sid]
            read = site_data_reader(archive_root, fha_config)
            sc = source_site_collection(meta, read)
            group = sc and record_collection_group(sc[0], sc[1], index)
            subjects = source_record_subjects(meta, read) if group else set()
            if subjects:
                people = {p[0] for p in conn.execute(
                    'SELECT person_id FROM source_people WHERE source_id=?', (sid,))}
                info[sid] = (sc, group, subjects, people, str(sources[sid].get('date_edtf') or ''))
        sids = sorted(info)
        for i, a in enumerate(sids):
            for b in sids[i + 1:]:
                ia, ib = info[a], info[b]
                if (ia[0][0] != ib[0][0] and ia[1][0] == ib[1][0]
                        and same_record_subject(ia[2], ib[2]) and (ia[3] & ib[3])
                        and source_dates_agree(ia[4], ib[4], ia[1][2])):
                    groups.append(('one record saved from two sites',
                                   set(by_source[a]) | set(by_source[b])))
    for r in rows:
        r['same_origin_as'] = []
        r['origin_notes'] = []
    for note, members in groups:
        for n in members:
            row = rows[n - 1]
            row['same_origin_as'] = sorted(set(row['same_origin_as']) | (members - {n}))
            if note not in row['origin_notes']:
                row['origin_notes'].append(note)


def _rows(conn, claims: list[dict], pid: str, archive_root: Path, fha_config: dict) -> list[dict]:
    sources = {}
    for c in claims:
        if c['source_id'] not in sources:
            s = conn.execute('SELECT * FROM sources WHERE id=?', (c['source_id'],)).fetchone()
            sources[c['source_id']] = dict(s) if s else {'id': c['source_id'], 'title': c['source_id'], 'path': ''}
    metas = {sid: _record_meta(archive_root, s) if s.get('path') else {} for sid, s in sources.items()}
    # Which wedding a record is of: the couple, not everyone named on it, so a
    # record that also names a witness is still the same wedding.
    people_of = {c['id']: frozenset(spouse_parties(_claim_people(conn, c['id']))) for c in claims}
    number = {c['id']: i + 1 for i, c in enumerate(claims)}
    rows = []
    for i, c in enumerate(claims):
        s = sources[c['source_id']]
        informants = []
        for p, role in conn.execute(
                'SELECT cp.person_id, cp.role FROM claim_persons cp WHERE cp.claim_id=? '
                'ORDER BY cp.position', (c['id'],)):
            if 'informant' in {role_meaning(r) for r in str(role or '').split(CLAIM_ROLE_SEP)}:
                name = conn.execute('SELECT name FROM persons WHERE id=?', (p,)).fetchone()
                informants.append(name[0] if name and name[0] else fmt_id_display(p))
        links = [{'rel': rel, 'target': tgt, 'row': number.get(tgt)}
                 for rel, tgt in conn.execute(
                     'SELECT rel, target_id FROM claim_links WHERE claim_id=? '
                     "AND rel IN ('corroborates','contradicts') ORDER BY rel, target_id", (c['id'],))]
        reviewed = bool(str(c.get('reviewed') or '').strip())
        rows.append({
            'n': i + 1,
            'claim_id': c['id'],
            'type': c['type'],
            'value': c['value'],
            'date_edtf': c['date_edtf'],
            'place_text': c['place_text'],
            'place_id': c['place_id'],
            'source_id': c['source_id'],
            'source_title': s['title'],
            'source_type': s.get('source_type'),
            'source_class': s.get('source_class'),
            'source_date': s.get('date_edtf'),
            'repository': s.get('repository'),
            'path': s.get('path', '').replace('\\', '/'),
            'recorded_after_years': _recorded_after(s, c),
            'informants': informants,
            'information': c['information'],
            'evidence': c['evidence'],
            'status': c['status'],
            'reviewed': c['reviewed'],
            'parked': c['status'] == 'suggested' and reviewed,
            'confidence': c['confidence'],
            'links': links,
            'anchor': c['anchor'],
            '_couple': people_of[c['id']],
            '_date_min': c['date_min'], '_date_max': c['date_max'],
        })
    _same_origin(rows, sources, metas, conn, archive_root, fha_config)
    return rows


def _disagree(rows: list[dict], conn) -> bool:
    """Two rows that rule each other out, by the shared same-fact rule
    (`_lib.same_fact_records_disagree`: same type, same couple for a
    marriage, dates that cannot overlap or places that differ). Places the
    words cannot tell apart are not a disagreement, and a written place is
    read as the fuller one another row gives (`_lib.fact_rules_out`, which
    the person's page asks too)."""
    facts = [{'type': r['type'], 'couple': r['_couple'], 'date_min': r['_date_min'],
              'date_max': r['_date_max'], 'place_id': r['place_id'],
              'place_text': r['place_text']} for r in rows]
    rules_out = fact_rules_out(conn, facts, PlaceReader(conn))
    return any(rules_out(a, b) for i, a in enumerate(facts) for b in facts[i + 1:])


def _waiting_text(name: str, pid: str, fact: str | None = None) -> str:
    """--accepted-only found nothing, but there are records still suggested or
    disputed: say so, rather than telling him there is no evidence at all."""
    what = f'{fact} records' if fact else 'records'
    return (f'None of the {what} about {name} {fmt_id_display(pid)} is accepted; '
            'they are still suggested or disputed. Leave out --accepted-only to see them.')


def _public(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in r.items() if not k.startswith('_')} for r in rows]


def _not_a_person(typed: str) -> Result | None:
    """The refusal for the ID of something else (a source, a claim), or None."""
    pid = normalize_id(typed)
    if not is_valid_id(pid) or id_type_of(pid) == 'P':
        return None
    r = Result(ok=False, exit_code=EXIT_ERRORS, data={'error': 'bad-id'})
    r.add('error', f'{typed!r} is not a person ID. Give one like `fha compare p-de957bcda1` '
                   'or a full name. `fha find "<name>"` looks an ID up by name.')
    return r


def _find_person(conn, typed: str, example: str) -> tuple[dict | None, Result | None]:
    """The person an ID or a full name means, as `{'person', 'name',
    'merged_note'}`, or the refusal to show him. `example` is the command to
    rerun with an ID."""
    pid = normalize_id(typed)
    if not is_valid_id(pid):
        matches = persons_named(conn, typed)
        if len(matches) != 1:
            r = Result(ok=False, exit_code=EXIT_ERRORS,
                       data={'error': 'ambiguous-name' if matches else 'bad-id',
                             'candidates': [m['id'] for m in matches]})
            r.add('error', person_name_refusal(typed, matches, example))
            return None, r
        pid = normalize_id(matches[0]['id'])
    row = conn.execute('SELECT id, name, status, merged_into FROM persons WHERE id=?',
                       (pid,)).fetchone()
    if row is None:
        r = Result(ok=False, exit_code=EXIT_WARNINGS, data={'error': 'no-person'})
        r.add('warning', f'No person {fmt_id_display(pid)} in the index. Check the ID with '
                         f'`fha find {fmt_id_display(pid)}`, or run `fha index` if the record is new.')
        return None, r
    merged_note = None
    if row['status'] == 'merged' and row['merged_into']:
        # A merged record is read through the merge, as `fha confirm draft` does.
        # The whole chain (A into B into C) is followed, as the index files claims.
        survivor = normalize_id(index_merge_survivors(conn).get(pid) or str(row['merged_into']))
        merged_note = (f'{fmt_id_display(pid)} was merged into '
                       f'{fmt_id_display(survivor)}; showing the surviving record.')
        pid = survivor
        row = conn.execute('SELECT id, name, status, merged_into FROM persons WHERE id=?',
                           (pid,)).fetchone()
        if row is None:
            r = Result(ok=False, exit_code=EXIT_WARNINGS, data={'error': 'no-person'})
            r.add('warning', merged_note)
            return None, r
    return {'person': pid, 'name': row['name'] or fmt_id_display(pid),
            'merged_note': merged_note}, None


def _statuses(accepted_only: bool, include_rejected: bool) -> tuple[str, ...]:
    statuses = ('accepted',) if accepted_only else _DEFAULT_STATUSES
    return statuses + ('rejected', 'superseded') if include_rejected else statuses


def run_compare(archive_root: Path, fha_config: dict, *, person: str, fact: str | None = None,
                accepted_only: bool = False, include_rejected: bool = False) -> Result:
    """Every record about one fact of one person. Read-only."""
    refusal = _not_a_person(person)
    if refusal is not None:
        return refusal
    conn = open_index_db(archive_root, _REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'error': 'no-index'})
    try:
        base, refusal = _find_person(conn, person, '`fha compare <p-id>`')
        if refusal is not None:
            return refusal
        pid, name = base['person'], base['name']
        statuses = _statuses(accepted_only, include_rejected)

        if fact is None:
            # Only a fact that has one true answer can "disagree": a person has
            # one birth and one death, but moves house and changes jobs.
            kinds = list(_ONE_ANSWER)
            summary, existing = [], []
            for k in kinds:
                claims = _fact_claims(conn, pid, k, statuses)
                if not claims:
                    continue
                existing.append({'fact': k, 'records': len(claims)})
                rows = _rows(conn, claims, pid, archive_root, fha_config)
                if len(claims) > 1 and _disagree(rows, conn):
                    # The years the records give, not the index's search bounds:
                    # "before 1840" is 1840, not year 1, and "about 1840" is 1840.
                    years = sorted({int(y) for c in claims
                                    if _dated(c['date_min'], c['date_max'])
                                    for y in re.findall(r'(?<!\d)\d{4}(?!\d)', str(c['date_edtf'] or ''))})
                    summary.append({'fact': k, 'records': len(claims),
                                    'first_year': years[0] if years else None,
                                    'last_year': years[-1] if years else None})
            # Facts with records that are not listed above, so he can pick one.
            for k in _available_facts(conn, pid, statuses):
                if k not in kinds:
                    existing.append({'fact': k, 'records': len(_fact_claims(conn, pid, k, statuses))})
            if not existing:
                r = Result(ok=False, exit_code=EXIT_WARNINGS,
                           data={**base, 'error': 'no-claims', 'facts': []})
                waiting = accepted_only and _available_facts(conn, pid, _DEFAULT_STATUSES)
                r.add('warning', _waiting_text(name, pid) if waiting else
                      f'No records name {name} {fmt_id_display(pid)} yet.')
                return r
            return Result(data={**base, 'fact': None, 'disagreeing': summary, 'facts': existing})

        claims = _fact_claims(conn, pid, fact, statuses)
        if not claims:
            existing = _available_facts(conn, pid, statuses)
            r = Result(ok=False, exit_code=EXIT_WARNINGS,
                       data={**base, 'error': 'no-claims', 'fact': fact, 'facts': existing})
            have = (', '.join(existing) + '.') if existing else 'none yet.'
            if accepted_only and _fact_claims(conn, pid, fact, _DEFAULT_STATUSES):
                r.add('warning', _waiting_text(name, pid, fact))
            else:
                r.add('warning', f'No {fact} records for {name}. Facts that have records: {have}')
            return r
        rows = _rows(conn, claims, pid, archive_root, fha_config)
        return Result(data={**base, 'fact': fact, 'rows': _public(rows)})
    finally:
        conn.close()


# ── two people, side by side ─────────────────────────────────────────────────
#
# "Is this the same Thomas?" is answered by laying the two records beside each
# other: what cannot both be true of one person first, then what agrees, then
# what only one of them has. The tests are the ones the other tools use (the
# possible-duplicate list's rules for names and dates, `joined_life_problems`
# for one life made of two, `fact_rules_out` for places), so this page,
# `fha lint` and the report never tell two stories. Only what no wording can
# explain rules one person out, so a place never does. It stops there: whether
# they are one person is his to say, so no line says it for him, nothing is
# scored, and when there is too little to go on it says that.
#
#   _VITALS          - the four vital facts, and which happen to a person once
#   _JOINED_LIFE     - each impossible life in one plain sentence
#   _two_dates       - can two dates of a birth or a death not be one event?
#   _verdict         - can both sides' readings of one fact belong to one person?
#   _Pair            - the two people's records, read once, and the rows they make
#   _too_little      - what he is told when almost nothing ties the two together
#   run_compare_pair - engine: the rows sorted into clash, agree, differ, only one

_PAIR_TABLES = _REQUIRED_TABLES + ('person_variants', 'person_external', 'places', 'source_places',
                                   'source_copies', 'source_named_as')
_CLASH, _AGREE, _DIFFER, _ONLY_ONE = 'clash', 'agree', 'differ', 'only-one'
_ONE_RECORD = 'One record gives both.'
_TWO_PLACES = 'Two places, or one place under two names: borders and names change.'

# (claim type, its line, its place's line, whether it happens to a person once).
# A child can be baptized twice and a grave moved, so those two never clash.
# Nor does a place: a man born at Suwałki is "born in Russia" in one census
# and "born in Poland" in the next.
_VITALS = (
    ('birth', 'Born', 'Birthplace', True),
    ('baptism', 'Baptized', 'Baptized in', False),
    ('death', 'Died', 'Place of death', True),
    ('burial', 'Buried', 'Burial place', False),
)
_LIVED_TYPES = ('residence', 'census')
# The claim types the columns always read. A divorce or a relationship is read
# when it ties someone to him; any other type is named as not compared.
_PAIR_TYPES = {v[0] for v in _VITALS} | set(_LIVED_TYPES) | {'marriage'}
_SITE_WORDS = {key: label for key, label, *_ in _PROFILE_SITES} | {'ancestry': 'Ancestry'}

_LIFE_WORDS = {'birth': 'born', 'baptism': 'baptized', 'death': 'died', 'burial': 'buried',
               'marriage': 'married', 'divorce': 'divorced'}
# One person made of both records, by the kind of problem the impossible-life
# rules name (lint W163 to W169; W170, one's own ancestor, is a tie row).
_JOINED_LIFE = {
    'death-before-birth': ('Lifetime', 'One person would have died before being born.'),
    'burial-before-death': ('Lifetime', 'One person would have been buried before dying.'),
    'baptism-before-birth': ('Lifetime', 'One person would have been baptized before being born.'),
    'burial-before-birth': ('Lifetime', 'One person would have been buried before being born.'),
    'long-life': ('Lifetime', 'One person would have lived more than '
                              f'{PLAUSIBLE_MAX_LIFESPAN_YEARS} years.'),
    'life-after-death': ('Lifetime', 'One person would be recorded alive after dying.'),
    'life-before-birth': ('Lifetime', 'One person would be recorded before being born.'),
    'married-before-born': ('Marriage', 'One person would be on a marriage record before being born.'),
    'married-after-death': ('Marriage', 'One person would be on a marriage record after dying.'),
    'married-young': ('Marriage', f'One person would have married before the age of {MARRIAGE_MIN_AGE}.'),
    'born-after-mother-died': ('Parent and child', 'A child would be born after the mother died.'),
    'born-after-father-died': ('Parent and child', 'A child would be born more than a year after '
                                                   'the father died.'),
    'parent-born-after-child': ('Parent and child', 'A parent would be younger than the child.'),
    'parent-too-young': ('Parent and child', f'A parent would be under {PLAUSIBLE_MIN_PARENT_AGE} '
                                             'when the child was born.'),
    'mother-too-old': ('Parent and child', f'A mother would be over {PLAUSIBLE_MAX_MOTHER_AGE} '
                                           'when the child was born.'),
    'father-too-old': ('Parent and child', f'A father would be over {PLAUSIBLE_MAX_FATHER_AGE} '
                                           'when the child was born.'),
    'siblings-too-close': ('Children', 'One mother would have two births a few months apart.'),
}
# The problems that set one person beside a relative; the rest are one person's own.
_JOINED_FAMILY_CODES = ('W167', 'W168', 'W169')


def _row(topic: str, label: str, verdict: str, a: list[dict], b: list[dict],
         note: str | None = None) -> dict:
    return {'topic': topic, 'label': label, 'verdict': verdict, 'a': a, 'b': b, 'note': note}


def _said(text: str) -> dict:
    """A cell's entry that rests on no claim: a name, a site's page number."""
    return {'text': text, 'person': None, 'records': []}


def _spelling_ratio(x: str, y: str) -> float:
    return difflib.SequenceMatcher(None, *sorted((x, y))).ratio()


def _names_match(x: dict, y: dict) -> bool:
    """The same first name and surname, and no Jr beside a Sr? A name is read
    by `_lib._name_form`, with case and accents already folded."""
    return (x['given'] == y['given'] and x['surname'] == y['surname']
            and not (x['suffix'] and y['suffix'] and x['suffix'] != y['suffix']))


def _same_name(mine: list[dict], theirs: list[dict]) -> bool:
    """Does some name of one match some name of the other?"""
    return any(_names_match(x, y) for x in mine for y in theirs)


def _middle_names(name: str, surnames: set[str]) -> list[str]:
    """The words between a first name and a surname, less a nickname in quotes
    or brackets, a "van", and any surname of either person, which is where a
    wife's birth name often stands."""
    return [_as_written_word(w) for w in strip_generational_suffix(name_words(name))[0][1:-1]
            if w[0].isupper() and not set(person_name_key(w).split()) <= surnames | SURNAME_PARTICLES]


def _middle_names_fit(a: list[str], b: list[str]) -> bool:
    """Could both be one person's middle names? "E." fits Edward, and a record
    may leave one out."""
    few, many = sorted((person_name_key(' '.join(words)).split() for words in (a, b)), key=len)
    return all(any(x.startswith(y) or y.startswith(x) for y in many) for x in few)


def _two_dates(a: dict | None, b: dict | None) -> bool:
    """Would one person have two births, or two deaths, with both of these
    dates (windows of years, `person_vital_window`)? The possible-duplicate
    list calls them different, and so does lint W174, which takes two exact
    dates up to two weeks apart as one event."""
    return _vital_relation(a, b) == 'different' and not (
        a['exact'] and b['exact']
        and not dates_are_two_events(*edtf_bounds(a['exact']), *edtf_bounds(b['exact'])))


def _dates_relation(x: dict, y: dict) -> str:
    """'agree', 'apart' (one event cannot have both dates) or 'unsure'.

    Apart takes all of the tools' date rules: the ranges do not overlap, and
    `_two_dates`, which lets "about 1849" and 1852 be one birth because a
    census age drifts. An open date ("before 1880") fits a great many people,
    so it can rule one out but never counts as agreeing."""
    if not claim_dates_rule_out(x['d_lo'], x['d_hi'], y['d_lo'], y['d_hi']):
        both_ends = _closed(x['d_lo'], x['d_hi']) and _closed(y['d_lo'], y['d_hi'])
        return 'agree' if both_ends else 'unsure'

    def window(c):
        return {'lo': c['y_lo'], 'hi': c['y_hi'],
                'exact': c['date'] if _EXACT_DATE_RE.match(c['date']) else None}
    return 'apart' if _two_dates(window(x), window(y)) else 'unsure'


def _verdict(mine: list[dict], theirs: list[dict], relate) -> str:
    """Can both sides' readings of one fact belong to one person?

    Each side's own readings are first gathered into versions, readings that
    can all be true together, so a record that already gives him two birth
    years is held to neither. It is a clash when no version of one side fits
    any version of the other, and an agreement when two that fit also match."""
    def versions(readings):
        out: list[list[dict]] = []
        for r in readings:
            home = next((v for v in out if all(relate(r, m) != 'apart' for m in v)), None)
            if home is None:
                out.append([r])
            else:
                home.append(r)
        return out

    fitting = [[(x, y) for x in v for y in w] for v in versions(mine) for w in versions(theirs)
               if not any(relate(x, y) == 'apart' for x in v for y in w)]
    if not fitting:
        return _CLASH
    return _AGREE if any(relate(x, y) == 'agree' for pairs in fitting for x, y in pairs) else _DIFFER


class _Pair:
    """Two people's records, read once, and the rows that set them side by side."""

    def __init__(self, archive_root: Path, conn, a: str, b: str, statuses: tuple[str, ...],
                 noted: set[frozenset[str]]):
        self.root, self.conn = archive_root, conn
        self.a, self.b, self.statuses, self.noted = a, b, statuses, noted
        self.ctx = completeness_context(conn)
        self.places = PlaceReader(conn)
        self.copies = source_copy_groups(conn)
        self.titles = {r[0]: r[1] for r in conn.execute('SELECT id, title FROM sources')}
        self.place_names = {r[0]: (r[1] or '', r[2] or '')
                            for r in conn.execute('SELECT id, name, hierarchy FROM places')}
        self._ties: dict[str, dict] = {}
        family = {a, b}
        for pid in (a, b):
            for others in self.ties(pid).values():
                family |= set(others)
            for parent in self.ties(pid)['parent']:
                family |= set(self.ties(parent)['child'])
        self.forms = _duplicate_name_forms(
            conn, {p: self.ctx['persons'][p] for p in family if p in self.ctx['persons']})

    # ── what a cell holds ──

    def claims(self, pid: str) -> list[tuple[str, dict]]:
        return _counted_claims(self.ctx, pid, self.statuses)

    def name(self, pid: str) -> str:
        return str((self.ctx['persons'].get(pid) or {}).get('name') or fmt_id_display(pid))

    def sex(self, pid: str) -> str:
        """'M', 'F' or '' for anything else, or nothing, recorded."""
        sex = str((self.ctx['persons'].get(pid) or {}).get('sex') or '').strip().upper()
        return sex if sex in ('M', 'F') else ''

    def records(self, claim_ids) -> list[dict]:
        out = []
        for cid in dict.fromkeys(claim_ids):
            c = self.ctx['claims'][cid]
            out.append({'claim_id': cid, 'source_id': c['source_id'],
                        'source_title': self.titles.get(c['source_id']) or c['source_id'],
                        'status': c['status']})
        return out

    def person(self, pid: str, claim_ids=(), detail: str = '') -> dict:
        text = f'{self.name(pid)} [{fmt_id_display(pid)}]' + (f', {detail}' if detail else '')
        return {'text': text, 'person': pid, 'records': self.records(claim_ids)}

    def entries(self, readings: list[dict]) -> list[dict]:
        """One entry for each thing said, with every record that says it."""
        said: dict[str, list[dict]] = {}
        for r in readings:
            said.setdefault(r['text'].casefold(), []).append(r)
        return [{'text': rs[0]['text'], 'person': None,
                 'records': self.records(r['id'] for r in rs if r['id'])} for rs in said.values()]

    def place_text(self, c: dict) -> str:
        """The place as the record words it, else the registered place in full."""
        return claim_place_shown(c['place_text'], *self.place_names.get(c['place_id'] or '', ('', '')))

    def when_where(self, c: dict) -> str:
        date = humanize_edtf(c['date']) if c['date'] else ''
        return ', '.join(filter(None, (date, self.place_text(c))))

    def one_record(self, a: list[dict], b: list[dict]) -> str | None:
        """Two cells that rest on one record, or on copies of it, are one
        piece of evidence, so their agreeing says little."""
        keys = [{self.copies.get(r['source_id'], r['source_id']) for e in side for r in e['records']}
                for side in (a, b)]
        return _ONE_RECORD if keys[0] == keys[1] and len(keys[0]) == 1 else None

    # ── names and dates ──

    def names(self, pid: str) -> list[tuple[str, str]]:
        """A person's names as his record spells them, each 'main', 'other' or
        'private'. One he marked private is matched by, and never printed. The
        index holds a birth or married name in small letters only."""
        row = self.ctx['persons'].get(pid) or {}
        meta = _record_meta(self.root, row) or {'name': row.get('name')}
        main = str(meta.get('name') or '').strip()
        found = [(n, 'main' if n == main else 'other') for n in person_alias_mirror(meta)]
        found += [(n, 'private') for n, private in _person_other_names(meta) if private]
        return [(n, kind) for n, kind in found if not is_placeholder_name(n)]

    def name_notes(self, p: str, q: str) -> tuple[str, str]:
        """What a match on a first name and a surname leaves out: (which name
        matched, when it is not the main one of both; middle names that
        differ), each a sentence or ''."""
        def forms(pid):
            main = next((f for f in self.forms.get(pid, []) if f['main']), None)
            return [(n, kind, main if kind == 'main' else _name_form(n)) for n, kind in self.names(pid)]

        surnames = {w for pid in (p, q) for f in self.forms.get(pid, []) for w in f['surname'].split()}
        private, found = False, []
        for (x, x_kind, x_form), (y, y_kind, y_form) in itertools.product(forms(p), forms(q)):
            if not x_form or not y_form or not _names_match(x_form, y_form):
                continue
            if 'private' in (x_kind, y_kind):
                private = True
                continue
            middles = [_middle_names(n, surnames) for n in (x, y)]
            fit = _middle_names_fit(*middles) if all(middles) else None
            found.append((not fit, (x_kind, y_kind).count('other'), x, y, fit, middles))
        if not found:
            return ('A name you marked private matches.' if private else 'Another name on file matches.'), ''
        # The names that match in full come first, then the main ones.
        found.sort(key=lambda f: f[:2])
        _loose, others, x, y, fit, _middles = found[0]
        apart = [] if fit else [' '.join(words) for f in found if f[4] is False for words in f[5]]
        same = person_name_key(x) == person_name_key(y)
        return ('' if not others else f'Both have the name {x}.' if same else f'{x} matches {y}.',
                f'The middle names differ: {apart[0]}, {apart[1]}.' if apart else '')

    def name_row(self) -> dict | None:
        cells = [[_said(n) for n, kind in self.names(pid) if kind != 'private'] for pid in (self.a, self.b)]
        if not any(cells):
            return None
        if not all(cells):
            return _row('name', 'Name', _ONLY_ONE, *cells)
        mine, theirs = self.forms.get(self.a, []), self.forms.get(self.b, [])
        suffixes = [forms[0]['suffix'] if forms and forms[0]['main'] else None
                    for forms in (mine, theirs)]
        # A name of one word ("Caesar") has no form to match, so it is read whole.
        whole = person_name_key(cells[0][0]['text']) == person_name_key(cells[1][0]['text'])
        if all(suffixes) and suffixes[0] != suffixes[1]:
            shown = [s.upper() if set(s) <= set('ivx') else s.capitalize() for s in suffixes]
            return _row('name', 'Name', _DIFFER, *cells, f'One is written {shown[0]}, the other {shown[1]}.')
        if whole or _same_name(mine, theirs):
            notes = self.name_notes(self.a, self.b) if _same_name(mine, theirs) else ()
            return _row('name', 'Name', _AGREE, *cells, ' '.join(filter(None, notes)) or None)
        close = _duplicate_name_match(mine, theirs, _spelling_ratio)
        return _row('name', 'Name', _DIFFER, *cells, 'Spelled almost the same.' if close else
                    'No name of one matches a name of the other.')

    def sex_row(self) -> dict | None:
        a, b = self.sex(self.a), self.sex(self.b)
        if not a or not b or a == b:
            return None
        return _row('sex', 'Recorded as', _CLASH, *([_said({'M': 'male', 'F': 'female'}[s])] for s in (a, b)))

    def vital_claims(self, pid: str, ctype: str) -> list[dict]:
        """The person's own claims of one vital type, oldest first. With no
        dated one, the estimate on the record itself stands in (`birth:`,
        `death:`), as a dated record supersedes it (SPEC §9)."""
        found = [{**c, 'id': cid, 'text': humanize_edtf(c['date'])} for cid, c in
                 _own_vital_claims(self.ctx, pid, self.statuses, (ctype,))]
        found.sort(key=lambda c: (c['d_lo'] or '9999', c['id']))
        noted = str((self.ctx['persons'].get(pid) or {}).get(ctype) or '').strip()
        if noted and is_valid_edtf(noted) and not any(_dated(c['d_lo'], c['d_hi']) for c in found):
            lo, hi = edtf_bounds(noted)
            y_lo, y_hi = _claim_year(lo, hi, noted)
            found.append({'id': None, 'date': noted, 'd_lo': lo, 'd_hi': hi, 'y_lo': y_lo, 'y_hi': y_hi,
                          'place_id': None, 'place_text': '',
                          'text': f'{humanize_edtf(noted)} (an estimate, with no record)'})
        return found

    def fact_row(self, topic: str, label: str, mine: list[dict], theirs: list[dict], relate,
                 once: bool) -> dict | None:
        """One fact a person has one of, one side against the other."""
        a, b = self.entries(mine), self.entries(theirs)
        if not a and not b:
            return None
        if not a or not b:
            return _row(topic, label, _ONLY_ONE, a, b)
        verdict, note = _verdict(mine, theirs, relate), None
        if verdict == _CLASH and not once:
            verdict = _DIFFER
        if verdict == _AGREE:
            apart = any(relate(x, y) == 'apart' for x in mine for y in theirs)
            note = 'Not every record agrees.' if apart else self.one_record(a, b)
        return _row(topic, label, verdict, a, b, note)

    def vital_rows(self) -> list[dict | None]:
        rows = []
        for ctype, when, where, once in _VITALS:
            mine, theirs = self.vital_claims(self.a, ctype), self.vital_claims(self.b, ctype)
            rows.append(self.fact_row(
                ctype, when, *([c for c in side if _dated(c['d_lo'], c['d_hi'])] for side in (mine, theirs)),
                _dates_relation, once))
            # The places by themselves, as `fact_rules_out` reads a record.
            a, b = ([{'id': c['id'], 'text': self.place_text(c), 'type': ctype, 'date_min': '', 'date_max': '',
                      'place_id': c['place_id'], 'place_text': c['place_text'] or None}
                     for c in side if c['place_id'] or c['place_text']] for side in (mine, theirs))
            rules_out = fact_rules_out(self.conn, a + b, self.places)

            def relate(x, y, rules_out=rules_out):
                if rules_out(x, y):
                    return 'apart'
                return 'agree' if self.places.compare(x, y) == PLACES_AGREE else 'unsure'
            row = self.fact_row(f'{ctype}-place', where, a, b, relate, once=False)
            if row and row['verdict'] == _DIFFER:
                row['note'] = _TWO_PLACES
            rows.append(row)
        return rows

    # ── relatives ──

    def ties(self, pid: str) -> dict[str, dict[str, list[tuple[str, str]]]]:
        """Everyone a person's records tie them to: {'parent' | 'child' |
        'spouse' | 'sibling' | 'other': {person: [(claim id, word), ...]}}, by
        the role rules `fha index` builds the family tree with. Suggested ties
        count, since a fresh import has no others."""
        if pid in self._ties:
            return self._ties[pid]
        found: dict[str, dict] = {k: {} for k in ('parent', 'child', 'spouse', 'sibling', 'other')}

        def add(kind, others, cid, word):
            for other in others:
                if other != pid:
                    found[kind].setdefault(other, []).append((cid, word))

        for cid, c in self.claims(pid):
            pairs, word = self.ctx['claim_people'].get(cid, []), c['subtype']
            if c['type'] in ('marriage', 'divorce'):
                parties = [('spouse', spouse_parties(pairs))]
            elif c['type'] == 'birth':
                parties = [('parentage', parentage_parties(pairs))]
            elif c['type'] == 'relationship':
                parties = relationship_claim_parties(pairs, word)
                parties.append(('sibling', [p for p, r in pairs if role_meaning(r) == 'sibling']))
            else:
                continue
            for kind, who in parties:
                if kind == 'parentage':
                    children, parents = who
                    add('parent', parents if pid in children else (), cid, word)
                    add('child', children if pid in parents else (), cid, word)
                elif kind == 'power':
                    for p, p_edge, q, q_edge in who:
                        if pid in (p, q):
                            add('other', (p, q), cid, _POWER_TIE_OTHER_ROLE[p_edge if pid == p else q_edge])
                elif pid in who:
                    add('other' if kind == 'social' else kind, who, cid, word)
        self._ties[pid] = found
        return found

    def relatives(self, pid: str, kind: str) -> dict[str, list[tuple[str, str]]]:
        """One kind of tie, less the two people themselves (`tie_rows`)."""
        return {p: v for p, v in self.ties(pid)[kind].items() if p not in (self.a, self.b)}

    def two_people(self, p: str, q: str) -> str | None:
        """Why two relatives cannot be one person, or None: the stops the
        report's list of possible duplicates uses, dates by `_two_dates`."""
        if frozenset((p, q)) in self.noted:
            return 'you noted that they are two people'
        if any(q in others for others in self.ties(p).values()):
            return 'a record ties them to each other'
        if {self.sex(p), self.sex(q)} == {'M', 'F'}:
            return 'one is recorded as male and the other as female'
        if self.line_up(p, q) or self.line_up(q, p):
            return 'one descends from the other'
        for kind in ('birth', 'death'):
            if _two_dates(*(person_vital_window(self.ctx, x, kind, self.statuses) for x in (p, q))):
                return f'their {kind} dates cannot both be right'
        return None

    def people_rows(self, topic: str, label: str, mine: dict, theirs: dict, detail) -> tuple:
        """(rows, left in a, left in b): the relatives both records name, by
        record and then by name, since an import can bring a whole family in
        twice; and each side's others, `{person: entry}`."""
        def cells(ps, side):
            return [self.person(p, [c for c, _w in side[p]], detail(side[p])) for p in ps]

        rows = []
        shared = [p for p in mine if p in theirs]
        if shared:
            a, b = cells(shared, mine), cells(shared, theirs)
            rows.append(_row(topic, label, _AGREE, a, b, self.one_record(a, b)))
        left = [[p for p in side if p not in shared] for side in (mine, theirs)]
        for p in list(left[0]):
            twin = next((q for q in left[1] if _same_name(self.forms.get(p, []), self.forms.get(q, []))
                         and self.two_people(p, q) is None), None)
            if twin:
                matched, middles = self.name_notes(p, twin)
                rows.append(_row(topic, label, _AGREE, cells([p], mine), cells([twin], theirs), ' '.join(
                    filter(None, (matched or 'One name on two records.', middles,
                                  f'`{fha_launcher()} compare {fmt_id_display(p)} {fmt_id_display(twin)}` '
                                  'sets those side by side.')))))
                left[0].remove(p)
                left[1].remove(twin)
        return rows, *(dict(zip(ps, cells(ps, side))) for ps, side in zip(left, (mine, theirs)))

    def parent_rows(self) -> list[dict]:
        """A person has one birth father and one birth mother, so two who
        cannot be one man (his own father and grandfather, two men whose dates
        rule each other out) are a clash, and two who might be only differ."""
        def born_to(pid, sex):
            return {p: v for p, v in self.relatives(pid, 'parent').items()
                    if self.sex(p) == sex and any(is_genetic_parent_subtype(w) for _c, w in v)}

        rows = []
        for sex, label, word, one, two in (('M', 'Father', 'father', 'man', 'men'),
                                           ('F', 'Mother', 'mother', 'woman', 'women'),
                                           ('', 'Parent', '', '', '')):
            found, left_a, left_b = self.people_rows('parents', label, born_to(self.a, sex),
                                                     born_to(self.b, sex), lambda claims: '')
            rows += found
            if not left_a and not left_b:
                continue
            verdict, note = _ONLY_ONE, None
            if word and left_a and left_b and not found:
                why = [self.two_people(p, q) for p in left_a for q in left_b]
                verdict = _CLASH if all(why) else _DIFFER
                note = (f'A person has one birth {word}, and these are two {two}: {why[0]}.' if all(why) else
                        f'A person has one birth {word}, so these would be one {one} recorded twice.')
            rows.append(_row('parents', label, verdict, list(left_a.values()), list(left_b.values()), note))
        return rows

    def relative_rows(self) -> list[dict]:
        def wedding(claims):
            dated = sorted((c['d_lo'], self.when_where(c)) for c in
                           (self.ctx['claims'][cid] for cid, _w in claims)
                           if c['type'] == 'marriage' and c['date'])
            return f'married {dated[0][1]}' if dated else ''

        def unnamed_weddings(pid):
            """A wedding on record with no one named beside him still has its
            date and its town."""
            out = {}
            for cid, c in self.claims(pid):
                pairs = self.ctx['claim_people'].get(cid, [])
                if (c['type'] == 'marriage' and not spouse_parties(pairs)
                        and claim_about_fact(pid, 'marriage', 'marriage', pairs)):
                    out[cid] = {**_said(f'someone not named, married {self.when_where(c)}'.rstrip()),
                                'records': self.records([cid])}
            return out

        def words(claims):
            return ', '.join(dict.fromkeys(w for _c, w in claims if w not in ('', 'biological')))

        def other_parents(pid):
            return {p: v for p, v in self.relatives(pid, 'parent').items()
                    if not any(is_genetic_parent_subtype(w) for _c, w in v)}

        def siblings(pid, other):
            # Brothers and sisters through a parent both records name are
            # shared for that reason alone, so they would say nothing more.
            found = {p: list(v) for p, v in self.relatives(pid, 'sibling').items()}
            for parent in self.relatives(pid, 'parent'):
                if parent not in self.ties(other)['parent']:
                    for child, v in self.relatives(parent, 'child').items():
                        found.setdefault(child, []).extend(v)
            return found

        a, b = self.a, self.b
        rows = self.parent_rows()
        for topic, label, mine, theirs, detail in (
                ('parents', 'Other parents', other_parents(a), other_parents(b), words),
                ('spouses', 'Married to', self.relatives(a, 'spouse'), self.relatives(b, 'spouse'), wedding),
                ('children', 'Children', self.relatives(a, 'child'), self.relatives(b, 'child'), words),
                ('siblings', 'Siblings', siblings(a, b), siblings(b, a), words),
                ('ties', 'Other ties', self.relatives(a, 'other'), self.relatives(b, 'other'), words)):
            found, left_a, left_b = self.people_rows(topic, label, mine, theirs, detail)
            rows += found
            if topic == 'spouses':
                left_a, left_b = left_a | unnamed_weddings(a), left_b | unnamed_weddings(b)
            if left_a or left_b:
                rows.append(_row(topic, label, _ONLY_ONE, list(left_a.values()), list(left_b.values())))
        return rows

    def tie_rows(self) -> list[dict]:
        """A record that makes one of them the other's father, wife, brother or
        neighbor, or a line of parents that runs from one up to the other: he
        cannot be his own."""
        words = {'parent': ({'M': 'son', 'F': 'daughter', '': 'child'}, {'M': 'father', 'F': 'mother', '': 'parent'}),
                 'spouse': ({'M': 'husband', 'F': 'wife', '': 'spouse'},) * 2,
                 'sibling': ({'M': 'brother', 'F': 'sister', '': 'sibling'},) * 2}
        words['child'] = words['parent'][::-1]
        rows = []
        for kind, others in self.ties(self.a).items():
            claims = others.get(self.b)
            if not claims:
                continue
            if kind == 'other':
                said = [', '.join(dict.fromkeys(w for _c, w in side if w))
                        for side in (self.ties(self.b)['other'].get(self.a, []), claims)]
            else:
                said = [names[self.sex(p)] for names, p in zip(words[kind], (self.a, self.b))]
            rows.append(_row('each-other', 'To each other', _CLASH, *(
                [{**_said(w), 'records': self.records(c for c, _w in claims)}] for w in said)))
        for low, high in ((self.a, self.b), (self.b, self.a)):
            line = self.line_up(low, high)
            if line:
                rows.append(_row('each-other', 'To each other', _CLASH, *(
                    [_said(_kin_lineal(len(line) + 1, self.sex(p), up=(p == high)))] for p in (self.a, self.b)),
                    'Through ' + ', then '.join(self.name(p) for p in line) + '.'))
        return rows

    def line_up(self, low: str, high: str) -> list[str]:
        """The people between a person and a grandparent or further forebear,
        by the shortest line of parents; empty when there is no such line."""
        lines, seen = [[low]], {low}
        while lines:
            longer = []
            for line in lines:
                for parent in self.ties(line[-1])['parent']:
                    if parent == high:
                        return line[1:]
                    if parent not in seen:
                        seen.add(parent)
                        longer.append([*line, parent])
            lines = longer
        return []

    def joined_life_rows(self) -> list[dict]:
        """What one person made of both records could not have lived."""
        kin = {p for pid in (self.a, self.b) for kind in ('parent', 'child', 'spouse')
               for p in self.relatives(pid, kind)}
        found: dict[str, dict[str, dict]] = {}
        for pr in joined_life_problems(self.ctx, _duplicate_claim_dicts(self.ctx, self.statuses),
                                       self.a, self.b, kin, self.statuses, {}):
            if pr.kind not in _JOINED_LIFE:
                continue   # one's own ancestor, which `tie_rows` tells
            cells = found.setdefault(pr.kind, {self.a: {}, self.b: {}})
            about = pr.pids[:2] if pr.code in _JOINED_FAMILY_CODES else (pr.pids[0],) * 2
            for who, claims in zip(about, pr.claims):
                for cid in (dated.claim_id for dated in claims):
                    c = self.ctx['claims'][cid]
                    text = f"{_LIFE_WORDS.get(c['type'], c['type'])} {self.when_where(c)}"
                    if who == self.a:   # the two read as one: the claim says whose it is
                        named = {p for p, _r in self.ctx['claim_people'].get(cid, [])}
                    else:               # a relative: on the side that is tied to them
                        named = {p for p in (self.a, self.b)
                                 if any(who in others for others in self.ties(p).values())}
                        text = f'{self.name(who)} [{fmt_id_display(who)}], {text}'
                    for side in named & {self.a, self.b}:
                        cells[side][cid] = {'text': text, 'person': None if who == self.a else who,
                                            'records': self.records([cid])}
        return [_row('joined-life', _JOINED_LIFE[kind][0], _CLASH, list(cells[self.a].values()),
                     list(cells[self.b].values()), _JOINED_LIFE[kind][1]) for kind, cells in found.items()]

    # ── places lived, pages on other sites, shared records ──

    def lived_rows(self) -> list[dict]:
        def homes(pid):
            found = [{**c, 'id': cid} for cid, c in self.claims(pid)
                     if c['type'] in _LIVED_TYPES and (c['place_id'] or c['place_text'])
                     and claim_about_fact(pid, c['type'], c['type'], self.ctx['claim_people'].get(cid, []))]
            for c in found:
                date = humanize_edtf(c['date']) if c['date'] else ''
                c['text'] = ', '.join(filter(None, (self.place_text(c), date)))
            return sorted(found, key=lambda c: (c['d_lo'] or '9999', c['id']))

        def year(c):
            return c['y_lo'] if c['y_lo'] == c['y_hi'] else None

        mine, theirs = homes(self.a), homes(self.b)
        rows, told = [], set()
        for y in sorted(({year(c) for c in mine} & {year(c) for c in theirs}) - {None}):
            a, b = ([c for c in side if year(c) == y] for side in (mine, theirs))
            if all(self.places.compare(p, q) == PLACES_DISAGREE for p in a for q in b):
                rows.append(_row('lived-one-year', f'Living in {y}', _DIFFER, self.entries(a),
                                 self.entries(b), 'Two places in one year.'))
                told |= {c['id'] for c in (*a, *b)}
        a, b = ([c for c in side if c['id'] not in told] for side in (mine, theirs))
        match = [[c for c in side if any(self.places.compare(c, o) == PLACES_AGREE for o in other)]
                 for side, other in ((a, b), (b, a))]
        if all(match):
            cells = [self.entries(side) for side in match]
            rows.append(_row('lived', 'Lived in', _AGREE, *cells, self.one_record(*cells)))
            told |= {c['id'] for side in match for c in side}
        rest = [self.entries([c for c in side if c['id'] not in told]) for side in (mine, theirs)]
        if any(rest):
            rows.append(_row('lived', 'Lived in', _ONLY_ONE, *rest))
        return rows

    def page_rows(self) -> list[dict]:
        """Their pages on other sites (`external_ids:`), one row a site."""
        pages: dict[str, tuple[list, list]] = {}
        for column, pid in enumerate((self.a, self.b)):
            for system, ext_id in self.conn.execute(
                    'SELECT system, ext_id FROM person_external WHERE person_id=? ORDER BY rowid', (pid,)):
                pages.setdefault(str(system).strip().lower(), ([], []))[column].append(str(ext_id).strip())
        rows = []
        for system in sorted(pages):
            a, b = pages[system]
            verdict = (_ONLY_ONE if not (a and b) else
                       _AGREE if {x.lower() for x in a} & {x.lower() for x in b} else _DIFFER)
            rows.append(_row('pages', _SITE_WORDS.get(system, system.capitalize()), verdict,
                             *([_said(x) for x in dict.fromkeys(side)] for side in (a, b))))
        return rows

    def sources_of(self, pid: str) -> set[str]:
        return set(self.ctx['source_people'].get(pid, ())) | {c['source_id'] for _cid, c in self.claims(pid)}

    def shared_records(self) -> list[dict]:
        """The records that name both, with how each is named on them. Copies
        of one record (SPEC A.6) are one record: she may be on the county's
        copy under one ID and on the state's under the other."""
        def named(pid, sid):
            said = [f'"{r[0]}"' for r in self.conn.execute(
                'SELECT as_written FROM source_named_as WHERE source_id=? AND person_id=? '
                'ORDER BY position', (sid, pid)) if r[0]]
            for cid, c in self.claims(pid):
                if c['source_id'] == sid:
                    roles = [clean_role_word(r).replace('_', ' ') for p, r in self.ctx['claim_people'][cid]
                             if p == pid and r]
                    said.append(c['type'] + (f" ({', '.join(dict.fromkeys(roles))})" if roles else ''))
            return {**_said(', '.join(dict.fromkeys(said)) or 'listed on the record'),
                    'records': [{'claim_id': None, 'source_id': sid,
                                 'source_title': self.titles.get(sid) or sid, 'status': None}]}

        both_named = {self.ctx['claims'][cid]['source_id']
                      for cid in {cid for cid, _c in self.claims(self.a)} & {cid for cid, _c in self.claims(self.b)}}
        together: dict[str, tuple[list, list]] = {}
        for column, pid in enumerate((self.a, self.b)):
            for sid in sorted(self.sources_of(pid)):
                together.setdefault(self.copies.get(sid, sid), ([], []))[column].append(sid)
        rows = []
        for a, b in together.values():
            if a and b:
                note = ('Copies of one record.' if a != b else
                        'One claim names them both.' if a[0] in both_named else None)
                rows.append(_row('record', f'{self.titles.get(a[0]) or a[0]} [{fmt_id_display(a[0])}]', 'shared',
                                 [named(self.a, sid) for sid in a], [named(self.b, sid) for sid in b], note))
        return sorted(rows, key=lambda r: r['label'])

    # ── what is left out, and which record a merge would keep ──

    def not_compared(self) -> list[str]:
        """The kinds of claim no row read, so silence is never taken for a
        match: an occupation, a note, a grandparent named with no parent."""
        types = set()
        for pid in (self.a, self.b):
            tied = {cid for others in self.ties(pid).values() for ties in others.values() for cid, _w in ties}
            types |= {c['type'] for cid, c in self.claims(pid) if cid not in tied}
        return sorted(types - _PAIR_TYPES)

    def keeper(self) -> str:
        """The full page over a short one, the lower couple folder, the one
        more claims name, then the one he typed first."""
        def rank(pid):
            p = self.ctx['persons'].get(pid) or {}
            folder = re.match(r'people[/\\](\d+)\b', str(p.get('path') or ''))
            return (p.get('tier') != 'curated', int(folder.group(1)) if folder else 10 ** 6,
                    -len(self.claims(pid)))
        return min((self.a, self.b), key=rank)


# What each agreeing row is called when he is told how little agrees.
_AGREED_WORDS = {'name': 'the name', 'birth': 'the birth date', 'baptism': 'the baptism date',
                 'death': 'the death date', 'burial': 'the burial date', 'lived': 'a place'}
_AGREED_WORDS |= {f'{v[0]}-place': 'a place' for v in _VITALS}


def _too_little(rows: list[dict], shared: list[dict]) -> str | None:
    """The sentence for when there is too little to tell, or None.

    Nothing clashes, and less than two dates or one relative or one page on
    another site agrees. Cousins named for one grandfather share a name and
    often a town, and a year is shared by many, so those alone settle
    nothing; and two cells that rest on one record are not two that agree."""
    agree = [r for r in rows if r['verdict'] == _AGREE]
    counted = [r['topic'] for r in agree if r['note'] != _ONE_RECORD]
    dates = [t for t in counted if t in ('birth', 'baptism', 'death', 'burial')]
    if (any(r['verdict'] == _CLASH for r in rows) or len(dates) > 1
            or any(t not in _AGREED_WORDS for t in counted)):
        return None
    words = list(dict.fromkeys(_AGREED_WORDS[r['topic']] for r in agree if r['topic'] in _AGREED_WORDS))
    if not words:
        found = 'nothing agrees'
    else:
        listed = ', '.join(words[:-1]) + ' and ' + words[-1] if len(words) > 1 else words[0]
        found = f'only {listed} {"agree" if len(words) > 1 else "agrees"}'
    look = ' Open the record that names both.' if shared else ''
    return f'Too little to tell. Nothing here rules out one person, but {found}.{look}'


def run_compare_pair(archive_root: Path, *, person: str, other: str, accepted_only: bool = False,
                     include_rejected: bool = False) -> Result:
    """Two people side by side: what cannot both be true of one person, what
    agrees, what only one of them has. Read-only, and the ruling is his."""
    for typed in (person, other):
        refusal = _not_a_person(typed)
        if refusal is not None:
            return refusal
    conn = open_index_db(archive_root, _PAIR_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE, data={'error': 'no-index'})
    try:
        people = []
        for typed in (person, other):
            who, refusal = _find_person(conn, typed, '`fha compare <p-id> <p-id>`')
            if refusal is not None:
                return refusal
            people.append(who)
        a, b = people
        if a['person'] == b['person']:
            r = Result(ok=False, exit_code=EXIT_WARNINGS, data={'error': 'one-record', 'person': a['person']})
            merged = next((w['merged_note'].split(';')[0] for w in people if w['merged_note']), None)
            r.add('warning', (f'{merged}, so there is one record to look at. ' if merged else
                              'That is one record, named twice. ')
                  + f"`{fha_launcher()} compare {fmt_id_display(a['person'])}` shows where its facts disagree.")
            return r
        # A note made before either record was merged still holds for the survivor.
        survivors = index_merge_survivors(conn)
        noted = {frozenset(survivors.get(x, x) for x in pair): date
                 for pair, date in load_not_same_person(archive_root).items()}
        pair = _Pair(archive_root, conn, a['person'], b['person'],
                     _statuses(accepted_only, include_rejected), set(noted))
        rows = [r for r in (*pair.tie_rows(), pair.sex_row(), pair.name_row(), *pair.vital_rows(),
                            *pair.relative_rows(), *pair.joined_life_rows(), *pair.lived_rows(),
                            *pair.page_rows()) if r]
        shared = pair.shared_records()

        def section(verdict, among):
            return [{k: v for k, v in r.items() if k != 'verdict'} for r in among if r['verdict'] == verdict]

        # A birthplace that differs is the first difference he should weigh.
        differ = sorted(section(_DIFFER, rows), key=lambda r: r['topic'] not in ('birth-place', 'death-place'))
        keep = pair.keeper()
        away = pair.b if keep == pair.a else pair.a
        both, ids = frozenset((pair.a, pair.b)), f'{fmt_id_display(pair.a)} {fmt_id_display(pair.b)}'
        return Result(data={
            'person_a': {**a, 'records': len(pair.sources_of(pair.a))},
            'person_b': {**b, 'records': len(pair.sources_of(pair.b))},
            'noted_as_two_people': {'date': noted[both]} if both in noted else None,
            'clashes': section(_CLASH, rows), 'agree': section(_AGREE, rows),
            'shared_records': section('shared', shared),
            'differ': differ, 'only_one': section(_ONLY_ONE, rows),
            'too_little': _too_little(rows, shared),
            'not_compared': pair.not_compared(),
            # Each command runs as it is printed, in PowerShell too, where `<` and `>` cannot stand.
            'next': {
                'merge': f'{fha_launcher()} confirm merge {fmt_id_display(away)} --into '
                         f'{fmt_id_display(keep)} --reason "one person recorded twice" --dry-run',
                'two_people': f'{fha_launcher()} confirm dismiss {ids} --not-same-person',
                'take_back': (f'{fha_launcher()} confirm undismiss {ids} --not-same-person'
                              if both in noted else None)}})
    finally:
        conn.close()


# ── rendering ────────────────────────────────────────────────────────────────

def _say(row: dict) -> str:
    date = humanize_edtf(row['date_edtf']) if row['date_edtf'] else 'no date'
    bits = [date.lower() if date.startswith('Undated') else date]
    if row['place_text']:
        bits.append(row['place_text'])
    return ', '.join(bits)


def _status_text(row: dict) -> str:
    s = str(row['status']).capitalize()
    if row['parked']:
        s += ' (parked)'
    return f"{s}, {row['confidence']}" if row['confidence'] else s


def _print_row(row: dict) -> None:
    src_date = humanize_edtf(row['source_date']) if row['source_date'] else 'undated'
    after = _after_text(row['recorded_after_years'])
    told = ', '.join(row['informants']) if row['informants'] else 'not named'
    info = _INFORMATION_TEXT.get(str(row['information'] or '').lower(), 'not known')
    how = _EVIDENCE_TEXT.get(str(row['evidence'] or '').lower())
    value = str(row.get('value') or '').strip()
    print(f"{row['n']:>2}. {_say(row)}")
    if value:
        print(f"    Says: {value}")
    print(f"    {row['source_title']} ({src_date}): {after}. Told by: {told}.")
    print(f"    Information: {info}. {(how + '. ') if how else ''}{_status_text(row)}.")


_PAIR_SECTIONS = (
    # (data key, heading, whether each entry lists its records)
    ('clashes', 'Cannot both be true of one person. They are two people, or a record is wrong:', True),
    ('agree', 'What agrees:', True),
    ('shared_records', 'Records that name both:', False),
    ('differ', 'Different, but one person could have both:', True),
    ('only_one', 'Only one of them has:', False),
)
_LABEL_WIDTH, _COLUMN_WIDTH = 17, 29
_CELL_SHOWN, _RECORDS_SHOWN = 6, 2   # the rest are counted here and listed by --json


def _cell_lines(entries: list[dict], with_records: bool) -> list[str]:
    lines: list[str] = []

    def put(text: str, indent: str = '') -> None:
        lines.extend(textwrap.wrap(text, _COLUMN_WIDTH, initial_indent=indent,
                                   subsequent_indent=indent + '  ', break_on_hyphens=False))
    for e in entries[:_CELL_SHOWN]:
        put(e['text'])
        records = e['records'] if with_records else []
        for r in records[:_RECORDS_SHOWN]:
            status = f", {r['status']}" if r['status'] not in (None, 'accepted') else ''
            put(f"{r['source_title']} [{fmt_id_display(r['source_id'])}]{status}", '  ')
        if len(records) > _RECORDS_SHOWN:
            put(f'and {len(records) - _RECORDS_SHOWN} more', '  ')
    if len(entries) > _CELL_SHOWN:
        put(f'and {len(entries) - _CELL_SHOWN} more')
    return lines


def _print_columns(label: list[str], a: list[str], b: list[str]) -> None:
    for left, mine, theirs in itertools.zip_longest(label, a, b, fillvalue=''):
        print(f'  {left:<{_LABEL_WIDTH}}{mine:<{_COLUMN_WIDTH + 2}}{theirs}'.rstrip())


def _print_pair(d: dict) -> None:
    a, b = d['person_a'], d['person_b']
    for who in (a, b):
        if who['merged_note']:
            print(who['merged_note'])
    print(f"{a['name']} and {b['name']}, side by side")
    _print_columns([], *([*textwrap.wrap(who['name'], _COLUMN_WIDTH), f"[{fmt_id_display(who['person'])}]",
                          f"named in {who['records']} record{'s' if who['records'] != 1 else ''}"]
                         for who in (a, b)))
    if not d['clashes']:
        print('\nCannot both be true of one person: nothing found.')
    for key, heading, with_records in _PAIR_SECTIONS:
        if not d[key]:
            continue
        print(f'\n{heading}')
        for row in d[key]:
            # A record's title is too long for the narrow column, so it gets a line.
            label = textwrap.wrap(row['label'], _LABEL_WIDTH - 1)
            if key == 'shared_records':
                print(f"  {row['label']}")
                label = []
            _print_columns(label, *(_cell_lines(row[side], with_records) for side in 'ab'))
            if row['note']:
                print(f"  {'':<{_LABEL_WIDTH}}{row['note']}")
    print()
    if d['too_little']:
        print(d['too_little'])
    if d['not_compared']:
        print(f"Not compared: {', '.join(d['not_compared'])}.")
    noted, commands = d['noted_as_two_people'], d['next']
    if noted:
        on = f" on {humanize_edtf(noted['date'])}" if noted['date'] else ''
        print(f'You noted{on} that these are two different people. To take that back:\n'
              f"  {commands['take_back']}")
    print('If they are one person, see what a merge would change, then run it without --dry-run. '
          f"Put your own reason between the quotes.\n  {commands['merge']}")
    if not noted:
        print('If they are two people, note it, and the report stops offering them as one:\n'
              f"  {commands['two_people']}")


def _cmd_compare(result: Result, use_json: bool = False) -> int:
    if use_json:
        print(json.dumps(result.as_dict(), indent=2))
        return result.exit_code
    if not result.ok:
        for m in result.messages:
            print(f"{'ERROR' if m.level == 'error' else 'WARNING'}: {m.text}", file=sys.stderr)
        return result.exit_code
    d = result.data
    if 'person_b' in d:
        _print_pair(d)
        return result.exit_code
    who = f"{d['name']} [{fmt_id_display(d['person'])}]"
    if d.get('merged_note'):
        print(d['merged_note'])
    if d['fact'] is None:
        if not d['disagreeing']:
            print(f'No fact of {who} has records that disagree.')
            print('Facts with records: ' + ', '.join(
                f"{f['fact']} ({f['records']})" for f in d['facts']) + '.')
            return result.exit_code
        print(f'Facts of {who} where the records disagree:')
        for f in d['disagreeing']:
            span = ''
            if f['first_year'] is not None:
                span = (f", years {f['first_year']} to {f['last_year']}"
                        if f['first_year'] != f['last_year'] else f", year {f['first_year']}")
            print(f"  {_FACT_LABEL.get(f['fact'], f['fact'].capitalize())}: "
                  f"{f['records']} records{span} (they disagree)")
        print('Run `fha compare ' + fmt_id_display(d['person']) + ' --fact <fact>` to see one side by side.')
        return result.exit_code
    rows = d['rows']
    label = _FACT_LABEL.get(d['fact'], d['fact'].capitalize())
    print(f"{label} of {who}: {len(rows)} record{'s' if len(rows) != 1 else ''}")
    print()
    for r in rows:
        _print_row(r)
    print()
    origin = [r for r in rows if r['same_origin_as']]
    if origin:
        print('Same origin (these are not independent evidence):')
        for r in origin:
            others = ', '.join(str(n) for n in r['same_origin_as'])
            print(f"  {r['n']} and {others}: {'; '.join(r['origin_notes'])}")
    else:
        print('Same origin: none found.')
    linked = [(r['n'], l) for r in rows for l in r['links'] if l['row']]
    if linked:
        seen, said = set(), []
        for n, l in linked:
            key = (l['rel'], frozenset((n, l['row'])))
            if key not in seen:
                seen.add(key)
                said.append(f"{n} {'agrees with' if l['rel'] == 'corroborates' else 'disagrees with'} {l['row']}")
        print('Already linked: ' + '; '.join(said) + '.')
    else:
        print('Already linked: none.')
    if any(r['information'] in (None, '', 'undetermined') or r['evidence'] == 'indirect' for r in rows):
        print('Ages in a census were often rounded; an age and the year worked out from it are one fact.')
    return result.exit_code


# ── CLI ──────────────────────────────────────────────────────────────────────

_CLI_DESCRIPTION = """\
Every record about one fact, side by side.

  fha compare p-xxxxxxxxxx               Which facts of this person have records that disagree
  fha compare "Mary Smith" --fact birth  Every birth or baptism record in one table: what it says,
                                         when it was written, who told it, firsthand or not, and
                                         which records are copies of one another
  fha compare p-xxxxxxxxxx --fact death  death, marriage, parents, name, residence, or any claim type
  fha compare p-xxxxxxxxxx --accepted-only   Leave out records not yet reviewed
  fha compare p-xxxxxxxxxx --include-rejected   Also show rejected and superseded records
  fha compare p-xxxxxxxxxx --json        The same answer as machine-readable JSON

Two people side by side, for "is this the same Thomas?":

  fha compare p-xxxxxxxxxx p-yyyyyyyyyy  Names, dates, places, relatives and shared records in two
                                         columns: what cannot both be true of one person, what
                                         agrees, what only one of them has. The ruling is yours
  fha compare "Thomas Hartley" "Thos. Hartley"   Names work for both (--fact is for one person)

Read-only: nothing is written."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('person', metavar='p-id', help='The person, by ID or by full name')
    p.add_argument('other', metavar='p-id-2', nargs='?',
                   help='A second person: shows the two side by side')
    p.add_argument('--fact', metavar='FACT',
                   help='birth, death, marriage, parents, name, residence or any claim type '
                        '(default: list the facts whose records disagree)')
    p.add_argument('--accepted-only', action='store_true', dest='accepted_only',
                   help='Only accepted claims (default also shows suggested and disputed)')
    p.add_argument('--include-rejected', action='store_true', dest='include_rejected',
                   help='Also show rejected and superseded claims')
    p.add_argument('--json', action='store_true', dest='use_json', help='Machine-readable JSON output')
    p.add_argument('--root', metavar='PATH', help='Archive root (overrides auto-detection)')


def register(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        'compare',
        help='Every record about one fact of one person, or two people, side by side.',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    p.set_defaults(func=_run_compare)


def _run_compare(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE
    try:
        fha_config = load_fha_yaml(archive_root, strict=True)
    except FhaConfigError as e:
        print(f'ERROR: {e}', file=sys.stderr)
        return EXIT_FAILURE
    fact = args.fact.strip().lower() if args.fact else None
    if args.fact is not None and not fact:
        print('ERROR: --fact needs a word such as birth, death or marriage.', file=sys.stderr)
        return EXIT_ERRORS
    if args.other is not None:
        if fact:
            print('ERROR: --fact looks at one person. Leave it out to see two people side by side.',
                  file=sys.stderr)
            return EXIT_ERRORS
        result = run_compare_pair(archive_root, person=args.person, other=args.other,
                                  accepted_only=args.accepted_only, include_rejected=args.include_rejected)
        return _cmd_compare(result, use_json=args.use_json)
    result = run_compare(archive_root, fha_config, person=args.person, fact=fact,
                         accepted_only=args.accepted_only, include_rejected=args.include_rejected)
    return _cmd_compare(result, use_json=args.use_json)


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha compare', description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    _add_arguments(parser)
    return _run_compare(parser.parse_args(argv))


if __name__ == '__main__':
    sys.exit(_standalone_main())
