"""
site_towns.py: which town a place is in, for the family site.

A relative reading a person's page wants to see "Millbrook, 1865 to 1885",
not one line for the house on Elm Street, one for the Fourth Ward and one
for the Grand Hotel. So the site names a person's places at the level of
the town: the finest level it shows. When no town is known it falls back
to the state, then the country. This module answers that one question for
a registered place (an l-id from `places/places.yaml`, read through the
index) or for the free place text a claim carries, so every page that
groups places by town (the place boxes beside the timeline, the timeline's
own rows, the Lived in fact) groups them the same way.

The rule (TOOLING §12, "Towns: the roll-up rule"):

  1. A registered place follows its `within:` links up (SPEC A.9: a house,
     a cemetery, a ward sits within the settlement that holds it) to the
     first place whose `kind:` is `town`. Failing that, the coarsest place
     with no kind that holds other places, below the first county, state or
     country on the way up (by kind, or with no kind by name), is the town, since only a settlement holds
     other places, unless its own name says it is a farm, a building, a
     county, a state or a country; a holder inside another (a church
     holding its churchyard, inside the town) never is. A `kind:` of
     county, state or country gives that level.
  2. Otherwise the place's `hierarchy:` text is read ("Town, County, State,
     Country"), and if it has none, its name.
  3. A claim with no registered place, or whose registered place gives
     nothing readable or only a county, state or country, has its own
     `place_text` read the same way.

Reading a text: split on commas, smallest part first. The last parts give
the country and the state (a U.S. state or Canadian province by name or a
common abbreviation, a colony or province by its own name; elsewhere the
part before the country is the region). Hedges ("near", "abt.",
"vicinity", a lower-case "rural") are dropped. Of the parts left, a county
(written or registered as one, "Riverton [County]" too) is never a town; a street address or rural
route, a ward and a building (a cemetery, church, hotel, school) are never
a town; a part with a site word that is also a common town ending or
start (Park, Lake, Island, Fort, The) gives way only to a later part that
is itself followed by another part or a county, since a lone later part
is most likely the county written without the word ("Fort Wayne, Allen,
Indiana"). A registered camp, station, park or neighborhood whose own
name the words skip counts as such a weak first part. A township is the
town only when nothing finer is named, and a part after it is its county.
A text whose first part names a registered town (by its name or one of its
`alt_names:`; a town's own name first) is that town, so an old and a new
name of one town read as one; a later part names one only after a weak
first part, when it is itself followed by another part or a county, or
when the registry puts that town in a county of another name
("Strasburg, Lancaster, Pennsylvania" is Strasburg when Lancaster is
registered in Lancaster County; "Williamsburg, Brooklyn, New York" is
Brooklyn when Brooklyn is registered in Kings County). Otherwise the first
part left is the town, but only when the text also names a county, state
or country (or is a registered place's own hierarchy): a bare "the lake"
or "Grange Hall" is not a town. A text that names more than one place
("to", "and", "or", "/", ";") names no town.

The answer is a `Town`: the level reached (`town`, `state`, `country` or
`none`), the name to show, a key ((town, state) for a U.S. or Canadian
town, (town, country) elsewhere) that keeps two Springfields apart, the
state, county and country when known, and the registered town's l-id when
there is one. "At sea" and anything else unreadable is level `none` with
the words as written, never a blank.

Inputs and the quick build: `TownReader` reads only the index's `places`
rows and `place_names` alt names, which the builder already loads
(`_SiteBuilder.place_meta`) and which the build record compares row by row
(`row:place`, `row:place_name`), so it reads no file of its own and needs no
`_note_external`. A registry change can change what a claim's words roll up
to without touching the claim, so the build record also keeps every reading
(`row:town`, `_SiteBuilder._town_decisions`) and a quick build rebuilds the
people whose readings moved.

The second half of the module is the place boxes beside a person's
timeline (TOOLING §12, "Place boxes: the towns a person lived in"):
`town_boxes` turns the person's records, each read as a town (`Mark`), into
the towns they lived in, each from when they came to when they left
(`Box`). The builder makes the marks (which records count, as the shared
site shows them) and lays the timeline's lines into the boxes
(`site.timeline_periods`).

Code map
--------
  Town                 the answer: level, name, key, state, county, country, place_id
  _read                a text split into town candidates, county, state, country
  TownReader           built once per site build from the registry
    .town_of           the one question: registered place and/or place text
    .read_words        the words alone, no registered town matched
    ._registry_town    rule 1 and 2 for an l-id (memoised)
    ._text_town        rule 3 for a text (memoised)
    ._decide           a reading to a Town
  coarser              a town's state, else its country (a town a build may not name)
  bare_town            a lone name as a town, for the place boxes only
                       (`TownReader.bare_town` asks the registry first)
  _could_be_town       whether a place's own name could be a town's
  helpers              _fold, _clean_part, _state_name, _country_name,
                       _region, _town_key, _field, _kind
  names_a_site         whether a text starts with an institution, building or address
  Mark, Box            a record read as a town; a town the person lived in
  town_boxes           the place boxes: marks to boxes
    _in_region         whether a county or state record is in a town's state
    _establishes       whether a run of records puts the person in a town
    _held, _only_held  newspaper items that keep the person in an open town
    _opening           the record a box opens at
    _too_short         whether a stay is too short to be a move
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from _lib import (PLACE_KINDS, _CENSUS_STATE_NAMES, _names_a_county, fold_place_words,
                  normalize_id, place_part_key)


@dataclass(frozen=True)
class Town:
    """Where a place sits, at the finest level the site shows.

    `level` is 'town', 'state', 'country' or 'none'. `name` is what a page
    shows at that level: the town ("Millbrook"), else the state ("Kansas"),
    else the country ("England"), else the words as written ("at sea"), or
    '' when there were none. `key` identifies the box a page groups by:
    (town, state or country) for a town, ('', state) and ('', country) for
    the coarser levels, case and accents folded; None at level 'none'.
    `state`, `county` and `country` are the names as written when known (a
    county is carried so a later step can tell which town's box a county
    record sits in; it is never itself a level). `place_id` is the l-id of
    the registered town, when the town is one."""

    level: str
    name: str
    key: tuple[str, str] | None = None
    state: str | None = None
    county: str | None = None
    country: str | None = None
    place_id: str | None = None


NO_PLACE = Town('none', '')

# ── words ─────────────────────────────────────────────────────────────────────

# U.S. states and Canadian provinces by name. The census list leaves out the
# names that are also somewhere else (Georgia, Maine, Florida); for grouping a
# person's places those read as the state, as people write them.
_STATES: dict[str, str] = {}
for _names in _CENSUS_STATE_NAMES.values():
    for _n in _names:
        _STATES[_n] = _n.title()
for _n in ('georgia', 'florida', 'maine', 'maryland', 'montana', 'hawaii',
           'newfoundland', 'newfoundland and labrador'):
    _STATES[_n] = _n.title()
_STATES['district of columbia'] = 'District of Columbia'
_STATES['quebec'] = _STATES['québec'] = 'Quebec'
# The older names of the two Canadas, and Dakota before it was two states.
_STATES.update({'upper canada': 'Ontario', 'canada west': 'Ontario',
                'lower canada': 'Quebec', 'canada east': 'Quebec',
                'dakota': 'Dakota Territory'})

# Postal codes, read only when written in capitals ("CA", "NY").
_POSTAL = {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California',
    'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware', 'FL': 'Florida', 'GA': 'Georgia',
    'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas',
    'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland', 'MA': 'Massachusetts',
    'MI': 'Michigan', 'MN': 'Minnesota', 'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana',
    'NE': 'Nebraska', 'NV': 'Nevada', 'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico',
    'NY': 'New York', 'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma',
    'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
    'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont',
    'VA': 'Virginia', 'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming',
    'DC': 'District of Columbia',
    'ON': 'Ontario', 'QC': 'Quebec', 'PQ': 'Quebec', 'NS': 'Nova Scotia', 'NB': 'New Brunswick',
    'MB': 'Manitoba', 'SK': 'Saskatchewan', 'AB': 'Alberta', 'BC': 'British Columbia',
    'PE': 'Prince Edward Island', 'NL': 'Newfoundland', 'NF': 'Newfoundland',
}
# The older written abbreviations, read with or without their dots ("Calif.",
# "Mass", "W. Va."). A two-letter one counts only written with a dot ("Pa.").
_OLD_ABBREVIATIONS = {
    'ala': 'Alabama', 'ariz': 'Arizona', 'ark': 'Arkansas', 'cal': 'California',
    'calif': 'California', 'colo': 'Colorado', 'conn': 'Connecticut', 'del': 'Delaware',
    'fla': 'Florida', 'ill': 'Illinois', 'ind': 'Indiana', 'kan': 'Kansas', 'kans': 'Kansas',
    'mass': 'Massachusetts', 'mich': 'Michigan', 'minn': 'Minnesota', 'miss': 'Mississippi',
    'mont': 'Montana', 'neb': 'Nebraska', 'nebr': 'Nebraska', 'nev': 'Nevada', 'okla': 'Oklahoma',
    'ore': 'Oregon', 'oreg': 'Oregon', 'penn': 'Pennsylvania', 'penna': 'Pennsylvania',
    'tenn': 'Tennessee', 'tex': 'Texas', 'wash': 'Washington', 'wis': 'Wisconsin',
    'wisc': 'Wisconsin', 'wyo': 'Wyoming', 'wva': 'West Virginia',
    'sdak': 'South Dakota', 'ndak': 'North Dakota', 'dak': 'Dakota Territory',
    'ont': 'Ontario', 'que': 'Quebec', 'man': 'Manitoba', 'sask': 'Saskatchewan',
    'alta': 'Alberta',
}
_OLD_ABBREVIATIONS.update({code.lower(): name for code, name in _POSTAL.items()})

# Countries as people write them at the end of a place, compared with their
# spaces and punctuation gone (`_country_key`): today's countries, their
# common short forms, and the older states and empires a record of the
# family's time names. The U.S. and Canada have states; elsewhere the part
# before the country is its region. Georgia is left out: at the end of a
# place it is the U.S. state far more often than the country. A registered
# `kind: country` place ends a place too (`TownReader`).
_COUNTRY_NAMES = """
usa | us | u.s. | u.s.a. | united states | united states of america | america | canada
england | eng | wales | scotland | ireland | eire | northern ireland | uk | united kingdom
great britain | britain | gb | isle of man | channel islands | jersey | guernsey
france | germany | deutschland | italy | italia | spain | espana | portugal | netherlands
holland | the netherlands | belgium | luxembourg | switzerland | schweiz | suisse | austria
osterreich | liechtenstein | monaco | andorra | san marino | malta | vatican | vatican city
denmark | danmark | sweden | sverige | norway | norge | finland | suomi | iceland
poland | polska | czech republic | czechia | slovakia | hungary | magyarorszag | romania
bulgaria | greece | albania | serbia | croatia | slovenia | bosnia | bosnia and herzegovina
montenegro | macedonia | north macedonia | kosovo | moldova | ukraine | belarus | russia
lithuania | latvia | estonia | armenia | azerbaijan | turkey | turkiye | cyprus
israel | palestine | lebanon | syria | jordan | iraq | iran | saudi arabia | yemen | oman
kuwait | qatar | bahrain | united arab emirates | uae | afghanistan | pakistan | india
bangladesh | sri lanka | nepal | bhutan | myanmar | thailand | laos | cambodia | vietnam
malaysia | singapore | indonesia | philippines | china | taiwan | hong kong | macau | japan
korea | south korea | north korea | mongolia | kazakhstan | uzbekistan | turkmenistan
kyrgyzstan | tajikistan | australia | new zealand | fiji | papua new guinea | samoa | tonga
mexico | guatemala | belize | honduras | el salvador | nicaragua | costa rica | panama
cuba | jamaica | haiti | dominican republic | puerto rico | bahamas | barbados | trinidad
trinidad and tobago | bermuda | colombia | venezuela | ecuador | peru | bolivia | brazil
chile | argentina | uruguay | paraguay | guyana | suriname | egypt | libya | tunisia
algeria | morocco | sudan | ethiopia | eritrea | somalia | kenya | uganda | tanzania
rwanda | congo | nigeria | ghana | liberia | sierra leone | senegal | cameroon | angola
zambia | zimbabwe | mozambique | malawi | botswana | namibia | south africa | madagascar
greenland | faroe islands
prussia | bohemia | moravia | silesia | austria-hungary | austro-hungarian empire
austrian empire | russian empire | ottoman empire | german empire | holy roman empire
czechoslovakia | yugoslavia | soviet union | ussr | persia | siam | ceylon | burma
east germany | west germany | east prussia | west prussia | kingdom of prussia
"""
_COUNTRIES = frozenset(''.join(fold_place_words(n))
                       for n in re.split(r'[|\n]', _COUNTRY_NAMES) if n.strip())
_STATE_COUNTRIES = frozenset(('usa', 'us', 'unitedstates', 'unitedstatesofamerica',
                              'america', 'canada'))
# The United Kingdom's four parts: under "UK" the part is the region, so
# "Edinburgh, Scotland, United Kingdom" and "Edinburgh, Scotland" are one town.
_UK = frozenset(('uk', 'unitedkingdom', 'greatbritain', 'britain', 'gb'))
_UK_PARTS = {'england': 'england', 'eng': 'england', 'scotland': 'scotland',
             'wales': 'wales', 'northernireland': 'northernireland'}

# Never a town, wherever it stands: a street address (or a lot, a box, an
# army post office), a ward, a building.
_ADDRESS_RE = re.compile(
    r"^\s*\d|\b(?:street|streets|st|sts|avenue|ave|road|rd|drive|dr|lane|ln|boulevard|blvd|"
    r"place|pl|court|ct|way|highway|hwy|route|rfd|rural route|terrace|circle|alley|square|row|"
    r"pike|plaza)\.?\s*$"
    r"|^\s*(?:lot|block|section|sec|range|tract|box|p\.?\s*o\.?\s*box|apo|apt|apartment|unit|suite)"
    r"\b\.?\s*(?:(?:no\.?|#)\s*)?\d"
    # A rural route: "Route 2", "Rural Route #2", "R.R. 1", "RR#1", "R.F.D. No. 3",
    # "Rt. 2", "R.D. 3".
    r"|^\s*(?:rural\s+route|route|rte|rt|r\.?\s*r|r\.?\s*f\.?\s*d|r\.?\s*d)\b\.?\s*"
    r"(?:(?:no\.?|#)\s*)?\d",
    re.IGNORECASE)
_WARD_RE = re.compile(
    r"\b(?:ward|wd|precinct|election district|enumeration district)\b"
    r"|\bdistrict\s+(?:no\.?\s*)?\d", re.IGNORECASE)
_BUILDING_RE = re.compile(
    r"(?:\b(?:cemetery|cemetary|graveyard|churchyard|memorial park|mausoleum|crematory|"
    r"crematorium|mortuary|church|chapel|cathedral|synagogue|hospital|sanitarium|sanatorium|"
    r"asylum|orphanage|school|academy|college|university|seminary|hotel|inn|funeral home|"
    r"home|house|hall|prison|penitentiary|jail|barracks|courthouse|building|bldg|office|"
    r"headquarters|store|factory|cannery|mill|library|bank|farm|homestead|"
    r"stadium|coliseum|theater|theatre|arsenal|cottage|block|residence)(?:'s)?\.?\s*$)"
    r"|^\s*(?:university of|college of)\b"
    r"|\b(?:home for|national home|soldiers'? home)\b", re.IGNORECASE)
# A site word that ends or starts many real town names (Highland Park, Grand
# Island, College Station, Temple, Fort Wayne, The Dalles): such a part gives
# way only to a later part that is itself followed by another (`_finest`).
_WEAK_SITE_RE = re.compile(
    r"\b(?:park|lake|lakes|river|island|field|beach|mountain|mountains|camp|station|depot|branch|"
    r"temple|ranch|plantation|area|section|vicinity|neighborhood)\.?\s*$"
    r"|^\s*(?:fort|ft|camp|the)\b", re.IGNORECASE)
# "City and County of ...": a county, though its first and last words say no
# division (`_lib._names_a_county` reads those two).
_COUNTY_OF_RE = re.compile(r"\bcounty of\b", re.IGNORECASE)
_TOWNSHIP_RE = re.compile(r"\b(?:township|twp|district)\b\.?", re.IGNORECASE)
# A number that is part of the name ("District 12", "Route 66"), kept when a
# postal zone or ZIP code is cut from the end of a part.
_NUMBERED_RE = re.compile(
    r"\b(?:district|precinct|no|number|route|rte|rt|rr|r\.\s*r|rfd|r\.\s*f\.\s*d|r\.?\s*d|"
    r"highway|hwy|lot|block|section|sec|range|tract|box|apo|apt|apartment|unit|suite)\.?\s*"
    r"(?:#\s*)?\d+\s*$", re.IGNORECASE)
# Words that hedge a place rather than name it ("near Millbrook", "abt.
# Millbrook", "Millbrook vicinity"): dropped, as "at" and "in" are. "rural"
# only in lower case ("rural Millbrook"), since Rural Retreat and Rural Valley
# are towns, and never before "route".
_HEDGE_START_RE = re.compile(
    r"^\s*(?:near|nr|abt|about|probably|prob|possibly|poss|outside(?:\s+of)?|at|in)\b\.?\s+",
    re.IGNORECASE)
_RURAL_RE = re.compile(r"^\s*rural\s+(?!route\b)")
_HEDGE_END_RE = re.compile(r"\s+(?:vicinity|area|environs)\.?\s*$", re.IGNORECASE)
# A place that is no place on land ("At sea", "Lost at sea", "On board
# ship", "En route"): read before any word is cleaned, so "at" is not
# dropped as a hedge and "sea" left as a town.
_AT_SEA_RE = re.compile(r"\b(?:at|on the)\s+(?:sea|the sea|the ocean)\b|\bon\s+board\b"
                        r"|\ben\s+route\b|\bin\s+transit\b", re.IGNORECASE)
# Words that join two places: the text names more than one, so no town.
_MULTI_RE = re.compile(r"[;/]|\b(?:to|and|or|then|between)\b", re.IGNORECASE)
# A county word written as an aside ("Riverton [County]", "Riverton (Co.)"):
# the part is a county, so the word stays when other asides are dropped.
_BRACKETED_COUNTY_RE = re.compile(r"[\[(]\s*(county|co\.?|parish)\s*[\])]", re.IGNORECASE)

_SUB_TOWN_KINDS = frozenset(PLACE_KINDS) - {'country', 'state', 'county', 'township',
                                            'district', 'town'}
# Registered kinds whose own name reads like a weak site word (Camp Dodge,
# Oak Park, Union Station): when the words skip that name, a lone part after
# it is the county written without the word, as after a weak first part. A
# cemetery is not one: "Greenwood Cemetery, Brooklyn" is in Brooklyn.
_WEAK_KINDS = frozenset(('military', 'station', 'park', 'neighborhood'))


def _fold(text: Any) -> str:
    """The comparison form of a name: case, accents and punctuation folded."""
    return ' '.join(fold_place_words(text))


def _clean_part(part: str) -> str:
    """One comma part as a name: bracketed asides dropped ("Colerain
    [Colrain]", "(now West Virginia)"), a ward number dropped ("Portland Ward
    9" is Portland), a postal zone or ZIP code dropped ("Los Angeles 37",
    "CA 90274"), and a leading "at", "near" or "city of" and a trailing
    "vicinity" dropped. A bracketed county word is kept as a word ("Riverton
    [County]" is Riverton County), since it says the part is a county,
    never the town of that name."""
    part = _BRACKETED_COUNTY_RE.sub(r' \1', part)
    part = re.sub(r'\[[^\]]*\]|\([^)]*\)', ' ', part)
    part = re.sub(r'\b(?:ward|wd)\.?\s*\d+\b', ' ', part, flags=re.IGNORECASE)
    if not _NUMBERED_RE.search(part):
        part = re.sub(r'(?<=[A-Za-z.])\s+\d{1,5}(?:-\d{4})?\s*$', '', part)
    for _ in range(3):    # "probably near Millbrook"
        part = _RURAL_RE.sub('', _HEDGE_START_RE.sub('', part))
    part = _HEDGE_END_RE.sub('', part)
    part = re.sub(r'^\s*(?:city|town|village) of\s+', '', part, flags=re.IGNORECASE)
    part = re.sub(r'^\s*township of\s+(.+)$', r'\1 Township', part, flags=re.IGNORECASE)
    return ' '.join(part.split()).strip(' ;:')


def _state_name(part: str) -> str | None:
    """The U.S. state or Canadian province a part names, as the site shows
    it, or None. "Kansas", "State of Kansas", "Kansas Territory", "KS",
    "Kans." and "Kan" all read as Kansas, and "Colony of Virginia" as
    Virginia. A colony, province or territory by another name ("Plymouth
    Colony", "Province of Quebec") is its own state-level division, named
    as written. "Wash. Terr." reads as Washington, and so does any "X
    Terr." or "X Territory" whose X is a state or its abbreviation."""
    bare = part.strip()
    folded = _fold(part)
    plain = re.sub(r'^\s*(?:state|commonwealth|province|colony|territory) of\s+', '', bare,
                   flags=re.IGNORECASE)
    plain = re.sub(r'\s+(?:territory|terr|ty|colony)\.?\s*$', '', plain, flags=re.IGNORECASE)
    if _fold(plain) in _STATES:
        return _STATES[_fold(plain)]
    if plain in _POSTAL:
        return _POSTAL[plain]
    squeezed = ''.join(fold_place_words(plain))
    if squeezed in _OLD_ABBREVIATIONS and (len(squeezed) > 2 or '.' in plain):
        return _OLD_ABBREVIATIONS[squeezed]
    words = folded.split()
    if len(words) > 1 and (words[0] in _DIVISION_WORDS or words[-1] in _DIVISION_WORDS):
        return bare
    return None


# The words that make a part name a state-level division of its own.
_DIVISION_WORDS = frozenset(('colony', 'province', 'territory'))


def _country_name(part: str, registered: frozenset[str] = frozenset()) -> bool:
    """Whether a part names a country: one of `_COUNTRY_NAMES`, or a place
    the registry holds as `kind: country` (`registered`, keys as
    `_country_key` gives them)."""
    key = _country_key(part)
    return key in _COUNTRIES or key in registered


@dataclass
class _Reading:
    """A text split up: town candidates in order, each as (name, weak,
    followed): weak when it has a site word that is also a common town
    ending (`_WEAK_SITE_RE`), followed when another candidate or a county
    comes after it. Then the first township, county, state and country,
    whether it names more than one place, and whether a weak registered
    place's own name was skipped before the candidates (`lead_weak`)."""
    candidates: list[tuple[str, bool, bool]]
    township: str | None = None
    county: str | None = None
    state: str | None = None
    country: str | None = None
    several: bool = False
    lead_weak: bool = False


def _read(text: Any, skip_first: bool = False, lead_weak: bool = False,
          names_town: Callable[[str, str | None, str | None], bool] | None = None,
          countries: frozenset[str] = frozenset()) -> _Reading:
    """Split a place text into what `TownReader` decides from. With
    `skip_first` the first part is the registered place itself (a cemetery
    registered by its hierarchy) and is never a town; with `lead_weak` too,
    that skipped part counts as a weak first part (a camp, a park).

    A part after a township, with no town before it, is the county written
    without the word ("Franklin Township, Johnson, Indiana"): a township is
    the town there.

    `names_town(part, state, country)` says whether a part is a registered
    town, and is asked before any filter, so a registered Falls Church or
    Rural Hall is not dropped as a building."""
    raw = str(text or '')
    out = _Reading([], lead_weak=bool(skip_first and lead_weak))
    if ';' in raw or _AT_SEA_RE.search(raw):
        out.several = True     # more than one place, or none on land
        return out
    parts = [_clean_part(p) for p in raw.split(',')]
    if skip_first and parts:
        parts = parts[1:]
    parts = [p for p in parts if p]
    if parts and _country_name(parts[-1], countries):
        out.country = parts.pop()
    country = _country_key(out.country)
    if parts:
        state = _state_name(parts[-1])
        if state and (not country or country in _STATE_COUNTRIES):
            parts.pop()
            out.state = state
        elif (out.country and country not in _STATE_COUNTRIES and len(parts) >= 2
              and not _MULTI_RE.search(parts[-1])
              and not all(_site_part(p) for p in parts[:-1])
              and not (names_town is not None and names_town(parts[-1], None, out.country))):
            # A region: Ile-de-France, Staffordshire. Not "France / London":
            # that joins two places, and the loop below says so. Not a
            # registered town either: "Riverside Park, Stowbridge, England"
            # is in Stowbridge, as the registered-town rule reads it.
            out.state = parts.pop()
    # The dot mattered only to read "Pa." as a state.
    parts = [p.rstrip('.').strip() for p in parts]
    found: list[tuple[str, bool]] = []    # candidates in order, '' where a county stood
    for part in parts:
        after_township = bool(out.township) and not any(name for name, _weak in found)
        if (names_town is not None and not after_township
                and names_town(part, out.state, out.country)):
            found.append((part, False))
            continue
        # A building or a county is one place even when its name has "and"
        # in it ("... Cemetery and Memorial Park", "City and County of ...");
        # a building first, so "County Hospital" is no county.
        if _ADDRESS_RE.search(part) or _WARD_RE.search(part) or _BUILDING_RE.search(part):
            continue
        if _names_a_county(part) or _COUNTY_OF_RE.search(part):
            out.county = out.county or part
            found.append(('', False))
            continue
        if _MULTI_RE.search(part):
            out.several = True
            continue
        if _TOWNSHIP_RE.search(part):
            out.township = out.township or part
            continue
        if _fold(part) in ('', 'unknown'):
            continue
        if after_township:
            out.county = out.county or part
            found.append(('', False))
            continue
        found.append((part, bool(_WEAK_SITE_RE.search(part))))
    out.candidates = [(name, weak, i + 1 < len(found))
                      for i, (name, weak) in enumerate(found) if name]
    return out


def _site_part(part: str) -> bool:
    """Whether a part is a street address, a ward or a building: never the
    town, and so, abroad, never the part before a region. "Oak Hill
    Cemetery, Quillan, France" is in Quillan, not in a region of that
    name."""
    return bool(_ADDRESS_RE.search(part) or _WARD_RE.search(part) or _BUILDING_RE.search(part))


def names_a_site(text: Any) -> bool:
    """Whether a place text starts with an institution, a building or an
    address ("Soldiers' Home, Riverton County, California"). With no town
    read from it, such a record says where in the town the person was,
    not that they moved (`town_boxes`)."""
    first = _clean_part(str(text or '').split(',')[0])
    return bool(first) and _site_part(first)


def _region(state: str | None, country: str | None) -> str:
    """The second half of a town's key: its U.S. state or Canadian province,
    else its country, else its region. So "Paris, France" and "Paris,
    Ile-de-France, France" are one town, and Springfield, Illinois is not
    Springfield, Missouri. Under the United Kingdom, England, Scotland,
    Wales and Northern Ireland stand as the country."""
    c = _country_key(country)
    if state and (not c or c in _STATE_COUNTRIES):
        return _fold(state)
    if c in _UK and _country_key(state) in _UK_PARTS:
        return _UK_PARTS[_country_key(state)]
    if c in _UK_PARTS:
        return _UK_PARTS[c]
    return c or _fold(state)


def _country_key(country: str | None) -> str:
    """A country folded with its spaces gone, so "U.S.A." is "usa"."""
    return ''.join(fold_place_words(country)) if country else ''


def _town_key(name: str, state: str | None, country: str | None) -> tuple[str, str]:
    """A town's key. A township's or district's key writes the word that
    says so one way, so "Franklin Township" and "Franklin Twp.", and "Dry
    Fork Magisterial District" and "Dry Fork District", read as one place,
    while "Franklin Township" and the town of Franklin stay two. "St.",
    "Ste.", "Mt." and "Ft." are spelled out, so "St. Louis" and "Saint
    Louis" are one town."""
    named = _TOWNSHIP_NAME_RE.sub(' township ', _DISTRICT_NAME_RE.sub(' district ', name))
    words = fold_place_words(named) or fold_place_words(name)
    folded = ' '.join(_SPELLED_OUT.get(w, w) for w in words)
    return (folded, _region(state, country))


_SPELLED_OUT = {'st': 'saint', 'ste': 'sainte', 'mt': 'mount', 'ft': 'fort'}
_TOWNSHIP_NAME_RE = re.compile(r"\b(?:civil\s+)?(?:township|twp)\b\.?", re.IGNORECASE)
_DISTRICT_NAME_RE = re.compile(r"\b(?:(?:magisterial|civil)\s+)?district\b\.?", re.IGNORECASE)


_DIVISION_NAME_RE = re.compile(r"\b(?:magisterial|civil)?\s*(?:township|twp|district)\b\.?",
                               re.IGNORECASE)


class TownReader:
    """Answers "which town is this in" for one site build.

    Made once per build from the registry rows the builder already holds
    (`places` from the index: id, name, hierarchy, within, kind; and the
    `place_names` alt names), and memoised per place and per text, since a
    busy person asks about the same few places hundreds of times. Its
    answers depend only on its arguments and those rows, so it is the same
    reader for the family site and the preview; what a shared build may not
    name is decided by the caller (`_SiteBuilder._town_of`)."""

    def __init__(self, places: Mapping[str, Mapping[str, Any]],
                 alt_names: Mapping[str, Iterable[str]] | None = None) -> None:
        self._places = {normalize_id(str(k)): v for k, v in places.items()}
        self._alt = {normalize_id(str(k)): [str(a) for a in v if str(a or '').strip()]
                     for k, v in (alt_names or {}).items()}
        self._holders = {normalize_id(str(_field(r, 'within'))) for r in self._places.values()
                         if _field(r, 'within')}
        self._by_place: dict[str, Town] = {}
        self._by_text: dict[tuple[str, str], Town] = {}
        # The registered towns, by key and by bare name, so a text naming one
        # (or one of its other names) is that town. Read without the lookup
        # first: a town's own reading never depends on another town's. A
        # town's own name wins over another town's alt name, and an alt name
        # two towns share names neither.
        self._towns: dict[tuple[str, str], Town] = {}
        self._towns_by_name: dict[str, set[tuple[str, str]]] = {}
        # Registered counties ("Breton County" as ('breton', 'kansas')), so a
        # text naming one without the word County is not read as a town.
        self._counties: set[tuple[str, str]] = set()
        self._lookup = False
        # Registered places by their names, for a lone name (`bare_town`).
        self._by_bare_name: dict[str, set[str]] | None = None
        # The registry's own countries end a place too, by name or alt name,
        # so "Quillan, Westmarch" is read once Westmarch is registered.
        self._country_alias: dict[str, str] = {}
        for lid, row in self._places.items():
            if _kind(row) == 'country':
                own = _country_key(str(_field(row, 'name') or ''))
                for n in (str(_field(row, 'name') or ''), *self._alt.get(lid, [])):
                    if n.strip() and own:
                        self._country_alias.setdefault(_country_key(n), own)
        self._countries = frozenset(self._country_alias)
        alts: dict[tuple[str, str], set[tuple[str, str]]] = {}
        by_key: dict[tuple[str, str], Town] = {}
        for lid in sorted(self._places):
            row = self._places[lid]
            if _kind(row) == 'county':
                reading = _read(_field(row, 'hierarchy') or '', countries=self._countries)
                name = str(_field(row, 'name') or '')
                self._counties.add(_town_key(place_part_key(name), reading.state, reading.country))
            town = self._registry_town(lid)
            if town.level != 'town' or town.place_id != lid:
                continue
            by_key.setdefault(town.key, town)
            self._towns.setdefault(town.key, town)
            for name in self._alt.get(lid, []):
                alts.setdefault(_town_key(name, town.state, town.country), set()).add(town.key)
        for key, owners in alts.items():
            if key not in self._towns and len(owners) == 1:
                self._towns[key] = by_key[next(iter(owners))]
        for key, town in self._towns.items():
            self._towns_by_name.setdefault(key[0], set()).add(town.key)
        self._by_place.clear()
        self._lookup = True

    # ── the question ─────────────────────────────────────────────────────────

    def town_of(self, place_id: Any = None, place_text: Any = None) -> Town:
        """The town a claim's place is in, else its state, else its country.

        A registered place (`place_id`, an l-id the registry holds) is read
        from the registry. When that reaches only a state or country (a
        county record reads as its state) and the claim's own words name a
        town in that same state or country, the words win: they are finer.
        When the registry gives nothing readable, the words are read. The
        words' first part is skipped when it is the registered place's own
        name, so a church registered as "Zion Lutheran" never becomes a town
        of that name. With no registered place, the words are read. Never
        raises; unreadable input is level 'none'."""
        lid = normalize_id(str(place_id or '')) if place_id else ''
        text = str(place_text or '').strip()
        if lid and lid in self._places:
            town = self._registry_town(lid)
            if town.level == 'town' or not text:
                return town
            name = str(_field(self._places[lid], 'name') or '')
            own = self._text_town(text, skip=name,
                                  weak=_kind(self._places[lid]) in _WEAK_KINDS)
            if town.level == 'none':
                return own if own.level != 'none' else town
            if own.level == 'town' and _inside(own, town, self._country_alias):
                return own
            return town
        if text:
            return self._text_town(text)
        return NO_PLACE

    def read_words(self, place_text: Any) -> Town:
        """The words alone, as written, with no registered town matched: no
        l-id, and no registered name the words did not write. For a shared
        build whose words named a place it may not show."""
        return self._decide(_read(str(place_text or '').strip(), countries=self._countries), str(place_text or ''),
                            registered=False, lookup=False)

    def bare_town(self, place_text: Any) -> Town | None:
        """A place written as one lone name, for the place boxes only. A name
        the registry holds (its name or an alt name, a division word such as
        "County" left out) reads as the registry says: "Breton" with Breton
        County registered is that county, so no town, and a farm registered
        within Fairview is Fairview. Several registered places of that name
        that read differently say nothing, and a name the registry does not
        hold is read as a town (`bare_town`, the module function). A name
        written as a county ("Riverton County", "Riverton [County]") is never
        the registered town its other word names."""
        text = str(place_text or '').strip()
        key = place_part_key(text)
        if key and ',' not in text:
            if self._by_bare_name is None:
                self._by_bare_name = {}
                for lid, row in self._places.items():
                    for name in [str(_field(row, 'name') or ''), *self._alt.get(lid, [])]:
                        if name.strip():
                            self._by_bare_name.setdefault(place_part_key(name), set()).add(lid)
            answers = {self._registry_town(lid) for lid in self._by_bare_name.get(key, ())}
            if _names_a_county(_clean_part(text)):
                answers = {t for t in answers if t.level != 'town'}
            if len(answers) == 1:
                return next(iter(answers))
        return bare_town(text)

    # ── a registered place ───────────────────────────────────────────────────

    def _registry_town(self, lid: str) -> Town:
        """Rule 1 and 2 for one l-id: follow `within:` up to a `kind: town`
        (or to the coarsest place below any county, state or country that
        holds other places, says no kind, sits in no other such place and
        whose name could be a town), else read the top place's
        `hierarchy:`, else its name."""
        if lid in self._by_place:
            return self._by_place[lid]
        chain, seen, cur = [], set(), lid
        while cur and cur in self._places and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = normalize_id(str(_field(self._places[cur], 'within') or ''))
        answer: Town | None = None
        for step in chain:
            row = self._places[step]
            if _kind(row) == 'town':
                answer = self._registered_as_town(step)
                break
        if answer is None:
            # A place other places sit within is a settlement (SPEC A.9),
            # unless its own name says it is a farm, a county or a state:
            # the coarsest such place below the first county, state or
            # country on the way up. A holder inside another holder (a
            # church holding its churchyard, inside the town) is never it.
            below = []
            for step in chain:
                if _division(self._places[step]):
                    break
                below.append(step)
            holders = [step for step in below
                       if not _kind(self._places[step]) and step in self._holders]
            holder = next((step for step in reversed(holders)
                           if _could_be_town(_field(self._places[step], 'name'))
                           and not (below.index(step) + 1 < len(below)
                                    and below[below.index(step) + 1] in holders)), None)
            if holder is not None:
                answer = self._registered_as_town(holder)
            else:
                top = chain[-1]
                answer = self._read_registered(top, _kind(self._places[top]))
        self._by_place[lid] = answer
        return answer

    def _registered_as_town(self, lid: str) -> Town:
        """A registered place that is itself the town: its own name, its
        state and country read from its hierarchy."""
        row = self._places[lid]
        name = str(_field(row, 'name') or '').strip()
        reading = _read(_field(row, 'hierarchy') or '', countries=self._countries)
        return Town('town', name or lid, _town_key(name or lid, reading.state, reading.country),
                    reading.state, reading.county, reading.country, lid)

    def _read_registered(self, lid: str, kind: str) -> Town:
        """The top of a chain that is no town by its kind: read its hierarchy
        (or name). A county, state or country gives its own level; a
        township or district is the town when its hierarchy names nothing
        finer; a building or address that sits within nothing reads the
        parts above its own name."""
        row = self._places[lid]
        name = str(_field(row, 'name') or '').strip()
        hierarchy = str(_field(row, 'hierarchy') or '').strip()
        text = hierarchy or name
        first = text.split(',')[0]
        names_itself = bool(name) and _fold(first) == _fold(name)
        if kind in ('county', 'state', 'country'):
            # The kind says what the place is, whatever its words look like
            # ("Bavaria, Germany" is a state; "Cork" a county).
            reading = _read(text, skip_first=names_itself, countries=self._countries)
            own = name or first
            if kind == 'county':
                reading.county = own
            elif kind == 'state':
                reading.state = _state_name(own) or own
            else:
                reading.country, reading.state, reading.county = own, None, None
            reading.candidates, reading.township, reading.several = [], None, False
            return self._decide(reading, text, registered=True)
        if kind in ('township', 'district'):
            # Its own name is read, not skipped, so the part after it is the
            # county ("Franklin Township, Johnson, Indiana").
            reading = _read(text, names_town=self._names_town, countries=self._countries)
            own = name or first
            if not self._finest(reading) and not (_ADDRESS_RE.search(own) or _WARD_RE.search(own)
                                                  or _BUILDING_RE.search(own)):
                # Never a ward or a building: "Fourth Ward" is no town,
                # whatever kind it is registered as.
                reading.township = own
            town = self._decide(reading, text, registered=True)
            if town.level == 'town' and _fold(town.name) == _fold(name):
                town = Town(town.level, town.name, town.key, town.state, town.county,
                            town.country, lid)
            return town
        reading = _read(text, skip_first=names_itself and kind in _SUB_TOWN_KINDS,
                        lead_weak=kind in _WEAK_KINDS, names_town=self._names_town,
                        countries=self._countries)
        town = self._decide(reading, text, registered=True)
        if (town.level == 'town' and town.place_id is None and names_itself
                and _fold(town.name) == _fold(name)):
            town = Town(town.level, town.name, town.key, town.state, town.county,
                        town.country, lid)
        return town

    # ── free text ────────────────────────────────────────────────────────────

    def _text_town(self, text: str, skip: str = '', weak: bool = False) -> Town:
        """A claim's words read as a town. `skip` is the registered place's
        own name: a first part that is that name is the place itself, never
        a town of its own, and with `weak` (a camp, a park) a weak first
        part."""
        skip_first = bool(skip) and _fold(text.split(',')[0]) == _fold(skip)
        memo = (text, ('weak' if weak else 'skip') if skip_first else '')
        if memo not in self._by_text:
            self._by_text[memo] = self._decide(
                _read(text, skip_first=skip_first, lead_weak=weak, names_town=self._names_town,
                      countries=self._countries),
                text, registered=False)
        return self._by_text[memo]

    # ── deciding ─────────────────────────────────────────────────────────────

    def _finest(self, reading: _Reading) -> tuple[str, bool, bool] | None:
        """The town candidate to take: the first, unless it is weak (Highland
        Park, Fort Wayne) and a later strong candidate is itself followed by
        another candidate or a county ("Lincoln Park, Chicago, Cook,
        Illinois" is Chicago). A lone later part is most likely the county
        written without the word ("Fort Wayne, Allen, Indiana" is Fort
        Wayne, not Allen). After a skipped weak registered place (a camp, a
        park) every candidate is such a later one, and with none followed
        there is no town."""
        if not reading.candidates:
            return None
        first = reading.candidates[0]
        if reading.lead_weak or first[1]:
            later = reading.candidates if reading.lead_weak else reading.candidates[1:]
            for cand in later:
                if not cand[1] and cand[2]:
                    return cand
            return None if reading.lead_weak else first
        return first

    def _names_town(self, part: str, state: str | None, country: str | None) -> bool:
        """Whether a part of a text is a registered town, in the state or
        country the text gives (`_registered_match`), before any word filter
        reads it: a registered Falls Church is a town, not a church."""
        part = part.rstrip('.').strip()
        return bool(part) and self._registered_match(
            part, _Reading([], state=state, country=country)) is not None

    def _registered_match(self, name: str, reading: _Reading) -> Town | None:
        """The registered town a name means: by (name, region) when the text
        gives a state or country, else by name alone when exactly one
        registered town has it. A registered town whose hierarchy gives no
        state is matched by name alone even when the text gives one. Abroad
        the key holds only the country, so a region the words give must be
        the town's own: Quillan in Northmark is not Quillan in Southmark."""
        if not self._lookup:
            return None
        key = _town_key(name, reading.state, reading.country)
        known = None
        if key[1] and key in self._towns:
            known = self._towns[key]
        else:
            keys = self._towns_by_name.get(key[0], set())
            if len(keys) == 1:
                only = next(iter(keys))
                if not key[1] or not only[1]:
                    known = self._towns.get(only)
        if known is not None and not _same_region(reading.state, known.state):
            return None
        return known

    def _is_division(self, known: Town) -> bool:
        """Whether a registered town is a township or district, by its kind
        or by the word in its name."""
        row = self._places.get(known.place_id or '')
        return bool(row is not None and _kind(row) in ('township', 'district')
                    or _DIVISION_NAME_RE.search(known.name))

    def _not_a_county(self, name: str, known: Town, reading: _Reading) -> bool:
        """Whether a lone later part naming the registered town `known` can
        only be that town: its registry names its county, by another name
        ("Williamsburg, Brooklyn, New York", Brooklyn being in Kings
        County), and no registered county has the part's name."""
        if not known.county:
            return False
        key = _town_key(name, reading.state, reading.country)
        county = _town_key(place_part_key(known.county), reading.state, reading.country)
        return key[0] != county[0] and key not in self._counties

    def _decide(self, reading: _Reading, text: str, *, registered: bool,
                lookup: bool = True) -> Town:
        """A reading to an answer: a registered town the first candidate
        names, or a later one after a weak first part, when it is itself
        followed, or when it cannot be a county (`_not_a_county`);
        else the finest candidate when the text names a county, state or
        country, or is a registered place's own hierarchy or name (the
        owner registered it as a place); else a township; else the state,
        the country, or the words as written. A candidate that is a
        registered county's name is no town. With `lookup` off no registered
        town is matched."""
        phrase = ' '.join(str(text).split())
        if reading.several:
            return Town('none', phrase, None, None, reading.county, None)
        if lookup:
            # The first candidate may name a registered town. A later one may
            # only after a weak first part, or when it is itself followed by
            # another part or a county, or when it cannot be a county: a lone
            # later part is most likely the county written without the word
            # ("Strasburg, Lancaster, Pennsylvania" is Strasburg, though
            # Lancaster is a town too, in Lancaster County).
            weak_lead = reading.lead_weak or bool(reading.candidates
                                                  and reading.candidates[0][1])
            for i, (name, _weak, followed) in enumerate(reading.candidates):
                known = self._registered_match(name, reading)
                if known is None:
                    continue
                if i and not (weak_lead or followed or self._not_a_county(name, known, reading)):
                    continue
                if self._is_division(known) and any(not w for _n, w, _f in reading.candidates[:i]):
                    # A registered township or district is the town only
                    # when nothing finer comes before it.
                    continue
                return Town('town', known.name, known.key, known.state or reading.state,
                            reading.county or known.county, known.country or reading.country,
                            known.place_id)
            if reading.township and not reading.candidates:
                # Only a registered township: "Lancaster Township" is not the
                # town of Lancaster.
                known = self._registered_match(reading.township, reading)
                if known is not None and _DIVISION_NAME_RE.search(known.name):
                    return known
            kept = [c for c in reading.candidates
                    if _town_key(c[0], reading.state, reading.country) not in self._counties]
            if len(kept) != len(reading.candidates):
                reading = _Reading(kept, reading.township, reading.county or next(
                    c[0] for c in reading.candidates if c not in kept),
                    reading.state, reading.country, reading.several, reading.lead_weak)
        placed = registered or bool(reading.state or reading.country or reading.county)
        best = self._finest(reading)
        if best is not None and placed:
            return Town('town', best[0], _town_key(best[0], reading.state, reading.country),
                        reading.state, reading.county, reading.country)
        if best is None and reading.lead_weak and reading.candidates and not reading.county:
            # The lone part after a camp or a park is its county.
            reading.county = reading.candidates[-1][0]
        if reading.township and placed:
            return Town('town', reading.township,
                        _town_key(reading.township, reading.state, reading.country),
                        reading.state, reading.county, reading.country)
        if reading.state:
            return Town('state', reading.state, ('', _fold(reading.state)), reading.state,
                        reading.county, reading.country)
        if reading.country:
            return Town('country', reading.country, ('', _country_key(reading.country)), None,
                        reading.county, reading.country)
        return Town('none', phrase, None, None, reading.county, None)


def _same_region(mine: str | None, theirs: str | None) -> bool:
    """Whether two states or regions, as written, can be one: either is
    missing, they fold alike, or either is one of the United Kingdom's four
    parts, which stand as the country (`_region`), so "Ashford, England"
    and Ashford in Kent are one town."""
    if not mine or not theirs or _fold(mine) == _fold(theirs):
        return True
    return _country_key(mine) in _UK_PARTS or _country_key(theirs) in _UK_PARTS


def _country_group(key: str) -> str:
    """A folded country key with its other spellings made one: every way of
    writing the United States, and the United Kingdom with its four parts."""
    if key in _STATE_COUNTRIES and key != 'canada':
        return 'us'
    if key in _UK or key in _UK_PARTS:
        return 'uk'
    return key


def _inside(own: Town, coarse: Town, aliases: Mapping[str, str] | None = None) -> bool:
    """Whether the town the words name lies in the registry's state or
    country: states (or regions abroad) compared by name for a state, and
    countries for a country. A town whose words give a state or province
    and no country lies in that state's own country: Ontario is in Canada,
    Kansas in the United States, and a colony read as written in neither."""
    aliases = aliases or {}
    mine = _country_key(own.country)
    theirs = _country_key(coarse.country)
    # A registered country's other names are that country.
    mine = _country_group(aliases.get(mine, mine))
    theirs = _country_group(aliases.get(theirs, theirs))
    if coarse.level == 'state':
        # The state or region by its own name, never the grouping key (which
        # abroad is the country): Hamburg is not in Bavaria. Words that name
        # no region ("Munich, Germany") do not contradict the registry, so
        # the town in that country is taken.
        if mine and theirs and mine != theirs:
            return False
        if own.state:
            return _fold(own.state) == _fold(coarse.state)
        return bool(mine) and mine == theirs
    if coarse.level == 'country':
        if mine:
            return mine == theirs
        return bool(own.state) and _state_country(own.state) == theirs
    return False


# The Canadian provinces and territories as `_state_name` gives them.
_CANADIAN = frozenset(_fold(n) for n in (
    'Ontario', 'Quebec', 'Nova Scotia', 'New Brunswick', 'Manitoba', 'Saskatchewan', 'Alberta',
    'British Columbia', 'Prince Edward Island', 'Newfoundland', 'Newfoundland and Labrador',
    'Yukon', 'Northwest Territories', 'Nunavut'))
_US_STATES = frozenset(_fold(n) for n in (*_STATES.values(), *_POSTAL.values())) - _CANADIAN


def _state_country(state: str) -> str:
    """The country a recognised state or province belongs to, as
    `_country_group` names it: 'us', 'canada', or '' for a colony or
    region read as written."""
    folded = _fold(state)
    if folded in _CANADIAN:
        return 'canada'
    return 'us' if folded in _US_STATES else ''


def bare_town(text: Any) -> Town | None:
    """A place written as one lone name ("Madison"), read as a town for the
    place boxes, or None. `town_of` reads such words as no place, since one
    name alone could be a county, a farm or a town; a box needs a name to
    group records by, and a lone name that is no building, address,
    county, township, state or country is most likely the town. Its key
    has no state; `town_boxes` callers join it to a town of that name the
    person's other records place in a state."""
    reading = _read(str(text or '').strip())
    if (reading.several or reading.lead_weak or reading.township or reading.county
            or reading.state or reading.country or len(reading.candidates) != 1):
        return None
    name, weak, _followed = reading.candidates[0]
    if weak:
        return None
    return Town('town', name, _town_key(name, None, None), None, None, None)


def coarser(town: Town) -> Town:
    """The same place one level up from its town: its state, else its
    country, else no place. For a town a shared build may not name."""
    if town.state:
        return Town('state', town.state, ('', _fold(town.state)), town.state, None, town.country)
    if town.country:
        return Town('country', town.country, ('', _country_key(town.country)), None, None,
                    town.country)
    return NO_PLACE


def _division(row: Mapping[str, Any]) -> bool:
    """Whether a registered place is a county, state or country: by its
    `kind:`, or, with no kind, by its own name ("Kansas", "Cook County")."""
    kind = _kind(row)
    if kind:
        return kind in ('county', 'state', 'country')
    name = str(_field(row, 'name') or '').strip()
    return bool(name) and bool(_country_name(name) or _state_name(name)
                               or _names_a_county(name) or _COUNTY_OF_RE.search(name))


def _could_be_town(name: Any) -> bool:
    """Whether a place's own name could be a town's: not an address, ward,
    building or farm, not a county, state or country. A place that holds
    others is a town only when its name passes (a family cemetery inside
    "Smith Farm" does not make the farm a town)."""
    name = str(name or '').strip()
    if not name or _country_name(name) or _state_name(name) or _AT_SEA_RE.search(name):
        return False
    if _fold(name) in ('unknown', ''):
        return False
    return not (_ADDRESS_RE.search(name) or _WARD_RE.search(name) or _BUILDING_RE.search(name)
                or _names_a_county(name) or _COUNTY_OF_RE.search(name)
                or _MULTI_RE.search(name))


def _field(row: Mapping[str, Any], name: str) -> Any:
    """A column of a registry row, None when the row has no such column (an
    index from before `kind:` was added)."""
    try:
        return row[name]
    except (KeyError, IndexError):
        return None


def _kind(row: Mapping[str, Any]) -> str:
    """A place's `kind:` as one lowercase word; '' when it has none or the
    owner's own word (SPEC §15: nothing is inferred from a kind the list
    does not hold)."""
    kind = str(_field(row, 'kind') or '').strip().lower()
    return kind if kind in PLACE_KINDS else ''


# ── Place boxes: the towns a person lived in ─────────────────────────────────

# What a record says about where the person was (`Mark.kind`). A census, a
# residence (or a directory entry), the birth and the death put the person in
# a town on their own; any other record counts only with a second one there.
CENSUS, HOME, BIRTH, DEATH, OTHER = 'census', 'home', 'birth', 'death', 'other'
# A newspaper item (a visit, a hunting trip, a career an obituary sums up):
# it never opens a box, but it keeps the person in a town other records
# open (`_held`).
NEWS = 'news'
_ON_ITS_OWN = frozenset((CENSUS, HOME, BIRTH, DEATH))
# A stay holding one of these is never too short to be a box: the town of
# the birth or the death. A census away is judged like a residence: a
# census taken while a family wintered elsewhere is a visit.
_ALWAYS_LONG_ENOUGH = frozenset((BIRTH, DEATH))
# Records on one day go birth first, death last, so a box never opens on the
# day of a death because a record of the same day sorted after it.
_KIND_ORDER = {BIRTH: 0, CENSUS: 1, HOME: 2, OTHER: 3, NEWS: 3, DEATH: 4}
# Years before this are placeholders ("0001-01-01" on an undated record).
FIRST_REAL_YEAR = 100
# How long a stay away must last to be a move: two years, one for a
# residence in another state or country (a posting abroad, a year out west).
_MOVE_YEARS = 2
_MOVE_YEARS_AWAY = 1


@dataclass(frozen=True)
class Mark:
    """One record that places the person in a town, for `town_boxes`.

    `when` is the timeline's sort key for the record ("1880 1880-06-01": the
    year, then the earliest date), so a box opens between two of the
    timeline's lines exactly where the record sits. `year` is the year it
    counts at and `reach` the last year it covers (a residence "1913/1919"
    reaches 1919). `kind` is one of CENSUS, HOME (a residence or directory
    entry), BIRTH, DEATH, OTHER, NEWS (a newspaper item). `town` is the place read as a town
    (`TownReader.town_of`, as the build names it). `stay` says whether a
    date over years means years there (a job, a residence "1913/1919"),
    not one day the records cannot pin down (a wedding "1860/1862").
    `site` says the words name an institution, a building or an address
    and no town (`names_a_site`), so the record never splits a stay."""

    when: str
    year: int
    reach: int
    kind: str
    town: Town
    claim_id: str = ''
    stay: bool = True
    site: bool = False


@dataclass
class Box:
    """One town the person lived in: `town` names it (its key groups the
    records), `start` is the sort key of its first record (`Mark.when`),
    `lo` its first year and `hi` its last, the next box's first year or the
    death year; None when the person has no known death and this is the last
    box (the page closes it at its last line). `claims` are the records
    there that put the person in the town in this box, oldest first, which
    `fha site trace` names and a box with no line of its own cites. `last`
    is the last year those records reach, so an open last box runs at
    least that far. `lived` is False for a birthplace no other record makes
    a home (take the birth away and the records there no longer put the
    person in the town, and none runs over years): that box ends at its last record there, the birth
    year for a birth alone, and Key facts' Lived in leaves it out."""

    town: Town
    start: str
    lo: int
    hi: int | None
    claims: list[str]
    last: int = 0
    lived: bool = True


def town_boxes(marks: Iterable[Mark], death_year: int | None = None) -> list[Box]:
    """The towns a person lived in, oldest first, each from when they came
    to when they left (TOOLING §12, "Place boxes: the towns a person lived
    in"). The rule, in order:

      1. A record after the death year, or with a placeholder year, is left
         out. A record that names an institution, a building or an address
         but no town (`Mark.site`: "Soldiers' Home, Riverton County,
         California") takes the town of the records either side of it when
         they are one town, whatever state it names: it never splits a
         stay. Any other county, state or country record takes the town of
         the nearest record before it in the same state (or country), else
         of the nearest after it; with neither it stands for its state or
         country (a stretch of life known no finer). The death counts only
         in a town the person's other records there would open, or where
         they hold a home record (any date); a newspaper item or one visit
         there does not count.
      2. Records in one town one after another are a run. A run that does
         not put the person there (`_establishes`: a residence, census,
         birth or death, or two records on different dates) is a visit,
         unless nothing comes before it: it goes, and the runs either side
         of it join when they are in one town. A run with a newspaper item
         in a town other records establish stays (`_held`): it keeps the
         person there, but it never opens a town. Leading runs that do not
         establish their towns go too, so the first box opens at the first
         town the records establish.
      3. A stay is judged from its first record to its last: a run of the
         town the person came from, between two runs of the new town, is
         part of the new town's stay when it holds no census and is too
         short to be a move (`_too_short`) or falls inside a residence the
         new town's records date over years. So records that alternate
         between two towns never make a box each.
      4. A stay that is neither the first nor the last, holds no birth or
         death and is too short to be a move goes (two years; one for a
         residence in another state or country with no residence back in
         the old town inside it), and the boxes either side join when they
         are in one town. So does a stay held only by newspaper items, and
         one at the end of the life. A stay is measured from its opening
         record (`_opening`), never from a newspaper item, to the first
         record of the next stay. In 5 the next town begins at its opening
         record.
      5. A first stay that is a birth alone opens its own box only when the
         next town begins two or more years later; otherwise the birth
         opens the next town's box.
      6. Each stay left is a box, opening at its first record that is no
         newspaper item and running to the next box's opening record, the
         last to the death year. A stay only its birth establishes (take
         the birth away and its own records no longer put the person there,
         and none of them runs over years) is a birthplace, not a home: its box ends at its last record (the
         birth year, for a birth alone) and is marked not `lived`.

    Pure: the records come in, the boxes go out, so the rule is tested on
    its own (tests/test_site_place_boxes.py)."""
    marks = [m for m in marks
             if m.year >= FIRST_REAL_YEAR and m.town.level in ('town', 'state', 'country')
             and (death_year is None or m.year <= death_year)]
    marks.sort(key=lambda m: (m.when, _KIND_ORDER.get(m.kind, 3), m.claim_id))
    if not marks:
        return []

    # 1. A county or state record sits with the nearest town in its state.
    # An institution in no named town between two records of one town is
    # in that town, wherever its state: it never splits a stay.
    towns = [i for i, m in enumerate(marks) if m.town.level == 'town']
    keyed: list[tuple[tuple[str, str], Mark]] = []
    for i, m in enumerate(marks):
        key = m.town.key
        if m.town.level != 'town':
            before = next((j for j in reversed(towns) if j < i), None)
            after = next((j for j in towns if j > i), None)
            if (m.site and before is not None and after is not None
                    and marks[before].town.key == marks[after].town.key):
                key = marks[before].town.key
            else:
                for j in (before, after):
                    if j is not None and _in_region(m.town, marks[j].town):
                        key = marks[j].town.key
                        break
        keyed.append((key, m))
    # The death opens a town only when the person's other records there
    # would open it, or hold a home record there: a death in the hospital
    # town next door, with at most a visit or a newspaper item there, sits
    # in the last box.
    others: dict[tuple[str, str], list[Mark]] = {}
    for key, m in keyed:
        if m.kind != DEATH:
            others.setdefault(key, []).append(m)
    lived = {key for key, ms in others.items()
             if _establishes({'marks': ms}) or {m.kind for m in ms} & {HOME, CENSUS}}
    if others:
        keyed = [(key, m) for key, m in keyed if m.kind != DEATH or key in lived]

    # 2. Runs of one town, and visits.
    runs: list[dict] = []
    for key, m in keyed:
        if runs and runs[-1]['key'] == key:
            runs[-1]['marks'].append(m)
        else:
            runs.append({'key': key, 'marks': [m]})
    opened = {run['key'] for run in runs if _establishes(run)}
    i = 1
    while i < len(runs):
        if _establishes(runs[i]) or _held(runs[i], opened):
            i += 1
            continue
        del runs[i]
        if i < len(runs) and runs[i - 1]['key'] == runs[i]['key']:
            runs[i - 1]['marks'] += runs.pop(i)['marks']
    while runs and not _establishes(runs[0]):
        runs.pop(0)      # a visit or a newspaper item never opens the first box
    if not runs:
        return []

    # 3. Stays, from the first record to the last: a short run of the town
    # the person came from, between two runs of the new town, is the new
    # town's.
    stays: list[list[dict]] = []
    i = 0
    while i < len(runs):
        stay = [runs[i]]
        came_from = runs[i - 1]['key'] if i else None
        k = i
        while (k + 2 < len(runs) and came_from is not None
               and runs[k + 1]['key'] == came_from and runs[k + 2]['key'] == runs[i]['key']
               and _between(runs[k + 1], runs[k + 2], stay)):
            stay += [runs[k + 1], runs[k + 2]]
            k += 2
        stays.append(stay)
        i = k + 1

    # 4. A stay away too short to be a move is a visit; the boxes either side
    # join when they are in one town.
    x = 1
    while x < len(stays) - 1:
        if _too_short(stays[x], stays[x + 1], stays[x - 1]) or _only_held(stays[x]):
            del stays[x]
            if stays[x - 1][0]['key'] == stays[x][0]['key']:
                stays[x - 1] += stays.pop(x)
            x = max(x - 1, 1)
            continue
        x += 1
    while len(stays) > 1 and _only_held(stays[-1]):
        stays.pop()

    # A birth alone opens its town only when the next town begins the move
    # length later; otherwise it opens the next town's box (born in the
    # hospital town next door, home a year later).
    if (len(stays) > 1 and _kinds(stays[0]) <= {BIRTH}
            and _opening(stays[1]).year - _opening(stays[0]).year < _MOVE_YEARS):
        born = [m for run in stays.pop(0) for m in run['marks']]
        stays[0].insert(0, {'key': stays[0][0]['key'], 'marks': born})

    # 5. The boxes.
    boxes: list[Box] = []
    for n, stay in enumerate(stays):
        key = stay[0]['key']
        own = [m for run in stay if run['key'] == key for m in run['marks']]
        first = _opening(stay)
        # The name the box shows: the registered town's, else as the first
        # record there writes it (a county record it took in names no town).
        named = [m.town for m in own if m.town.key == key] or [first.town]
        label = next((t for t in named if t.place_id), named[0])
        nxt = _opening(stays[n + 1]) if n + 1 < len(stays) else None
        last = max(max(m.reach, m.year) for m in own)
        rest = [m for m in own if m.kind != BIRTH]
        # Without the birth: a home record, records on two dates, or one
        # record over years there, a newspaper's too (the obituary's
        # teacher there from 1978 to 2012).
        home = (_establishes({'marks': rest})
                or any(m.reach > m.year and m.stay for m in rest))
        hi: int | None
        if not home:
            # Born here, and nothing after says they stayed: the box ends at
            # the last record placing them here, never at the next town or
            # the death (#834).
            hi = last if nxt is None else max(min(last, nxt.year), first.year)
        elif nxt is not None:
            hi = max(nxt.year, first.year)
        elif death_year is not None:
            hi = max(death_year, first.year)
        else:
            hi = None
        boxes.append(Box(label, first.when, first.year, hi,
                         list(dict.fromkeys(m.claim_id for m in own if m.claim_id)),
                         last, home))
    return boxes


def _in_region(coarse: Town, town: Town) -> bool:
    """Whether a county, state or country record (`coarse`) is in the state,
    or the country, of `town`."""
    if coarse.level == 'state':
        return bool(town.state) and _fold(town.state) == _fold(coarse.state or coarse.name)
    if coarse.level == 'country':
        mine = _country_key(coarse.country or coarse.name)
        if mine in _STATE_COUNTRIES:
            # "USA" holds every town read with a U.S. or Canadian state.
            return bool(town.state) and (not town.country
                                         or _country_key(town.country) in _STATE_COUNTRIES)
        return town.key is not None and town.key[1] == _region(None, coarse.country or coarse.name)
    return False


def _kinds(stay: Iterable[dict]) -> set[str]:
    return {m.kind for run in stay for m in run['marks']}


def _establishes(run: dict) -> bool:
    """Whether a run of records in one town puts the person there: a
    census, a residence or directory entry, the birth or the death (in a
    town another record names too), or two records on different dates, not
    counting newspaper items. One wedding or one job elsewhere is a
    visit. A residence or the person's own birth, marriage or death from a
    newspaper counts as from any other record."""
    return (bool(_kinds([run]) & _ON_ITS_OWN)
            or len({m.when for m in run['marks'] if m.kind != NEWS}) >= 2)


def _held(run: dict, opened: set) -> bool:
    """Whether a run that does not put the person in its town on its own is
    kept all the same: it holds a newspaper item, and other records open
    that town (`opened`). So the papers' notices of a man at home in
    Millbrook keep his Millbrook years whole, but never open a town."""
    return any(m.kind == NEWS for m in run['marks']) and run['key'] in opened


def _only_held(stay: list[dict]) -> bool:
    """Whether a stay's own town is there only by runs `_held` kept: such a
    stay is never a box of its own."""
    return not any(_establishes(run) for run in stay if run['key'] == stay[0]['key'])


def _opening(stay: list[dict]) -> Mark:
    """The record a stay's box opens at: its first own record that is no
    newspaper item."""
    own = [m for run in stay if run['key'] == stay[0]['key'] for m in run['marks']]
    return next((m for m in own if m.kind != NEWS), own[0])


def _too_short(stay: list[dict], after: list[dict], before: list[dict]) -> bool:
    """Whether a stay between two others is too short to be a move: it holds
    no birth or death, and the next stay begins less than two years
    after it does (one year when it holds a residence in another state or
    country than the stay before it, and no residence back in the old town
    falls inside it). The stay starts at its opening record (`_opening`),
    never at a newspaper item, and ends at the first record of the next,
    a newspaper item too: the papers seeing him back home end a stay away."""
    kinds = _kinds(stay)
    if kinds & _ALWAYS_LONG_ENOUGH:
        return False
    away = before[0]['key'][1] != stay[0]['key'][1]
    key = stay[0]['key']
    own = _kinds([run for run in stay if run['key'] == key])
    back_home = HOME in _kinds([run for run in stay if run['key'] != key])
    need = _MOVE_YEARS_AWAY if (HOME in own and away and not back_home) else _MOVE_YEARS
    return after[0]['marks'][0].year - _opening(stay).year < need


def _between(back: dict, again: dict, stay: list[dict]) -> bool:
    """Whether `back`, a run of the town the person came from that falls
    between two runs of the new town (`stay` so far, then `again`), is part
    of the new town's stay: it holds no census, and it is too short to be a
    move, or it ends inside a residence the stay's records date over years
    ("1913/1919")."""
    if CENSUS in _kinds([back]):
        return False
    if _too_short([back], [again], stay):
        return True
    reach = max((m.reach for run in stay if run['key'] == stay[0]['key']
                 for m in run['marks'] if m.kind == HOME), default=0)
    return back['marks'][-1].year <= reach
