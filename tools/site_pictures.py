"""Pictures first: make every web copy of a picture before any page is written.

A first `fha site` of a big archive spends most of its time decoding scans.
Doing that as its own step means the owner sees one honest "Pictures" stage
with a count, a picture that cannot be made is known before any page is
written (its pages leave it off, with a warning), and the pages are then
written from saved copies without waiting on a decode.

This module holds the two halves: `wanted` lists the pictures a page could ask
for, from the index and the photo catalog alone (no privacy decision is made
here, because nothing is published here), and `fill` makes the ones the saved
picture cache (`.cache/site-derivatives/`, `site._DerivativeCache`) does not
have yet. The cache is private; a picture reaches `media/` only when a page of
a build asks for it (`_SiteBuilder._derive`), after every privacy gate.

`site.py` passes in what it owns (the recipe, the cache, the workers), so this
module imports nothing from it. TOOLING §12, "Pictures first".
"""
from __future__ import annotations

import os
import re
import sqlite3
from collections import deque
from pathlib import Path
from typing import Callable, NamedTuple

# The saved copies are always JPEG (`site.media_file_name`).
SUFFIX = '.jpg'
# A picture named by its source's code (`s-...`) is that source's file.
_SOURCE_CODE = re.compile(r'(?i)^s-[0-9a-z]+$')


class Request(NamedTuple):
    """One web copy to have saved: the original, its longest edge, its format."""
    src: Path
    max_px: int
    suffix: str = SUFFIX


class Result(NamedTuple):
    """What a pass found: `total` asked for, `saved` already there, `made` now,
    `failed` that cannot be made (each with its `.failed` note), `skipped`
    left for the page build (an original changed in the last few seconds)."""
    total: int
    saved: int
    made: int
    failed: int
    skipped: int
    failed_keys: frozenset = frozenset()   # the saved-picture names of those that failed
    keys: frozenset = frozenset()          # the saved-picture names of every one it handled


def _photos_conn(archive_root: Path) -> sqlite3.Connection | None:
    path = archive_root / '.cache' / 'photos.sqlite'
    if not path.is_file():
        return None
    try:
        conn = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.DatabaseError:
        return None


def wanted(conn: sqlite3.Connection, archive_root: Path, fha_config: dict, *,
           resolve: Callable[[str], Path], image_suffixes: frozenset | set,
           full_px: int, thumb_px: int, scan_order: Callable,
           hero_ref: str | None = None, hero_find: Callable[[str], Path | None] | None = None,
           hero_edge: Callable[[Path], int | None] | None = None,
           source_thumbs: bool = True,
           photo_suffixes: frozenset | set | None = None,
           chosen_refs: Callable[[], list[str]] | None = None,
           chosen_find: Callable[[list[str]], dict[str, Path]] | None = None) -> list[Request]:
    """Every web copy a page could ask for, whoever it shows, in a steady order.

    Each picture file a source lists (full size; the record's lead scan also
    small, as the Sources list draws it), each photo in the catalog (full size
    for strips and photo pages, small for gallery tiles), the home banner
    (with its phone copy) and each picture the owner placed by its file name
    that is neither a source's file nor in the catalog (`chosen_refs`: a
    person's `profile_photo:`, a `![[...]]` picture in a page's writing; full
    size and small, found all at once by `chosen_find` the way the pages
    look for them, so bare file names cost one walk of the photos folder
    between them, never one each). Face crops and
    the other small special copies stay with the page build. A file that is
    not there is left out; a copy no page ends up asking for costs only its
    place in the private cache.

    `photo_suffixes` are the kinds of catalog photo it tries (default
    `image_suffixes`): the site adds camera raw files, whose copy is made
    when Pillow can read the file and named in the warning when it cannot."""
    found: dict[tuple, Request] = {}
    kinds = photo_suffixes or image_suffixes

    def add(path: Path | None, px: int) -> None:
        if path is None:
            return
        try:
            if not path.is_file():
                return
        except OSError:
            return
        found.setdefault((str(path), px), Request(path, px))

    def resolved(rel: str) -> Path | None:
        try:
            return resolve(rel)
        except Exception:  # noqa: BLE001 - an unresolvable path asks for nothing
            return None

    try:
        rows = conn.execute(
            'SELECT source_id, path, role, is_primary FROM source_files '
            'ORDER BY source_id, rowid').fetchall()
    except sqlite3.DatabaseError:
        rows = []
    by_source: dict[str, list] = {}
    for r in rows:
        if r['path'] and Path(r['path']).suffix.lower() in image_suffixes:
            by_source.setdefault(r['source_id'], []).append(r)
    for files in by_source.values():
        paths = [resolved(f['path']) for f in files]
        for p in paths:
            add(p, full_px)
        # The small picture is the page the viewer opens on, chosen among the
        # pictures that exist (a missing file is not a page).
        there = [i for i, p in enumerate(paths) if p is not None and p.is_file()]
        if source_thumbs and there:
            first = there[scan_order([(files[i]['is_primary'], files[i]['role']) for i in there])[0]]
            add(paths[first], thumb_px)

    # The catalog's paths and file names: a reference to one of them is that
    # catalog photo (as the site resolves it), already asked for below.
    catalogued: set[str] = set()
    photos = _photos_conn(archive_root)
    if photos is not None:
        try:
            for r in photos.execute("SELECT path FROM photos WHERE path NOT LIKE 'MISSING:%' "
                                    'ORDER BY path'):
                catalogued.update((r['path'], r['path'].rsplit('/', 1)[-1].lower()))
                if Path(r['path']).suffix.lower() not in kinds:
                    continue
                path = resolved(r['path'])
                add(path, full_px)
                add(path, thumb_px)
        except sqlite3.DatabaseError:
            pass
        finally:
            photos.close()

    if hero_ref and hero_find is not None:
        path = hero_find(hero_ref)
        add(path, full_px)
        edge = hero_edge(path) if path is not None and hero_edge is not None else None
        if edge:
            add(path, edge)

    if chosen_refs is not None and chosen_find is not None:
        refs: set[str] = set()
        for ref in chosen_refs():
            ref = ref.strip().replace('\\', '/')
            # An s- code is a source's file, listed above; a catalog photo too.
            if (not ref or _SOURCE_CODE.match(ref) or Path(ref).suffix.lower() not in kinds
                    or ref in catalogued or ref.rsplit('/', 1)[-1].lower() in catalogued):
                continue
            refs.add(ref)
        for path in chosen_find(sorted(refs)).values():
            add(path, full_px)
            add(path, thumb_px)
    return sorted(found.values(), key=lambda q: (str(q.src), q.max_px))


def fill(cache, requests: list[Request], *, make_bytes: Callable, settled: Callable,
         pool=None, made_here_first: int = 8, warn: Callable | None = None,
         count: Callable[[str], None] | None = None,
         tick: Callable[[int, int], None] | None = None,
         helpers_failed: Callable[[], None] | None = None,
         helper_can_open: Callable[[Path], bool] | None = None,
         check_stop: Callable[[], None] | None = None) -> Result:
    """Save the copies `cache` lacks. Makes only what is missing, so a pass
    that is stopped and run again carries on where it was.

    `make_bytes(src, max_px, suffix)` is the recipe (None when the picture
    cannot be made); `settled(src, st)` says an original has not been touched
    lately (a copy of a file still being saved is not kept); `pool` is the
    worker processes (`site._PicturePool`) or None; `warn` replays a warning
    a worker caught; `count('made' | 'reused' | 'failed')` and
    `tick(done, total)` report progress; `helper_can_open(src)` says whether
    the helpers can read that kind of file (else it is made here);
    `check_stop()` may raise to end the pass between pictures. A pool is closed before returning,
    stopped hard when this ends early (Ctrl+C or an error).

    The first few misses are made here without starting any workers, so a
    rebuild after a few new scans never pays to start them."""
    count = count or (lambda outcome: None)
    saved = made = failed = skipped = 0
    failed_keys: set[str] = set()
    seen: set[str] = set()
    pending: deque = deque()
    made_here = 0
    finished = False
    total = len(requests)

    def land() -> None:
        nonlocal made, failed
        job = pending[0]           # stays queued while awaited: Ctrl+C finds it
        try:
            data, caught = job['future'].result()
            broken = False
        except Exception:  # noqa: BLE001 - a worker died or could not start
            data, caught, broken = None, [], True
        pending.popleft()
        if broken:
            if pool is not None:
                pool.broken = True
            if helpers_failed is not None:
                helpers_failed()
            data, caught = make_bytes(job['src'], job['px'], job['suffix']), []
        elif data is None:
            # A helper can give up for a passing reason (no memory while
            # others decode big scans). Only this process's own try says the
            # picture cannot be made.
            data = make_bytes(job['src'], job['px'], job['suffix'])
        if warn is not None:
            for message, category, filename, lineno in caught:
                warn(message, category, filename, lineno)
        if data is None:
            _note_failed(job)
            failed += 1
            failed_keys.add(job['key'])
            count('failed')
        else:
            if _still_same(job):
                cache.save(job['key'], job['fields'], data)
            made += 1
            count('made')

    def _still_same(job) -> bool:
        try:
            return settled(job['src'], job['st'])
        except OSError:
            return False

    def _note_failed(job) -> None:
        if _still_same(job):
            cache.save_failure(job['key'], job['fields'])

    try:
        for done, req in enumerate(requests, start=1):
            if tick is not None:
                tick(done, total)
            if check_stop is not None:
                check_stop()   # `fha site --stop`: end after the picture in hand
            if cache.write_error is not None:
                break   # nothing can be saved: the page build makes its own, as before
            try:
                st = os.stat(req.src)
            except OSError:
                continue
            fields = cache.entry_fields(req.src, st, req.max_px, req.suffix)
            key = cache.entry_key(fields)
            if key in seen:
                continue
            seen.add(key)
            # `has` is the quick look; a miss is then read in full once, so a
            # damaged copy is noted as the page build would have noted it.
            if cache.has(key, fields) or cache.fetch(key, fields) is not None:
                saved += 1
                count('reused')
                continue
            legacy = cache.fetch_legacy(req.src, st, req.max_px, req.suffix)
            if legacy is not None:
                cache.save(key, fields, legacy)
                saved += 1
                count('reused')
                continue
            try:
                if not settled(req.src, st):
                    skipped += 1
                    continue
            except OSError:
                continue
            job = {'src': req.src, 'px': req.max_px, 'suffix': req.suffix,
                   'key': key, 'fields': fields, 'st': st}
            # A picture that failed before is tried here, not by a worker: it
            # fails at once, and a fixed one is a new file with no note.
            use_pool = (pool is not None and not pool.broken
                        and not cache.failed_before(key, fields)
                        and (helper_can_open is None or helper_can_open(req.src)))
            if use_pool and made_here < made_here_first:
                made_here += 1
                use_pool = False
            future = pool.submit(req.src, req.max_px, req.suffix) if use_pool else None
            if future is not None:
                job['future'] = future
                pending.append(job)
                while pending and (len(pending) > pool.queue_limit or pending[0]['future'].done()):
                    land()   # save what the helpers have finished, oldest first
                continue
            data = make_bytes(req.src, req.max_px, req.suffix)
            if data is None:
                _note_failed(job)
                failed += 1
                failed_keys.add(key)
                count('failed')
            else:
                if _still_same(job):
                    cache.save(key, fields, data)
                made += 1
                count('made')
        while pending:
            if check_stop is not None:
                check_stop()   # a stop between the helpers' last pictures too
            land()
        finished = True
    finally:
        if pool is not None:
            pool.close(abort=not finished)
    return Result(total, saved, made, failed, skipped, frozenset(failed_keys), frozenset(seen))
