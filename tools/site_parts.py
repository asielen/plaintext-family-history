"""
site_parts.py - the long lists of the family site cut into part files
(TOOLING §12, "Long lists in parts").

A cousin on a phone opens the Records page of a large family site, or types a
name in the search box. She should see an answer after about a megabyte, not
after the whole list has come down. So past `PARTS_FROM` entries the list
files (`data/search-data.js` for the search box, `data/sources-data.js`) give
way to many small ones, and the page asks for the ones its answer needs
(`vendor/fha-parts.js`). A shorter list stays one file.

This module only turns lists into files. What may be in a list is decided
before it gets here (`site._SiteBuilder._search_entries`): every part is cut
from the same entries the one-file lists hold, so nothing new can reach a
visitor, and no count is made of anything left out.

Every part is a script that hands its data to `FHA_PART(name, data)`, because
a page opened from a USB stick may load a script beside it and may not
`fetch()` a file.

WHY AN EDIT REWRITES FEW FILES. Two rules keep one new record from moving
everything after it:
  - A part starts at an entry whose own id says so (`cut`: a hash of the id,
    one in `mean`), not after every so many entries, so the parts before and
    after a new entry stay as they are. The part is named for that entry.
  - The word lists point at an entry by its part and a two-letter `slot` from
    a hash of its id, never by its position.
Positions are written only in the few whole-list files ("records/index",
"records/found", "records/by-title", "records/by-held").

THE FILES (under `data/`, `.js` left off):
  find                     `window.FHA_FIND`: which form this site has
                           (`{'whole': true}` for a short list), else the
                           spelling table, each kind's parts in order and the
                           word files there are
  find/{kind}-{code}       one part of a kind's entries, in the list's order
  find/names-{xx}          for people, places, events, organizations and
                           pages: each search word starting `xx`, with the
                           entries that have it
  find/titles-{xx}         the same for records, apart because they are many
  find/near                every word in a person's or place's name, for the
                           close matches (a slip of the keys, a nickname)
  records/index            the Records page's list, oldest first: each
                           record's kind, the years, the parts and the mark
                           (`stamp`) of every file read by position
  records/{code}           one part of its rows
  records/found            where in that list each record of the word files is
  records/by-title, -held  the two orders the index does not give
  records/who-{x}          each person and place: name, and records
  records/words            every word of the records' titles, holders and
                           people, and records/w-{xx} the records with each

Functions:
  in_parts      is this site's list long enough to cut?
  pack          numbers as fixed-width text
  cut           a list into (code, entries) parts
  slots         a two-letter name for each entry of a part
  Refs          where each entry is, and the text that points at several
  find_files    the search box's files
  record_files  the Records page's files
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Callable, Iterable

# The most people, places, records, events and the rest together that stay in
# one file each. At about 450 bytes an entry this is under a megabyte.
PARTS_FROM = 2000
# About how many entries a part holds. A record found by a word is in a part
# of its own as often as not, so those are small.
FIND_MEAN = 50
RECORD_MEAN = 100

_B64 = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_'
_B32 = '0123456789abcdefghjkmnpqrstvwxyz'     # lower case: these name files
_CODE = 5
FIRST = '0' * _CODE         # the part a list starts with, whoever is in it
_WORD_KEY_RE = re.compile(r'[^a-z0-9]+')


def in_parts(entries: dict) -> bool:
    """Whether the lists of `entries` ({kind: [...]}) are long enough to cut."""
    return sum(len(found or ()) for found in entries.values()) > PARTS_FROM


def _hash(text: str) -> int:
    return int.from_bytes(hashlib.sha1(text.encode('utf-8')).digest()[:8], 'big')


def _letters(n: int, width: int, alphabet: str) -> str:
    out = []
    for _ in range(width):
        n, r = divmod(n, len(alphabet))
        out.append(alphabet[r])
    return ''.join(reversed(out))


def pack(values: Iterable[int]) -> dict:
    """Whole numbers as text, `{'w': letters each, 's': the text}`: a third
    of the size of a JSON list, and quick for a phone to read."""
    values = list(values)
    width, top = 1, max(values, default=0)
    while len(_B64) ** width <= top:
        width += 1
    return {'w': width, 's': ''.join(_letters(v, width, _B64) for v in values)}


def stamp(data: object) -> str:
    """Five letters that change with what a file holds. A page left open while
    the site is published, or a copy the browser kept, would else read a part
    of one build by the list of another."""
    return _letters(_hash(json.dumps(data, ensure_ascii=False, sort_keys=True)), 5, _B64)


def cut(entries: list, key: Callable[[object], str], mean: int) -> list[tuple[str, list]]:
    """`entries` as [(code, part)], in order. See the module note for why a
    part begins where it does."""
    parts: list[tuple[str, list]] = []
    used = {FIRST}
    for entry in entries:
        k = key(entry)
        if not parts:
            parts.append((FIRST, []))
        elif _hash(k) % mean == 0:
            code, again = '', 0
            while not code or code in used:
                code = _letters(_hash(f'{k} part {again}'), _CODE, _B32)
                again += 1
            used.add(code)
            parts.append((code, []))
        parts[-1][1].append(entry)
    return parts


def slots(keys: Iterable[str]) -> dict[str, str]:
    """Two letters for each of `keys`, no two the same. From a hash, so a new
    entry leaves the others' as they were (but for a rare clash)."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for k in sorted(keys):
        slot, again = '', 0
        while not slot or slot in used:
            slot = _letters(_hash(f'{k} slot {again}'), 2, _B64)
            again += 1
        used.add(slot)
        out[k] = slot
    return out


class Refs:
    """Where each entry of one kind is: `at[key]` is (which part, slot)."""

    def __init__(self, parts: list[tuple[str, list]], key: Callable[[object], str]):
        self.codes = [code for code, _part in parts]
        self.at: dict[str, tuple[int, str]] = {}
        self.slots: list[str] = []      # each part's slots, in its order
        for i, (_code, part) in enumerate(parts):
            given = slots(key(e) for e in part)
            self.slots.append(''.join(given[key(e)] for e in part))
            for k, slot in given.items():
                self.at[k] = (i, slot)

    def text(self, keys: Iterable[str]) -> str:
        """The entries `keys` as text: each part's code followed by its
        slots, the parts apart by a space."""
        by_part: dict[int, list[str]] = defaultdict(list)
        for k in keys:
            i, slot = self.at[k]
            by_part[i].append(slot)
        return ' '.join(self.codes[i] + ''.join(sorted(by_part[i])) for i in sorted(by_part))


def _href(entry: dict) -> str:
    return entry['href']


def _entry_keys(listed: list[dict]) -> Callable[[dict], str]:
    """What tells the entries of `listed` apart: each one's page, with its
    name where two open the same page (two lodges in one old letter)."""
    count: dict[str, int] = defaultdict(int)
    for e in listed:
        count[e['href']] += 1
    keys: dict[int, str] = {}
    used: set[str] = set()
    for e in listed:
        key = e['href'] if count[e['href']] == 1 else f"{e['href']} {e.get('name') or e.get('title') or ''}"
        while key in used:
            key += '+'
        used.add(key)
        keys[id(e)] = key
    return lambda e: keys[id(e)]


def _by_start(words: dict[str, object], start: Callable[[str], str]) -> dict[str, dict]:
    out: dict[str, dict] = defaultdict(dict)
    for word, value in words.items():
        out[start(word)][word] = value
    return out


# What a record found by the search box shows; the Records page's rows say more.
_FOUND_RECORD_KEYS = ('title', 'href', 't', 'year', 'type', 'dt', 'k', 'r', 'th', 'g')


def find_files(entries: dict, fold: dict, *, tags: list[str], words: bool) -> tuple[dict, dict]:
    """The search box's files: ({name: data}, `FHA_FIND`).

    `entries` are the search lists as the one-file form writes them. With
    `words` false (search is off) only the records' parts are made: the
    relationship page takes a record's title from them.

    The drawn faces and record tags are positions in a list; the lists are
    put in order here, so a new person seldom moves them."""
    files: dict[str, dict] = {}
    kinds: dict[str, dict] = {}
    names: dict[str, dict[str, dict[str, set]]] = defaultdict(lambda: defaultdict(dict))
    faces = list(entries.get('faces') or ())
    in_order = {'x': sorted(faces), 'g': sorted(tags)}
    before = {'x': faces, 'g': tags}
    for kind in ('people', 'places', 'sources', 'events', 'organizations', 'pages'):
        listed = entries.get(kind) or []
        if not listed or not (words or kind == 'sources'):
            continue
        key = _entry_keys(listed)
        parts = cut(listed, key, FIND_MEAN)
        refs = Refs(parts, key)
        kinds[kind] = {'n': len(listed), 'c': ''.join(refs.codes), 'm': pack(len(p) for _c, p in parts)}
        kinds[kind]['h'] = stamp(kinds[kind])
        field = 'x' if kind == 'people' else 'g' if kind == 'sources' else None
        for i, (code, part) in enumerate(parts):
            out = []
            for e in part:
                if kind == 'sources':
                    e = {k: e[k] for k in _FOUND_RECORD_KEYS if k in e}
                if field in e:
                    e = {**e, field: in_order[field].index(before[field][e[field]])}
                out.append(e)
            files[f'find/{kind}-{code}'] = {'s': refs.slots[i], 'e': out}
        if not words:
            continue
        own: dict[str, set] = defaultdict(set)
        aside: dict[str, set] = defaultdict(set)
        for e in listed:
            for word in e['t'].split():
                own[word].add(key(e))
            for other in (*e.get('m', ()), *e.get('o', ())):
                for word in other['t'].split():
                    aside[word].add(key(e))
        group = 'titles' if kind == 'sources' else 'names'
        for label, found in ((kind, own), (f'{kind}~', aside)):
            for word, keys in found.items():
                names[f'{group}-{word[:2]}'][label][word] = refs.text(keys)
        if kind in ('people', 'places'):
            files.setdefault('find/near', {})[kind] = ' '.join(sorted(own))
    for name, data in names.items():
        files[f'find/{name}'] = data
    find = {'v': 1, 'fold': fold, 'kinds': kinds}
    if words:
        files.setdefault('find/near', {})
        for group in ('names', 'titles'):
            find[group] = ' '.join(sorted(n[len(group) + 1:] for n in names if n.startswith(group + '-')))
    if faces:
        find['faces'] = in_order['x']
    if tags:
        find['tags'] = in_order['g']
    find['at'] = stamp([find, files])
    return files, find


def word_key(word: str) -> str:
    """The word file a word of the Records page's own search is in: its first
    two plain letters or digits, `_` when it has none. The same as `wordKey`
    in vendor/fha-parts.js."""
    return _WORD_KEY_RE.sub('', word)[:2] or '_'


def record_files(ordered: list[dict], entries: dict, *, plain: Callable[[object], str],
                 people_words: Callable[[dict], str], tags: list[str], words: bool) -> dict:
    """The Records page's files, {name: data}. `ordered` is the records as
    the page opens on them (oldest first, then by title); `entries` the search
    lists, whose records are the same ones in the search box's order; `plain`
    the fold every list on the site compares words by."""
    files: dict[str, dict] = {}
    sources, people, places = (entries.get(k) or [] for k in ('sources', 'people', 'places'))
    at = {e['href']: i for i, e in enumerate(ordered)}
    kinds = sorted({e['type'] for e in ordered}, key=lambda t: (plain(t), t))
    kind_at = {t: i for i, t in enumerate(kinds)}
    parts = cut(ordered, _href, RECORD_MEAN)
    for code, part in parts:
        rows = []
        for e in part:
            row = {'href': e['href'], 'title': e['title'], 'date': e.get('dt') or e['year'],
                   'kind': e.get('k') or e['type'], 'held': e.get('r'), 'people': people_words(e),
                   'facts': e.get('n'), 'differ': e.get('x'), 'thumb': e.get('th'), 'note': e.get('nt'),
                   'tag': tags[e['g']] if 'g' in e else None}
            rows.append({k: v for k, v in row.items() if v})
        files[f'records/{code}'] = {'rows': rows, 'h': stamp(rows)}
    years: list[list[int]] = []
    for e in ordered:
        year = int(e['year']) if e['year'] else 0      # 0: no year known
        if years and years[-1][0] == year:
            years[-1][1] += 1
        else:
            years.append([year, 1])
    files['records/index'] = {
        'n': len(ordered), 'kinds': kinds, 'k': pack(kind_at[e['type']] for e in ordered),
        'years': years, 'c': ''.join(code for code, _p in parts), 'm': pack(len(p) for _c, p in parts)}
    files['records/by-title'] = pack(at[e['href']] for e in sorted(sources, key=lambda e: plain(e['title'])))
    held: dict[str, int] = {'': 0}
    held_at = [held.setdefault(' '.join(str(e.get('r') or '').split()), len(held)) for e in ordered]
    keys = [' '.join(plain(h).split()) for h in held]
    ranked = sorted({k for k in keys if k and k != 'unknown'})
    rank = {k: i + 1 for i, k in enumerate(ranked)}
    files['records/by-held'] = {'held': list(held), 'rank': [rank.get(k, 0) for k in keys], 'i': pack(held_at)}
    if not words:
        return _stamped(files, [code for code, _part in parts])

    # The word files name a record as the search box's files do.
    refs = Refs(cut(sources, _href, FIND_MEAN), _href)
    table = {'n': len(sources), 'c': ''.join(refs.codes), 'm': pack(len(s) // 2 for s in refs.slots)}
    files['records/found'] = {'s': ''.join(refs.slots), 'at': pack(at[e['href']] for e in sources),
                              'f': stamp(table)}      # the `find` list its places are in
    who: dict[str, dict] = defaultdict(dict)
    for field, listed in (('p', people), ('l', places)):
        linked: dict[int, list[str]] = defaultdict(list)
        for e in sources:
            for i in e.get(field, ()):
                linked[i].append(e['href'])
        for i, one in enumerate(listed):
            rid = one['href'].rsplit('/', 1)[-1].rsplit('.', 1)[0]
            who[rid[-1]][rid] = [one['name'], refs.text(linked.get(i, ()))]
    for last, found in who.items():
        files[f'records/who-{last}'] = found
    having: dict[str, set] = defaultdict(set)
    folded = [plain(p['name']) for p in people]
    for e in sources:
        said = [plain(e['title']), plain(e.get('r') or ''), *(folded[i] for i in e.get('p', ()) if i < len(folded))]
        for word in {w for s in said for w in s.split()}:
            having[word].add(e['href'])
    files['records/words'] = {'w': ' '.join(sorted(having))}
    for start, found in _by_start(having, word_key).items():
        files[f'records/w-{start}'] = {w: refs.text(keys) for w, keys in found.items()}
    return _stamped(files, [code for code, _part in parts])


def _stamped(files: dict[str, dict], codes: list[str]) -> dict[str, dict]:
    """`files` with the marks of the ones read by position (each part of the
    rows, `h`; the whole-list files, `f`) in the index, and the whole
    build's own (`at`), which every address carries."""
    index = files['records/index']
    index['h'] = ''.join(files[f'records/{code}']['h'] for code in codes)
    index['f'] = {}
    for name in ('records/found', 'records/by-title', 'records/by-held'):
        if name in files:
            files[name]['h'] = index['f'][name] = stamp(files[name])
    index['at'] = stamp([v for _k, v in sorted(files.items())])
    return files
