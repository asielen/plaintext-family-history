"""
site_changes.py - `fha site --changed`: rebuild only the pages a change reaches.

A full `fha site` empties its folder and writes every page. After a small
edit (a claim reviewed, a biography touched) most of those pages come out
byte for byte the same, so `--changed` rebuilds only the record pages the
edit can reach, plus the shared pages (home, indexes, search, charts,
calendar, what's new, statistics, map, graves, family, surname and period
pages, photos and galleries), which read everything and are always rebuilt.
The result must be exactly what a full build writes (tests/site_equivalence.py
holds the tools to that), and whenever this module cannot be sure, it says
why and the build is a full one.

THE BUILD RECORD. Every real build (full or not) leaves a record of itself
in `.cache/site-builds/` (never in the site folder, which is shared): the
mode, the tools, every input file's size and time, every output file's size
and time, the whole-site decisions (`_SiteBuilder.decision_digests`), and
for each record page what it wrote and left for the shared pages
(`_SiteBuilder._build_unit`). The record is removed before a build touches
the folder and written only when the build finishes, so an interrupted
build leaves none and the next build is a full one.

WHAT FORCES A FULL BUILD (`plan_changed_build` returns the reason):
  - no record for this folder, a record from other tools or another mode
    (shared, linked preview, workbench), or a site folder that is not as
    the record left it (a file added, removed or edited by hand);
  - any whole-site decision differs: a page appears or goes (a source
    added, deleted or withheld; a person made living, private or merged;
    a family, surname, period page or gallery appears or goes), any privacy
    decision (living, restricted, by-request, publication marks, withheld
    claims, restricted names or places, which interview quotes and
    recordings may be shared and every quote's words), any person's,
    source's or place's name, dates, kind or file name (a rename),
    alternate names, the menu, the home person, any family tie, and how
    anyone is related to the home person (person, source, event and photo
    pages all print it);
  - fha.yaml, places/places.yaml, a place or event file, anything in
    notes/ the site reads other than notes/home.md, the photo catalog, or
    any file outside the records this build read, copied or looked for
    and did not find (transcripts, pictures, recordings) changed, or a
    photo the site found by its bare file name under the photos root now
    matches a different set of files;
  - any changed file it cannot place (fail closed);
  - the workbench (`fha serve`), which bakes per-session values into every
    page. To use this there (serve.py `_build_snapshot_pages`, #679): copy
    the pages on show into the folder being built, with this module's record
    keyed to that folder, and first move the per-session values (the review
    and inbox counts, the token) out of the pages, or every page differs.

WHICH PAGES A CHANGE REACHES (`_expand`):
  - a changed source (its record, or a file attached to it inside the
    archive) and a changed person file are the seeds. The people a seed
    reaches are the person itself, and for a source everyone its claims,
    `people:` list or interview `speakers:` named before or after the edit
    (merged ids followed); on the linked preview, also everyone the open
    questions of a changed research file name in `refs:`, before and after;
  - person pages: those people, everyone within three family steps of them
    (parent, child, spouse; the family tree shows grandparents,
    grandchildren and step-families with their years), and all their
    ancestors (the "line to the home person" and the descendant charts);
    every person page when an Ancestry tree number a changed source gives
    changed;
  - source pages: the changed sources, and every source whose claims or
    `people:` name one of the people reached (their names, years and
    "agrees with the person page" marks, and same-household cards);
  - place pages: the places of the changed sources' claims before and after,
    every place where one of the people reached has a claim, and every
    place above those (`within:`), whose pages list what is inside them;
  - event pages: all of them (few, and cheap).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from _lib import db_mtime, normalize_id, record_freshness_snapshot, record_manifest_is_stale

MANIFEST_VERSION = 1
MANIFEST_DIR = Path('.cache') / 'site-builds'

# The archive folders whose files a site build reads, walked to find what
# changed since the last build. Anything else in the archive (the inbox,
# the tools, docs, the caches, the site itself) is not read by `fha site`.
_INPUT_DIRS = ('people', 'sources', 'places', 'events', 'notes')
_INPUT_FILES = ('fha.yaml',)
# notes/ files the shared site does not read: changing them changes no page.
# The site reads home.md (the home page, always rebuilt), and through the
# shared readers discoveries.md, questions.md, research-log.md,
# records-to-get.md, cooccur_dismissed.json, narratives/ and surnames/;
# those, and every notes/ file in the linked preview (its open questions
# can come from anywhere), rebuild everything.
_NOTES_READ = ('notes/discoveries.md', 'notes/questions.md', 'notes/research-log.md',
               'notes/records-to-get.md', 'notes/cooccur_dismissed.json')
_NOTES_READ_DIRS = ('notes/narratives/', 'notes/surnames/')
_HOME_NOTE = 'notes/home.md'
# How far, in family steps, a person's change shows on relatives' pages.
_KIN_REACH = 3


def after_digests_changed(manifest: dict | None, after: dict) -> bool:
    """After a `--changed` build: did a shared decision worked out while
    the pages were written (a family or period page, a gallery, the menu)
    come out different from the last build's? Then pages left unbuilt may
    link to a page that is gone or miss one that is new, and the caller
    builds everything."""
    old = (manifest or {}).get('digests') or {}
    return any(old.get(name) != value for name, value in after.items())


def manifest_path(archive_root: Path, out_dir: Path) -> Path:
    """Where the build record for the site in `out_dir` lives."""
    try:
        key = str(out_dir.resolve())
    except OSError:
        key = str(out_dir)
    digest = hashlib.sha256(os.path.normcase(key).encode('utf-8')).hexdigest()[:16]
    return archive_root / MANIFEST_DIR / f'{digest}.json'


def forget_build(archive_root: Path, out_dir: Path) -> None:
    """Remove the build record before a build changes the folder, so a
    build that stops half way leaves none (the next build is a full one)."""
    try:
        manifest_path(archive_root, out_dir).unlink()
    except OSError:
        pass


def site_tools_fingerprint() -> str:
    """A hash of every file of the running tools (the page templates, the
    tree library and the design system included). A build record from other
    tools forces a full build."""
    here = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for folder in (here, here.parent / 'design'):
        if not folder.is_dir():
            continue
        for dirpath, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d != '__pycache__')
            for name in sorted(files):
                path = Path(dirpath) / name
                digest.update(os.path.relpath(path, folder).replace('\\', '/').encode('utf-8'))
                try:
                    digest.update(path.read_bytes())
                except OSError:
                    digest.update(b'?')
    return digest.hexdigest()[:20]


def _walk_sigs(root: Path, rel_dir: str, out: dict[str, list[int]]) -> None:
    stack = [root / rel_dir]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                stack.append(Path(entry.path))
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            rel = os.path.relpath(entry.path, root).replace('\\', '/')
            out[rel] = [st.st_mtime_ns, st.st_size]


def scan_inputs(archive_root: Path) -> dict[str, list[int]]:
    """{archive-relative path: [mtime_ns, size]} of every file a site build
    may read from the archive's own folders."""
    out: dict[str, list[int]] = {}
    for rel_dir in _INPUT_DIRS:
        _walk_sigs(archive_root, rel_dir, out)
    for name in _INPUT_FILES:
        try:
            st = os.stat(archive_root / name)
            out[name] = [st.st_mtime_ns, st.st_size]
        except OSError:
            pass
    return out


def scan_outputs(out_dir: Path) -> dict[str, list[int]]:
    """{site-relative path: [mtime_ns, size]} of every file in the site folder."""
    out: dict[str, list[int]] = {}
    if out_dir.is_dir():
        for top in os.scandir(out_dir):
            if top.is_dir(follow_symlinks=False):
                _walk_sigs(out_dir, top.name, out)
            else:
                try:
                    st = top.stat()
                except OSError:
                    continue
                out[top.name] = [st.st_mtime_ns, st.st_size]
    return out


def _file_sig(path: str) -> list[int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def _photo_catalog_sig(archive_root: Path) -> list[int] | None:
    return _file_sig(str(archive_root / '.cache' / 'photos.sqlite'))


def index_is_stale(archive_root: Path) -> bool:
    """Is a record newer than the index, or gone from it? A shared build
    refuses a stale index outright; the linked preview builds from it with
    a warning, and its `--changed` build then builds everything, since its
    record would otherwise vouch for pages made from the older index."""
    db_path = archive_root / '.cache' / 'index.sqlite'
    mtime = db_mtime(db_path)
    if mtime is None:
        return True
    snapshot = record_freshness_snapshot(archive_root)
    return snapshot.newest > mtime or record_manifest_is_stale(archive_root, snapshot.manifest)


def build_mode(linked: bool, workbench: bool) -> str:
    return 'workbench' if workbench else ('linked' if linked else 'standalone')


def record_reach(builder) -> dict:
    """What each record touches, kept so the next build can see what a
    record touched BEFORE it was edited: {'sources': {sid: [people,
    places]}, 'records': {archive-relative path: id}, 'attached':
    {archive-relative path: sid}, 'generated': [paths of generated person
    views, which the site never reads], 'questions': {archive-relative
    path: people its open questions name (linked preview)}}. A source's
    people are everyone its claims or `people:` name and its interview
    `speakers:`, merged ids followed to the page they now belong to."""
    conn = builder.conn
    people: dict[str, set[str]] = {}
    places: dict[str, set[str]] = {}
    for sid, pid in conn.execute(
            'SELECT c.source_id, cp.person_id FROM claims c '
            'JOIN claim_persons cp ON cp.claim_id = c.id'):
        people.setdefault(normalize_id(str(sid)), set()).add(pid)
    for sid, pid in conn.execute('SELECT source_id, person_id FROM source_people'):
        people.setdefault(normalize_id(str(sid)), set()).add(pid)
    # A speaker's quote and recording are on the speaker's page.
    for sid, info in builder.recordings.items():
        for pid in info.get('speakers') or ():
            people.setdefault(normalize_id(str(sid)), set()).update(
                {pid, builder._merge_survivor(pid)})
    for sid, lid in conn.execute('SELECT source_id, place_id FROM claims WHERE place_id IS NOT NULL'):
        places.setdefault(normalize_id(str(sid)), set()).add(lid)
    for sid, lid in conn.execute('SELECT source_id, place_id FROM source_places'):
        places.setdefault(normalize_id(str(sid)), set()).add(lid)
    sources = {sid: [sorted(people.get(sid, ())), sorted(places.get(sid, ()))]
               for sid in set(people) | set(places)}
    records: dict[str, str] = {}
    for rid, path in conn.execute('SELECT id, path FROM persons'):
        if path:
            records[str(path).replace('\\', '/')] = rid
    for rid, path in conn.execute('SELECT id, path FROM sources'):
        if path:
            records[str(path).replace('\\', '/')] = normalize_id(str(rid))
    generated: list[str] = []
    for pid, path, gen in conn.execute('SELECT person_id, path, generated FROM person_files'):
        if not path:
            continue
        rel = str(path).replace('\\', '/')
        if gen:
            generated.append(rel)
        else:
            records.setdefault(rel, pid)
    attached: dict[str, str] = {}
    for sid, path in conn.execute('SELECT source_id, path FROM source_files'):
        rel = str(path or '').replace('\\', '/')
        if rel.split('/', 1)[0] in _INPUT_DIRS:
            attached[rel] = normalize_id(str(sid))
    return {'sources': sources, 'records': records, 'attached': attached,
            'generated': sorted(generated),
            'questions': {rel: sorted(pids) for rel, pids in builder.question_refs.items()}}


@dataclass
class Plan:
    """The pages a `--changed` build rebuilds, and the last build's record
    of every other page."""
    rebuild: set[str]
    units: dict[str, dict]
    static_files: list[str]
    changed_files: list[str] = field(default_factory=list)

    def previous_unit(self, key: str) -> dict:
        return self.units[key]


def plan_changed_build(builder, manifest: dict | None, inputs: dict, *,
                       mode: str, tools: str, digests: dict,
                       out_dir: Path, archive_root: Path) -> Plan | str:
    """The `--changed` plan, or the plain reason a full build is needed."""
    if mode == 'workbench':
        return 'the workbench always builds every page'
    if manifest is None:
        return 'there is no record of the last build of this folder'
    if manifest.get('version') != MANIFEST_VERSION:
        return 'the last build was made by an older version of the tools'
    if manifest.get('mode') != mode:
        return f"the last build of this folder was a {manifest.get('mode')} build"
    if manifest.get('tools') != tools:
        return 'the tools have changed since the last build'
    if manifest.get('outputs') != scan_outputs(out_dir):
        return 'the site folder is not as the last build left it'
    if manifest.get('photos') != _photo_catalog_sig(archive_root):
        return 'the photo catalog has changed'
    for path, sig in (manifest.get('external') or {}).items():
        if _file_sig(path) != sig:
            return 'a picture, recording or transcript the site uses has changed'
    for ref, found in (manifest.get('photo_names') or {}).items():
        if builder._photo_name_walk(ref) != found:
            return 'a photo named only by its file name was added, moved or removed'
    old_digests = manifest.get('digests') or {}
    whole_site = [name.split(':', 1)[1] for name in digests
                  if digests[name] != old_digests.get(name)]
    if whole_site:
        return ('a change reaches every page (' + ', '.join(sorted(whole_site)) + ')')

    old_inputs = manifest.get('inputs') or {}
    changed = sorted(rel for rel in set(inputs) | set(old_inputs)
                     if inputs.get(rel) != old_inputs.get(rel))
    old_reach = manifest.get('reach') or {}
    new_reach = record_reach(builder)
    records = {**old_reach.get('records', {}), **new_reach['records']}
    attached = {**old_reach.get('attached', {}), **new_reach['attached']}
    generated = set(old_reach.get('generated', ())) | set(new_reach['generated'])
    changed_people: set[str] = set()
    changed_sources: set[str] = set()
    old_questions = old_reach.get('questions') or {}
    for rel in changed:
        # The linked preview files a research file's open questions on the
        # page of everyone their `refs:` name, before and after the edit.
        for pid in (old_questions.get(rel) or []) + sorted(builder.question_refs.get(rel, ())):
            changed_people.add(pid)
        rid = records.get(rel)
        old_rid = (old_reach.get('records') or {}).get(rel)
        if rid or old_rid:
            for one in {rid, old_rid} - {None}:
                (changed_sources if one.lower().startswith('s-') else changed_people).add(one)
            continue
        if rel in generated:
            continue
        if rel in attached:
            changed_sources.add(attached[rel])
            continue
        if rel == _HOME_NOTE:
            continue
        if rel.startswith('notes/') and mode == 'standalone' and not (
                rel in _NOTES_READ or rel.startswith(_NOTES_READ_DIRS)):
            continue
        return f'{rel} changed'

    # Ancestry tree numbers read from the source records (person pages link
    # a bare Ancestry person number to the tree a source names for it): read
    # back from the last build, and read again only from the sources that
    # changed. When those changed the numbers, every person page is rebuilt.
    trees_changed = False
    known = None
    old_trees = manifest.get('ancestry')
    if old_trees is not None:
        known = {sid: trees for sid, trees in old_trees.items() if sid not in changed_sources}
        for sid in sorted(changed_sources):
            trees = builder._ancestry_trees_of(sid) if sid in builder.source_meta else {}
            if trees != old_trees.get(sid, {}):
                trees_changed = True
            if trees:
                known[sid] = trees

    rebuild = _expand(builder, changed_people, changed_sources,
                      old_reach.get('sources') or {}, new_reach['sources'],
                      all_people=trees_changed)
    units = manifest.get('units') or {}
    expected = ({f's:{s}' for s in builder.source_pages} | {f'p:{p}' for p in builder.person_pages}
                | {f'l:{p}' for p in builder.place_pages} | {f'e:{e}' for e in builder.event_views})
    missing = expected - set(units) - rebuild
    if missing:
        return 'the record of the last build is incomplete'
    # The pages not rebuilt still show what they read last time (checked
    # unchanged above), so their files stay in this build's record.
    builder.external_reads.update(manifest.get('external') or {})
    if known is not None:
        builder.ancestry_by_source = known
    return Plan(rebuild=rebuild, units=units, static_files=manifest.get('static') or [],
                changed_files=changed)


def _expand(builder, changed_people: set[str], changed_sources: set[str],
            old_sources: dict, new_sources: dict, *, all_people: bool) -> set[str]:
    """The unit keys ('s:'/'p:'/'l:'/'e:' + id) of the record pages the
    changed people and sources reach (see the module docstring)."""
    conn = builder.conn
    people = set(changed_people)
    places: set[str] = set()
    for sid in changed_sources:
        for reach in (old_sources.get(sid), new_sources.get(sid)):
            if reach:
                people.update(reach[0])
                places.update(reach[1])
    # A merged duplicate's claims show on the survivor's page.
    for pid in list(people):
        row = builder.person_meta.get(pid)
        seen = set()
        while row is not None and row['merged_into'] and row['id'] not in seen:
            seen.add(row['id'])
            survivor = normalize_id(str(row['merged_into']))
            people.add(survivor)
            row = builder.person_meta.get(survivor)

    parents: dict[str, set[str]] = {}
    neighbours: dict[str, set[str]] = {}
    for a, rel, b in conn.execute('SELECT person_id, rel, other_id FROM relationships'):
        neighbours.setdefault(a, set()).add(b)
        neighbours.setdefault(b, set()).add(a)
        if rel == 'parent':
            parents.setdefault(a, set()).add(b)
        elif rel == 'child':
            parents.setdefault(b, set()).add(a)
    persons = set(people)
    frontier = set(people)
    for _step in range(_KIN_REACH):
        frontier = {n for p in frontier for n in neighbours.get(p, ())} - persons
        persons |= frontier
    stack = list(people)
    while stack:
        for parent in parents.get(stack.pop(), ()):
            if parent not in persons:
                persons.add(parent)
                stack.append(parent)
    if all_people:
        persons |= builder.person_pages

    sources = set(changed_sources)
    if people:
        marks = ','.join('?' * len(people))
        args = sorted(people)
        for (sid,) in conn.execute(
                'SELECT DISTINCT c.source_id FROM claims c JOIN claim_persons cp '
                f'ON cp.claim_id = c.id WHERE cp.person_id IN ({marks})', args):
            sources.add(normalize_id(str(sid)))
        for (sid,) in conn.execute(
                f'SELECT DISTINCT source_id FROM source_people WHERE person_id IN ({marks})', args):
            sources.add(normalize_id(str(sid)))
        for (lid,) in conn.execute(
                'SELECT DISTINCT c.place_id FROM claims c JOIN claim_persons cp '
                f'ON cp.claim_id = c.id WHERE cp.person_id IN ({marks}) '
                'AND c.place_id IS NOT NULL', args):
            places.add(lid)
    within = {lid: row['within'] for lid, row in builder.place_meta.items()}
    for lid in list(places):
        seen = set()
        up = within.get(lid)
        while up and up not in seen:
            seen.add(up)
            up = normalize_id(str(up))
            places.add(up)
            up = within.get(up)

    return ({f's:{s}' for s in sources if s in builder.source_pages}
            | {f'p:{p}' for p in persons if p in builder.person_pages}
            | {f'l:{p}' for p in places if p in builder.place_pages}
            | {f'e:{e}' for e in builder.event_views})


def load_manifest(archive_root: Path, out_dir: Path) -> dict | None:
    try:
        with open(manifest_path(archive_root, out_dir), encoding='utf-8') as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def save_manifest(builder, archive_root: Path, out_dir: Path, *, inputs: dict,
                  mode: str, tools: str, digests: dict) -> None:
    """Write the record of a finished build (see the module docstring). A
    record that cannot be written only means the next `--changed` build is
    a full one."""
    data = {
        'version': MANIFEST_VERSION,
        'mode': mode,
        'tools': tools,
        'inputs': inputs,
        'photos': _photo_catalog_sig(archive_root),
        'external': builder.external_reads,
        'digests': digests,
        'reach': record_reach(builder),
        'static': builder.static_files(),
        'units': builder.unit_log,
        'ancestry': builder.ancestry_by_source,
        'photo_names': builder.photo_name_walks,
        'outputs': scan_outputs(out_dir),
    }
    path = manifest_path(archive_root, out_dir)
    tmp = path.with_suffix('.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
