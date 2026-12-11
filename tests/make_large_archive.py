"""
make_large_archive.py: a made-up family archive the size of a real one.

The owner's own archive holds about 2,000 people and close to 10,000 sources,
and the family site's indexes, pickers and search have to stay quick at that
size. `example-archive/` holds about twenty people, which proves nothing
about speed. This script writes a synthetic archive of any size so the build
and the browser side can be timed against it (tests/test_site_indexes.py).

Every name is invented: given names are common first names and surnames are
built from syllables, so nothing here describes a real family. Each run with
the same arguments writes the same files byte for byte (a fixed random seed),
so two timings compare like with like.

What it writes, as plain archive files `fha index` reads:
  - fha.yaml with a root person and a site name;
  - places/places.yaml: countries, states and counties written only in
    `hierarchy:` text, towns registered with that text, and a few houses
    registered `within:` a town (one of them restricted);
  - people/connections/*.md: curated person records, about one in ten
    living or of unknown status, a few restricted, married women carrying a
    `married_name:`;
  - sources/{type}/*.md: births, marriages, deaths, censuses and newspaper
    items with accepted claims naming the people, with places, and parent and
    marriage ties so relationships and the family-tree numbers work.

Run it by hand to make a copy to look at:

    py -3.14 tests/make_large_archive.py OUT_DIR [--people 2000] [--sources 10000]
"""

from __future__ import annotations

import argparse
import random
from pathlib import Path

_ALPHABET = '0123456789abcdefghjkmnpqrstvwxyz'   # Crockford base32 as the archive writes it

_GIVEN_F = ['Ada', 'Alma', 'Bertha', 'Clara', 'Cora', 'Dora', 'Edith', 'Ella', 'Emma',
            'Esther', 'Flora', 'Grace', 'Hattie', 'Ida', 'Iris', 'Josefa', 'Lena', 'Lottie',
            'Mabel', 'Martha', 'Minnie', 'Nora', 'Olive', 'Pearl', 'Rosa', 'Ruth', 'Stella',
            'Tillie', 'Vera', 'Zofia']
_GIVEN_M = ['Abel', 'Amos', 'Arno', 'Calvin', 'Cyrus', 'Elias', 'Emil', 'Felix', 'Frank',
            'Gideon', 'Hiram', 'Homer', 'Ira', 'Jasper', 'Jonas', 'Lyman', 'Milo', 'Nils',
            'Oren', 'Otto', 'Pavel', 'Rufus', 'Silas', 'Stefan', 'Tobias', 'Virgil', 'Walter',
            'Wendell', 'Willis', 'Zeke']
_MIDDLE = ['Anne', 'Louise', 'May', 'Rose', 'James', 'Lee', 'Ray', 'Dale', 'Jean', 'Mae']
_SYLL_A = ['Ash', 'Bran', 'Cal', 'Dun', 'Eld', 'Fal', 'Gar', 'Hol', 'Kest', 'Lor', 'Mar',
           'Nor', 'Oak', 'Pell', 'Quil', 'Rad', 'Stam', 'Tarn', 'Vell', 'Wick', 'Yarl', 'Zell',
           'Brod', 'Krem', 'Wis', 'Szy', 'Dob', 'Lach']
_SYLL_B = ['ford', 'by', 'wick', 'ley', 'ton', 'ham', 'mere', 'stead', 'well', 'brook',
           'ski', 'ova', 'berg', 'holm', 'dale', 'gate', 'cott', 'marsh', 'ridge', 'worth']
_SOURCE_KINDS = [('vital-record', 'birth'), ('vital-record', 'death'),
                 ('vital-record', 'marriage'), ('census', 'census'), ('newspaper', 'newspaper'),
                 ('church-record', 'baptism'), ('military', 'military')]


def _id(prefix: str, n: int) -> str:
    """A valid record id from a counter: the prefix, then 10 Crockford
    characters. A leading 'z' keeps these apart from any hand-made id."""
    chars = []
    for _ in range(9):
        chars.append(_ALPHABET[n % 32])
        n //= 32
    return f'{prefix}-z' + ''.join(reversed(chars))


def _slug(text: str) -> str:
    return ''.join(ch if ch.isalnum() else '-' for ch in text.lower()).strip('-')


def _write(path: Path, text: str) -> None:
    """LF line endings on every platform, the way the archive's tools write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode('utf-8'))


def _quote(text: str) -> str:
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def make_archive(root: Path, people: int = 2000, sources: int = 10000, seed: int = 610) -> dict:
    """Write the synthetic archive under `root` and return a summary:
    `{'people': [...ids], 'living': [...], 'restricted': [...],
    'sources': [...ids], 'surnames': [...]}` for tests to aim at."""
    rng = random.Random(seed)
    root.mkdir(parents=True, exist_ok=True)

    surnames = sorted({rng.choice(_SYLL_A) + rng.choice(_SYLL_B) for _ in range(400)})
    surnames = surnames[:max(10, people // 8)]

    # Places: towns registered with hierarchy text; houses within a town.
    states = [('Ohio', 'USA'), ('Kansas', 'USA'), ('Iowa', 'USA'), ('Ontario', 'Canada'),
              ('Bohemia', 'Austria'), ('Galicia', 'Austria')]
    place_lines = ['# Synthetic place registry (invented places).']
    towns = []
    for n in range(60):
        state, country = states[n % len(states)]
        county = f'{rng.choice(_SYLL_A)}{rng.choice(["wood", "field", "vale"])} County'
        town = f'{rng.choice(_SYLL_A)}{rng.choice(["ville", "burg", "ton", " Creek", " Falls"])}'
        lid = _id('l', n)
        towns.append(lid)
        place_lines += [f'- id: {lid}', f'  name: {_quote(town)}',
                        f'  hierarchy: {_quote(f"{town}, {county}, {state}, {country}")}']
        if n % 3 == 0:
            place_lines.append(f'  coords: [{38 + n % 7 + 0.1}, {-95 + n % 11 + 0.2}]')
    houses = []
    for n in range(6):
        lid = _id('l', 1000 + n)
        houses.append(lid)
        place_lines += [f'- id: {lid}', f'  name: "{10 + n} Mill Street"', f'  within: {towns[n]}']
        if n == 0:
            place_lines.append('  restricted: true')
    _write(root / 'places' / 'places.yaml', '\n'.join(place_lines) + '\n')

    # People, in generations: each person after the first 40 gets parents
    # from an earlier couple, so the relationship page has paths to walk.
    pids = [_id('p', n) for n in range(people)]
    info: dict[str, dict] = {}
    for n, pid in enumerate(pids):
        sex = 'F' if n % 2 else 'M'
        given = rng.choice(_GIVEN_F if sex == 'F' else _GIVEN_M)
        if rng.random() < 0.5:
            given += ' ' + rng.choice(_MIDDLE)
        born = 1790 + (n * 210) // max(1, people) + rng.randint(-3, 3)
        living = 'true' if born > 1975 else ('unknown' if born > 1950 and n % 4 == 0 else 'false')
        info[pid] = {'n': n, 'sex': sex, 'given': given, 'surname': rng.choice(surnames),
                     'born': born, 'died': None if living != 'false' else born + rng.randint(20, 90),
                     'living': living, 'restricted': n % 97 == 5, 'parents': [], 'spouse': None,
                     'town': rng.choice(towns)}
    couples: list[tuple[str, str]] = []
    for i in range(0, people - 1, 2):
        man, woman = pids[i], pids[i + 1]
        if abs(info[man]['born'] - info[woman]['born']) < 15:
            couples.append((man, woman))
            info[man]['spouse'], info[woman]['spouse'] = woman, man
    for pid in pids[40:]:
        older = [c for c in couples if info[c[0]]['born'] + 18 < info[pid]['born'] < info[c[0]]['born'] + 45]
        if older:
            father, mother = rng.choice(older[-40:])
            info[pid]['parents'] = [father, mother]
            info[pid]['surname'] = info[father]['surname']

    root_person = next(p for p in reversed(pids) if info[p]['living'] == 'false'
                       and not info[p]['restricted'])
    _write(root / 'fha.yaml', (
        'roots:\n  photos: photos\n  documents: documents\n'
        f'root_person: {root_person}\n'
        'site:\n  archive_name: The Synthetic Family Archive\n'))

    for pid, p in info.items():
        name = f'{p["given"]} {p["surname"]}'
        lines = ['---', f'id: {pid}', f'name: {_quote(name)}', f'sex: {p["sex"]}',
                 f'living: {p["living"]}', 'tier: curated']
        if p['restricted']:
            lines.append('restricted: true')
        if p['sex'] == 'F' and p['spouse']:
            lines.append(f'married_name: {_quote(p["given"].split()[0] + " " + info[p["spouse"]]["surname"])}')
        lines += ['---', f'# {name}', '', '## Biography', '', '*(none yet)*', '']
        _write(root / 'people' / 'connections' /
               f'{_slug(p["surname"])}__{_slug(p["given"]).replace("-", "_")}_{pid}.md',
               '\n'.join(lines))

    # Sources: every person gets a birth record first, then the rest are
    # spread over marriages, deaths, censuses and newspaper items.
    sids = []
    claim_n = 0
    for n in range(sources):
        sid = _id('s', n)
        sids.append(sid)
        if n < people:
            stype, kind = 'vital-record', 'birth'
            subject = pids[n]
        else:
            stype, kind = _SOURCE_KINDS[n % len(_SOURCE_KINDS)]
            subject = rng.choice(pids)
        p = info[subject]
        year = p['born'] if kind in ('birth', 'baptism') else (
            p['died'] if kind == 'death' and p['died'] else p['born'] + rng.randint(5, 60))
        title_name = f'{p["given"]} {p["surname"]}'
        title = {'birth': f'Birth of {title_name}', 'death': f'Death of {title_name}',
                 'marriage': f'Marriage of {title_name}', 'census': f'{year // 10 * 10} census, {title_name} household',
                 'newspaper': f'{title_name} in the {rng.choice(_SYLL_A)}ville Courier',
                 'baptism': f'Baptism of {title_name}',
                 'military': f'Muster roll naming {title_name}'}[kind]
        claims = []

        def claim(ctype, value, persons, roles=None, place=None, date=None):
            nonlocal claim_n
            cid = _id('c', claim_n)
            claim_n += 1
            out = [f'- id: {cid}', f'  type: {ctype}', f'  value: {_quote(value)}', '  persons:']
            out += [f'    - "[[{q}]]"' for q in persons]
            out += [f'  date: {date or year}', '  status: accepted', '  reviewed: 2026-11-01']
            if place:
                out.append(f'  place: {place}')
            if roles:
                out.append('  roles:')
                for role, who in roles.items():
                    out.append(f'    {role}: {who if isinstance(who, str) else "[" + ", ".join(who) + "]"}')
            claims.append('\n'.join(out))

        town = p['town']
        if kind == 'birth':
            claim('birth', f'{title_name} born', [subject], place=town)
            if p['parents']:
                claim('relationship', 'parents named in the birth record',
                      [subject, *p['parents']],
                      roles={'child': subject, 'parent': p['parents']})
        elif kind == 'marriage' and p['spouse']:
            claim('marriage', f'{title_name} married', [subject, p['spouse']],
                  roles={'spouse': [subject, p['spouse']]}, place=town)
        elif kind == 'death' and p['died']:
            claim('death', f'{title_name} died', [subject], place=town)
        elif kind == 'census':
            household = [subject] + [q for q in pids[max(0, p['n'] - 2):p['n'] + 3] if q != subject][:2]
            claim('residence', f'household of {title_name}', household,
                  roles={'head': subject, 'household_member': household[1:]}, place=town)
        else:
            claim('event' if kind != 'military' else 'military', title, [subject], place=town)
        body = ['---', f'id: {sid}', f'title: {_quote(title)}', f'source_type: {stype}',
                f'source_date: {year}', f'citation: {_quote(title + " (invented record).")}']
        if n % 101 == 7:
            body.append('restricted: true')
        body += ['---', '', '## Claims', '```yaml', '\n\n'.join(claims), '```', '']
        _write(root / 'sources' / stype / f'{_slug(title)[:60]}_{sid}.md', '\n'.join(body))

    return {'people': pids, 'living': [q for q in pids if info[q]['living'] != 'false'],
            'restricted': [q for q in pids if info[q]['restricted']], 'sources': sids,
            'surnames': surnames, 'names': {q: f'{info[q]["given"]} {info[q]["surname"]}' for q in pids},
            'root_person': root_person}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('out', type=Path)
    ap.add_argument('--people', type=int, default=2000)
    ap.add_argument('--sources', type=int, default=10000)
    args = ap.parse_args()
    summary = make_archive(args.out, args.people, args.sources)
    print(f'Wrote {len(summary["people"])} people and {len(summary["sources"])} sources '
          f'under {args.out}.')


if __name__ == '__main__':
    main()
