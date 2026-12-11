"""
busy_person.py: a made-up archive with one very busy person, for testing the
family site against the shapes that broke on a real archive.

A well-documented ancestor's page, his towns' pages and his family's charts
turned out far too long and confusing once he had dozens of records for each
fact, three wives, forty newspaper mentions and addresses inside his towns.
`example-archive/` has no one that busy. This helper writes an archive that
does, so a change to the person page, the place page or the charts can be
tried against those shapes before a relative meets them. Every name is
invented, in the style of example-archive (Hartley, Millbrook). Nothing here
describes a real family. Each call writes the same files byte for byte.

    import busy_person
    ids = busy_person.make_busy_archive(root)          # writes the files
    ids['man'], ids['wives'], ids['places']['Millbrook'], ...

`make_busy_archive(root, living_visitors=False)` writes plain archive files
under `root` (made if missing) and returns a dict of ids for tests to aim at.
It does not build the index; `build_busy_index(root)` does that, and
`build_busy_site(root, out)` builds the site (see tests/test_busy_person.py).
Every claim is `status: accepted` with a `reviewed:` date, and `fha lint`
gives no errors on it.

Who is in it (all `living: false`, filed under people/connections/)
-------------------------------------------------------------------
    man          Amos Walter Hartley, 1838-1906, born Ashford (Ohio), lived in
                 Millbrook then Stowbridge (Kansas), died in Stowbridge.
    father       Ezra Hartley (died 1862)      mother  Lydia Fenwick (died 1871)
    siblings     Hannah Hartley (m. Peter Voss), Orrin Hartley (m. Louisa Reed)
    wives        Sarah Ellen Cole (m. 1864), Harriet Dunn (m. 1881),
                 Nora Lindqvist (m. 1893), in that order
    children     Clara, Edwin, Nellie (by Sarah); Ruth (by Nora)
    descendants  Frank Hartley (son of Edwin); Alice and Robert Hartley
                 (Frank's children). With `living_visitors=True` Alice and
                 Robert are written `living: true`.

Places (places/places.yaml; `within:` is the physical containment link)
-----------------------------------------------------------------------
    Millbrook       town, the first home (1865-1885)
      214 Elm Street   address within Millbrook
      Fourth Ward      district within Millbrook
      Grand Hotel      business within Millbrook
      Riverside Cemetery   cemetery within Millbrook
    Breton County   county, hierarchy text only (no `within:` anywhere)
    Stowbridge         town, the second home (1886-1906)
    Pellham         town, one visit in 1875
    Quillan          town, a research visit that found nothing
    Ashford         town in Ohio, where he was born and married the first time
    Ohio            state, used alone where a record names no town

What is in the man's records, and why it is there
-------------------------------------------------
    12 birth claims   Three dates: 1838-03-14 (six records), 1838-03-16
                      (three), 1840 (three, from ages stated in later records). Ashford on
                      four, Ohio alone on eight. The person page's key facts
                      must fold a dozen records of one fact into a few lines
                      and the source numbers must not run on.
    5 marriage claims One marriage (Sarah, 1864, Ashford). One of the five, a
                      pension affidavit, names no spouse. Siblings' weddings
                      have two records each (a register and a newspaper
                      notice).
    3 wives           Marriages in 1864, 1881 and 1893. Every wife must join
                      the man and never another wife.
    4 children        Three by Sarah, one by Nora; each child's birth record
                      names both parents.
    6 death claims    1906-02-11 (four records) and 1906-02-14 (two), Stowbridge.
    3 burial claims   1906-02-15 at Riverside Cemetery, a cemetery inside
                      Millbrook (he died in Stowbridge and is buried in the
                      first town).
    Residence, census and occupation claims, 1865 to 1905:
        Millbrook 1865-1885: at the town, at 214 Elm Street, in the Fourth
        Ward (registered), at the Grand Hotel (registered), and two claims
        whose place is only text that names the town ("Second Ward,
        Millbrook", "Water Street, Millbrook"). One event in Pellham on
        1875-07-04 sits in the middle of this stay (a visit).
        Breton County 1885: one record at county level, between the two towns.
        Stowbridge 1886-1905.
        Where the page rolls places up to towns, the street, ward and hotel
        must count as Millbrook, and the county record must not end a stay.
    40 clippings      Newspaper sources, one dated claim each (alternating
                      `event` and `occupation`, one a year from 1866 to 1905),
                      each with a title and a short transcript file. A page
                      with this many single mentions must show them as a
                      summary, not forty timeline rows.
    10 undated claims One family-notes source, no dates (occupation, residence,
                      event and name claims). An undated fact has no place on
                      a timeline.
    3 written stories notes/narratives/, `share: true`, naming him, for the
                      person page's Stories section.
    Parents' deaths   Ezra 1862, Lydia 1871, one record each.

Other shapes
------------
    Research visit   One undated `event` claim at Quillan with
                     `roles: {subject: [Alice, Robert], mentioned: [man,
                     father]}`: two descendants searched the courthouse and
                     found nothing. A place page lists the two as visitors
                     and never lists the man or his father as having been
                     there.

Event record
------------
    events/hartley-cole-wedding-1864_{e-id}.md  The man's first wedding
                     (`kind: wedding`, `subjects:` the man and Sarah), gathering
                     the five marriage records above, with a two-sentence
                     story. Real archives have no event records yet, so the
                     timeline work can be tried on one here. A claim belongs to
                     at most one event (SPEC §15a).

`ids` holds: `events` (the one event's id, in a list), `man`, `father`, `mother`, `siblings`, `sibling_spouses`,
`wives` (in marriage order), `children`, `grandson`, `visitors`, `places`
(name to id), `sources` (key to id) and `counts` (what the lists above say).
"""

from __future__ import annotations

import contextlib
import io
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'tools'))
sys.path.insert(0, str(HERE))

from make_large_archive import _id, _quote, _slug, _write   # noqa: E402  (one id/file style for made-up archives)

REVIEWED = '2026-12-01'

_HEADLINES = [
    ('event', 'is back from a trip to the county seat on business'),
    ('occupation', 'has opened his mill for the season and will grind on shares'),
    ('event', 'served on the jury at the spring term of court'),
    ('occupation', 'has put a new stock of dry goods on his shelves'),
    ('event', 'spoke at the meeting of the town council about the bridge'),
    ('occupation', 'is hauling grain to the elevator for the farmers'),
    ('event', 'lost a horse to the fever, a fine bay mare'),
    ('occupation', 'has been named a judge of the township election'),
    ('event', 'gave a supper for the lodge on the anniversary'),
    ('occupation', 'is now buying wheat at the highest price'),
]


class _Builder:
    """Collects people, places, sources and stories, then writes the files."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.n_person = self.n_place = self.n_source = self.n_claim = 0
        self.people: dict[str, dict] = {}
        self.places: dict[str, str] = {}
        self.place_lines: list[str] = []
        self.sources: dict[str, str] = {}
        self.claims_of: dict[str, list[str]] = {}

    # -- ids -----------------------------------------------------------------
    def person(self, name: str, sex: str, living: bool = False) -> str:
        pid = _id('p', 100 + self.n_person)
        self.n_person += 1
        self.people[pid] = {'name': name, 'sex': sex, 'living': living}
        return pid

    def place(self, name: str, kind: str, hierarchy: str | None = None, within: str | None = None,
              coords: tuple[float, float] | None = None) -> str:
        lid = _id('l', 100 + self.n_place)
        self.n_place += 1
        self.places[name] = lid
        lines = [f'- id: {lid}', f'  name: {_quote(name)}', f'  kind: {kind}']
        if within:
            lines.append(f'  within: {within}')
        if hierarchy:
            lines.append(f'  hierarchy: {_quote(hierarchy)}')
        if coords:
            lines.append(f'  coords: [{coords[0]}, {coords[1]}]')
        self.place_lines += lines
        return lid

    # -- claims and sources --------------------------------------------------
    def claim(self, ctype: str, value: str, persons: list[str], date: str | None = None,
              place: str | None = None, place_text: str | None = None,
              roles: dict | None = None, subtype: str | None = None,
              confidence: str = 'medium') -> str:
        cid = _id('c', 100 + self.n_claim)
        self.n_claim += 1
        out = [f'- id: {cid}', f'  type: {ctype}']
        if subtype:
            out.append(f'  subtype: {subtype}')
        out += [f'  value: {_quote(value)}', '  persons:']
        out += [f'    - "[[{p}|{self.people[p]["name"]}]]"' for p in persons]
        if date:
            out.append(f'  date: {date}')
        if place:
            out.append(f'  place: {place}')
        if place_text:
            out.append(f'  place_text: {_quote(place_text)}')
        out += ['  status: accepted', f'  reviewed: {REVIEWED}', '  reviewed_by: human',
                f'  confidence: {confidence}']
        if roles:
            out.append('  roles:')
            for role, who in roles.items():
                out.append(f'    {role}: {who if isinstance(who, str) else "[" + ", ".join(who) + "]"}')
        return '\n'.join(out)

    def source(self, key: str, stype: str, title: str, date: str, claims: list[str],
               persons: list[str], places: list[str] = (), newspaper: str | None = None,
               transcript: str | None = None) -> str:
        sid = _id('s', 100 + self.n_source)
        self.n_source += 1
        self.sources[key] = sid
        self.claims_of[key] = [m for t in claims for m in re.findall(r'^- id: (c-\S+)', t, re.M)]
        stem = f'{_slug(title)[:60]}_{sid}'
        head = ['---', f'id: {sid}', f'title: {_quote(title)}', f'source_type: {stype}',
                f"source_date: '{date}'", 'source_class: original']
        if newspaper:
            head.append(f'newspaper: {_quote(newspaper)}')
        head.append(f'citation: {_quote(title + " (invented record).")}')
        head.append('people:')
        head += [f'  - "[[{p}|{self.people[p]["name"]}]]"' for p in dict.fromkeys(persons)]
        if places:
            head.append('places:')
            head += [f'  - "[[{lid}]]"' for lid in dict.fromkeys(places)]
        if transcript:
            doc = f'documents/{stype}/{stem}/{stem}.txt'
            head += ['files:', f'  - file: {doc}', '    role: transcript', '    is_primary: true']
            _write(self.root / doc, transcript + '\n')
        head += ['created: 2026-12-01', '---', '', '## Claims', '```yaml',
                 '\n\n'.join(claims), '```', '', '## Notes', 'Invented for tests.', '']
        _write(self.root / 'sources' / stype / f'{stem}.md', '\n'.join(head))
        return sid


def make_busy_archive(root: Path, living_visitors: bool = False) -> dict:
    """Write the busy-person archive under `root` and return its ids (see the
    module docstring for what is in it and why)."""
    root.mkdir(parents=True, exist_ok=True)
    b = _Builder(root)

    # Places ---------------------------------------------------------------
    millbrook = b.place('Millbrook', 'town', 'Millbrook, Breton County, Kansas, USA', coords=(38.9, -96.2))
    elm = b.place('214 Elm Street', 'address', within=millbrook, coords=(38.9012, -96.2031))
    ward = b.place('Fourth Ward', 'district', within=millbrook)
    hotel = b.place('Grand Hotel', 'business', within=millbrook, coords=(38.8995, -96.2018))
    cemetery = b.place('Riverside Cemetery', 'cemetery', within=millbrook, coords=(38.9051, -96.1987))
    county = b.place('Breton County', 'county', 'Breton County, Kansas, USA')
    stowbridge = b.place('Stowbridge', 'town', 'Stowbridge, Breton County, Kansas, USA', coords=(38.7, -96.5))
    pellham = b.place('Pellham', 'town', 'Pellham, Ridge County, Kansas, USA', coords=(39.3, -95.8))
    quillan = b.place('Quillan', 'town', 'Quillan, Ridge County, Kansas, USA', coords=(39.5, -96.9))
    ashford = b.place('Ashford', 'town', 'Ashford, Marlow County, Ohio, USA', coords=(40.4, -82.7))
    ohio = b.place('Ohio', 'state', 'Ohio, USA')
    _write(root / 'places' / 'places.yaml', '# Invented places for the busy-person archive.\n'
           + '\n'.join(b.place_lines) + '\n')

    # People ---------------------------------------------------------------
    man = b.person('Amos Walter Hartley', 'M')
    father = b.person('Ezra Hartley', 'M')
    mother = b.person('Lydia Fenwick', 'F')
    hannah = b.person('Hannah Hartley', 'F')
    orrin = b.person('Orrin Hartley', 'M')
    peter = b.person('Peter Voss', 'M')
    louisa = b.person('Louisa Reed', 'F')
    sarah = b.person('Sarah Ellen Cole', 'F')
    harriet = b.person('Harriet Dunn', 'F')
    nora = b.person('Nora Lindqvist', 'F')
    clara = b.person('Clara Hartley', 'F')
    edwin = b.person('Edwin Hartley', 'M')
    nellie = b.person('Nellie Hartley', 'F')
    ruth = b.person('Ruth Hartley', 'F')
    frank = b.person('Frank Hartley', 'M')
    alice = b.person('Alice Hartley', 'F', living=living_visitors)
    robert = b.person('Robert Hartley', 'M', living=living_visitors)
    wives = [sarah, harriet, nora]
    children = [clara, edwin, nellie, ruth]

    c = b.claim
    cohort = {'child': man, 'parent': [father, mother]}

    # 12 birth claims for the man (three dates; a town on four, the state alone on eight).
    births = [
        ('vital-record', 'Ashford birth register, Hartley', '1838-03-14', '1838-03-14', ashford, True),
        ('vital-record', 'Ashford Methodist baptism and birth register, Hartley', '1838-04-22', '1838-03-14', ashford, True),
        ('other', 'Hartley family Bible, births', '1850', '1838-03-14', ashford, True),
        ('military-record', 'Union Army enlistment paper, Hartley', '1862-08-14', '1838-03-14', ohio, False),
        ('military-record', 'Pension application, Hartley', '1890-05-02', '1838-03-14', ohio, False),
        ('other', 'Millbrook lodge membership roll, Hartley', '1884-01-10', '1838-03-14', ohio, False),
        ('newspaper', 'Millbrook Courier, fiftieth birthday notice', '1888-03-16', '1838-03-16', ashford, False),
        ('other', 'Breton County history, sketch of Hartley', '1890', '1838-03-16', ohio, False),
        ('vital-record', 'Stowbridge marriage license, Hartley and Lindqvist', '1893-04-18', '1838-03-16', ohio, False),
        ('other', 'Stowbridge postmaster appointment, Hartley', '1892-06-01', '1840', ohio, False),
        ('other', 'Stowbridge school board minutes, Hartley', '1896', '1840', ohio, False),
        ('other', 'Stowbridge bank directors list, Hartley', '1901', '1840', ohio, False),
    ]
    for n, (stype, title, sdate, bdate, where, parents) in enumerate(births, 1):
        who = [man, father, mother] if parents else [man]
        cl = c('birth', f'Amos Walter Hartley born {bdate}' + (', Ashford, Ohio' if where == ashford else ', Ohio'),
               who, date=bdate, place=where, roles=cohort if parents else {'child': man},
               confidence='high' if stype in ('vital-record', 'vital-record') else 'medium')
        b.source(f'birth-{n}', stype, title, sdate, [cl], who, [where],
                 newspaper='Millbrook Courier' if stype == 'newspaper' else None)

    # Parents and siblings: relationship ties, and each parent's death.
    ties = [c('relationship', f'{b.people[k]["name"]} was a child of Ezra Hartley and Lydia Fenwick',
              [k, father, mother], roles={'child': k, 'parent': [father, mother]}, subtype='biological')
            for k in (hannah, man, orrin)]
    b.source('family-tree', 'other', 'Hartley family tree notes, typescript', '1930', ties,
             [hannah, man, orrin, father, mother])
    b.source('father-death', 'vital-record', 'Ashford death register, Ezra Hartley', '1862-09-03',
             [c('death', 'Ezra Hartley died', [father], date='1862-09-03', place=ashford, roles={'deceased': father}, confidence='high')],
             [father], [ashford])
    b.source('mother-death', 'vital-record', 'Ashford death register, Lydia Fenwick', '1871-01-20',
             [c('death', 'Lydia Fenwick died', [mother], date='1871-01-20', place=ashford, roles={'deceased': mother}, confidence='high')],
             [mother], [ashford])

    # Siblings' weddings, two records each.
    for key, a, z, year, where in (('hannah', hannah, peter, '1858-05-09', ashford),
                                   ('orrin', orrin, louisa, '1867-10-17', millbrook)):
        for kind, stype, title in (('register', 'vital-record', 'marriage register'),
                                   ('notice', 'newspaper', 'marriage notice')):
            nm = f'{b.people[a]["name"]} and {b.people[z]["name"]}'
            b.source(f'{key}-wedding-{kind}', stype, f'{title.capitalize()}, {nm}', year,
                     [c('marriage', f'{nm} married', [a, z], date=year, place=where, roles={'spouse': [a, z]},
                        confidence='high' if kind == 'register' else 'medium')],
                     [a, z], [where], newspaper='Millbrook Courier' if kind == 'notice' else None)

    # Five records of the first marriage, one naming no spouse; then the later two.
    sx = 'Amos Walter Hartley and Sarah Ellen Cole married, Ashford, Ohio'
    for n, (stype, title, sdate) in enumerate((
            ('vital-record', 'Ashford marriage register, Hartley and Cole', '1864-06-12'),
            ('vital-record', 'Ashford Methodist marriage register, Hartley and Cole', '1864-06-12'),
            ('newspaper', 'Ashford Gazette, marriage notice, Hartley and Cole', '1864-06-18'),
            ('other', 'Hartley family Bible, marriages', '1880')), 1):
        b.source(f'marriage-1-{n}', stype, title, sdate,
                 [c('marriage', sx, [man, sarah], date='1864-06-12', place=ashford, roles={'spouse': [man, sarah]},
                    confidence='high' if n < 3 else 'medium')],
                 [man, sarah], [ashford], newspaper='Ashford Gazette' if stype == 'newspaper' else None)
    b.source('marriage-1-5', 'military-record', 'Pension affidavit, Hartley, on his marriage', '1890-05-02',
             [c('marriage', 'Amos Walter Hartley swore he was married in June 1864 and named no wife',
                [man], date='1864-06', place=ohio, roles={'spouse': man})], [man], [ohio])
    b.source('marriage-2', 'vital-record', 'Millbrook marriage register, Hartley and Dunn', '1881-10-05',
             [c('marriage', 'Amos Walter Hartley and Harriet Dunn married, Millbrook', [man, harriet],
                date='1881-10-05', place=millbrook, roles={'spouse': [man, harriet]}, confidence='high')],
             [man, harriet], [millbrook])
    b.source('marriage-3', 'vital-record', 'Stowbridge marriage register, Hartley and Lindqvist', '1893-04-20',
             [c('marriage', 'Amos Walter Hartley and Nora Lindqvist married, Stowbridge', [man, nora],
                date='1893-04-20', place=stowbridge, roles={'spouse': [man, nora]}, confidence='high')],
             [man, nora], [stowbridge])

    # Children's births name both parents.
    for key, kid, mom, when, where in (('clara', clara, sarah, '1865-02-08', millbrook),
                                       ('edwin', edwin, sarah, '1868-09-30', millbrook),
                                       ('nellie', nellie, sarah, '1872-05-19', millbrook),
                                       ('ruth', ruth, nora, '1895-07-03', stowbridge)):
        nm = b.people[kid]['name']
        b.source(f'birth-{key}', 'vital-record', f'Birth register, {nm}', when,
                 [c('birth', f'{nm} born', [kid, man, mom], date=when, place=where,
                    roles={'child': kid, 'parent': [man, mom]}, confidence='high')],
                 [kid, man, mom], [where])

    # Later generations, for the descendants chart and the visit.
    b.source('descendants', 'other', 'Hartley descendants chart, typescript', '1990',
             [c('relationship', 'Frank Hartley was a son of Edwin Hartley', [frank, edwin],
                roles={'child': frank, 'parent': edwin}, subtype='biological'),
              c('relationship', 'Alice Hartley was a daughter of Frank Hartley', [alice, frank],
                roles={'child': alice, 'parent': frank}, subtype='biological'),
              c('relationship', 'Robert Hartley was a son of Frank Hartley', [robert, frank],
                roles={'child': robert, 'parent': frank}, subtype='biological')],
             [frank, edwin, alice, robert])

    # 6 death claims (two dates) and 3 burial claims.
    deaths = [('vital-record', 'Stowbridge death register, Hartley', '1906-02-11', '1906-02-11', 'high'),
              ('newspaper', 'Stowbridge Ledger, death of Amos Hartley', '1906-02-15', '1906-02-11', 'medium'),
              ('other', 'Stowbridge physician\'s record, Hartley', '1906-02-11', '1906-02-11', 'medium'),
              ('other', 'Hartley family Bible, deaths', '1906', '1906-02-11', 'medium'),
              ('newspaper', 'Millbrook Courier, death of a former townsman', '1906-02-16', '1906-02-14', 'low'),
              ('other', 'Lodge memorial minutes, Hartley', '1906-03-03', '1906-02-14', 'low')]
    for n, (stype, title, sdate, ddate, conf) in enumerate(deaths, 1):
        b.source(f'death-{n}', stype, title, sdate,
                 [c('death', f'Amos Walter Hartley died, Stowbridge, {ddate}', [man], date=ddate, place=stowbridge,
                    roles={'deceased': man}, confidence=conf)],
                 [man], [stowbridge],
                 newspaper={2: 'Stowbridge Ledger', 5: 'Millbrook Courier'}.get(n))
    for n, (stype, title, sdate) in enumerate((
            ('other', 'Riverside Cemetery burial book, Hartley', '1906-02-15'),
            ('newspaper', 'Stowbridge Ledger, funeral of Amos Hartley', '1906-02-17'),
            ('other', 'Riverside Cemetery lot deed, Hartley', '1884')), 1):
        b.source(f'burial-{n}', stype, title, sdate,
                 [c('burial', 'Amos Walter Hartley buried, Riverside Cemetery, Millbrook', [man], date='1906-02-15',
                    place=cemetery, roles={'deceased': man})],
                 [man], [cemetery], newspaper='Stowbridge Ledger' if stype == 'newspaper' else None)

    # Residence, census and occupation over 40 years in two towns.
    def one(key, stype, title, sdate, claims, places, **kw):
        b.source(key, stype, title, sdate, claims, [man], places, **kw)

    one('res-1865', 'other', 'Millbrook tax roll, 1865', '1865',
        [c('residence', 'Hartley lived in Millbrook', [man], date='1865', place=millbrook)], [millbrook])
    one('census-1870', 'census', '1870 census, Millbrook, Hartley household', '1870-06-14',
        [c('residence', 'Hartley household, Millbrook', [man], date='1870-06-14', place=millbrook, roles={'head': man}),
         c('occupation', 'Hartley, miller', [man], date='1870-06-14', place=millbrook)], [millbrook])
    one('res-1871', 'other', 'Millbrook city directory, 1871', '1871',
        [c('residence', 'Hartley lived at 214 Elm Street', [man], date='1871', place=elm)], [elm])
    one('visit-1875', 'other', 'Pellham Independence Day program, 1875', '1875-07-04',
        [c('event', 'Hartley visited Pellham for the Fourth of July', [man], date='1875-07-04', place=pellham,
           subtype='visit')], [pellham])
    one('res-1876', 'other', 'Millbrook voters list, 1876', '1876',
        [c('residence', 'Hartley lived in the Fourth Ward', [man], date='1876', place=ward)], [ward])
    one('res-1878', 'other', 'Millbrook school census, 1878', '1878',
        [c('residence', 'Hartley lived in the Second Ward', [man], date='1878', place_text='Second Ward, Millbrook')],
        [])
    one('census-1880', 'census', '1880 census, Millbrook, Hartley household', '1880-06-09',
        [c('residence', 'Hartley household, Millbrook', [man], date='1880-06-09', place=millbrook, roles={'head': man}),
         c('occupation', 'Hartley, grocer', [man], date='1880-06-09', place=millbrook)],
        [millbrook])
    one('res-1882', 'other', 'Grand Hotel register, 1882', '1882',
        [c('residence', 'Hartley lived at the Grand Hotel', [man], date='1882', place=hotel)], [hotel])
    one('res-1884', 'other', 'Millbrook water bills, 1884', '1884',
        [c('residence', 'Hartley lived on Water Street', [man], date='1884', place_text='Water Street, Millbrook')], [])
    one('res-1885', 'other', 'Breton County land records, 1885', '1885',
        [c('residence', 'Hartley owned land in Breton County', [man], date='1885', place=county)], [county])
    one('res-1886', 'other', 'Stowbridge tax roll, 1886', '1886',
        [c('residence', 'Hartley lived in Stowbridge', [man], date='1886', place=stowbridge)], [stowbridge])
    one('res-1890', 'other', 'Stowbridge city directory, 1890', '1890',
        [c('residence', 'Hartley lived in Stowbridge', [man], date='1890', place=stowbridge),
         c('occupation', 'Hartley, hardware dealer', [man], date='1890', place=stowbridge)], [stowbridge])
    one('occ-1892', 'other', 'Postmaster appointments, Stowbridge, 1892', '1892-06-01',
        [c('occupation', 'Hartley appointed postmaster of Stowbridge', [man], date='1892-06-01', place=stowbridge)], [stowbridge])
    one('res-1895', 'other', 'Stowbridge voters list, 1895', '1895',
        [c('residence', 'Hartley lived in Stowbridge', [man], date='1895', place=stowbridge)], [stowbridge])
    one('census-1900', 'census', '1900 census, Stowbridge, Hartley household', '1900-06-04',
        [c('residence', 'Hartley household, Stowbridge', [man], date='1900-06-04', place=stowbridge, roles={'head': man}),
         c('occupation', 'Hartley, postmaster', [man], date='1900-06-04', place=stowbridge)],
        [stowbridge])
    one('res-1905', 'other', 'Stowbridge tax roll, 1905', '1905',
        [c('residence', 'Hartley lived in Stowbridge', [man], date='1905', place=stowbridge)], [stowbridge])

    # 40 newspaper clippings, one mention each.
    for i in range(40):
        year = 1866 + i
        when = f'{year}-{1 + (i * 5) % 12:02d}-{1 + (i * 7) % 28:02d}'
        ctype, line = _HEADLINES[i % len(_HEADLINES)]
        town, paper = ('Millbrook', 'Millbrook Courier') if year < 1886 else ('Stowbridge', 'Stowbridge Ledger')
        where = millbrook if year < 1886 else stowbridge
        has_place = i % 7 != 3
        title = f'{paper}, {when}: Mr. Hartley {line.split(",")[0]}'
        text = (f'{town.upper()} NEWS. Mr. A. W. Hartley {line}. Our townsman is well known to all.\n\n'
                f'(Clipping {i + 1} of 40, {paper}, {when}.)')
        one(f'clipping-{i + 1:02d}', 'newspaper', title, when,
            [c(ctype, f'A newspaper noted that Hartley {line}', [man], date=when,
               place=where if has_place else None)],
            [where] if has_place else [], newspaper=paper, transcript=text)

    # Ten undated claims about him in one family-notes source.
    notes = [c('occupation', 'Hartley was said to have worked as a ferryman as a boy', [man]),
             c('occupation', 'Hartley once kept a livery stable', [man]),
             c('occupation', 'Hartley served as a deacon of the Methodist church', [man]),
             c('residence', 'Hartley lived for a time in Millbrook', [man], place=millbrook),
             c('residence', 'Hartley ended his life in Stowbridge', [man], place=stowbridge),
             c('event', 'Hartley walked from Ashford to Millbrook with a wagon of goods', [man]),
             c('event', 'Hartley was thrown from a wagon and kept a limp for life', [man]),
             c('event', 'Hartley won a prize for his wheat at the county fair', [man], place=county),
             c('event', 'Hartley never learned to swim and never went near the river', [man]),
             c('name', 'Hartley was called Wally by his sisters', [man], subtype='nickname')]
    b.source('family-notes', 'other', 'Hartley family notes, undated recollections', '1935', notes, [man],
             [millbrook, stowbridge, county])

    # The research visit at Quillan.
    visitors = [alice, robert]
    b.source('visit-quillan', 'other', 'Quillan courthouse visit, research log', '2008-05-10',
             [c('event', 'Alice and Robert Hartley searched the Quillan courthouse for Amos and Ezra Hartley and found nothing',
                visitors + [man, father], place=quillan, subtype='research-visit',
                roles={'subject': visitors, 'mentioned': [man, father]})],
             visitors + [man, father], [quillan])

    # One event record: the first wedding, gathering its five records.
    eid = _id('e', 100)
    keys = [f'marriage-1-{n}' for n in range(1, 6)]
    link = lambda pid: f'[[{pid}|{b.people[pid]["name"]}]]'   # noqa: E731
    event = '\n'.join(
        ['---', f'id: {eid}', 'aliases:', f'  - {eid}', 'title: Hartley-Cole wedding, 1864', 'kind: wedding',
         'date: 1864-06-12', f'place: "[[{ashford}|Ashford]]"', 'subjects:', f'  - "{link(man)}"',
         f'  - "{link(sarah)}"', 'people:', f'  - "{link(man)}"', f'  - "{link(sarah)}"', 'sources:']
        + [f'  - "[[{b.sources[k]}]]"' for k in keys] + ['claims:']
        + [f'  - "[[{cid}]]"' for k in keys for cid in b.claims_of[k]]
        + ['summary: Amos Hartley and Sarah Cole marry in Ashford in June 1864.', 'created: 2026-12-01', '---', '',
           "> **This event's record - yours to write.** One happening in the family: who it",
           '> belongs to, who was there, the records of it, and its story. Tools add the people',
           '> and sources of its claims; everything else here is yours.', '', '## Story',
           f'{link(man)} and {link(sarah)} were married at Ashford on 12 June 1864 [[{b.sources["marriage-1-1"]}]]. '
           f'The marriage was announced in the Ashford paper a few days later [[{b.sources["marriage-1-3"]}]].',
           '', '## Notes', ''])
    _write(root / 'events' / f'hartley-cole-wedding-1864_{eid}.md', event)

    # Three written stories.
    stories = [('How Amos Hartley came to Millbrook', '1865/1885',
                'He left Ohio with a young wife and a wagon, and made a mill town his home.'),
               ('The three wives of Amos Hartley', '1864/1893',
                'Three marriages, each in a different town and a different decade.'),
               ('The postmaster of Stowbridge', '1886/1906',
                'The last twenty years of his life, handing out the mail.')]
    for n, (title, span, summary) in enumerate(stories):
        body = (f'---\ntitle: {title}\nsummary: {summary}\ndate: {span}\nshare: true\n'
                f'people:\n  - "[[{man}|Amos Walter Hartley]]"\nplaces:\n  - "[[{millbrook}|Millbrook]]"\n'
                f'created: 2026-12-0{n + 1}\n---\n\n# {title}\n\n{summary} Amos Hartley lived in '
                f'[[{millbrook}|Millbrook]] and later in [[{stowbridge}|Stowbridge]].\n')
        _write(root / 'notes' / 'narratives' / f'{_slug(title)}.md', body)

    # People files and fha.yaml.
    for pid, p in b.people.items():
        surname = p['name'].split()[-1].lower()
        given = '_'.join(p['name'].split()[:-1]).lower()
        text = '\n'.join(['---', f'id: {pid}', f'name: {_quote(p["name"])}', f'sex: {p["sex"]}',
                          f'living: {"true" if p["living"] else "false"}', 'tier: curated', '---',
                          f'# {p["name"]}', '', '## Biography', '', '*(none yet)*', ''])
        _write(root / 'people' / 'connections' / f'{surname}__{given}_{pid}.md', text)
    _write(root / 'fha.yaml', ('roots:\n  photos: photos\n  documents: documents\n'
                               f'root_person: {man}\n'
                               'site:\n  archive_name: The Busy Person Archive\n'))
    (root / 'photos').mkdir(exist_ok=True)

    return {'man': man, 'father': father, 'mother': mother, 'siblings': [hannah, orrin],
            'sibling_spouses': [peter, louisa], 'wives': wives, 'children': children,
            'grandson': frank, 'visitors': visitors,
            'events': [eid], 'places': dict(b.places), 'sources': dict(b.sources),
            'people': {pid: p['name'] for pid, p in b.people.items()},
            'counts': {'births': 12, 'marriage_records': 5, 'deaths': 6, 'burials': 3,
                       'clippings': 40, 'undated': 10, 'stories': 3}}


def build_busy_index(root: Path) -> None:
    """Index the archive the way `fha index` does, quietly."""
    import index as index_mod
    from _lib import load_fha_yaml
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        index_mod.build_index(root, load_fha_yaml(root))


def build_busy_site(root: Path, out: Path, site, **mode) -> dict:
    """Build the family site from the indexed archive with the loaded `site`
    module and return its result (`status`, `messages`)."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return site.run_site(root, out, **mode)
