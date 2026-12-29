"""
site_shared.py - the shared pages a quick build (`fha site --changed`)
leaves as they are (TOOLING §12, "Rebuilding only what changed").

After one edited biography, the owner should not wait while the site writes
every photo page, gallery and list again, and a page that comes out the same
should keep its file time, so a copy or a sync sends only what changed. Two
parts:

WRITTEN ONLY WHEN DIFFERENT (`write_if_changed`). Every page, data file and
web picture a build writes goes through here: a file whose bytes on disk are
already the bytes the build made is left alone. A full build writes into an
empty staging folder, so this changes nothing there. In a quick build, a
list page (people, sources, places, search, the home page) is still worked
out from the current records, privacy decisions included, and only its
writing is skipped when nothing in it changed.

PHOTO PAGES AND GALLERIES, BUILT ONLY WHEN THEIR INPUTS CHANGED
(`SharedPages`). Each photo page and gallery is a unit of the journal, like a
record page (`ph:<photo group>`, `g:<gallery>`), whose line keeps the files
it wrote, the outside files it read, its warnings, what it left for the
pages after it (a photo's title and web picture, which the gallery tiles
use), a fingerprint of its own inputs (`photo_local`, `gallery_local`) and
the records it shows (`refs`: every record ID, story and gallery its files
name, and the people and records the catalog ties to the photo). The build
record also keeps, per record shown, a short hash of what these pages show
of it (`card`: a person's row, name and link; a place's name, map position
and larger place; an event's or story's title; a source's facts, page and
places), and one hash of what every such page reads (`global_fingerprint`:
every privacy decision, the private keyword names, the albums listed). What
the photo catalog said of each photo is kept too (`photo_facts`). A quick build writes a photo page or gallery again
when:

  - any privacy decision changed, this build notes a change for every page
    (`*`: `fha.yaml`, a photo catalog it cannot compare), a file changed that the
    build cannot place, a menu item changed that `site_menu` does not write
    into the pages it kept, or the build record has no fingerprints
    (`Plan.all_shared`, `SharedPages.start`): then every one, as before;
  - its own inputs changed: for a photo, what the catalog says of it (its
    keywords, faces, caption, date), the pages that show it, the
    galleries it is in (their order and size, which photos have pages),
    whom the names on its faces mean, its year; for a gallery, its own
    shape and every photo in it;
  - an outside file it read changed, came or went;
  - a record it shows looks different (its card changed, or its card could
    not be worked out, now or last time);
  - for a gallery, a photo in it was written again;
  - it is new.
Otherwise its line is read back (`site._SiteBuilder._shared_unit`) and its
files kept.
A failure to make any of these decisions means "write it again".

Privacy is never decided here: every decision is remade from the current
records in `prepare`, and any change to one writes every shared page again.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from pathlib import Path

import site_touched

# The photo catalog's tables the site reads (`.cache/photos.sqlite`).
_CATALOG_TABLES = ('meta', 'photos', 'photo_groups', 'photo_keywords',
                   'photo_face_regions', 'photo_people')

# A record ID as pages write it (in a link, a face box, a picker's value).
_ID_RE = re.compile(r'(?<![0-9A-Za-z_-])([PSLEpsle]-[0-9a-zA-Z]{4,})(?![0-9A-Za-z_])')
_STORY_RE = re.compile(r'stories/([^/"\'#?<>\s]+)\.html')
_GALLERY_RE = re.compile(r'galleries/([^/"\'#?<>\s]+)\.html')


def digest(value) -> str:
    """A short hash of a value's `repr`."""
    return hashlib.sha256(repr(value).encode('utf-8')).hexdigest()[:16]


def _words_digest(builder):
    """`digest` of a value with any slot markers in it filled in with this
    build's own words, so the hash is the same in every build."""
    if getattr(builder, 'slots', None) is None:
        return digest

    def words(value) -> str:
        text = builder._filled(repr(value), 'photo page check')
        return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]
    return words


# - writing only what changed -

def page_bytes(text: str, newline: str | None = None) -> bytes:
    """The bytes `Path.write_text(text, encoding='utf-8', newline=newline)`
    puts on disk."""
    if newline is None:
        newline = os.linesep
    if newline != '\n' and newline != '':
        text = text.replace('\n', newline)
    return text.encode('utf-8')


def write_if_changed(path: Path, data: bytes) -> bool:
    """Write `data` to `path` unless the file already holds exactly those
    bytes. True when it was written. A file that cannot be read is written."""
    try:
        if os.stat(path).st_size == len(data):
            with open(path, 'rb') as fh:
                if fh.read() == data:
                    return False
    except OSError:
        pass
    site_touched.before(path)
    path.write_bytes(data)
    return True


# - the photo catalog -

def catalog_digest(path: Path) -> str | None:
    """A hash of everything the site reads from the photo catalog, or None
    when it cannot be read. A rescan that found nothing new leaves it the
    same, though the file's time changes."""
    try:
        conn = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    except sqlite3.Error:
        return None
    try:
        return _digest_of(conn)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


def _digest_of(conn) -> str:
    h = hashlib.sha256()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in _CATALOG_TABLES:
        h.update(f'\x00{table}\x00'.encode('utf-8'))
        if table not in names:
            continue
        for row in conn.execute(f'SELECT * FROM {table} ORDER BY 1, 2'):
            h.update(repr(tuple(row)).encode('utf-8'))
            h.update(b'\n')
    return h.hexdigest()[:20]


def photo_facts(path: Path) -> dict | None:
    """What the photo catalog says of each photo, for the build's record, so
    the next quick build can tell which photos a new scan changed and build
    only the pages that use them (`site_changes._pages_with_changed_photos`):
    {'digest': the catalog's hash (`catalog_digest`), 'groups': {photo group
    (its id, or the path of a photo with none): [a short hash of every row
    about it, its paths, the people and records its rows name]}}. None when
    the catalog cannot be read. Read in one go, so the hash and the photos
    are of the same scan."""
    from _lib import normalize_id, related_keyword_target   # noqa: PLC0415 - read only when a scan changed
    try:
        conn = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    except sqlite3.Error:
        return None
    try:
        conn.execute('BEGIN')
        whole = _digest_of(conn)
        group_of: dict[str, str] = {}
        paths: dict[str, list[str]] = {}
        names: dict[str, set[str]] = {}
        hashes: dict[str, object] = {}

        def add(key: str, table: str, row) -> None:
            hashes.setdefault(key, hashlib.sha256()).update(f'{table}{tuple(row)!r}\n'.encode('utf-8'))
        for path_, group, sid in conn.execute('SELECT path, group_id, source_id FROM photos ORDER BY path'):
            key = group_of[path_] = group or path_
            paths.setdefault(key, []).append(path_)
            if sid:
                names.setdefault(key, set()).add(normalize_id(str(sid)))
        for table in ('photos', 'photo_keywords', 'photo_face_regions', 'photo_people'):
            for row in conn.execute(f'SELECT path, * FROM {table} ORDER BY path, rowid'):
                if row[0] in group_of:
                    add(group_of[row[0]], table, row[1:])
        for row in conn.execute('SELECT group_id, * FROM photo_groups ORDER BY group_id'):
            if row[0] in paths:
                add(row[0], 'photo_groups', row[1:])
        for path_, ref in conn.execute('SELECT path, person_ref FROM photo_people'):
            if ref and path_ in group_of:
                names.setdefault(group_of[path_], set()).add(normalize_id(str(ref)))
        for path_, keyword in conn.execute('SELECT path, keyword FROM photo_keywords'):
            target = related_keyword_target(keyword)
            if target and path_ in group_of:
                names.setdefault(group_of[path_], set()).add(normalize_id(str(target)))
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return {'digest': whole, 'groups': {
        key: [hashes[key].hexdigest()[:12], paths[key], sorted(names.get(key, ()))] for key in paths}}


# - what a page shows -

def refs_in(text: str) -> set[str]:
    """The records, stories and galleries a page's text names."""
    out = {m.group(1).lower() for m in _ID_RE.finditer(text)}
    out |= {f'story:{m.group(1)}' for m in _STORY_RE.finditer(text)}
    out |= {f'gallery:{m.group(1)}' for m in _GALLERY_RE.finditer(text)}
    return out


def gallery_shape(builder, gid: str):
    """What every photo page and gallery shows of one gallery: its kind,
    title, page and album, its photos in order and which of them have a
    page (Previous and Next step through those). None for no gallery."""
    g = builder._galleries().get(gid)
    if g is None:
        return None
    pages = builder._photo_page_groups()
    page = (Path(os.path.relpath(g['page'], builder.out_dir)).as_posix()
            if g.get('page') else None)
    return (g['kind'], g['title'], page, g.get('album'), list(g['keys']),
            [k in pages for k in g['keys']])


def card(builder, ref: str, encode=repr) -> str:
    """A short hash of what a photo page or gallery can show of one record,
    story or gallery (`refs_in`). Never an absolute path: a full build
    writes into a staging folder, a quick one in place. `encode` turns a
    source's facts into plain values (`site._encode_page_value`)."""
    b = builder
    photos = b.photos_dir
    # A row may carry a slot marker (`site_slots`), new in every build: hash
    # the words the page shows, or every photo page would be written again.
    digest = _words_digest(b)
    if ref.startswith('story:'):
        views = b._story_views()
        view = views.get(ref[6:])
        return digest(None if view is None else ('story', view.get('title')))
    if ref.startswith('gallery:'):
        return digest(gallery_shape(b, ref[8:]))
    kind = ref[:1]
    if kind == 'p':
        meta = b.person_meta.get(ref)
        if meta is None:
            return digest(None)
        redacted = not b.linked and b._person_is_redacted(meta)
        return digest(('person', b._person_row(ref, photos), b._shown_row(meta)['name'],
                       redacted, str(b._person_link(ref, photos))))
    if kind == 'l':
        coords = parent = None
        if ref in b.place_meta:
            coords = b._place_coords(ref)
            parent = b._place_parent(ref)
        return digest(('place', ref in b.place_pages, b.place_names.get(ref), coords,
                       parent, b.place_names.get(parent) if parent else None,
                       str(b.render_token(ref, photos))))
    if kind == 'e':
        view = b.event_views.get(ref)
        return digest(None if view is None else ('event', view.title))
    if kind == 's':
        row = b.source_meta.get(ref)
        try:
            places = sorted(str(r[0]) for r in b.conn.execute(
                'SELECT place_id FROM source_places WHERE source_id = ?', (ref,)))
        except sqlite3.DatabaseError:
            places = None
        return digest(('source', ref in b.source_pages, tuple(row.values()) if row is not None else None,
                       encode(b._source_page_ctx.get(ref)), places))
    return digest(('?', ref))


def global_fingerprint(builder) -> str:
    """What every photo page and gallery reads: every privacy decision, the
    names a photo's keywords may not show, the albums `fha.yaml` lists, the
    kind of site. What the photo catalog says of one photo is that page's
    own (`SharedPages.photo_local`)."""
    b = builder
    # Sorted all the way down: a decision made from a set lists its records
    # in a different order in each run.
    privacy = sorted((cat, sorted(v.items()) if isinstance(v, dict) else v)
                     for cat, v in (b.journal_decisions or {}).items()
                     if cat.startswith('privacy:'))
    return digest((b.linked, digest(privacy),
                   sorted(b._private_keyword_names()), b._listed_albums()))


def _catalog_ties(builder, key: str) -> tuple[list, list[str]]:
    """(whom each name on the photo's faces means, the people and records
    the catalog ties to the photo) for photo group `key`."""
    b = builder
    faces: list = []
    refs: set[str] = set()
    conn = b.photos_conn
    if conn is None:
        return faces, []
    tags, names = b._face_names()
    paths = [r[0] for r in conn.execute(
        'SELECT path FROM photos WHERE group_id = ? OR path = ?', (key, key))]
    for path in sorted(paths):
        for (name,) in conn.execute(
                'SELECT name FROM photo_face_regions WHERE path = ? ORDER BY rowid', (path,)):
            name = ' '.join(str(name or '').split())
            faces.append((name, sorted(tags.get(name, ())), sorted(names.get(name, ()))))
        for (ref,) in conn.execute('SELECT person_ref FROM photo_people WHERE path = ?', (path,)):
            if ref:
                refs.add(str(ref).lower())
        for (sid,) in conn.execute('SELECT source_id FROM photos WHERE path = ?', (path,)):
            if sid:
                refs.add(str(sid).lower())
    mark = b._photo_marks().get(key) or {}
    refs |= {str(t).lower() for t in mark.get('related', ())}
    return faces, sorted(refs)


# The card of a record that could not be worked out: never the same as the
# last build's, so the page that shows it is written again.
_UNKNOWN = '?'


def _unpatched(menu) -> dict | None:
    """The menu items a quick build cannot write into the pages it kept
    (all but `site_menu.PATCHABLE`)."""
    if not isinstance(menu, dict):
        return menu
    import site_menu   # noqa: PLC0415 - site_menu needs nothing from here
    return {k: v for k, v in menu.items() if k not in site_menu.PATCHABLE}


class SharedPages:
    """Which photo pages and galleries this build writes again, and the
    fingerprints it keeps for the next one (see the module docstring)."""

    def __init__(self, builder, plan, encode=repr) -> None:
        self.b = builder
        self.encode = encode
        self.plan = plan
        quick = plan is not None and not plan.resume
        self.old = (getattr(plan, 'shared', None) or {}) if quick else {}
        self.old_cards: dict = self.old.get('cards') or {}
        self.units = plan.units if quick else {}
        self.every = (not quick or getattr(plan, 'all_shared', True)
                      or not self.old.get('global'))
        self.cards: dict[str, str] = {}
        self.written: set[str] = set()
        self._locals: dict[str, str] = {}
        self._ties: dict[str, list[str]] = {}
        self._shapes: dict[str, str] = {}
        self.global_now: str | None = None

    def start(self, menu_before) -> None:
        """At the photo pages: work out what every one of them reads."""
        b = self.b
        self.global_now = global_fingerprint(b)
        if b.photo_facts is None:
            self.every = True      # no telling which photo a scan changed
        if self.every:
            return
        if self.global_now != self.old.get('global'):
            self.every = True
        elif not b._menu_worked_out or _unpatched(menu_before) != _unpatched(
                b.site_decisions('menu')['after:menu']):
            # The menu is on every page. A quick build writes the items
            # `site_menu` can patch into the pages it kept; any other item
            # that came or went writes every photo page and gallery again.
            self.every = True

    def card(self, ref: str) -> str:
        if ref not in self.cards:
            try:
                self.cards[ref] = (self.shape(ref[8:]) if ref.startswith('gallery:')
                                   else card(self.b, ref, self.encode))
            except Exception:  # noqa: BLE001 - a card that cannot be worked out is "changed"
                self.cards[ref] = _UNKNOWN
        return self.cards[ref]

    def photo_local(self, key: str) -> str:
        """A photo page's own inputs (see the module docstring)."""
        if key not in self._locals:
            b = self.b
            faces, ties = _catalog_ties(b, key)
            self._ties[key] = ties
            galleries = [(gid, self.shape(gid)) for gid in b._galleries_of.get(key, ())]
            said = ((b.photo_facts or {}).get('groups') or {}).get(key) or [None]
            self._locals[key] = digest((said[0], list(b._photo_seen_on.get(key, ())), galleries, faces,
                                        ties, b._group_year(key)))
        return self._locals[key]

    def photo_ties(self, key: str) -> list[str]:
        self.photo_local(key)
        return self._ties.get(key, [])

    def shape(self, gid: str) -> str:
        """A gallery's shape (`gallery_shape`) as a short hash, made once a
        build: every photo in a gallery of thousands reads it."""
        if gid not in self._shapes:
            self._shapes[gid] = digest(gallery_shape(self.b, gid))
        return self._shapes[gid]

    def gallery_local(self, gid: str) -> str:
        g = self.b._galleries().get(gid)
        keys = list(g['keys']) if g is not None else []
        return digest((self.shape(gid), [self.photo_local(k) for k in keys]))

    def needed(self, key: str, local: str, members=()) -> bool:
        """Must this photo page or gallery (`key`, 'ph:'/'g:') be written
        again?"""
        if self.every:
            return True
        rec = self.units.get(key)
        if not rec or rec.get('local') != local or 'refs' not in rec:
            return True
        if key in (getattr(self.plan, 'outside_changed', None) or ()):
            return True
        if any(f'ph:{k}' in self.written for k in members):
            return True
        for ref in rec['refs']:
            now = self.card(ref)
            if now == _UNKNOWN or self.old_cards.get(ref) != now:
                return True
        return False

    def note(self, key: str, refs) -> None:
        """This page was written or kept: remember the cards of what it shows."""
        for ref in refs:
            self.card(ref)

    def record(self) -> dict:
        """What the build record keeps for the next quick build."""
        return {'global': self.global_now, 'cards': dict(sorted(self.cards.items()))}
