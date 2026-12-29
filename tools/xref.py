#!/usr/bin/env python3
"""
xref.py - fha xref: cross-reference pass over the claim index.

  fha xref [--around ID [ID ...]] [--include-suggested] [--root PATH]

Read-only candidate-suggestion tool (TOOLING §14a). Does not write to the
archive - it only prints candidate pairs for a human (or a future skill
layer) to confirm. Confirmation, link-writing, and question-spawning are out
of scope for this tool.

ALGORITHM
---------
For every person, group their accepted/parked claims by claim `type`
(relationship claims are further split by `subtype` - the *nature* of the bond,
e.g. biological vs. adoptive - this person's part, and who is at the other end of
the tie (`_ties_by_person`), since a person can be e.g. a child in one relationship claim
and a parent in another, a biological and an adoptive parent of the same child are
co-valid edges rather than a contradiction, and one couple's two children are two
ties). Within each group, every pair of claims from *different* sources that isn't
already linked via `claim_links` is a candidate:

  - negation polarity differs (`negated`)          -> contradiction candidate,
                                                        when bounds overlap and
                                                        (non-vital types) the two
                                                        claims don't name
                                                        different places; never
                                                        for `event`/`note`
  - bounds don't overlap, vital type                -> contradiction candidate
  - bounds don't overlap, substantive type           -> not a candidate
    (residence, occupation, ... recur by design, §8.2; non-overlapping dates
    are expected, not a conflict)
  - bounds overlap, vital/relationship/divorce type  -> corroboration candidate
  - vital type AND bounds overlap AND the recorded    -> contradiction candidate,
    places rule each other out                           though the dates agree
    (`_lib.compare_claim_places`, as `fha compare`)
  - the same, but the words cannot say whether the    -> `may disagree`: a pair to
    places are one or two, or a place is only read       read, never a contradiction
    out of a claim's wording ("born in Ohio")            by itself (#955)
  - bounds overlap, any other type                   -> corroboration candidate
    ONLY when something specific agrees (#245): see
    "WHAT COUNTS AS AGREEMENT" below. `event`/`note`
    never get one.

WHAT COUNTS AS AGREEMENT (#245)
-------------------------------
For a vital type, a relationship, or a divorce, the bucket a claim lands in
already says WHICH fact it is (this person's one birth; this bond with this
counterpart; this couple's divorce), so overlapping dates are enough to call
two claims a match, once a vital's places agree too ("THE PLACE OF A VITAL"
below). Every other type recurs: a person has many residences,
occupations, censuses, events. "Same person, same type, dates overlap" said
nothing there - and an undated claim gets unbounded bounds, so it overlapped
everything. One undated interview anecdote was proposed as corroborating
every other `event` on file for that man, and a bulk confirm wrote the links.

So for those types a pair is a candidate only when something specific
agrees (`_recurring_agreement`):

  - `event` / `note`: never - neither as corroborating nor, through a
    negation, as contradicting. The type says nothing about what the fact
    is; matching them up is a reading job for a person or an agent.
  - both claims carry a registered `place_id` and the ids differ: no - a
    registered place is a decision someone made. It also vetoes a town
    against its own county (two ids); that is an owner-reversible choice
    (#247 review), one line to flip in `_places_differ`.
  - both claims carry the same `place_id`, or the same normalized
    `place_text`: agrees, whatever the dates.
  - otherwise, two `place_text`s are compared by `_compare_place_texts`.
    SPEC §8 and §15 keep `place_text` as the source wrote it, so one town
    arrives as "Riverton, Ohio" and "Riverton, Hamilton Co., Ohio" - an exact
    comparison hid real pairs (two copies of one 1880 census entry), while no
    comparison at all offered "Riverton" 1880 against "Oakdale" 1880. A
    verdict of 'differ' (the towns plainly disagree: "Riverton" vs "Oakdale",
    "Riverton" vs "Riverside") vetoes. 'same' (a wording variant) or
    'no-signal' ("Ohio" vs "Riverton, Ohio": one side only names the larger
    area; "Suwałki" vs "Suwalki", "Riverton, OH", "St. Louis" vs "Saint
    Louis", "Rivertown": possibly one town spelled two ways) never admits a
    pair by itself - it falls through to the date test. The veto is kept
    gentle on purpose: wrongly calling one town two places hides a real
    match, while two same-name towns in different states ("Springfield,
    Ohio" / "Springfield, Illinois") only fall through to the date test.
  - both claims dated and the dates agree: agrees. Dates agree when both
    claims carry the IDENTICAL finite range (`1861/1865` twice - a war
    service, a long career - however wide), or when each date is no wider
    than `_CLOSE_DATE_MAX_YEARS` calendar years and they overlap. Three years
    admits "about 1880" (`1880~`, which edtf_bounds widens to 1879-1881) and
    a short range like `1905/1907`; it rules out an undated claim, an
    open-ended one (`[1906..]`, "from 1906 on"), and a decade or long span
    that is not the same span on both sides.
  - anything else: no.

The negated-vs-positive branch does NOT require agreement: a researched
absence is usually written undated and placeless ("did not serve; no roster
or pension record", "never left the old country"), and it is meant to be
weighed against every positive claim of that type. For a recurring type it is
a contradiction candidate unless the two claims name different places, read
through the same `_places_differ` test ("did not live in Topeka" and "lived in
Boston" can both be true; "never lived in Riverton" against "Riverton,
Hamilton Co., Ohio" is a real conflict). `event` and `note` never produce
one - "never went to sea" says nothing about a mortgage. Relationship and
divorce are held against each other by `_lib.compare_claim_places`: a
"did not divorce" about another town is no conflict. A vital's negation always
is one.

THE PLACE OF A VITAL
--------------------
Two births, deaths, marriages, baptisms or burials are held against each other
by `_lib.compare_claim_places`, the comparison `fha compare` and the site use:
"Kans." is Kansas, a town agrees with the county it sits in, and only two
places that rule each other out are a contradiction. "Breton County" beside
"Fairview, Kansas" may be one place or two, so such a pair is listed as
`may disagree`, for a person to read.

A claim that records no place at all may still name one in its `value` ("born
in Ohio"). That wording is free prose: a county mentioned in passing once made
a contradiction out of two records that agree (#955). So a place read from it
never contradicts anything by itself; at most the pair `may disagree`.

A claim with no `date_edtf` gets the unbounded
`('0001-01-01', '9999-12-31')` bounds from `edtf_bounds`, so an undated claim
always overlaps rather than being treated as conflicting.

MARRIAGE/DIVORCE BUCKETING (#63)
---------------------------------
`persons:` on a marriage/divorce claim is who the claim is ABOUT, not a
couple list (SPEC §8.3) - a certificate routinely names both sets of
parents alongside the couple. Bucketing by "every other named person"
(as this file once did) keys a six-person certificate by all five
bystanders, so it never matches a plain two-person claim of the *same*
marriage keyed by just the one spouse - two records of one marriage that
never get compared, and the tool's silence reads as "no contradictions"
rather than "couldn't tell". `_lib.spouse_parties` is the shared, already-
correct rule for "who does this claim say married whom" (also used by
`fha index`'s spouse edges and `fha gedcom`'s FAM grouping); every
marriage/divorce claim is read through it once, up front, before any
per-person bucketing:

  - `negated: true` (SPEC §8.6, a real "researched, did not happen") is
    always compared against every marriage/divorce claim this person has
    - checked on the claim's own `negated` field, never inferred from an
    empty party set - narrowed further to one counterpart's claims when
    `spouse_parties` did resolve a specific ex-partner.
  - A claim naming fewer than two people at all has no counterpart to be
    ambiguous ABOUT, negated or not - unchanged from before #63, it takes
    the same broad every-claim-of-this-type path a negation does.
  - A resolved couple (`spouse_parties` non-empty) buckets narrowly by that
    couple. `spouse_parties`'s serial case (`roles: spouse:` naming 3+ people,
    one claim recording successive marriages) buckets once per individual
    partner rather than once per whole remaining party set, the same way the
    `relationship` branch below already bundles several counterparts - so a
    claim naming {Jane, Mary} as this person's spouses still lands in the
    same bucket as a plain claim naming just {Mary}, instead of the two only
    matching a claim naming the exact same pair.
  - An unresolved, non-negated claim naming 2+ people (a roles-less
    certificate, or a `roles:` map that names fewer than two spouses) is
    AMBIGUOUS: comparing it against everything fabricates contradictions
    against unrelated marriages (a groom's own certificate "contradicting"
    his parents' wedding); comparing it against nothing is the original
    bug. It is excluded from every comparison bucket and listed instead in
    the Result's `unscoped` list, so the human can see it and add a
    `roles: spouse:` map to enable comparison.
  - A person named on the claim but not among its resolved parties (a
    witness, an informant, a parent on a certificate) never enters that
    claim into their own marriage/divorce bucket at all - the claim asserts
    nothing about their marital status.

OTHER VITAL-TYPE BUCKETING (#136's second deferred fix)
---------------------------------------------------------
The other vital types (`_VITAL_TYPES` minus marriage/divorce - birth, death,
baptism, burial) had the identical "everyone named shares a bucket" bug: a
mother's own birth claim and her son's birth claim - naming her under
`roles: {parent: [...]}` - landed in the same `('birth',)` bucket for her,
reading non-overlapping dates as a fabricated contradiction between two
different people's births. Fixed through `_lib.vital_subjects`: a claim is
bucketed under a named person only when they're among its resolved subjects
(the type's subject role - `child` for birth/baptism - when the claim names
one, otherwise whoever `roles:` left unroled, the ordinary shape for a death
record). A legacy claim naming AT MOST ONE person with no `roles:` map at
all (`vital_subjects` returns `None`) keeps the old broad behavior
unchanged - there is nobody else to be ambiguous about. A claim naming
TWO OR MORE people with no `roles:` map at all has not said which of them
the claim is about; `vital_subjects` returns `[]` for that shape (#126,
reopened) and the claim enters neither person's bucket - reported instead
in the Result's `unscoped` list (#172), the same treatment the ambiguous
marriage/divorce case above already gets, so the human sees it rather than
watching it vanish from every bucket with no trace. This applies EQUALLY
when that zero-role, 2+-person claim is `negated: true` (#173 follow-up,
second round). An earlier version of this fix treated a negated claim of
this shape as automatically "about everyone named" (modeled on the
marriage/divorce negation bullet above) - but that model does not transfer:
a marriage genuinely is a relationship BETWEEN the two people it names, so
treating a counterpart-less marriage claim as being about both is correct,
while a vital event (birth, death, baptism, burial) happens to exactly ONE
person. Negation flips the assertion's polarity, not which named person the
claim is about - a negated certificate naming the real subject alongside an
incidental bystander ("it wasn't A who died - B just happened to be there
too") is exactly as ambiguous as the positive version of the same claim, and
guessing "definitely about both" let a bystander's own unrelated, accepted
death claim read as "contradicting" a negation that was never about them.
So a negated case-2a claim is excluded into `unscoped` exactly like its
positive counterpart, until `roles: deceased:`/`child:` says who it is
actually about.

This scoping is deliberately NOT applied to a substantive type (`census`,
`residence`, `occupation`, ...): those claims legitimately role every
person on the record (`head`/`household_member`, ...), so `vital_subjects`
would find nobody unroled and wrongly empty every such claim's bucket
archive-wide; substantive types keep their original unscoped same-type
bucketing.

AROUND ONE RECORD
-----------------
On a large archive the whole list is tens of thousands of pairs, while the
question after a review is "what about the record I just reviewed?". `--around`
answers it with exactly the pairs of the whole list that have a claim of that
source, or that claim, on one side, or that stand under that person.

There is one set of rules, not two: `_run_xref_queries` reads fewer rows and
then runs the same code. A pair is made from one person's claims, so for a
source or a claim it reads every claim of everyone named on it (`_claims_near`),
and with each of those claims everyone it names, since who a claim is about is
read from all its people. Nothing else of the archive is read, apart from the
table `source_copies`, which is read whole, and the places'
other names and histories when a pair needs them.

What needs a decision comes first: contradictions, then `may disagree`, then
what agrees (`_DECIDE_FIRST`). Within each, the whole list's order.

UNREVIEWED CLAIMS
-----------------
A claim nobody has reviewed (`suggested`, no `reviewed:` date) is left out, and
the printed list says how many were. `--include-suggested` compares them too,
with each other as well, by the same rules, so that he can see whether another
record already backs a new fact. Every such pair is `unreviewed`, and says so
where it is printed: it is a lead, never a settled agreement or conflict.

CODE MAP
--------
  DB / root helpers - open_index_db, resolve_root_arg, both shared via _lib.py

  Classification
    _place_from_vital_value     - the place a vital claim's wording names, if any
    _classify_pair              - corroborates/contradicts/may disagree for one claim pair
    _recurring_agreement        - "same place or agreeing dates" test for recurring types (#245)
    _places_differ / _compare_place_texts
                                - "do these claims name two different places?" (ids, else
                                  as-written text compared town-first, token-subset)
    _follow_around              : the sources, claims and people `--around` was given
    _claims_near                : which claims `--around` has to read for them
    run_xref                    - group claims by person+type, pair, classify
                                   (marriage/divorce grouping uses _lib.spouse_parties,
                                   see "MARRIAGE/DIVORCE BUCKETING" above)

  CLI
    _fmt_claim                  - display formatting (uses _lib.fmt_id_display)
    _cmd_xref, register, _standalone_main
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).parent))

from _lib import (
    configure_utf8_stdout,
    EXIT_CLEAN,
    EXIT_FAILURE,
    NON_PARTY_ROLES,
    PLACES_AGREE,
    PLACES_DISAGREE,
    POWER_TIE_ROLES,
    PlaceReader,
    Result,
    SOCIAL_TIE_SUBTYPES,
    _MONTH_NAMES,
    _written_country,
    _written_state,
    edtf_bounds,
    fmt_id_display,
    fold_accents,
    index_person_survivor,
    merged_source_holder,
    normalize_id,
    normalize_place_text,
    place_text_cluster_key,
    open_index_db,
    resolve_root_arg,
    claim_relationship_nature,
    claim_role_pairs,
    relationship_claim_parties,
    role_meaning,
    source_copy_groups,
    spouse_parties,
    vital_subjects,
)

configure_utf8_stdout()

_VITAL_TYPES = {'birth', 'death', 'marriage', 'baptism', 'burial'}

# Types whose comparison bucket already pins down which single fact a claim is
# about, so overlapping dates are enough for a corroboration candidate. See
# the module docstring's "WHAT COUNTS AS AGREEMENT" section (#245).
_PINNED_TYPES = _VITAL_TYPES | {'divorce', 'relationship'}

# Incidental types (SPEC §8.2): the type says nothing about what the fact is,
# so two of them are never proposed as corroborating each other (#245).
_NO_CORROBORATION_TYPES = {'event', 'note'}

# The parts in a relationship whose tie is plain: the family tree's, and a brother's.
_TIED_PARTS = {'child', 'parent', 'spouse', 'sibling', *SOCIAL_TIE_SUBTYPES,
               *(role for sides in POWER_TIE_ROLES for role, _edge in sides)}

# How wide (in calendar years) each claim's date may be for a date match to
# count as agreement on a recurring type (#245). Three admits `1880~`.
_CLOSE_DATE_MAX_YEARS = 3

# Two records of one vital whose dates agree, but whose places may be one or two:
# the words cannot say, or a place is named only in a claim's wording. A pair for
# a person to read, not a contradiction (#955).
MAY_DISAGREE = 'may disagree'

# The order `--around` lists its pairs in.
_DECIDE_FIRST = ('contradicts', MAY_DISAGREE, 'corroborates')

# From this many pairs on, the whole list ends with a line about `--around`.
# An assistant is shown some 30,000 characters, which is about fifty pairs.
_LONG_LIST_PAIRS = 50

_REQUIRED_TABLES = ('persons', 'claims', 'sources', 'claim_persons', 'claim_links')


# ── Core query ────────────────────────────────────────────────────────────────


_LEADS_INTO_A_DATE = r'(?:(?:in|on|about|abt\.?|around|circa|ca?\.|before|after|between)\s+)'
_MONTH_OR_SEASON = (r'(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?)?(?:'
                    + '|'.join([*_MONTH_NAMES, 'spring', 'summer', 'autumn', 'fall', 'winter']) + r')\b\.?')

# A date in a claim's wording, with the words that lead into it: "in 1840", ", 3 May
# 1840", "in the spring of 1840", "in May". A town whose name holds a month or a season
# ("March, Ohio", "Spring Hill", "Cape May") is not a date.
_DATE_IN_WORDING_RE = re.compile(
    rf'(?<!\s),?\s+(?:{_LEADS_INTO_A_DATE}{{0,2}}(?:the\s+)?'
    rf'(?:{_MONTH_OR_SEASON}(?:\s+of)?(?:\s+\d{{1,2}}(?:st|nd|rd|th)?)?,?\s+)?\d{{4}}s?\b'
    rf'|{_LEADS_INTO_A_DATE}(?:the\s+)?{_MONTH_OR_SEASON}(?=\s*(?:[.;\n]|$)|\s+(?:in|at)\b))', re.I)

# The place after a claim's own verb. A marriage's "born 1812 in Ohio, married Margaret
# Cole" says where he was born, so it says nothing about the wedding. `\0` is a date
# taken out. A dot ends the place, but not in "St.", "Breton Co." or "N.Y.".
_PLACE_IN_WORDING_RES = {
    claim_type: re.compile(
        rf'(?:\b(?:{verb})[\s\0]+(?:in|at)\s+(?:the\s+)?'
        rf'|(?:\b{claim_type}\s*place|\bplace\s+of\s+{claim_type}|(?<!\w\s)\bplace)\s*:\s*)'
        r'((?:\b(?:st|mt|ft|co|[a-z])\.|[^.;\n()\0])+)', re.I)
    for claim_type, verb in (('birth', 'born'), ('death', 'died'), ('marriage', 'married'),
                             ('burial', 'buried'), ('baptism', 'baptized|baptised'))}

# What a wording says before the place's own name: "her home in Fairview", "town of
# Easton", "age 34 in Ohio". A name starts with a capital, or in a script that has
# none, after any house number: "12 Elm Street", but not "infancy" or "aged 9".
_BEFORE_THE_NAME_RE = re.compile(r"^(?:[a-z\d][\w'’-]*\s+)+(?:in|at|of)\s+(?=[^\W\d_a-z])")
_STARTS_A_NAME_RE = re.compile(r'(?:\d+\w*\s+)?[^\W\d_a-z]')


def _place_from_vital_value(claim_type: str, text: str | None) -> str:
    """The place a vital claim's free-prose `value` names for its own event
    ("born in ...", "birth place: ..."), or '' when it names none: "born in
    1840", "died in infancy", "died at age 34"."""
    # Dates come out first: "in" leads into a year as often as into a town.
    match = _PLACE_IN_WORDING_RES[claim_type].search(_DATE_IN_WORDING_RE.sub('\0', text or ''))
    words = _BEFORE_THE_NAME_RE.sub('', match.group(1).strip()) if match else ''
    parts = [part.strip() for part in words.split(',')]
    # The wording goes on after the place: "Easton, New York, daughter of ...".
    ends = next((n for n, part in enumerate(parts) if not _STARTS_A_NAME_RE.match(part)), len(parts))
    if not ends:
        # Typed without capitals, "ohio" and "easton, new york" still end in a
        # state or a country, and "infancy" doesn't. Two letters may be a word.
        ends = max((n for n, part in enumerate(parts, 1)
                    if len(part) > 3 and (_written_state(part) or _written_country(part))), default=0)
    return ', '.join(parts[:ends])


def _ties_by_person(people: list[tuple[str, str | None]], subtype: str | None) -> dict[str, list[tuple]]:
    """The ties a relationship claim makes, under each of its people: (the tie's
    nature, this person's part, who is at the other end). `people` is every
    (person, role) on the claim.

    A parent, child, spouse, friend or employer is tied to whom the family tree
    ties them to (`relationship_claim_parties`): a parent to the child, never to
    the other parent, so a record of one child says nothing about another, and
    whoever only told it to nobody. The tree draws nothing for a brother, who is
    tied to the others and to the child the record is about, nor for a grandparent
    or a stepmother, nor where nobody's part is written: `across` picks who those
    are tied to."""
    parts = [(p, role_meaning(r) if r else None) for p, r in people]
    parts = [(p, part) for p, part in parts if part not in NON_PARTY_ROLES]
    pairs = [(a, 'sibling', b, 'sibling') for a, part in parts if part == 'sibling'
             for b, theirs in parts if theirs in ('sibling', 'child')]
    for kind, parties in relationship_claim_parties(people, subtype):
        if kind == 'parentage':
            pairs += [(child, 'child', parent, 'parent') for child in parties[0] for parent in parties[1]]
        elif kind == 'power':
            pairs += parties
        else:
            pairs += [(a, kind, b, kind) for n, a in enumerate(parties) for b in parties[n + 1:]]
    ties: dict[str, list[tuple[str | None, str]]] = {}
    for a, part_a, b, part_b in pairs:
        if a != b:
            ties.setdefault(a, []).append((part_a, b))
            ties.setdefault(b, []).append((part_b, a))

    tied = set(ties)
    for person, part in parts:
        if person in tied and (part is None or part in _TIED_PARTS):
            continue
        others = [(p, theirs) for p, theirs in parts if p != person]
        across = next(filter(None, (
            [p for p, theirs in others if theirs in ('child', 'grandchild') and part not in ('child', 'grandchild', 'spouse')],
            [p for p, theirs in others if part != theirs == 'subject'],
            [p for p, theirs in others if part != theirs],
            [p for p, _theirs in others])), [])
        ties.setdefault(person, []).extend((part, p) for p in across)

    claim = {'type': 'relationship', 'subtype': subtype, 'roles': {role: p for p, role in people if role}}
    return {person: list(dict.fromkeys((claim_relationship_nature(claim, part), part, other) for part, other in found))
            for person, found in ties.items()}


def _with_place_from_wording(claim: dict) -> dict:
    """The claim, with the place its wording names when it records none."""
    if claim['place_id'] or claim['place_text']:
        return claim
    return {**claim, 'place_text': _place_from_vital_value(claim['type'], claim['value'])}


def _classify_pair(a: dict, b: dict, places: PlaceReader) -> str | None:
    """
    Return 'corroborates', 'contradicts', 'may disagree' (MAY_DISAGREE), or
    None (not a comparable pair) for a same-person, same-type pair.
    Overlapping dates are enough to corroborate only for `_PINNED_TYPES`;
    every other type goes through `_recurring_agreement` (#245).
    """
    a_min, a_max = edtf_bounds(a['date_edtf'])
    b_min, b_max = edtf_bounds(b['date_edtf'])
    bounds_overlap = a_min <= b_max and b_min <= a_max

    if not bounds_overlap:
        if a['type'] in _VITAL_TYPES:
            return 'contradicts'
        # Substantive types (residence, occupation, ...) are recurring by
        # design (§8.2) - non-overlapping dates are expected, not a conflict.
        return None

    if bool(a['negated']) != bool(b['negated']):
        # One claim asserts the fact happened, the other confirms it never
        # did, for the same place in time - that's a genuine conflict. (Vital
        # types always reach here: an undated negated claim gets unbounded
        # bounds, so it overlaps any dated positive claim of the same type.)
        # For repeatable substantive types (residence, occupation, ...) the
        # absence and the presence have to be about the *same* place - a
        # negated "did not reside in Topeka" doesn't conflict with a positive
        # "resided in Boston" the same year, since both can be true at once.
        if a['type'] in _PINNED_TYPES - _VITAL_TYPES:
            # relationship / divorce
            if places.compare(a, b) == PLACES_DISAGREE:
                return None
        elif a['type'] not in _VITAL_TYPES:
            # An undated "never went to sea" is not in conflict with every
            # other event on file (#245's contradiction-side twin).
            if a['type'] in _NO_CORROBORATION_TYPES:
                return None
            # Otherwise a researched absence is weighed against every
            # positive claim of the type - unless they name different places.
            if _places_differ(a, b):
                return None
        return 'contradicts'

    if a['type'] in _VITAL_TYPES:
        if places.compare(a, b) == PLACES_DISAGREE:
            return 'contradicts'
        if places.compare(_with_place_from_wording(a), _with_place_from_wording(b)) == PLACES_AGREE:
            return 'corroborates'
        return MAY_DISAGREE

    if a['type'] in _PINNED_TYPES:
        return 'corroborates'

    if _recurring_agreement(a, b, a_min, a_max, b_min, b_max):
        return 'corroborates'
    return None


def _year_span(lo: str, hi: str) -> int:
    """Calendar years an edtf_bounds pair covers (1880-01-01..1880-12-31 -> 1)."""
    return int(hi[:4]) - int(lo[:4]) + 1


_OPEN_MIN, _OPEN_MAX = edtf_bounds(None)

# Words that say what kind of place a token names, not which place: dropped
# before comparing two place texts ("Riverton City" is "Riverton").
_PLACE_FILLER_WORDS = frozenset({
    'city', 'county', 'township', 'twp', 'usa', 'us', 'united', 'states', 'of',
    'america',
})


def _place_part_tokens(part: str) -> set[str]:
    return set(place_text_cluster_key(part).split()) - _PLACE_FILLER_WORDS


_TOWN_LEADING_ABBREVIATIONS = {'st': 'saint', 'mt': 'mount', 'ft': 'fort'}
# difflib ratio at or above which two town names read as one name spelled
# two ways ("Riverton" / "Rivertown" / "Riverten"), while "Riverton" /
# "Riverside", "Fairview" / "Fairfield" and "Newton" / "Newport" stay apart.
_TOWN_VARIANT_RATIO = 0.8


def _town_key(text: str | None) -> str:
    """The town part of an as-written place text, folded for spelling
    variants: first comma part, cut before any "(", accents folded
    (Suwałki -> suwalki, München -> munchen, and "ue" -> "u" for Muenchen),
    a leading St/Mt/Ft spelled out, filler words dropped."""
    first = (text or '').split(',')[0].split('(')[0]
    folded = fold_accents(first).lower()
    folded = folded.replace('ue', 'u')
    words = [w for w in re.sub(r'[^\w\s]', ' ', folded).split()
             if w not in _PLACE_FILLER_WORDS]
    if words:
        words[0] = _TOWN_LEADING_ABBREVIATIONS.get(words[0], words[0])
    return ' '.join(words)


def _towns_are_variants(text_a: str | None, text_b: str | None) -> bool:
    """Whether two place texts' towns could be one town written two ways:
    equal once folded, one a run of whole words inside the other ("farm
    outside Riverton" / "Riverton", "farm outside New York" / "New York"),
    or close spellings by difflib ratio."""
    town_a, town_b = sorted((_town_key(text_a), _town_key(text_b)))
    if not town_a or not town_b:
        return False
    if (town_a == town_b or f' {town_a} ' in f' {town_b} '
            or f' {town_b} ' in f' {town_a} '):
        return True
    return difflib.SequenceMatcher(None, town_a, town_b).ratio() >= _TOWN_VARIANT_RATIO


def _compare_place_texts(text_a: str | None, text_b: str | None) -> str:
    """
    Compare two as-written place texts: 'same', 'differ', or 'no-signal'.

    Each text is split on commas into parts (town first, then the larger
    areas), and each part into tokens through `_lib.place_text_cluster_key`
    ("Co." -> "County", punctuation dropped) minus `_PLACE_FILLER_WORDS`.

      - the towns (first parts) agree, or one side is the comma-less form of
        the other ("Riverton Ohio" / "Riverton, Ohio"), AND the shorter
        text's tokens all appear in the longer's -> 'same':
          "Riverton, Ohio" / "Riverton, Hamilton Co., Ohio"
          "Fairview City, Breton, Kansas" / "Fairview, Breton County, Kansas"
          "Fairview" / "Fairview, Breton County, Kansas"
      - one side names only a larger area the other lies in -> 'no-signal':
          "Ohio" / "Riverton, Ohio"; "Hamilton, Ohio" / "Riverton, Hamilton
          Co., Ohio" (a town called Hamilton, or the county? can't tell)
      - the towns agree but the rest of the words don't line up -> never
        'differ', only 'no-signal' ("Riverton, Ohio" / "Riverton, OH";
        "Springfield, Ohio" / "Springfield, Illinois" - same-name towns in
        two states fall through to the date test)
      - the towns disagree, but `_towns_are_variants` says they may be one
        town written two ways -> 'no-signal' (Suwałki / Suwalki; Muenchen /
        München; St. Louis / Saint Louis; Riverton / Rivertown; "farm
        outside Riverton" / "Riverton, Ohio"; "Riverton (Hamilton County),
        Ohio"; also York / New York, accepted)
      - anything else -> 'differ':
          "Riverton" / "Oakdale"; "Riverton, Ohio" / "Oakdale, Ohio";
          "Riverton" / "Riverside"; "Fairview" / "Fairfield"
      - either side empty -> 'no-signal'.

    Callers treat only 'differ' as meaningful (a veto); 'same' and
    'no-signal' never admit a pair on their own (#245).
    """
    parts_a = [t for t in (_place_part_tokens(x) for x in (text_a or '').split(',')) if t]
    parts_b = [t for t in (_place_part_tokens(x) for x in (text_b or '').split(',')) if t]
    if not parts_a or not parts_b:
        return 'no-signal'
    all_a, all_b = set().union(*parts_a), set().union(*parts_b)
    small, big = (all_a, all_b) if len(all_a) <= len(all_b) else (all_b, all_a)
    if parts_a[0] == parts_b[0]:
        # The towns agree: never a veto, whatever the rest says.
        return 'same' if small <= big else 'no-signal'
    rest_a, rest_b = set().union(*parts_a[1:]), set().union(*parts_b[1:])
    if all_a <= rest_b or all_b <= rest_a:
        return 'no-signal'
    commaless = (
        (len(parts_a) == 1 and parts_a[0] <= all_b and parts_b[0] <= parts_a[0])
        or (len(parts_b) == 1 and parts_b[0] <= all_a and parts_a[0] <= parts_b[0])
    )
    if commaless and small <= big:
        return 'same'
    return 'no-signal' if _towns_are_variants(text_a, text_b) else 'differ'


def _places_differ(a: dict, b: dict) -> bool:
    """Whether two claims name two different places: different registered
    `place_id`s (a town and its own county included - owner-reversible, #247
    review), or, short of two ids, two `place_text`s `_compare_place_texts`
    calls 'differ'."""
    if a['place_id'] and b['place_id']:
        return a['place_id'] != b['place_id']
    if normalize_place_text(a['place_text']) == normalize_place_text(b['place_text']):
        return False
    return _compare_place_texts(a['place_text'], b['place_text']) == 'differ'


def _recurring_agreement(a: dict, b: dict, a_min: str, a_max: str,
                         b_min: str, b_max: str) -> bool:
    """
    Whether two claims of a recurring type (residence, occupation, census,
    ...) whose dates already overlap say something specific in common: the
    same place, or dates that agree. Gates corroboration only. See the module
    docstring's "WHAT COUNTS AS AGREEMENT" section (#245).
    """
    if a['type'] in _NO_CORROBORATION_TYPES:
        return False

    if a['place_id'] and b['place_id']:
        # Two registered places: the ids decide. Different ids (a town vs
        # its county included) veto.
        return a['place_id'] == b['place_id']
    text_a = normalize_place_text(a['place_text'])
    text_b = normalize_place_text(b['place_text'])
    if text_a and text_a == text_b:
        return True
    if _places_differ(a, b):
        return False
    # A wording variant of one place, or no signal either way, proves
    # nothing on its own (SPEC §8, §15: place_text is as the source wrote
    # it) - the dates decide.

    if not (a['date_edtf'] and b['date_edtf']):
        return False
    if (a_min, a_max) == (b_min, b_max) and a_min != _OPEN_MIN and a_max != _OPEN_MAX:
        # The identical finite range on both sides (1861/1865 twice), however
        # wide - not an open-ended one.
        return True
    return (_year_span(a_min, a_max) <= _CLOSE_DATE_MAX_YEARS
            and _year_span(b_min, b_max) <= _CLOSE_DATE_MAX_YEARS)


# "One of these ids", as one parameter however many there are: a list of
# question marks has a limit, and a family tree import holds thousands of claims.
_AMONG = 'IN (SELECT value FROM json_each(?))'


# A claim nobody has looked at yet (SPEC §8.1), as a condition on `claims c`.
_UNREVIEWED = "(c.status = 'suggested' AND COALESCE(c.reviewed, '') = '')"


class _Around(NamedTuple):
    """What `--around` was asked about: people, and claims (a source is its claims)."""
    people: set[str]
    claims: set[str]


def _follow_around(conn: sqlite3.Connection, asked: list[str], result: Result) -> _Around | None:
    """The people and claims the given ids stand for. A merged person or source
    is followed to the record that stays, with a line saying so. None, with the
    error on `result`, when the index holds no such source, claim or person."""
    around = _Around(set(), set())
    shown = []
    for raw in asked:
        given = normalize_id(raw)
        record = index_person_survivor(conn, given)
        if conn.execute('SELECT 1 FROM persons WHERE id = ?', (record,)).fetchone():
            around.people.add(record)
        elif conn.execute('SELECT 1 FROM claims WHERE id = ?', (record,)).fetchone():
            around.claims.add(record)
        else:
            if not conn.execute('SELECT 1 FROM sources WHERE id = ?', (record,)).fetchone():
                record = merged_source_holder(conn, given)
            if record is None:
                result.ok, result.exit_code = False, EXIT_FAILURE
                result.add('error', f'{raw} is not a source, claim or person in the index. Check the ID '
                                    'with `fha find`; if the record is new, run `fha index` first.')
                return None
            around.claims.update(
                row['id'] for row in conn.execute('SELECT id FROM claims WHERE source_id = ?', (record,)))
        if record != given:
            result.add('info', f'{fmt_id_display(given)} was merged into {fmt_id_display(record)}; '
                               f'showing the pairs around {fmt_id_display(record)}.')
        shown.append(fmt_id_display(record))
    result.data['around'] = list(dict.fromkeys(shown))
    return around


def _claims_near(conn: sqlite3.Connection, around: _Around) -> tuple[set[str], set[str]]:
    """(the people whose claims can make a pair `--around` asks for, every claim
    of theirs): the people asked about and everyone on a claim asked about."""
    people = around.people | {row['person_id'] for row in conn.execute(
        f'SELECT person_id FROM claim_persons WHERE claim_id {_AMONG}', (json.dumps(sorted(around.claims)),))}
    claims = around.claims | {row['claim_id'] for row in conn.execute(
        f'SELECT claim_id FROM claim_persons WHERE person_id {_AMONG}', (json.dumps(sorted(people)),))}
    return people, claims


def run_xref(archive_root: Path, around: list[str] | None = None, *,
             with_drafts: bool = False, include_suggested: bool = False) -> Result:
    """
    Find corroboration/contradiction candidate claim pairs.

    `around` (source, claim or person ids) keeps only the pairs around those
    records, what needs a decision first (the module docstring's "AROUND ONE
    RECORD"), so a person can head a group of contradictions and, further down,
    a group of pairs that agree. `data['around']` is then the ids, merged ones
    followed.

    `with_drafts` also holds the facts `around` asks for against the others when
    nobody has looked at them yet (`status: suggested`, no `reviewed:` date).
    The workbench's Review page uses it to show, beside a drafted fact, what the
    accepted facts say. Two drafts are never paired with each other: neither
    says anything the archive holds yet.

    `include_suggested` compares every claim nobody has looked at yet, with each
    other too (the module docstring's "UNREVIEWED CLAIMS"). It covers what
    `with_drafts` asks for and more.

    Returns a `Result` whose `data` is {'status': 'ok'|'failed', 'groups':
    [{'person_id', 'person_name', 'pairs': [{'kind', 'claim_a', 'claim_b',
    'unreviewed'}, …]}, …], 'unscoped': [{'claim', 'persons'}, …],
    'unreviewed_left_out': int}. A pair is `unreviewed` when nobody has looked at
    one of its claims yet: whatever its `kind`, it settles nothing, so nothing
    may be written into the records from it without a person's decision.
    `unreviewed_left_out` counts the claims left out for that reason: in the
    whole archive, or among the claims `around` would have read.  Result exposes dict-style
    access (_lib.py), so callers and tests keep reading `result['status']` /
    `result['groups']` unchanged.

    Each claim dict embedded in a pair (or in `unscoped`) carries: id,
    source_id, source_title, type, date_edtf, place_text, value, `negated`,
    `unreviewed`, and
    `place_shown`: the place as the claim wrote it, else the registered place's
    whole path, so two towns of one name look like two.

    `unscoped` is the secondary "here's what I couldn't do" list (matching
    `run_index`'s `unreadable_records`/warnings shape) - claims left out of
    every comparison bucket in `groups` rather than risking a fabricated
    contradiction, reported here so a human can see them instead of the
    claim just vanishing. Two shapes populate it: marriage/divorce claims
    naming 2+ people where `_lib.spouse_parties` could not tell the couple
    from everyone else named on the claim (#63; see the module docstring's
    "MARRIAGE/DIVORCE BUCKETING" section), and death/burial/baptism claims
    naming 2+ people with no `roles:` map at all - `_lib.vital_subjects`'s
    case 2a, the same zero-role-signal shape `fha lint`'s W132 reports (#172;
    see "OTHER VITAL-TYPE BUCKETING"). Each entry's `persons` is the display
    names of everyone the claim names, in claim order; `claim['type']` tells
    the two shapes apart for anyone reading the list programmatically.
    """
    conn = open_index_db(archive_root, _REQUIRED_TABLES)
    if conn is None:
        return Result(ok=False, exit_code=EXIT_FAILURE,
                      data={'status': 'failed', 'groups': [], 'unscoped': []})

    try:
        result = Result()
        asked = None
        if around is not None:
            asked = _follow_around(conn, around, result)
            if asked is None:
                result.data = {'status': 'failed', 'groups': [], 'unscoped': []}
                return result
        result.data.update(_run_xref_queries(conn, asked, with_drafts, include_suggested))
        return result
    except sqlite3.OperationalError:
        print(
            'ERROR: .cache/index.sqlite is unreadable or has an incompatible schema. '
            'Run `fha index` to rebuild.',
            file=sys.stderr,
        )
        return Result(ok=False, exit_code=EXIT_FAILURE,
                      data={'status': 'failed', 'groups': [], 'unscoped': []})
    finally:
        conn.close()


def _run_xref_queries(conn: sqlite3.Connection, around: _Around | None = None,
                      with_drafts: bool = False, include_suggested: bool = False) -> dict:
    """`run_xref`'s `data`: every pair, or only those around some records."""
    near_people, near_claims = _claims_near(conn, around) if around else (set(), set())

    def _rows(sql: str, where: str, ids, order: str = '') -> sqlite3.Cursor:
        """Every row for the whole list; for `--around` those of `ids` only."""
        if around is None:
            return conn.execute(f'{sql} {order}')
        return conn.execute(f'{sql} {where} {_AMONG} {order}', (json.dumps(sorted(ids)),))

    not_looked_at: set[str] = set()
    drafts: set[str] = set()
    if not include_suggested:
        not_looked_at = {row['id'] for row in _rows(
            f'SELECT id FROM claims c WHERE {_UNREVIEWED}', 'AND id', near_claims)}
        if around and with_drafts:
            drafts = not_looked_at & around.claims
            near_claims -= not_looked_at - drafts       # the drafts nobody asked about stay out

    claims_by_id = {
        row['id']: dict(row)
        for row in _rows(
            f'''
            SELECT c.id, c.source_id, c.type, c.subtype, c.date_edtf, c.place_id, c.place_text,
                   COALESCE(NULLIF(c.place_text, ''), NULLIF(p.hierarchy, ''), p.name) AS place_shown,
                   c.value, c.negated, {_UNREVIEWED} AS unreviewed
            FROM claims c LEFT JOIN places p ON p.id = c.place_id
            WHERE (c.status = 'accepted' OR (c.status = 'suggested' AND (
                   {int(include_suggested or bool(drafts))} OR COALESCE(c.reviewed, '') != '')))
            ''', 'AND c.id', near_claims
        )
    }
    source_titles = {
        row['id']: row['title'] for row in _rows(
            'SELECT id, title FROM sources', 'WHERE id', {c['source_id'] for c in claims_by_id.values()})
    }
    for claim in claims_by_id.values():
        claim['source_title'] = source_titles.get(claim['source_id'], claim['source_id'])
        claim['unreviewed'] = bool(claim['unreviewed'])

    claims_by_person: dict[str, list[str]] = {}
    claim_persons: dict[str, list[str]] = {}
    claim_role: dict[tuple[str, str], str] = {}
    # ORDER BY position: _lib.spouse_parties reads "the claim's people paired
    # with their role, in the claim's own order" - it only matters for its
    # first-occurrence-wins duplicate handling, but that is the contract the
    # rest of the codebase (fha index, fha gedcom) already relies on, so xref
    # reads claim_persons the same way rather than trusting sqlite's
    # unspecified default row order. The rowid settles the rows of one position,
    # so `--around`, which reads through a lookup, puts a pair's two sides the
    # way round the whole list does.
    for row in _rows('SELECT claim_id, person_id, role FROM claim_persons',
                     'WHERE claim_id', claims_by_id, 'ORDER BY position, rowid'):
        if row['claim_id'] not in claims_by_id:
            continue
        claims_by_person.setdefault(row['person_id'], []).append(row['claim_id'])
        claim_persons.setdefault(row['claim_id'], []).append(row['person_id'])
        # The role column holds every role this person carries on the claim
        # (#266); `claim_role_pairs` splits it where the rules read it.
        # First occurrence's row wins, same as claim_persons/claims_by_person
        # just above and the same contract vital_subjects/spouse_parties
        # document for their own input - `persons: [P-a, "[[Alice Smith]]"]`
        # is one person written twice, and a plain assignment here would let
        # the LAST row silently overwrite an earlier, correct role (e.g. the
        # birth subject's `child` role) with a duplicate row's blank or
        # different one.
        claim_role.setdefault((row['claim_id'], row['person_id']), row['role'])

    linked_pairs: set[frozenset[str]] = set()
    for row in _rows('SELECT claim_id, target_id FROM claim_links', 'WHERE claim_id', claims_by_id):
        linked_pairs.add(frozenset((row['claim_id'], row['target_id'])))

    person_names = {row['id']: row['name'] for row in _rows(
        'SELECT id, name FROM persons', 'WHERE id', set(claims_by_person))}
    copy_groups = source_copy_groups(conn)
    places = PlaceReader(conn)      # one reading of the registry for every pair

    _COUNTERPART_VITAL_TYPES = {'marriage', 'divorce'}

    # Who each marriage/divorce claim actually names as the couple, read
    # through the shared _lib.spouse_parties rule (see the module docstring's
    # "MARRIAGE/DIVORCE BUCKETING" section for the full reasoning behind
    # #63's fix). Computed once per claim, up front - who a claim names as a
    # couple does not depend on whose bucket is being built, and every
    # person named on the claim needs the same answer.
    #
    # `unscoped_claim_ids` collects the AMBIGUOUS claims: 2+ distinct people
    # named, not negated, and spouse_parties still could not tell the couple
    # from everyone else on the record (a roles-less certificate, or a
    # roles: map naming fewer than two spouses). That is deliberately a
    # narrower test than "spouse_parties resolved nothing" - a claim naming
    # fewer than two people has no counterpart to be ambiguous ABOUT (it
    # takes the same broad every-claim-of-this-type path a negation does,
    # preserved below exactly as before #63), and a genuine negation (SPEC
    # §8.6) is a real, on-purpose absence, not an unscoped certificate - so
    # it is read off the claim's own `negated` field, never inferred from an
    # empty party set. Only the true "certificate could name any of several
    # people" case is ambiguous: comparing it against everything fabricates
    # contradictions against unrelated marriages (the #63 repro: a groom's
    # own certificate "contradicting" his parents' wedding); comparing it
    # against nothing is the original #63 bug (two records of one marriage
    # that never get compared). Excluded from every bucket below and
    # reported back in the Result's `unscoped` list instead.
    claim_parties: dict[str, list[str]] = {}
    unscoped_claim_ids: set[str] = set()
    for cid, claim in claims_by_id.items():
        if claim['type'] not in _COUNTERPART_VITAL_TYPES:
            continue
        persons_with_roles = claim_role_pairs(
            (pid, claim_role.get((cid, pid))) for pid in claim_persons.get(cid, [])
        )
        parties = spouse_parties(persons_with_roles)
        claim_parties[cid] = parties
        named = set(claim_persons.get(cid, []))
        if not parties and not claim['negated'] and len(named) >= 2:
            unscoped_claim_ids.add(cid)

    # Who each OTHER vital claim (birth/death/baptism/burial - _VITAL_TYPES
    # minus the couple types already handled above) is actually a record OF,
    # read through the shared `_lib.vital_subjects` rule (see the module
    # docstring's reasoning for #63, extended here to the same bug one level
    # over: #126 is a mother's own summary box reading `Born: 1888` off her
    # SON's birth certificate because `persons:` names her as a parent on it;
    # the identical shape here is her birth claim and his birth claim landing
    # in the same `('birth',)` bucket and being compared as if they were two
    # records of HER birth, because bucketing this branch used to key on
    # "every person named" the same way marriage/divorce did before #63.
    #
    # Deliberately scoped to _VITAL_TYPES only, NOT every non-relationship,
    # non-couple type. `vital_subjects` answers "who does this claim have no
    # OTHER role for" (VITAL_SUBJECT_ROLES, or - lacking that - whoever the
    # roles: map left unroled) - a rule written for records that name exactly
    # one kind of subject and cast everyone else as a bystander. A substantive
    # claim like census or residence has no such shape: `roles: {head: [...],
    # household_member: [...]}` legitimately roles EVERY person on the
    # record, so vital_subjects would find nobody unroled and return `[]` for
    # every one of them - silently emptying every substantive claim's bucket
    # and making `fha xref` report no candidates at all for census/occupation/
    # residence/etc. Substantive types keep their original, unscoped
    # same-type bucketing; only the four genuine vital record types (where
    # exactly one kind of "whose own X is this" question has an answer) are
    # scoped this way.
    # Computed once per claim, up front, for the same reason claim_parties is:
    # who a claim is a vital record of does not depend on whose bucket is
    # being built.
    #
    # `unscoped_vital_claim_ids` is this branch's twin of `unscoped_claim_ids`
    # above (#172): a death/burial/baptism claim naming 2+ people with NO
    # `roles:` map at all is `vital_subjects`'s case 2a - the exact
    # zero-role-signal shape `fha lint`'s W132 reports - and has not said
    # which of them it is a record of, any more than a roles-less marriage
    # certificate has said which two people married. `subjects == []` alone
    # is not enough to tell case 2a from case 5 (some role present, but
    # resolving to no subject either - a claim that DID answer the question,
    # just not in any of these people's favor); testing `not any(role for
    # _, role in persons_with_roles)` alongside it is what W132 does to tell
    # the two apart, reused here rather than re-derived a third time.
    #
    # Applies identically regardless of the claim's `negated` field (#173
    # follow-up, second round - see the module docstring's "OTHER VITAL-TYPE
    # BUCKETING" section for the full reasoning). A first pass at #173's
    # follow-up let a negated case 2a claim skip this set entirely, modeled
    # on the marriage/divorce negation bullet above - but a negated claim
    # naming a genuine subject and an incidental bystander with no `roles:`
    # map is exactly as ambiguous as the positive version of the same shape;
    # negation says the event didn't happen, not which named person it
    # didn't happen TO. Guessing "about everyone named" there let a
    # bystander's own real, accepted death claim read as contradicting a
    # negation that was never about them - so this stays a plain headcount
    # test with no polarity check, and `claim_vital_subjects[cid]` is always
    # `subjects` as `vital_subjects` returned it, never overridden to `None`.
    #
    # Covers both `accepted` and parked claims (`suggested` with a
    # `reviewed:` date, SPEC §8.1), matching every other comparison `fha xref`
    # makes (the module-level query above already restricts `claims_by_id`
    # to those two) - a claim that dropped
    # out of every bucket here is a claim this tool compared nothing
    # against, whether or not it has cleared review yet. `fha lint`'s W132
    # matches this same accepted-or-parked, either-polarity scope for
    # its own case 2a check, so a human always has exactly one path (`roles:
    # deceased:`/`child:`) to resolve an ambiguous claim of this shape,
    # whichever tool surfaces it first.
    _OTHER_VITAL_TYPES = _VITAL_TYPES - _COUNTERPART_VITAL_TYPES
    claim_vital_subjects: dict[str, list[str] | None] = {}
    unscoped_vital_claim_ids: set[str] = set()
    for cid, claim in claims_by_id.items():
        if claim['type'] not in _OTHER_VITAL_TYPES:
            continue
        persons_with_roles = claim_role_pairs(
            (pid, claim_role.get((cid, pid))) for pid in claim_persons.get(cid, [])
        )
        subjects = vital_subjects(claim['type'], persons_with_roles)
        claim_vital_subjects[cid] = subjects
        if subjects == [] and not any(role for _pid, role in persons_with_roles):
            unscoped_vital_claim_ids.add(cid)

    # Read once per claim: everyone named on it shares the answer.
    claim_ties = {
        cid: _ties_by_person(claim_role_pairs(
            (pid, claim_role.get((cid, pid))) for pid in claim_persons.get(cid, [])), claim['subtype'])
        for cid, claim in claims_by_id.items() if claim['type'] == 'relationship'
    }

    groups = []
    for person_id, claim_ids in sorted(claims_by_person.items()):
        if around and person_id not in near_people:
            continue        # on a claim read for someone else: not all of theirs were read
        by_group: dict[tuple, list[str]] = {}
        # Marriage/divorce claims with no specific counterpart identified -
        # a genuine negation naming no ex-partner, or (preserved from before
        # #63) a claim naming fewer than two people at all - compared
        # against every claim of that type for this person instead of just
        # one counterpart's bucket. Ambiguous claims do NOT land here (see
        # unscoped_claim_ids above); they are excluded from this loop
        # entirely.
        no_counterpart: dict[str, list[str]] = {}
        all_of_type: dict[str, list[str]] = {}
        for cid in claim_ids:
            claim = claims_by_id[cid]
            if claim['type'] == 'relationship':
                # A person can be e.g. a child in one relationship claim and a
                # parent in another - only pair claims with the same subtype
                # (nature) and this person's part, so a biological and an
                # adoptive parent of the same child never read as a contradiction.
                # A claim can bundle several ties at once (e.g. roles: child:
                # [P2, P3]), so it's bucketed once per tie rather than once per
                # whole set - otherwise a claim naming {P2, P3} would never
                # compare against one naming only {P2}. `claim_role_pairs`
                # gives each of a person's roles by itself (#266 review), so an
                # informant who is also the parent meets a plain parent claim.
                for tie in claim_ties[cid].get(person_id, ()):
                    by_group.setdefault((claim['type'], *tie), []).append(cid)
            elif claim['type'] in _COUNTERPART_VITAL_TYPES:
                parties = claim_parties.get(cid, [])
                if parties and person_id not in parties:
                    # Named on the claim (a witness, an informant, a parent
                    # on a certificate) but not one of the people
                    # spouse_parties actually names as married - this claim
                    # asserts nothing about THIS person's own marital
                    # status, so it does not enter their marriage/divorce
                    # bucket at all (#63's second open question). Without
                    # this skip, a certificate would still land in the
                    # parents' buckets too and could be compared against
                    # claims about their own, unrelated marriage - the same
                    # fabrication risk the ambiguous case guards against,
                    # just reached from the other direction.
                    continue
                if cid in unscoped_claim_ids:
                    # Ambiguous - already collected above, reported via
                    # `unscoped` instead of being forced into a bucket here.
                    continue
                # Everything else (a resolved couple, a genuine negation
                # with or without a specific ex-partner, or - unchanged from
                # before #63 - a claim naming fewer than two people at all)
                # buckets by counterpart the same way: narrow when
                # spouse_parties named one, broad (no_counterpart, compared
                # against every claim of this type) when it didn't.
                all_of_type.setdefault(claim['type'], []).append(cid)
                others = [p for p in parties if p != person_id]
                if others:
                    # Bucketed once per individual partner, not once per
                    # whole remaining party set - same reasoning as the
                    # relationship branch above. spouse_parties' serial case
                    # (roles: spouse: naming 3+ people, SPEC §8.3) leaves
                    # `others` with 2+ entries for this person; keying on the
                    # full frozenset would bucket that claim only against
                    # another claim naming the exact same set of partners,
                    # so a plain claim recording just one of those marriages
                    # (`roles: spouse:` naming this person and just one of
                    # the 2+) would never land in the same bucket - the same
                    # missed-comparison shape #63 fixed, reintroduced one
                    # level up.
                    for other in others:
                        key = (claim['type'], other)
                        by_group.setdefault(key, []).append(cid)
                else:
                    no_counterpart.setdefault(claim['type'], []).append(cid)
            else:
                subjects = claim_vital_subjects.get(cid)
                if subjects is not None and person_id not in subjects:
                    # Named on the claim (a parent, a witness, an informant)
                    # but not the person(s) `vital_subjects` says it's a
                    # record OF - this claim asserts nothing about THIS
                    # person's own birth/death/etc., so it does not enter
                    # their vitals bucket at all (#126's xref twin, same
                    # skip the marriage/divorce branch above already takes
                    # for spouse_parties). `None` here is the legacy vital
                    # claim naming at most one person with no roles: map (or
                    # any non-vital substantive type never looked up above),
                    # which keeps the old broad behavior unchanged - there is
                    # nobody else to be ambiguous about, negated or not
                    # (`vital_subjects` case 2). A vital claim naming two or
                    # more people with no roles: map at all - negated or
                    # positive alike (#173 follow-up, second round) - is NOT
                    # this case: `subjects` stays `[]`, so the `continue`
                    # above fires for everyone it names (#126, reopened) -
                    # the claim has not said whose vital it is, and negation
                    # only flips whether the event happened, not which named
                    # person it happened to. That zero-role-signal shape
                    # (case 2a, `unscoped_vital_claim_ids` above) is already
                    # reported in the Result's `unscoped` list rather than
                    # just dropped here (#172) - this `continue` still
                    # empties every person's bucket for it, but the claim
                    # itself is no longer untraceable.
                    continue
                key = (claim['type'],)
                by_group.setdefault(key, []).append(cid)

        pairs = []
        seen_pairs: set[frozenset[str]] = set()

        def _try_pair(cid_a: str, cid_b: str) -> None:
            pair_key = frozenset((cid_a, cid_b))
            if around and person_id not in around.people and not pair_key & around.claims:
                return
            if pair_key in seen_pairs or pair_key <= drafts:
                return
            seen_pairs.add(pair_key)
            claim_a, claim_b = claims_by_id[cid_a], claims_by_id[cid_b]
            if claim_a['source_id'] == claim_b['source_id']:
                return
            if pair_key in linked_pairs:
                return
            kind = _classify_pair(claim_a, claim_b, places)
            if kind is None:
                return
            # Two copies of one record (`copy_of:`) are one witness: their
            # claims never corroborate each other (SPEC §8.5). Copies that
            # disagree are still a contradiction to look at.
            copy_a = copy_groups.get(claim_a['source_id'])
            if kind == 'corroborates' and copy_a \
                    and copy_a == copy_groups.get(claim_b['source_id']):
                return
            pairs.append({
                'kind': kind,
                'claim_a': claim_a,
                'claim_b': claim_b,
                'unreviewed': claim_a['unreviewed'] or claim_b['unreviewed'],
            })

        for ids in by_group.values():
            ids = sorted(set(ids))
            # A relationship claim can land in more than one per-counterpart
            # bucket; _try_pair dedupes via seen_pairs.
            if around and person_id not in around.people:
                # Only pairs with a claim asked about on one side: a person with
                # a thousand facts of one kind is not gone through in pairs.
                for one in around.claims.intersection(ids):
                    for other in ids:
                        if other != one:
                            _try_pair(min(one, other), max(one, other))
                continue
            for i in range(len(ids)):
                for j in range(i + 1, len(ids)):
                    _try_pair(ids[i], ids[j])

        for ctype, no_ids in no_counterpart.items():
            for cid_a in no_ids:
                for cid_b in all_of_type.get(ctype, []):
                    if cid_a == cid_b:
                        continue
                    _try_pair(cid_a, cid_b)

        if pairs:
            pairs.sort(key=lambda p: (p['claim_a']['type'], p['claim_a']['id'], p['claim_b']['id']))
            groups.append({
                'person_id': person_id,
                'person_name': person_names.get(person_id, person_id),
                'pairs': pairs,
            })

    groups.sort(key=lambda g: g['person_name'] or '')
    if around:
        groups = [{**group, 'pairs': pairs} for kind in _DECIDE_FIRST for group in groups
                  if (pairs := [pair for pair in group['pairs'] if pair['kind'] == kind])]

    # Sorted by claim id for stable output - unscoped_claim_ids and
    # unscoped_vital_claim_ids were both built as sets while walking
    # claims_by_id, whose order sqlite does not guarantee. The two sets are
    # disjoint (marriage/divorce vs. the other four vital types never share a
    # claim `type`), so the union below adds no claim twice; the CLI tells
    # them apart afterward by each entry's own `claim['type']`.
    unscoped = [
        {
            'claim': claims_by_id[cid],
            # dict.fromkeys dedupes while keeping first-seen order - a claim
            # can name the same person twice (an alias written two ways,
            # `_lib.spouse_parties`'s own documented duplicate-handling
            # case), and claim_persons stores a row per entry with no
            # UNIQUE constraint to stop it, so without this a repeated
            # person shows up twice in the "Names ..." list below.
            'persons': [
                person_names.get(pid, pid)
                for pid in dict.fromkeys(claim_persons.get(cid, []))
            ],
        }
        for cid in sorted(unscoped_claim_ids | unscoped_vital_claim_ids)
        if not around or cid in around.claims or around.people.intersection(claim_persons[cid])
    ]

    return {'status': 'ok', 'groups': groups, 'unscoped': unscoped,
            'unreviewed_left_out': len(not_looked_at - drafts)}


# ── CLI ───────────────────────────────────────────────────────────────────────

def _fmt_claim(c: dict) -> str:
    mark = '[suggested, not yet reviewed] ' if c['unreviewed'] else ''
    date_label = c['date_edtf'] or '(no date)'
    place = f"  @ {c['place_shown']}" if c.get('place_shown') else ''
    return (
        f"{mark}{fmt_id_display(c['id'])}  [{c['source_title']} / {fmt_id_display(c['source_id'])}]  "
        f"{date_label}{place} - {c['value']}"
    )


def _not_settled(pair: dict) -> str:
    """What a pair's heading adds when nobody has reviewed one of its claims, or ''."""
    sides = [side for side in 'AB' if pair[f'claim_{side.lower()}']['unreviewed']]
    if not sides:
        return ''
    has = 'has' if len(sides) == 1 else 'have'
    return f" (not settled: {' and '.join(sides)} {has} not been reviewed yet)"


def _left_out_line(count: int, around: bool) -> str:
    """The line that says how many unreviewed claims were not compared."""
    one = count == 1
    return (f"{count} suggested claim{'' if one else 's'}{' about the same people' if around else ''} that nobody "
            f"has reviewed yet {'was' if one else 'were'} left out. "
            f"Add `--include-suggested` to compare {'it' if one else 'them'} too.")


def _vital_unscoped_advice(claim_type: str) -> str:
    """Repair text for one `unscoped` entry whose claim is birth/death/
    baptism/burial (#172) - the vital twin of the marriage/divorce advice in
    `_cmd_xref` below, worded per type the same way `fha lint`'s W132
    branches its message."""
    if claim_type in ('birth', 'baptism'):
        verb = 'was born' if claim_type == 'birth' else 'was baptized'
        return (f"not who {verb}, so it can't be compared against other records. "
                f"Add a roles: map - an indented `child: [P-…]` line naming who {verb}.")
    verb = 'died' if claim_type == 'death' else 'was buried'
    return (f"not which of them {verb}, so it can't be compared against other records. "
            f"Add a roles: map - either `deceased: [P-…]` naming who {verb} (more than "
            f"one id if they {verb} together), or leave that person unroled and name "
            "everyone else instead - `spouse:`, `child:`, `parent:`, or `witness:`.")


def _cmd_xref(args: argparse.Namespace) -> int:
    archive_root = resolve_root_arg(args)
    if archive_root is None:
        return EXIT_FAILURE

    around = getattr(args, 'around', None)
    include_suggested = getattr(args, 'include_suggested', False)
    result = run_xref(archive_root, around, include_suggested=include_suggested)
    for m in result.messages:
        if m.level == 'error':
            print(f'ERROR: {m.text}', file=sys.stderr)
        else:
            print(m.text)
    if result['status'] == 'failed':
        return EXIT_FAILURE

    groups = result['groups']
    unscoped = result.get('unscoped') or []

    where, nothing = '', 'No candidate pairs found.'
    if around:
        ids = result['around']
        where = f" around {ids[0] if len(ids) == 1 else f'the {len(ids)} records named'}"
        which = 'accepted, reviewed or suggested' if include_suggested else 'accepted or reviewed'
        nothing = f'No candidate pairs found among the {which} facts{where}.'
    left_out = result['unreviewed_left_out']

    if not groups and not unscoped:
        print(nothing)
        if left_out:
            print(_left_out_line(left_out, bool(around)))
        return EXIT_CLEAN

    if groups:
        total = sum(len(g['pairs']) for g in groups)
        people = {g['person_id'] for g in groups}
        print(f'Found {total} candidate pair(s) across {len(people)} person(s){where}:')
        for group in groups:
            print(f"\n{group['person_name']}  [{fmt_id_display(group['person_id'])}]")
            for pair in group['pairs']:
                why = ' (the dates agree, so check the places)' if pair['kind'] == MAY_DISAGREE else ''
                print(f"  {pair['kind']}{why}{_not_settled(pair)}:")
                print(f"    A: {_fmt_claim(pair['claim_a'])}")
                print(f"    B: {_fmt_claim(pair['claim_b'])}")
    else:
        print(nothing)

    # Two shapes share the `unscoped` list (#172): a roles-less marriage/
    # divorce certificate `_lib.spouse_parties` couldn't pair off, and a
    # death/birth/baptism/burial claim naming 2+ people with no roles: map at
    # all (`_lib.vital_subjects`'s case 2a). Each gets its own section and its
    # own repair wording - a shared sentence would either say "the couple"
    # to a birth claim or "who was born" to a marriage certificate.
    couple_items = [item for item in unscoped if item['claim']['type'] in ('marriage', 'divorce')]
    vital_items = [item for item in unscoped if item['claim']['type'] not in ('marriage', 'divorce')]

    if couple_items:
        print(f"\n{len(couple_items)} marriage/divorce claim(s) could not be scoped for comparison:")
        for item in couple_items:
            names = ', '.join(item['persons'])
            print(f"  {_fmt_claim(item['claim'])}")
            print(f"    Names {names} but not which two of them were the couple, so it "
                  "can't be compared against other records. Add a roles: map naming the "
                  'pair - `roles:` then an indented `spouse: [P-…, P-…]` line.')

    if vital_items:
        print(f"\n{len(vital_items)} birth/death/baptism/burial claim(s) could not be scoped for comparison:")
        for item in vital_items:
            names = ', '.join(item['persons'])
            print(f"  {_fmt_claim(item['claim'])}")
            print(f"    Names {names} but {_vital_unscoped_advice(item['claim']['type'])}")

    not_settled = sum(pair['unreviewed'] for group in groups for pair in group['pairs'])
    if not_settled:
        print(f"\n{not_settled} of these pairs rest{'s' if not_settled == 1 else ''} on a suggested claim that nobody "
              'has reviewed yet. Decide on that claim first (`fha claim`); only then record what the pair shows.')
    if left_out:
        print('\n' + _left_out_line(left_out, bool(around)))

    if not around and sum(len(g['pairs']) for g in groups) >= _LONG_LIST_PAIRS:
        print('\nThis is a long list. `fha xref --around ID` shows only the pairs around one '
              'source, claim or person.')
    return EXIT_CLEAN


# User-facing --help text (the module docstring stays developer-facing).
_CLI_DESCRIPTION = """\
Find which of your facts back each other up and which ones conflict.

  fha xref                Every pair in the archive, person by person
  fha xref --around ID    Only the pairs around one record: a source (s-...), one
                          fact on it (c-...) or a person (p-...)
  fha xref --around ID --include-suggested
                          Also hold them against facts nobody has reviewed yet

Read-only: it lists pairs that agree, pairs that conflict, and pairs whose dates
agree but whose places you should check. Record what you decide with
`fha confirm xref`. It never writes to the archive.

--around is the one to use after reviewing a record. It lists the same pairs the
whole list has, those that conflict first, and reads only the facts of the people
concerned, so it stays short and quick in a large archive.

Suggested facts nobody has reviewed yet are left out, and the list ends by saying
how many. --include-suggested compares them too, so you can see whether another
record already backs a new fact. Every such pair says it is not settled: review
the fact before you record what the pair shows."""


def _add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument('--around', nargs='+', metavar='ID',
                   help='Show only the pairs around these records: a source or one of its '
                        'claims (the pairs it is one side of), or a person (every pair of theirs).')
    p.add_argument('--include-suggested', action='store_true',
                   help='Also compare suggested claims nobody has reviewed yet. Each such pair is '
                        'marked as not settled.')
    p.add_argument('--root', metavar='PATH', help='Archive root (auto-detected if omitted).')
    p.set_defaults(func=_cmd_xref)


def register(subs: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Register 'xref' onto the main fha parser."""
    p = subs.add_parser(
        'xref',
        help='Cross-reference accepted/parked claims for corroboration/contradiction candidates',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(p)
    return p


def _standalone_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='fha xref',
        description=_CLI_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_arguments(parser)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(_standalone_main())
