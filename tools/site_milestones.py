"""
site_milestones.py: a person's timeline on the family site as the life in
about twenty lines.

A well-documented ancestor has dozens of records of each fact: fifteen of
his birth, a dozen of his death, a newspaper item for every year of his
working life. One timeline line per record buried the life under them. The
site's timeline is a summary instead (TOOLING §12, "Life at a glance: one
row per fact"): one row per event in the life, "(14 records)" in place of
fourteen record numbers, and at most `ROW_LIMIT` rows. The Records list at
the foot of the page stays complete, and `fha views timeline` (the private
view) keeps every claim.

This module holds the parts of that rule that read only words and numbers:
how a job, a school or a war is read from a claim's words, how a milestone
date is put in words, and which rows go when there are too many. The
builder (`site._SiteBuilder._milestone_rows`) decides which records make
which row, under the site's privacy line, and writes the rows; nothing here
reads the index or knows which site is being built.

Code map
--------
  ROW_LIMIT, rule names    the cap and the name of each kind of row
  job_phrase               the job an occupation claim gives ("bookkeeper")
  job_key, with_article    one job however spelled; "a miller"
  org_of                   the organisation a membership names
  event_words              "Court case", "Visited Pellham"
  school_of                the school and degree an education claim gives
  service_kind, war_name   what a military claim says (enlisted, discharged)
  is_naturalization        an immigration claim that is a naturalization
  milestone_date_words     the date shapes a row words its own way
  count_words, number_word "(14 records)", "Four children born"
  fit_rows                 the drop order, when a life has too many rows
"""

from __future__ import annotations

import datetime
import difflib
import re
from typing import Callable

# A timeline longer than this is trimmed by `fit_rows`.
ROW_LIMIT = 20

# The rule that made each row. `fha site trace` names it beside the row.
BIRTH, BAPTISM, MARRIAGE, DIVORCE = 'birth', 'baptism', 'marriage', 'divorce'
DEATH, BURIAL, IMMIGRATION = 'death', 'burial', 'immigration'
HOME, WORK, SCHOOL, SERVICE = 'home', 'work', 'school', 'service'
FAMILY, CHILDREN, EVENT = 'family', 'children', 'event'
MEMBERSHIP, OWN_EVENT = 'membership', 'own event'

# Rows no drop step takes away.
NEVER_DROPPED = frozenset((BIRTH, MARRIAGE, DEATH))

# The drop steps, in order (`fit_rows`).
DROP_STEPS = ('memberships and events', 'baptism', 'jobs', 'schools', 'short stays',
              'children')


# - jobs -

# Words that make a claim's words a sentence about the person ("is hauling
# grain", "has opened his mill") rather than the name of a job.
_SENTENCE_WORDS = frozenset((
    'a', 'an', 'the', 'he', 'she', 'they', 'his', 'her', 'their', 'is', 'was', 'were',
    'are', 'has', 'had', 'have', 'will', 'would', 'once', 'said', 'now', 'also', 'been',
    'being', 'did', 'does', 'who', 'that', 'which', 'became', 'served', 'worked',
    'noted', 'reported', 'born',
))
# Words ending in "-ed" that start a job, not a sentence ("hired man").
_JOB_ED_WORDS = frozenset(('hired',))
# A finite verb inside the candidate words means they are a sentence ("Cole
# worked as a bookkeeper"), never the name of a job.
_FINITE_VERBS = frozenset(('worked', 'served', 'employed', 'listed', 'appeared', 'lived', 'held',
                           'became', 'kept', 'operated', 'ran', 'said', 'reported', 'noted',
                           'earned', 'made', 'took', 'moved', 'joined', 'sold', 'owned'))
_SENTENCE_ANYWHERE = frozenset(('is', 'was', 'were', 'are', 'has', 'had', 'have', 'will',
                                'would', 'that', 'his', 'her', 'their'))

# What a census writes for someone with no job ("at home", "scholar",
# "keeping house", "retired farmer"): no row. Matched at the start of the
# words, so "retired farmer" is no job; "housekeeper", a paid job, is one.
_NON_JOBS = (
    'none', 'nil', 'no occupation', 'no trade', 'unknown', 'not stated', 'at home', 'at school',
    'in school', 'attending school', 'going to school', 'scholar', 'student', 'pupil',
    'keeping house', 'keeps house', 'keep house', 'kept house', 'housekeeping', 'housework',
    'house work', 'housewife', 'house wife', 'homemaker', 'home maker', 'own means',
    'living on own means', 'of independent means', 'independent means', 'own income',
    'retired', 'unemployed', 'out of work', 'invalid', 'disabled', 'pauper', 'inmate',
    'prisoner', 'convict', 'patient', 'lunatic', 'insane', 'boarder', 'lodger', 'visitor',
    'gentleman', 'gentlewoman', 'lady', 'annuitant', 'pensioner', 'son', 'daughter',
    'wife', 'child', 'infant', 'baby',
)
# Words that tie the job to someone else: "son of a miller", "his father was
# a farmer", "lives with her husband, a carpenter".
_RELATION_WORDS = frozenset((
    'father', 'mother', 'husband', 'wife', 'brother', 'sister', 'son', 'daughter', 'uncle',
    'aunt', 'nephew', 'niece', 'cousin', 'grandfather', 'grandmother', 'grandson',
    'granddaughter', 'widow', 'widower', 'child', 'children', 'parents', 'parent', 'stepfather',
    'stepmother', 'son-in-law', 'daughter-in-law', 'father-in-law', 'mother-in-law',
    'brother-in-law', 'sister-in-law',
))
_RELATION_OF_RE = re.compile(
    r'^(?:the\s+)?(?:son|daughter|wife|widow|widower|child|children|heir|relict|ward|'
    r'servant|apprentice)(?:-in-law)?\s+of\b', re.IGNORECASE)
_MONTHS = frozenset(('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
                     'september', 'october', 'november', 'december', 'jan', 'feb', 'mar',
                     'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec'))

# The fallback: a job word found inside a sentence ("appointed postmaster of
# Stowbridge"). Read only from a record that is no newspaper item, since a
# newspaper's sentence names many jobs it does not give the person.
_JOB_WORDS = (
    'agent', 'attorney', 'baker', 'banker', 'barber', 'blacksmith', 'bookkeeper',
    'brakeman', 'bricklayer', 'butcher', 'cabinetmaker', 'carpenter', 'clergyman', 'clerk',
    'coachman', 'conductor', 'constable', 'cook', 'cooper', 'dentist', 'doctor', 'draftsman',
    'dressmaker', 'druggist', 'editor', 'engineer', 'farmer', 'ferryman', 'fireman',
    'fisherman', 'foreman', 'gardener', 'grocer', 'housekeeper', 'innkeeper', 'jeweler',
    'judge', 'laborer', 'labourer', 'lawyer', 'machinist', 'manager', 'mason', 'mayor',
    'mechanic', 'merchant', 'midwife', 'miller', 'milliner', 'miner', 'minister', 'nurse',
    'painter', 'pastor', 'peddler', 'pharmacist', 'physician', 'plasterer', 'plumber',
    'postmaster', 'postmistress', 'preacher', 'priest', 'printer', 'publisher', 'saddler',
    'salesman', 'sawyer', 'schoolteacher', 'seamstress', 'servant', 'sheriff', 'shoemaker',
    'shopkeeper', 'storekeeper', 'superintendent', 'surveyor', 'tailor', 'teacher',
    'teamster', 'telegrapher', 'wagonmaker', 'weaver', 'wheelwright',
)
_JOB_WORD_RE = re.compile(r'\b(' + '|'.join(_JOB_WORDS) + r')s?\b', re.IGNORECASE)

# Where a job's name ends: "bookkeeper, Plains Junction Railroad", "clerk of
# the district court in Millbrook", "miller (journeyman)".
_JOB_END_RE = re.compile(r'\s*[,;(:]\s*|\s+-\s+|\s+(?:in|at|for|near)\s+', re.IGNORECASE)


def _initials_lead(text: str, names) -> int:
    """How many characters of `text` are the person's name written with
    initials ("J. Q. Hartley", "J.Q. Hartley", "J. Hartley"): initials with
    stops, then one of the person's surnames (the last word of a name of two
    words or more, or a name of one word). 0 when the words do not open so."""
    surnames = {w for n in (str(n or '').split() for n in names)
                for w in (n[-1:] if len(n) > 1 else n)}
    if not surnames:
        return 0
    m = re.match(r'(?:[A-Z]\.\s*)+(?:' + '|'.join(re.escape(w) for w in sorted(surnames)) + r')\b',
                 text)
    return m.end() if m else 0


_TITLE_RE = re.compile(r'(?:Dr|Rev|Mr|Mrs|Miss|Capt|Col|Hon)\.?\s+')
# A surname after a name taken off, with any middle initials before it
# ("Thomas" off the front of "Thomas E. Hartly, 16, was ...").
_SURNAME_VERB_RE = re.compile(r"(?:\s+[A-Z]\.)*\s+([A-Z][a-z'-]+)(?=\s+(?:" + '|'.join(sorted(
    _FINITE_VERBS | {'was', 'is'})) + r")\b)")
_SURNAME_COMMA_RE = re.compile(r"(?:\s+[A-Z]\.)*\s+([A-Z][a-z'-]+)"
                               r"(?=\s*(?:[,;(]|(?:Sr|Jr)\b)(?:(?<=[,(])\s*(\d{1,3})\b)?)")
# How alike two spellings of a surname must be: "Hartly" and "Hartley" are,
# "Potter" and "Porter" are not.
_SURNAME_SPELLING = 0.85
_SUFFIX_RE = re.compile(r'^(?:,?\s*(?:Sr|Jr)\b\.?|\s+(?:II|III|IV)\b)')


def _past_name(raw: str, surnames=frozenset(), given_only: bool = False) -> str:
    """The words after a name taken off: a suffix ("Sr.", "III") and a
    married surname ("Cole" in "Mary Hartley Cole, bookkeeper") go too. A
    capitalised word before a comma is a surname when it is one the person
    is known by or a spouse's (`surnames`, lower case), so "Thomas Hartley
    Sailor, Millbrook" keeps "Sailor". When only a first name was taken off
    (`given_only`), it is one too, unless it is a job word, if a record
    spelled a surname of theirs its own way ("Hartly") or gives the age after
    it ("Thomas Hartly, 16, was ..."). Before a verb ("Cole worked as ...")
    it is the subject of a sentence, unless it is a job word."""
    raw = _SUFFIX_RE.sub('', raw)
    m = _SURNAME_VERB_RE.match(raw)
    if m and not _JOB_WORD_RE.fullmatch(m.group(1)):
        return raw[m.end():]
    m = _SURNAME_COMMA_RE.match(raw)
    if not m:
        return raw
    word = m.group(1).casefold()
    if word in surnames or (given_only and not _JOB_WORD_RE.fullmatch(word) and (
            m.group(2) or any(difflib.SequenceMatcher(None, word, s).ratio()
                              >= _SURNAME_SPELLING for s in surnames))):
        return _SUFFIX_RE.sub('', raw[m.end():]).lstrip('; ')
    return raw


def _take_name_off(text: str, names) -> tuple[str, bool]:
    """(the words after the person's name, whether the value was only the
    name written with initials). The name may follow a title ("Dr.", "Rev.",
    "Mrs.") and be written in full, as one of `names`, or as initials and a
    surname; a surname they are known by or a spouse's after it ("Mary Hartley Cole, bookkeeper",
    "Mary Hartley Cole worked as ...") goes with it. A value that is only
    the name in full is left whole (John Miller's "miller" stays his job)."""
    surnames = frozenset(w.casefold() for n in (str(n or '').split() for n in names)
                         for w in (n[-1:] if len(n) > 1 else n))
    family = {n.split()[-1].casefold() for n in map(str, names) if len(n.split()) > 1}
    title = _TITLE_RE.match(text)
    body = text[title.end():] if title else text
    for name in sorted((str(n) for n in names if n), key=len, reverse=True):
        if body.lower().startswith(name.lower()) and not body[len(name):len(name) + 1].isalnum():
            raw = body[len(name):]
            raw = _past_name(raw, surnames, name.split()[-1].casefold() not in family)
            rest = raw.lstrip(' ,:-')
            if rest:
                return rest, False
    lead = _initials_lead(body, names)
    if lead:
        raw = body[lead:]
        raw = _past_name(raw, surnames)
        rest = raw.lstrip(' ,:-')
        return rest, not rest
    return text, False


def job_phrase(value: str | None, names=(), sentences: bool = True,
               subtype: str | None = None) -> str | None:
    """The job an occupation claim gives, in a few words, or None.

    SPEC §8.4 keeps an occupation's job in the claim's `value:`, first
    ("bookkeeper, Plains Junction Railroad"), so that is read: the person's
    own name taken off its front when words follow it (any of `names`,
    "Hartley, miller"; John Miller's "miller" stays his job), then the words
    up to the first comma, bracket or place ("in Millbrook"). Those words
    are the job when they read as one: at most five words, not a sentence
    about the person (a word such as "is", "has" or "the" at its start, or a
    past-tense verb, though "hired man" is a job), and no relation
    ("husband"). With `sentences` (a record that is no newspaper item), a
    sentence still gives a job when it holds one word of a fixed list
    ("appointed postmaster of Stowbridge" gives "postmaster"), unless a
    relation word is anywhere in the words ("farmer's wife"), the job word
    is someone's ("farmer's"), or another person's name comes before it
    ("boarded with Ezra Hartley, blacksmith"). A census's words for no job ("at home", "scholar",
    "keeping house", "retired") and a relation ("son of a miller") give
    none. The job is lower-cased at its start, so "Miller" and "miller" are
    one job (`job_key` joins other spellings); an initialism keeps its
    capitals ("US Marshal", "M.D.").

    The name is also taken off in its initial forms ("J. Q. Hartley, newly
    elected Clerk of the District Court"), and when the value is no more
    than the name, the claim's `subtype` (a hyphened job, "school-teacher")
    stands for the job, else there is none. A married surname written after
    the name ("Mary Hartley Cole worked as a bookkeeper") goes with it, and
    words holding a finite verb ("worked", "served") are never a job."""
    text = ' '.join(str(value or '').split())
    own_words: set[str] = set()
    for name in names:
        own_words |= {w.casefold() for w in str(name or '').split()}
    text, name_only = _take_name_off(text, names)
    if name_only:
        text = ' '.join(str(subtype or '').replace('-', ' ').split())
    plain = ' '.join(re.sub(r"[^a-z' -]", ' ', text.lower()).split())
    if any(plain == w or plain.startswith(w + ' ') for w in _NON_JOBS) or \
            'own means' in plain or _RELATION_OF_RE.match(text):
        return None
    head = _JOB_END_RE.split(text, maxsplit=1)[0].strip(' ').lstrip('.')
    if not re.search(r"\b(?:[A-Za-z]\.){2,}$", head):
        head = head.rstrip(' .')  # "M.D." keeps its last stop
    words = head.split()
    if 1 <= len(words) <= 5:
        first = words[0].lower()
        lowered = {w.lower() for w in words}
        if (first not in _SENTENCE_WORDS
                and (not first.endswith('ed') or first in _JOB_ED_WORDS)
                and not _SENTENCE_ANYWHERE & lowered and not _RELATION_WORDS & lowered
                and not _FINITE_VERBS & lowered
                and all(re.fullmatch(r"[A-Za-z][A-Za-z'.&-]*", w) for w in words)):
            return head if _initialism(head) else head[:1].lower() + head[1:]
    if sentences:
        m = _JOB_WORD_RE.search(text)
        if m and not _about_someone_else(text[:m.start()], own_words) \
                and not _RELATION_WORDS & {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z-]*", text)} \
                and not re.match(r"['’]s\b", text[m.end():]):
            return m.group(1).lower()
    return None


def _initialism(words: str) -> bool:
    """Whether words open with an initialism ("US Marshal", "M.D.",
    "RN"): its second character a capital or a full stop."""
    first = str(words or '').split()[0] if str(words or '').split() else ''
    return len(first) > 1 and (first[1].isupper() or first[1] == '.')


def _about_someone_else(before: str, own_words: set[str]) -> bool:
    """Whether the words before a job word tie it to someone else: a
    relation ("his father was"), or a name that is not the person's own
    ("boarded with Ezra Hartley")."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", before)
    if any(w.lower() in _RELATION_WORDS for w in words):
        return True
    return any(w[:1].isupper() and w.casefold() not in own_words
               and w.lower() not in _MONTHS for w in words[1:])


def job_key(job: str) -> str:
    """One job however it is spelled: "Clerk of District Court" and "clerk
    of the district court" are one job (case, "the" and punctuation
    dropped)."""
    words = re.sub(r"[^\w\s]", ' ', str(job or '').casefold()).split()
    return ' '.join(w for w in words if w != 'the')


_AN_EXCEPT_RE = re.compile(r'(?:uni|use|usu|uti|ure|eu|one\b|once)', re.IGNORECASE)
_AN_SILENT_H_RE = re.compile(r'(?:hour|honest|honor|honour|heir)', re.IGNORECASE)


def with_article(job: str) -> str:
    """The job as "Worked as" says it: "a miller", "an engineer"; no
    article before "the", a plural ("farm laborers") or a title-like name
    ("clerk of the district court", "Justice of the Peace"). An initialism
    takes it by the sound of its first letter's name: "a US Marshal", "an
    IRS agent", "an RN"."""
    job = str(job or '').strip()
    words = job.split()
    if not words:
        return job
    low = job.lower()
    last = words[-1].lower()
    if (words[0].lower() in ('the', 'a', 'an') or ' of ' in f' {low} '
            or (last.endswith('s') and not last.endswith(('ss', 'us', 'is')))):
        return job
    if _initialism(job):
        an = job[0].upper() in 'AEFHILMNORSX'
    else:
        an = (low[0] in 'aeiou' and not _AN_EXCEPT_RE.match(low)) or bool(_AN_SILENT_H_RE.match(low))
    return f'{"an" if an else "a"} {job}'


# - the person's own events -

def event_words(subtype: str, place: str = '', town: str = '') -> str:
    """The words of a row for an `event` claim of the person's own, from
    its subtype: hyphens read as spaces ("Court case", "Social security
    application in Baltimore"), and a visit says where ("Visited Pellham";
    `place` is the row's "in ..." words, `town` the town alone)."""
    kind = ' '.join(str(subtype or '').replace('-', ' ').split())
    if kind.lower() == 'visit':
        return f'Visited {town}' if town else 'Visit'
    kind = kind[:1].upper() + kind[1:]
    return f'{kind} {place}' if place else kind


# - memberships -

_MEMBER_LEAD_RE = re.compile(r'^(?:an?\s+)?member(?:ship)?(?:\s+(?:of|in))?\s*[,:-]?\s*(?:the\s+)?',
                             re.IGNORECASE)


def org_of(value: str | None, names=()) -> str | None:
    """The organisation a membership claim names, or None: "Thomas Hartley,
    member, Fairview Masonic Lodge No. 12 (1882 roster)" gives "Fairview
    Masonic Lodge No. 12" (the person's name, "member" and a closing
    bracket taken off)."""
    text, _only = _take_name_off(' '.join(str(value or '').split()), names)
    text = _MEMBER_LEAD_RE.sub('', text)
    text = re.sub(r'\s*\([^)]*\)\s*$', '', text).strip(' .,;:-')
    return text or None


# - schools -

_SCHOOL_RE = re.compile(r'\b(university|college|academy|seminary|institute|polytechnic|'
                        r'conservatory|normal school|high school|school)\b', re.IGNORECASE)
_GRADE_SCHOOL_RE = re.compile(r'\b(grade school|grammar school|elementary|primary school|'
                              r'common school|district school|eighth grade|8th grade)\b',
                              re.IGNORECASE)
_HIGHER_RE = re.compile(r'\b(university|college|seminary|institute|polytechnic|conservatory|'
                        r'normal school)\b', re.IGNORECASE)
_GRADUATED_RE = re.compile(r'\b(graduat\w*|degree|diploma|[BM]\.?[AS]\.?|Ph\.?D\.?|M\.?D\.?|'
                           r'LL\.?B\.?|bachelor\w*|master\w*|doctor\w*)\b', re.IGNORECASE)
_FROM_AT_RE = re.compile(r'\b(?:from|at)\s+', re.IGNORECASE)
_DEGREE_NAME_RE = re.compile(r"\b((?:bachelor|master|doctor)(?:'s)?\s+of\s+[A-Za-z ]+?)"
                             r"(?:\s+degree)?\s*$", re.IGNORECASE)


def school_of(value: str | None) -> dict | None:
    """The school an education claim names, as {'school', 'degree', 'rank',
    'graduated'}, or None for no row: a grade-school diploma (high school and
    above make rows), or words that name no school at all.

    The school is the part of the words (split at commas and semicolons)
    holding a school word ("Kansas State University"), less a leading "from"
    or "at" phrase; the degree is the first other part that is not a bare
    year ("BA History"). `rank` is 2 for a college, university, seminary or
    the like and 1 for a high school or academy, so the highest school is
    known when schools must go. `graduated` is True when the words say a
    degree, a diploma or a graduation."""
    text = ' '.join(str(value or '').split())
    if not text or _GRADE_SCHOOL_RE.search(text):
        return None
    parts = [p.strip(' .') for p in re.split(r'\s*[,;]\s*', text) if p.strip(' .')]
    part = next((p for p in parts if _SCHOOL_RE.search(p)), None)
    if part is None:
        return None
    school, lead_degree = part, None
    # What follows the last "from" or "at" that leads to a school's name ("a
    # master of arts degree from the University of Ohio", "attended school at
    # Fairview Academy"); the words before it may name the degree, and a year
    # after the school is no part of it. With none leading to a name, what
    # follows the first "from" or "at".
    cuts = list(_FROM_AT_RE.finditer(part))
    named = [m for m in cuts if _SCHOOL_RE.search(part[m.end():])]
    cut = named[-1] if named else (cuts[0] if cuts else None)
    if cut:
        school = part[cut.end():]
        degree_named = _DEGREE_NAME_RE.search(part[:cut.start()])
        lead_degree = degree_named.group(1) if degree_named else None
    school = re.sub(r'\s+(?:in\s+)?\d{4}\s*$', '', school).strip(' .')
    others = [p for p in parts if p is not part and not _SCHOOL_RE.search(p)
              and not re.fullmatch(r'(?:in\s+)?\d{4}', p)
              and not re.match(r'(?i)(?:graduated|attended|studied)\b', p)]
    degree = others[0] if others else lead_degree
    return {'school': school, 'degree': degree,
            'rank': 2 if _HIGHER_RE.search(school) else 1,
            'graduated': bool(_GRADUATED_RE.search(text))}


# - military service -

_PENSION_RE = re.compile(r"\bpension|\bsoldiers'?\s+home|\bveterans'?\s+home|\bwidow'?s claim",
                         re.IGNORECASE)
_DRAFT_RE = re.compile(r'\bdraft(?:ed)?\b|\bregistration\b|\bregistered\b', re.IGNORECASE)
_ENLIST_RE = re.compile(r'\benlist\w*|\bmustered in\b|\binducted\b|\bjoined the\b|\bvolunteered\b',
                        re.IGNORECASE)
_DISCHARGE_RE = re.compile(r'\bdischarg\w*|\bmustered out\b|\bhonorabl\w* separated\b',
                           re.IGNORECASE)
_WAR_RE = re.compile(r"\b(World War (?:I{1,2}|One|Two|1|2)\b|(?:First|Second) World War|"
                     r"War of \d{4}|(?:[A-Z][\w'.-]*\s+)+War)\b")


def service_kind(value: str | None, subtype: str | None = None) -> str | None:
    """What a military claim says the person did: 'enlisted', 'discharged',
    'served', or None for a record that is no service. A draft registration
    is not service (most men who registered never served), and a pension or
    a soldiers' home record tells of later life, so both are None."""
    text = f'{subtype or ""} {value or ""}'
    if _PENSION_RE.search(text) or _DRAFT_RE.search(text):
        return None
    if _ENLIST_RE.search(text):
        return 'enlisted'
    if _DISCHARGE_RE.search(text):
        return 'discharged'
    return 'served'


def war_name(text: str | None) -> str | None:
    """The war a record names ("Civil War", "War of 1812", "World War I"),
    as written, or None."""
    m = _WAR_RE.search(str(text or ''))
    if not m:
        return None
    words = m.group(1).split()
    # "Served in the Civil War": the capitalised words before "War" only.
    while words and words[0].lower() in ('the', 'in', 'served', 'enlisted', 'for'):
        words = words[1:]
    return ' '.join(words) or None


def is_naturalization(value: str | None, subtype: str | None = None) -> bool:
    """An immigration claim that records a naturalization, which is left off
    the timeline: becoming a citizen is not arriving."""
    return bool(re.search(r'\bnaturali[sz]|\bcitizenship\b|\bfirst papers\b|\bdeclaration of intent',
                          f'{subtype or ""} {value or ""}', re.IGNORECASE))


# - dates -

_YEAR_RE = re.compile(r'(\d{4})')


def milestone_date_words(raw: str | None) -> str | None:
    """The words for the date shapes a timeline row says its own way, or
    None to use the site's usual date words (`_humanize_edtf`):

    - two years in a row, "1858/1859", reads "1858 or 1859"; both about,
      "1922~/1923~", reads "about 1922";
    - a span inside one year of three months or more ("1871-02/1871-05")
      reads as the year; a shorter span ("1871-02/1871-03", even across a
      new year) keeps the site's words ("February or March 1871");
    - a span of more than five years reads "between 1840 and 1852";
    - "before 15 February 1871" for `[..1871-02-15]`, without "on or".
    The stored form stays in the page's markup for the owner."""
    s = str(raw or '').strip()
    if not s:
        return None
    if s.startswith('[..') and s.endswith(']'):
        return None          # `before_words` handles it after the usual words
    if '/' not in s or s.startswith('[') or s.startswith('{') or '..' in s:
        return None
    left, right = s.split('/', 1)
    a, b = _YEAR_RE.search(left), _YEAR_RE.search(right)
    if not a or not b:
        return None
    if _short_span(left, right):
        return None
    lo, hi = int(a.group(1)), int(b.group(1))
    if hi < lo:
        return None
    approx = '~' in left and '~' in right
    if lo == hi:
        return f'about {lo}' if approx else str(lo)
    if hi - lo == 1:
        return f'about {lo}' if approx else f'{lo} or {hi}'
    if hi - lo > 5:
        return f'between {lo} and {hi}'
    return None


_DAY_RE = re.compile(r'^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?[~?%]*$')


def _short_span(left: str, right: str) -> bool:
    """Whether a span that names months on both sides covers less than
    three months: "1871-02/1871-03" (two months), "1871-02-15/1871-04-01"
    (45 days). A span of years is never short."""
    a, b = _DAY_RE.match(left.strip()), _DAY_RE.match(right.strip())
    if not a or not b or not a.group(2) or not b.group(2):
        return False
    try:
        if a.group(3) and b.group(3):
            start = datetime.date(int(a.group(1)), int(a.group(2)), int(a.group(3)))
            end = datetime.date(int(b.group(1)), int(b.group(2)), int(b.group(3)))
            return (end - start).days < 90
    except ValueError:
        return False
    months = (int(b.group(1)) - int(a.group(1))) * 12 + int(b.group(2)) - int(a.group(2)) + 1
    return months < 3


def before_words(words: str) -> str:
    """"on or before 15 February 1871" as a row says it: "before 15
    February 1871"."""
    return re.sub(r'^on or before\b', 'before', words)


# - counts -

_NUMBER_WORDS = ('no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight',
                 'nine', 'ten', 'eleven', 'twelve')


def number_word(n: int) -> str:
    """"four" for 4, up to twelve; digits past it."""
    return _NUMBER_WORDS[n] if 0 <= n < len(_NUMBER_WORDS) else str(n)


def count_words(n: int) -> str:
    """"(14 records)": what a row says in place of its record numbers."""
    return f'({n} records)' if n != 1 else '(1 record)'


# - fitting the rows -

def fit_rows(rows: list[dict], limit: int = ROW_LIMIT,
             fold_children: Callable[[list[dict]], list[dict]] | None = None
             ) -> tuple[list[dict], list[str], list[tuple[dict, str]]]:
    """Trim a life's rows to `limit`, by the owner's drop order, and return
    (the rows kept, the drop steps that ran, the rows dropped with the step
    that dropped each).

    Each row is a dict with at least 'rule' (the rule names above) and
    'records' (how many records back it). Steps, in order, each run only
    while the rows are over `limit`, and each drops one row at a time:

    1. memberships and the person's own event records (a hunting trip),
       the fewest records first (the earlier first on a tie);
    2. a baptism, when there is a birth row;
    3. jobs with the fewest records first (the earlier job first on a tie),
       never the two best-documented jobs;
    4. schools below the highest (`rank`, then the latest);
    5. town stays under two years (`stay_years` below 2), the shortest first;
    6. the children's births folded into one row by `fold_children`, which
       gets every row and gives them back with the births joined.

    Birth, marriages and death never drop. A life still over the limit after
    every step keeps all its rows."""
    rows = list(rows)
    ran: list[str] = []
    dropped: list[tuple[dict, str]] = []

    def over() -> bool:
        return len(rows) > limit

    def drop(candidates: list[dict], step: str) -> None:
        for row in candidates:
            if not over():
                return
            rows.remove(row)
            dropped.append((row, step))

    if not over():
        return rows, ran, dropped
    ran.append('memberships and events')
    drop(sorted((r for r in rows if r['rule'] in (MEMBERSHIP, OWN_EVENT)),
                key=lambda r: (r.get('records', 0), r.get('when') or '')), 'memberships and events')
    if not over():
        return rows, ran, dropped
    ran.append('baptism')
    if any(r['rule'] == BIRTH for r in rows):
        drop([r for r in rows if r['rule'] == BAPTISM], 'baptism')
    if not over():
        return rows, ran, dropped
    ran.append('jobs')
    jobs = [r for r in rows if r['rule'] == WORK]
    best = sorted(jobs, key=lambda r: (-r.get('records', 0), r.get('when') or ''))[:2]
    drop(sorted((r for r in jobs if r not in best),
                key=lambda r: (r.get('records', 0), r.get('when') or '')), 'jobs')
    if not over():
        return rows, ran, dropped
    ran.append('schools')
    schools = [r for r in rows if r['rule'] == SCHOOL]
    top = max(schools, key=lambda r: (r.get('rank', 0), r.get('when') or ''), default=None)
    drop(sorted((r for r in schools if r is not top),
                key=lambda r: (r.get('rank', 0), r.get('when') or '')), 'schools')
    if not over():
        return rows, ran, dropped
    ran.append('short stays')
    drop(sorted((r for r in rows if r['rule'] == HOME and r.get('stay_years') is not None
                 and r['stay_years'] < 2),
                key=lambda r: (r['stay_years'], r.get('when') or '')), 'short stays')
    if not over():
        return rows, ran, dropped
    ran.append('children')
    if fold_children is not None:
        before = list(rows)
        rows = fold_children(rows)
        dropped += [(r, 'children') for r in before if r not in rows]
    return rows, ran, dropped
