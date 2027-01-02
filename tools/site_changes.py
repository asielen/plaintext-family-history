"""
site_changes.py - the quick build, `fha site`'s default: rebuild the pages
a change reaches, and note the rest for the next full build.

A full build (`fha site --full`) writes every page (into a staging folder
it swaps in, `site_journal`). After a small
edit (a claim reviewed, a biography touched) most of those pages come out
byte for byte the same, so a quick build (plain `fha site`, or its older
name `--changed`) rebuilds the record pages the edit
reaches, plus the shared pages (home, indexes, search, charts, calendar,
what's new, statistics, map, graves, family, surname and period pages),
which read everything and are always rebuilt, and the photo and gallery
pages whose inputs or named records changed (`site_shared.SharedPages`;
all of them on a privacy change, a `*` entry, or a menu item
`site_menu` cannot patch). Every file is written only when its bytes
differ, so an unchanged page keeps its time. The photo catalog counts as
changed only when its content digest does (`photo_catalog_state`), and a
changed person, place or photo record rebuilds the record pages whose
photo strip names it (`_photo_groups_naming`). What
it does not rebuild but may be out of date it notes in the folder's
pending-rebuild log (`_lib.pending_rebuild_*`), which `fha lint` reads
(W204) and a full build clears. tests/test_site_changed.py checks every
`--changed` folder against a full build: byte for byte, or with only the
pages the log names different.

THE BUILD RECORD. Every real build (full or not) keeps a journal of itself
in `.cache/site-builds/` (never in the site folder, which is shared;
`site_journal`): the mode, the tools, every input file's size and time,
the outside files read, copied or looked for, the whole-site decisions per
record (`_SiteBuilder.site_decisions`), for each record page what it
wrote, used and left for the pages after it (`_SiteBuilder._build_unit`),
and, once the folder is complete and in place, every output file's size
and time. Only a journal with that last line is a record
(`load_manifest`). A quick build writes its journal beside the last one and
puts it in place at the end, and lists each file before it changes it: one
that stops half way leaves the last record and that list, and the next quick
build goes on from both (`site_touched`). A full build that stops carries on
from its journal (`site_journal`).

ALWAYS A FULL BUILD (`plan_changed_build` returns the reason): no record
for this folder, a record from tools whose changes since are not listed page
by page (`site_updates`), or from another mode (shared, linked
preview, workbench), a site folder that is not as the record left it (a
file added, removed or edited by hand), a linked preview on a stale index,
and, found after the pages are written, a shared page that went (a family or
gallery page, a menu item `site_menu` does not write into the pages, or a
page with no menu markers) with no privacy change waiting, since a page
left as it was would still link it. A photo catalog that is out of date
drops no page: with no privacy change waiting, the quick build keeps the
last build's photo section (`site._SiteBuilder._hold_photo_section`).

REBUILT AT ONCE (`plan_changed_build`, `_expand`):
  - the pages an update of the tools changed, as its list names them
    (`site_updates.pages_changed_since`);
  - the seeds: changed source records (or files attached to them inside
    the archive), changed person files, records whose row in the index
    changed (a rename, dates, kind, file name, alternate names, link
    aliases, a place's history), records whose page appeared or went,
    places from `places/*_l-….md`, events, and
    everyone with a birth, marriage, death or burial that an open question
    begins or stops putting in doubt (`row:identity`), since such a fact
    dates nothing on their relatives' pages either;
  - person pages: everyone a seed reaches (for a source, everyone its
    claims, `people:` or interview `speakers:` named before or after, merged
    ids followed), their family within three steps (the family tree shows
<<<<<<< HEAD
    grandparents, grandchildren and step-families with their years, and a
    half-sister's box stands under her other parent's name), all
    their ancestors (the "line to the home person", the descendant charts)
    and, for a changed person, everyone whose "who shares records" chart
=======
    grandparents, grandchildren and step-families with their years) and,
    for a changed person, everyone whose "who shares records" chart
>>>>>>> plaintext-family-history/master
    named them last build, and everyone who shares a record with them
    before or after (only those whose chart names them now, its first
    `_SWARM_CAP`, when the change was a rename that kept their records).
    A family tie counts as a change of both people it joins; what it can
    change far from them is compared for itself (`row:family_number`,
    `row:surname_groups`, `swarm_ties`), so a person added to the tree
    rebuilds the pages that show them. A story, a line in
    `notes/research-log.md`, a newspaper clipping and an Ancestry tree number
    reach the people they name. Only another home person, or a new name for
    that person, rebuilds every person page;
  - source pages: the changed sources and the other copies of their
    records (`copy_of:`, as the index now has it and as the last build
    had it), every source whose claims, `people:` or interview `speakers:`
    name one of the people reached, and the records their pages
    name (the ones before and after in date order, at the same place and
    time, of the same event: `source_page_neighbours`);
  - place pages: the places of those claims, before and after, a changed
    place, every place inside it (and their claims' people and sources) and
    every place above (`within:`), the one it was moved out of too; every
    place a changed story mentions;
  - what an event says of its records, people and place on other pages: when
    a record it lists, one of its people or its place changed, its guests'
    pages and its place's page, with the places above;
  - for a changed place, the families of everyone born, baptised, married,
    dead or buried there ("Daughter Ethel born in Easton"), and every record
    and place that lists one of them ("born in Easton" beside the name);
  - the person and record pages a changed reading of a place reaches
    (`_place_reading_pages`): when a place's name, alternate names,
    hierarchy, `within:` or history changes, everyone on a birth, marriage,
    death, baptism or burial record whose place reads differently now, by
    its id or only in words, and every record of the same event of theirs.
    A person for whom another record leads the fact now is a seed;
  - pages that link a seed in words (the index's `citations`, and the notes
    in places.yaml), by an id, a name, an old id of a merged record or the
    id of one of its facts; the words of a fact are also on the pages of its
    people and places (`_pages_showing_words`);
  - when a name gains or loses a holder and two records had it, before or
    after, every page whose words link by that name, which links nobody
    while two have it, and both holders' pages (`_pages_of_shared_names`);
    a record that names its people or places so counts as changed;
  - the record pages with a web link to another site's page about a person
    whose `external_ids:` or living mark changed, since the shared site
    leaves out a link to a living relative's page (`units[...]['profiles']`,
    `row:private_profile`);
  - the pages of people that name a changed person as the one a record is
    about ("About Margaret Cole", in the page's list of records), kept in
    the page's build record (`units[...]['about']`);
  - once the changed records' pages are built, the pages that list one of
    them with a count that has changed since ("2 facts, 1 differs",
    `units[...]['counts']`, `_SiteBuilder._pages_with_changed_counts`);
  - when a birth or death date changed, the charts of the two people whose
    lives now met, or no longer did (`_SiteBuilder.charts_parted`);
  - pages that used an outside file that changed, came or went (each page
    records the files it used, `_memo` passing them on to the pages that reuse a
    portrait or transcript, and a page that plays a recording counts it), or
    a recording left off for want of ffmpeg, once ffmpeg is installed;
  - after a build that could not read the photo catalog, once it can: the
    pages built without it that the catalog changes or that held a picture
    back on its old tags (`photos_back`), so a build that left the photos
    out is put right by `fha photoindex` and one quick build, privacy
    checks included;
  - on the linked preview, which withholds nothing but says on its pages
    what the family site holds back (a restricted place's "Not on the
    shared site"), every record a privacy decision changed for, as a seed
    (`_preview_privacy_seeds`): a person or record as for an edit of its
    file, a place with the places inside it, a claim's record, people and
    place;
  - when a list of the photos that stay home for somebody set aside changed
    (`photos_held:` in a MANIFEST.md in `set-aside/`): every page that shows
    a picture, since the line put in or taken out can name any photo;
  - the page of a person whose own page shows a question differently, alone:
    the words beside a fact it puts in doubt, the workbench's question log,
    the shared site's count of their questions. Any other edit of
    `notes/questions.md`, a working file saved many times a day, builds no
    record page;
  - every event page, and every new page.

NOTED FOR THE NEXT FULL BUILD (reasons in the log):
  - `kin`: written by builds before the relationship line was taken off
    every page; read so an old log still brings those source pages up to
    date;
  - `related`: a source page that might list a changed record under "Related
    sources" (a record of the same event, or with a fact at the same small
    place); it keeps its old rows, and `fha lint` counts them;
  - `privacy`: every record a privacy decision changed for, `*` for a
    changed fha.yaml (what is shared), or a new photo scan that cannot be
    compared with the last build's (otherwise the pages that use a changed
    photo are rebuilt, `_pages_with_changed_photos`). Pages
    that must go are deleted at once; the pages that named them are
    rebuilt as seeds; anything left waits for the full build;
  - `links`: `*` for a menu item that came (not the items `site_menu` writes
    into every page: Photos, Stories & events, What's new, Questions and
    Where the records differ), and the records of kept pages that show a
    photo whose page came. A new family, surname, period, story or gallery
    page leaves nothing: whoever should link it is rebuilt (`after_changes`).
    A shared page that went and a kept page links, while a privacy change
    waits, is noted the same way under `privacy`. On the
    preview only a `*` (fha.yaml, such a photo scan) or such a page that
    went waits, and the build then says so in the preview's own words
    (`PREVIEW_WAITING`, naming `fha site --linked --full`);
  - `unknown`: a changed file this module cannot place;
  - `skipped`: a page a build written in place into a shared folder could
    not build (`skipped_entries`); a record page keeps its last good
    version and the next build tries it again.

THE WORKBENCH (`fha serve`, mode 'workbench') leaves nothing for later: its
folder must equal a full build. What the others note as `related` it
rebuilds, and what they note for every page builds every page
(`_WORKBENCH_FULL`, `workbench_needs_every_page`). It also compares what
only its pages show (`_SiteBuilder.workbench_decisions`), and when the photo
catalog goes out of date it draws the pages that show it again without it
(`photos_gone`).

While the log holds anything, a shared folder carries `NOT_READY_FILE`
until the full build (`finish_build`). A log that exists but cannot be read reads as a privacy change on every page
(`_lib.pending_rebuild_read`), and the next quick build is a full one.
A quick build into a shared folder puts `NOT_READY_FILE` there before it
writes a page (`mark_quick_build_started`), so one that stops half way
leaves the folder marked until the next build finishes.

THE LAST LOOK (`privacy_changes`). Every shared build, full or quick, lists
the record folders once more when its pages are done and opens the files that
changed since it began: when someone or something was made private meanwhile,
the build stops, says which record, and leaves no build record. Words that
were private from the start (a note typed into a fence, a new restricted
claim or name) stop nothing. So that words public for part of the build are
not taken for those, the build keeps the text of every changed file it reads
(`keep_reads`), and `note_saves` looks about once a minute.
"""

from __future__ import annotations

import contextvars
import hashlib
import os
import re
import sqlite3
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from _lib import (
    PENDING_REBUILD_DAMAGED, PENDING_REBUILD_PRIVACY, PENDING_REBUILD_URGENT_AT, PENDING_REBUILD_WARN_AT,
    _PRIVATE_MARK_RE, RECORDING_SUFFIXES, TEXT_READ, alias_key_text, ancestry_id_parts, citation_rows, claim_status,
    db_mtime, fmt_id_display, fold_accents, merge_pointer, narrative_is_restricted, normalize_id, NotingNames,
    pending_rebuild_add, pending_rebuild_clear, pending_rebuild_path, pending_rebuild_read,
    person_file_kind, person_other_name_entries, person_restricted_names, place_marker_withholds,
    place_page_search_text, private_fence_spans, public_events, read_event, read_narrative,
    read_places_registry, read_record, read_restriction_marker, read_text_exact,
    record_freshness_snapshot, record_manifest_is_stale, open_name_people, publication_marker, recording_ok_marked, same_name_key,
    shell_quote, _written_country,
)
import site_css
import site_journal
import site_touched
import site_updates
import site_own_pages

MANIFEST_VERSION = 3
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
# those feed the shared pages, or are compared person by person.
_HOME_NOTE = 'notes/home.md'
_NARRATIVES = 'notes/narratives/'
_RESEARCH_LOG = 'notes/research-log.md'
_PLACES_YAML = 'places/places.yaml'
# The file a shared site folder carries while anything waits for a full
# build, and while a quick build is writing into it (see `finish_build`).
NOT_READY_FILE = 'NOT READY TO SHARE - open this to see why.txt'
# Its names before (which command is needed differs, so the file says it, not
# its name): removed with it, and never carried into a new folder as one of
# the owner's files.
OLD_NOT_READY_FILES = ('NOT READY TO SHARE - run fha site --full.txt',
                       'NOT READY TO SHARE - run fha site.txt')
# Why neither a quick build nor `fha site page` can use the index as it is.
INDEX_FIRST = 'the index is older than the records; run `fha index` first'
# The note a quick build leaves when a privacy change waits for a full build.
# The end-of-build summary shows it among the warnings, never cut off.
PRIVACY_WAITING = ('A change to what the shared site may show is waiting: run `fha site --full` '
                   'before sharing the site.')
# The note a quick build of the shared site leaves when some pages wait for a
# full build for any other reason. Shown among the warnings too.
FULL_BUILD_WAITING = ('Some pages are not up to date yet: run `fha site --full` before '
                      'sharing the site.')
# The preview's own note when a privacy entry waits in its log (a change to
# `fha.yaml` or the photo tags, a photo page that went while the photo
# catalog was out of date): it is never shared, so it carries no "not
# ready to share" file, and the shared site's note would name the wrong
# command. Shown among the warnings too.
PREVIEW_WAITING = ('Some pages of your private preview still show how things were before '
                   'your last change: run `fha site --linked --full` to bring them up to date.')
# The pending-rebuild reason for a page a build written in place could not
# build (`skipped_entries`).
SKIPPED = 'skipped'
# The decisions about the pages a photo page or gallery is made for or
# links: a person's, place's, event's or source's page, its name and what
# it shows, and every name a link is written with. A quick build on an
# out-of-date photo catalog keeps the last build's photo section only when
# none of them changed (`site._SiteBuilder._hold_photo_section`).
_SHOWN_ON_PHOTO_PAGES = (
    'page:person', 'row:person', 'row:person_variant',
    'page:place', 'row:place', 'row:place_name', 'row:place_history',
    'page:event', 'row:event', 'page:source', 'row:source', 'alias',
)
# What a page built without a fresh photo catalog notes for a picture the
# out-of-date catalog held back, before its path: the first build that can
# read the catalog always builds that page again (`photos_back`).
CATALOG_HELD = 'held:'
# How far, in family steps, a person's change shows on relatives' pages.
_KIN_REACH = 3
# The facts of a relative a person's timeline shows, with their place
# (`_lib.family_life_events`).
_FAMILY_FACTS = ('birth', 'baptism', 'marriage', 'death', 'burial')


def after_changes(manifest: dict | None, after: dict,
                  patched_menu: frozenset | set = frozenset(),
                  plan: 'Plan | None' = None) -> tuple[list[str], list[str]]:
    """After a `--changed` build, compare the shared decisions worked out
    while the pages were written (family, surname, period, gallery, story
    and photo pages, the menu) with the last build's: (the records whose
    pages should now link a shared page that came or changed, the records
    whose pages may still link one that went). A family page belongs to its
    couple and a gallery to its person, place or event; any other shared
    page or menu item to every page (`*`). `patched_menu` names menu items a
    quick build writes into the other pages itself (`site_menu`): they are
    left out, since no page keeps the old menu.

    With the quick build's `plan`, only the pages it kept are asked, so one
    more or one fewer family, surname, period, story or gallery page owes no
    full build. Whoever should link a new one is rebuilt by the change that
    made it (`plan_changed_build` compares each person's family names, ties
    and stories, and `_pages_of_moved_photos` the photos and galleries), so
    nothing is owed for it; a kept page that links one that
    went is found by its own links (`units[...]['links']`), and one that
    shows a photo whose page came or went by its photos (`seen`).

    `plan` too, when it put photos back on pages built
    without the catalog (`Plan.photos_back`): a page built without the
    catalog links no photo page or gallery, and one that would now is
    rebuilt, so the photo pages and galleries that came or went are owed by
    no page it did not build; when every page was built without it
    (`Plan.catalog_free`), by none."""
    old = (manifest or {}).get('decisions') or {}
    came: set[str] = set()
    went: set[str] = set()
    caught_up = plan is not None and plan.photos_back is not None
    for category, now in after.items():
        before = old.get(category) or {}
        if category == 'after:menu' and patched_menu:
            now = {k: v for k, v in now.items() if k not in patched_menu}
            before = {k: v for k, v in before.items() if k not in patched_menu}
        gone = set(before) - set(now)
        new = set(now) - set(before) | {k for k in set(before) & set(now) if before[k] != now[k]}
        for keys, into in ((gone, went), (new, came)):
            for key in keys:
                owners = (_page_owners(category, key) if plan is None or category == 'after:menu'
                          else _kept_pages_owed(plan, category, key, went=into is went))
                if caught_up and category in ('after:photo', 'after:gallery'):
                    owners = [] if plan.catalog_free else [
                        o for o in owners if f'{o[:1]}:{o}' not in plan.rebuild]
                into.update(owners)
    return sorted(came), sorted(went)


# Where the pages of each kind of shared page are, for `_kept_pages_owed`.
_LINKED_FOLDERS = {'after:family': 'families/', 'after:surname': 'surnames/', 'after:period': '',
                   'after:gallery': 'galleries/', 'after:story': 'stories/'}
_SHARED_LINK_RE = re.compile(
    r'''(?<![\w-])((?:families|surnames|born|galleries|stories)/[^/"'#?<>\s\\]+)\.html''')


def shared_links_in(text: str) -> set[str]:
    """The shared pages a written page links ("surnames/hartley"), kept
    with its build record."""
    return set(_SHARED_LINK_RE.findall(text))


def _kept_pages_owed(plan: 'Plan', category: str, key: str, *, went: bool) -> list[str]:
    """The records whose pages a quick build kept and that link the shared
    page `key` that went, or show the photo whose page came or went."""
    kept = [(unit, rec) for unit, rec in plan.units.items()
            if unit not in plan.rebuild and unit in plan.expected]
    if category == 'after:photo':
        return [unit.split(':', 1)[1] for unit, rec in kept if key in (rec.get('seen') or ())]
    if category not in _LINKED_FOLDERS:
        return ['*']
    if not went:
        return []
    page = _LINKED_FOLDERS[category] + str(key).removesuffix('.html')
    return [unit.split(':', 1)[1] for unit, rec in kept if page in (rec.get('links') or ())]


def _page_owners(category: str, key: str) -> list[str]:
    """The records whose pages link a shared page (`after_changes`)."""
    if category == 'after:family':
        owners = [part for part in str(key).split('_') if re.fullmatch(r'p-[0-9a-z]+', part)]
        return owners or ['*']
    if category == 'after:gallery' and re.fullmatch(r'[pel]-[0-9a-z]+', str(key)):
        return [str(key)]
    return ['*']


def manifest_path(archive_root: Path, out_dir: Path) -> Path:
    """Where the build record for the site in `out_dir` lives: the folder's
    journal (`site_journal`)."""
    return site_journal.journal_path(archive_root, out_dir)


def forget_build(archive_root: Path, out_dir: Path) -> None:
    """Remove the folder's build record (its journal), so the next build of
    it is a full one."""
    site_journal.forget(archive_root, out_dir)


def site_tools_fingerprint() -> str:
    """What a build's record keeps of the tools: a hash of the code and
    templates the pages are made from, and one of the files the site holds a
    copy of (`site_updates.fingerprint`). A tool no page is made from
    (`lint.py`), and the owner's own style sheets, change neither."""
    return site_updates.fingerprint()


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


def _changed_by_others(before: dict, out_dir: Path, touched: set[str]) -> bool:
    """Does the site folder hold a file that differs from the last build's
    record (`before`, its `outputs`) and that no build since has changed
    (`site_touched`)?"""
    now = scan_outputs(out_dir)
    return any(before.get(rel) != now.get(rel) for rel in (before.keys() | now.keys()) - touched)


def _file_sig(path: str) -> list[int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


# - the last look before a shared site goes in place -

# The notes a shared page prints, whose private fences the last look reads.
_NOTES_SHOWN = (_HOME_NOTE, 'notes/discoveries.md', 'notes/questions.md', 'notes/surnames/')


# Seconds between two looks at the files while a shared build runs.
LOOK_EVERY = 60.0
_LINK = re.compile(r'\[\[([^\[\]]+)\]\]')


_WORD = re.compile(r'\w+')


def _split_private(texts: list[str]) -> tuple[Counter, str]:
    """(the words inside each private fence, the words outside them all),
    spacing and capitals evened out. The fences are counted, so fencing a
    sentence that already stands in another fence still shows as a new one."""
    fenced: Counter = Counter()
    outside = []
    for text in texts:
        at = 0
        for start, end in private_fence_spans(text):
            fenced[_even(_PRIVATE_MARK_RE.sub(' ', text[start:end]))] += 1
            outside.append(text[at:start])
            at = end
        outside.append(text[at:] + '\n')
    return fenced, _even(''.join(outside))


def _even(text: str) -> str:
    return ' '.join(text.split()).casefold()


def _went_private(was: tuple[Counter, str], now: tuple[Counter, str]) -> bool:
    """May words that were public in `was` stand in a private fence in `now`
    (both from `_split_private`)?

    Yes when a fence holds a passage that stands in public less often than it
    did, or when a fence that was not there holds any word that does: he may
    have changed the sentence as he fenced it. Words that only moved within
    the file count as still public."""
    fences, public = now
    for passage in fences:
        if passage and was[1].count(passage) > public.count(passage):
            return True
    new = ' '.join(fences - was[0])
    gone = Counter(_WORD.findall(was[1])) - Counter(_WORD.findall(public)) if new else {}
    return any(word in gone for word in _WORD.findall(new))


def _indexed_prose(rel: str, path: Path) -> list[str]:
    """The prose of the file `rel`, read at `path` the way `fha index` reads
    it into `notes_fts`, so the two can be compared. Raises OSError or
    UnicodeError when the file cannot be read."""
    if rel == _PLACES_YAML:
        return [str(row.get('notes') or '').strip()
                for row in read_places_registry(path.parents[1])[0]]
    text = read_text_exact(path)
    if rel.startswith('notes/'):
        return [text]
    if rel.startswith('places/'):
        return [place_page_search_text(text)]
    if rel.startswith('events/'):
        event = read_event(path)
        return [f'{event.title}\n\n{event.body}']
    return [read_record(path)['body']]


def _names_now(meta: dict) -> set[str]:
    """Every name a person's record holds that is not restricted."""
    aliases = meta.get('aliases')
    names = [meta.get('name'), *(aliases if isinstance(aliases, list) else [])]
    names += [value for _field, value, _marker in person_other_name_entries(meta)]
    return {same_name_key(alias_key_text(n)) for n in names if n} - person_restricted_names(meta)


def _claim_ids(rec: dict, *, restricted: bool) -> set[str]:
    """The IDs of a source record's claims that are (or are not) restricted."""
    return {normalize_id(str(claim.get('id') or '')) for claim in rec['claims']
            if isinstance(claim, dict) and place_marker_withholds(claim.get('restricted')) == restricted}


def _drafts(rec: dict) -> set[str]:
    """The IDs of a source record's claims that are drafts (`suggested`)."""
    return {normalize_id(str(claim.get('id') or '')) for claim in rec['claims']
            if isinstance(claim, dict) and claim_status(claim) == 'suggested'}


def privacy_start(conn) -> dict:
    """What `privacy_changes` cannot ask the builder later, read from the
    index as a shared build begins, before the owner's edits can update it.
    The index holds every record's prose, so no file is opened. That prose is
    copied to a table of this connection's own, which sqlite keeps in a
    temporary file: an archive of 100,000 records takes no memory for it. So
    `conn` has to stay open until the last look, also when the build itself
    goes on with another connection.

    {'prose': what gives the prose of a file, 'events': {file: id}, 'claims':
    {source id: its claims' ids}, 'drafts': the ids of the claims that are
    drafts, 'names': {person id: the names on the record}} and, kept while
    the build runs, 'versions' {file: its text
    each time the build or a look read it after a save}, 'saved' {file: the
    save last looked at} and 'look_at', when to look next."""
    conn.execute('DROP TABLE IF EXISTS temp.prose_at_start')
    conn.execute("CREATE TEMP TABLE prose_at_start AS "
                 "SELECT replace(path, '\\', '/') AS path, content FROM notes_fts")
    conn.execute('CREATE INDEX temp.prose_at_start_path ON prose_at_start(path)')

    def prose(rel: str) -> list[str]:
        return [text for (text,) in conn.execute(
            'SELECT content FROM temp.prose_at_start WHERE path = ?', (rel,))]
    claims: dict[str, set[str]] = {}
    drafts: set[str] = set()
    for cid, sid, status in conn.execute('SELECT id, source_id, status FROM claims'):
        claims.setdefault(sid, set()).add(normalize_id(str(cid)))
        if status == 'suggested':
            drafts.add(normalize_id(str(cid)))
    names: dict[str, set[str]] = {}
    for name, pid in conn.execute(
            # A name that also stands in `aliases:` is a 'stem' here.
            "SELECT alias, canonical_id FROM aliases WHERE kind IN ('stem', 'name', 'variant') "
            "AND canonical_id LIKE 'p-%'"):
        names.setdefault(pid, set()).add(same_name_key(name))
    return {'prose': prose,
            'events': {str(rel).replace('\\', '/'): eid
                       for rel, eid in conn.execute('SELECT path, id FROM events')},
            'claims': claims, 'drafts': drafts, 'names': names, 'versions': {}, 'saved': {},
            'look_at': time.monotonic() + LOOK_EVERY}


def keep_reads(archive_root: Path, began: dict, start: dict) -> contextvars.Token:
    """From here on, keep in `start` the text of every record file the build
    reads that was saved since it began (`_lib.TEXT_READ`; the caller resets
    it with the token this returns). A page can only show what was read, so a
    sentence he opens and fences again between two looks is not missed."""
    root = Path(archive_root)

    def told(path: Path, text: str) -> None:
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            return
        if _file_sig(str(path)) != began.get(rel):
            _keep_version(start, rel, text)
    return TEXT_READ.set(told)


def _keep_version(start: dict, rel: str, text: str) -> None:
    start['versions'].setdefault(rel, set()).add(text.replace('\r\n', '\n'))


def note_saves(archive_root: Path, began: dict, start: dict) -> None:
    """A short look between two pages, about once a minute, at the files
    saved since the shared build began.

    He adds a fact or a name, a page is built with it from the index, and
    then he restricts it. At the end the file reads as if it had always been
    private. So what each save showed in public is added to `start` while it
    is there to see. Only a file with a new save is opened. On a disk so slow
    that listing the folders takes seconds, the looks come further apart."""
    if time.monotonic() < start['look_at']:
        return
    looked = time.monotonic()
    root = Path(archive_root)
    for rel, sig in scan_inputs(root).items():
        if (sig in (began.get(rel), start['saved'].get(rel))
                or not (rel.endswith('.md') or rel == _PLACES_YAML)):
            continue
        start['saved'][rel] = sig
        try:
            _keep_version(start, rel, read_text_exact(root / rel))
            rec = (read_record(root / rel) if rel.startswith(('people/', 'sources/'))
                   else None)
        except (OSError, UnicodeError):
            continue    # half saved: the last look says so if it stays that way
        if rec is not None:
            rid = normalize_id(str(rec['meta'].get('id') or ''))
            if rel.startswith('sources/'):
                known = start['claims'].setdefault(rid, set())
                shown, drafts = _claim_ids(rec, restricted=False), _drafts(rec)
                start['drafts'] -= shown - drafts
                start['drafts'] |= (shown & drafts) - known
                known |= shown
            else:
                start['names'].setdefault(rid, set()).update(_names_now(rec['meta']))
    now = time.monotonic()
    start['look_at'] = now + max(LOOK_EVERY, 20 * (now - looked))


def privacy_changes(builder, began: dict, start: dict) -> list[str]:
    """The last look of a shared build, just before its pages count as the
    site: what the owner made private while it ran, one plain phrase for
    each, or [] when the site may go in place.

    A build of a large archive runs for an hour, and works from what it read
    at the start. If he marks Amy Tillman living at half past, the finished
    pages still name her. So the files are listed once more, and each whose
    size or time is not what it was in `began` (`scan_inputs` at the start)
    is opened and held against what this build decided from it: `living`,
    `restricted` (a record, claim, name or place), a merge, a private fence,
    a story no longer shared, a record that is gone. A file that did not
    change is never opened. A change that only makes something public, words
    that were never public, and every other edit are no reason to stop; the
    next build brings them in. When it cannot tell, the build stops.

    `start` is `privacy_start`'s answer."""
    root = Path(builder.archive_root)
    now = scan_inputs(root)
    changed = [rel for rel in sorted(set(began) | set(now)) if began.get(rel) != now.get(rel)]
    if not changed:
        return []
    # A record that left its place: the new file in the same top folder whose
    # name ends in its ID is where it went (a stub promoted, a merge renamed).
    came = [rel for rel in changed if rel not in began and rel.endswith('.md')]

    def where_now(rel: str, rid: str) -> str | None:
        if rel in now:
            return rel
        for other in came:
            if other.split('/', 1)[0] == rel.split('/', 1)[0] and _id_in_name(other, rid[0]) == rid:
                if rid[0] != 'p' or person_file_kind(root / other, {}) == 'profile':
                    return other
        return None

    def by_file(rows: dict) -> dict[str, str]:
        return {str(row['path']).replace('\\', '/'): rid for rid, row in rows.items() if row['path']}
    people, sources = by_file(builder.person_meta), by_file(builder.source_meta)
    stories = {view['rel']: view['title'] for view in (builder._stories_cache or {}).values()}
    found: list[str] = []
    for rel in changed:
        rid = people.get(rel) or sources.get(rel) or start['events'].get(rel) or _id_in_name(rel, 'l')
        at = where_now(rel, rid or ' ')
        path = root / at if at else None
        # `prose`: does a shared page print this file's words, so that a new
        # private fence in it matters?
        if rel in people:
            who = f"{builder.person_meta[rid]['name'] or 'A person'} ({fmt_id_display(rid)})"
            why, prose = _person_now_private(builder, rid, path, start), rid in builder.person_pages
        elif rel in sources:
            who = f'"{builder.source_meta[rid]["title"]}" ({fmt_id_display(rid)})'
            prose = rid in builder.source_pages
            why = _source_now_private(builder, rid, path, start) if prose else None
        elif rel in start['events']:
            prose = rid in builder.event_views
            who = f'"{builder.event_views[rid].title}" ({fmt_id_display(rid)})' if prose else rel
            why = _event_now_private(builder, rid, path) if prose else None
        elif rel.startswith(_NARRATIVES):
            prose = rel in stories
            who = f'the story "{stories[rel]}" ({rel})' if prose else rel
            why = _story_now_private(path) if prose else None
        elif rel == _PLACES_YAML:
            places, why = _places_now_private(builder, root)
            who, prose = rel, True
            found += places
        else:
            who, prose = rel, rid in builder.place_pages or rel.startswith(_NOTES_SHOWN)
            why = 'was taken away' if prose and path is None and rid else None
        if prose and not why and path is not None:
            why = _newly_fenced(rel, path, start)
        if why:
            found.append(f'{who} {why}')
    if site_own_pages.REGISTRY_REL in changed:
        found += site_own_pages.now_private(builder)
    return found


_UNREADABLE = 'can no longer be read'
_NOT_UTF8 = f'{_UNREADABLE} (open it and save it again as UTF-8 text)'


def _newly_fenced(rel: str, path: Path, start: dict) -> str | None:
    """Has the owner put words that were public into a private fence?

    The file as it is now is held against its prose when the build began, and
    against each version the build or a look read since (`_went_private`). A
    new fence in a part of the file the index does not keep (the block of
    fields at the top, a place page's facts) cannot be told apart from one
    round public words, and stops the build."""
    try:
        whole = _split_private([read_text_exact(path)])
        prose = _split_private(_indexed_prose(rel, path))
    except UnicodeError:
        return _NOT_UTF8
    except OSError:
        return _UNREADABLE
    began = _split_private(start['prose'](rel))
    if (whole[0] - prose[0] - began[0] or _went_private(began, prose)
            or any(_went_private(_split_private([text]), whole)
                   for text in start['versions'].get(rel, ()))):
        return 'has words that may have been moved into a private part'
    return None


def _person_now_private(builder, pid: str, path: Path | None, start: dict) -> str | None:
    """What the person's record says now that keeps more home than the build
    did, in plain words, or None. No record at all counts as living."""
    was = builder.person_meta[pid]
    hidden = builder._person_is_redacted(was)
    if path is None:
        return None if hidden else 'has no record any more'
    marker, trouble = read_restriction_marker(path)
    if trouble:
        return None if pid in builder.restricted_persons else 'has a record that can no longer be read'
    if place_marker_withholds(marker) and pid not in builder.restricted_persons:
        return 'is now marked restricted'
    meta = read_record(path)['meta']
    if (merge_pointer(meta.get('status'), meta.get('merged_into'))
            != merge_pointer(was['status'], was['merged_into'])):
        return 'was merged, or taken out of a merge'
    living = str(meta.get('living', 'unknown')).lower()
    # A merged record's `living: true` also hides the person it became.
    if (living != 'false' and not hidden) or (living == 'true' != was['living'] and was['merged_into']):
        return 'is now marked living' if living == 'true' else 'is no longer marked `living: false`'
    private = builder.restricted_names.get(pid, set())
    new = person_restricted_names(meta) - private
    if new:
        # One that was never on the record is no reason to stop, unless a
        # public name went (it is that name, or may be it spelled anew) or a
        # link somewhere shows it.
        public = start['names'].get(pid, set()) - private
        if public - _names_now(meta) or _shown_by_a_link(builder.conn, new):
            return 'has a name that is now restricted'
    return None


def _shown_by_a_link(conn, names: set[str]) -> bool:
    """Do the words of any `[[…|link]]` read as one of `names`? The site
    prints those words, and no longer once the name is restricted."""
    for (text,) in conn.execute("SELECT content FROM notes_fts WHERE content LIKE '%[[%'"):
        for link in _LINK.findall(text):
            if any(same_name_key(part) in names for part in link.split('|')):
                return True
    return False


def _source_now_private(builder, sid: str, path: Path | None, start: dict) -> str | None:
    """As `_person_now_private`, for a source this build shows."""
    if sid not in builder.source_pages:
        return None
    if path is None:
        return 'has no record any more'
    marker, trouble = read_restriction_marker(path)
    rec = None if trouble else read_record(path)
    if rec is None or rec['parse_errors']:
        return 'can no longer be read'
    meta = rec['meta']
    if place_marker_withholds(marker) or str(meta.get('source_type')).strip().lower() == 'dna':
        return 'is now restricted'
    if publication_marker(meta) is False:
        return 'is now marked not for publication'
    if (builder.recordings.get(sid) or {}).get('public') and not recording_ok_marked(meta):
        return 'has a recording that may no longer be shared'
    # A restricted claim that was never public is no reason to stop, unless a
    # public claim went (it may be that one, given a new ID). No shared page
    # shows a draft; one accepted meanwhile may be on a page.
    drafts = start['drafts'] & _drafts(rec)
    new = _claim_ids(rec, restricted=True) - builder.restricted_claims - drafts
    public = start['claims'].get(sid, set()) - drafts
    if new & public:
        return f'has a fact that is now restricted ({", ".join(sorted(new & public))})'
    if new and public - _claim_ids(rec, restricted=False) - builder.restricted_claims:
        return 'has a restricted fact that may stand for one taken out'
    return None


def _event_now_private(builder, eid: str, path: Path | None) -> str | None:
    """As `_person_now_private`, for an event this build shows, by the
    reader that decides every event (`_lib.public_events`)."""
    if path is None:
        return 'has no record any more'
    if eid in public_events([read_event(path)], builder.event_privacy_rules()):
        return None
    return 'may no longer be shown'


def _story_now_private(path: Path | None) -> str | None:
    """As `_person_now_private`, for a story this build shows."""
    if path is None:
        return 'was taken away'
    story = read_narrative(path)
    if story['share'] is not True or narrative_is_restricted(story):
        return 'is no longer shared'
    return None


def _places_now_private(builder, root: Path) -> tuple[list[str], str | None]:
    """(the places this build shows that the registry now restricts, itself or
    through a place above, or no longer lists; why the registry cannot be
    read, or None). An editor may have saved it in Windows' own encoding."""
    try:
        rows, trouble = read_places_registry(root)
    except UnicodeError:
        return [], _NOT_UTF8
    if trouble:
        return [], f'{_UNREADABLE} (`fha lint` says why)'
    places = {normalize_id(str(row.get('id'))): row for row in rows}
    found = []
    for lid in sorted(builder.place_pages):
        who = f'{builder.place_names.get(lid) or "a place"} ({fmt_id_display(lid)})'
        if lid not in places:
            found.append(f'{who} is no longer in places/places.yaml')
            continue
        up, seen = lid, set()
        while up in places and up not in seen:
            seen.add(up)
            if place_marker_withholds(places[up].get('restricted')):
                found.append(f'{who} is now restricted')
                break
            up = normalize_id(str(places[up].get('within') or ''))
    return found, None


def index_waits(archive_root: Path) -> bool:
    """Must `fha index` run before the next build? As `index_is_stale`, but
    asked while this build still holds the index open: an index updated
    meanwhile is then in SQLite's `-wal` file beside it, and the index file
    itself keeps its old time until the last reader closes."""
    db_path = archive_root / '.cache' / 'index.sqlite'
    snapshot = record_freshness_snapshot(archive_root)
    updated = max(db_mtime(db_path) or 0, db_mtime(db_path.with_name('index.sqlite-wal')) or 0)
    return snapshot.newest > updated or record_manifest_is_stale(archive_root, snapshot.manifest)


def privacy_stop_message(found: list[str], out_dir: Path, where: str, *,
                         in_place: bool, index_first: bool) -> str:
    """What the owner reads when the last look stops a shared build: what
    changed, how the site he has now stands, and what to run. `where` is
    `out_dir` as he knows it; `index_first` is `index_waits`' answer."""
    listed = '; '.join(found[:10]) + (f'; and {len(found) - 10} more' if len(found) > 10 else '')
    if in_place:
        stands = (f'Some pages in {where} were already rewritten, so that folder is marked as not '
                  'ready to share until the next build finishes.')
    elif out_dir.is_dir():
        stands = f'The new site was not put in place, and the site already in {where} was left as it was.'
    else:
        stands = 'The new site was not put in place.'
    again = 'Run `fha index`, then the same command again' if index_first else 'Run the same command again'
    return ('ERROR: Your records changed while the shared site was being built, and the pages may show '
            f'something you now keep private, merged or took out: {listed}. {stands} {again}: it builds the '
            'site as things stand now.')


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


def records_moved(archive_root: Path, inputs: dict) -> bool:
    """Was a record saved since `inputs` was listed, or since the index read
    it (a save whose index update has not finished)? Each file's time is
    held against the one the index kept for it, never against the index's
    own: a record dated in the future by a wrong clock would otherwise look
    newer than every index."""
    return scan_inputs(archive_root) != inputs or record_manifest_is_stale(archive_root)


def build_mode(linked: bool, workbench: bool) -> str:
    return 'workbench' if workbench else ('linked' if linked else 'standalone')


def record_reach(builder) -> dict:
    """What each record touches, kept so the next build can see what a
    record touched BEFORE it was edited: {'sources': {sid: [people,
    places]}, 'records': {archive-relative path: id}, 'attached':
    {archive-relative path: sid}, 'generated': [paths of generated person
    views, which the site never reads], 'copies':
    {sid: its copy group's key} (`copy_of:`)}. A source's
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
    # A name the record leaves open is shown or not by everyone it can mean.
    for sid, _cid, pid, _role in open_name_people(conn):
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
    steps = {sid: [other or '' for other in builder.source_step_ids(sid)]
             for sid in builder.source_pages if builder.source_step_ids(sid) != (None, None)}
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
    found: dict[str, tuple[set, set, set]] = {}

    def event(eid) -> tuple[set, set, set]:
        return found.setdefault(normalize_id(str(eid)), (set(), set(), set()))
    for eid, view in builder.event_views.items():
        e = event(eid)
        e[0].update(str(p) for p in view.people or ())
        e[1].update(normalize_id(str(s)) for s in view.sources or ())
        if view.place:
            e[2].add(view.place)
    for eid, pid in conn.execute('SELECT event_id, person_id FROM event_people'):
        event(eid)[0].add(pid)
    for eid, sid in conn.execute('SELECT event_id, source_id FROM event_sources'):
        event(eid)[1].add(normalize_id(str(sid)))
    for eid, lid in conn.execute('SELECT id, place_id FROM events WHERE place_id IS NOT NULL'):
        event(eid)[2].add(lid)
    events = {eid: [sorted(a), sorted(b), sorted(c)] for eid, (a, b, c) in found.items()}
    # Which record pages link each record in their prose ([[p-…]]).
    pages_of = _pages_showing_words(builder, records)
    cited: dict[str, set[str]] = {}

    def cite(token, units: set[str]) -> None:
        """Kept under the id typed and the record it opens now: a merged
        person's or record's other half, a fact's record."""
        rid = normalize_id(str(token))
        now = {'p': builder._merge_survivor, 's': builder._kept_source,
               'c': builder._claim_source}.get(rid[:1])
        for one in {rid, normalize_id(str(now(rid) or '')) if now else rid} - {''}:
            if units and one[:1] != 'c':
                cited.setdefault(one, set()).update(units)
    # Nearly every row is wanted: read in order, not through a lookup.
    for token, rel in conn.execute('SELECT DISTINCT token, path FROM citations NOT INDEXED'):
        cite(token, pages_of(rel))
    for lid, tokens, _asked in _links_in_place_notes(builder):
        for token in tokens:
            cite(token, {f'l:{lid}'})
    for pages, tokens, _asked in _links_in_questions(builder):
        for token in tokens:
            cite(token, pages)
    return {'sources': sources, 'steps': steps, 'records': records, 'attached': attached,
            'generated': sorted(generated), 'events': events,
            'cited_by': {rid: sorted(keys) for rid, keys in cited.items()},
            'copies': dict(sorted(builder._source_copy_map().items()))}


def _pages_showing_words(builder, records: dict[str, str]):
    """For a file of the archive (its path in the index), the record pages
    that show its words: its own record's page, and for a record with a link
    in the words of a fact, the pages of that fact's people and places too.
    `records` is `record_reach`'s: {path: record id}. An open question's
    words are followed one question at a time (`_links_in_questions`)."""
    facts: dict[str, set[str]] = {}
    for sid, pid, lid in builder.conn.execute(
            'SELECT c.source_id, cp.person_id, c.place_id FROM claims c '
            "LEFT JOIN claim_persons cp ON cp.claim_id = c.id WHERE c.value LIKE '%[%'"):
        units = facts.setdefault(normalize_id(str(sid)), set())
        if pid:
            units.update(f'p:{one}' for one in _both_ids(builder, pid))
        units.update(f'l:{one}' for one in _with_larger_places(builder, lid))

    def pages(rel) -> set[str]:
        rel = str(rel or '').replace('\\', '/')
        rid = records.get(rel) or (_id_in_name(rel, 'l') if rel.startswith('places/') else None)
        units = {f'{rid[:1].lower()}:{rid}'} if rid else set()
        return units | facts.get(rid, set())
    return pages


def _links_in_place_notes(builder):
    """(place id, the records its notes in places.yaml link, the names they
    link by) for each place. The index keeps no links for that file."""
    for lid, row in builder.place_meta.items():
        notes = str(row['notes'] or '')
        if '[' in notes:
            asked: set[str] = set()
            rows = citation_rows(notes.splitlines(), NotingNames(builder.alias_map, asked))
            yield lid, {normalize_id(str(token)) for token, _kind, _line in rows}, asked


def _links_in_questions(builder):
    """(the pages that show it, the records it links, the names it links by)
    for each open question people's pages show. One question at a time: one
    file can hold thousands, and a person linked in one of them is on the
    pages of the people that one names, not of everybody in the file."""
    shown: dict[int, tuple[dict, set[str]]] = {}
    for pid, infos in builder.questions_on_pages().items():
        for info in infos:
            shown.setdefault(id(info), (info, set()))[1].add(f'p:{pid}')
    for info, pages in shown.values():
        asked: set[str] = set()
        rows = citation_rows(info['block'].splitlines(), NotingNames(builder.alias_map, asked))
        yield pages, {normalize_id(str(token)) for token, _kind, _line in rows}, asked


def _with_larger_places(builder, lid: str | None) -> list[str]:
    """A place and every larger place it is in, nearest first."""
    out: list[str] = []
    lid = normalize_id(str(lid)) if lid else None
    while lid and lid not in out:
        out.append(lid)
        row = builder.place_meta.get(lid)
        lid = normalize_id(str(row['within'])) if row is not None and row['within'] else None
    return out


def _pages_of_shared_names(builder, before: dict, now: dict, records: dict[str, str]) -> set[str]:
    """The pages a name reaches when a second record takes it, or gives it
    up (`before` and `now`: `site_decisions`' 'alias', {id: [[name, kind]]}).
    `[[Edwin Pryor]]` links a record only while one record has the name, so
    this gives every page whose words link by such a name, whoever they
    meant, and the holders' own pages, which list the stories naming them."""
    def holders(aliases: dict) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for rid, names in aliases.items():
            for name, _kind in names:
                out.setdefault(name, set()).add(rid)
        return out
    old, new = holders(before), holders(now)
    names = {name for name in set(old) | set(new)
             if old.get(name) != new.get(name)
             and max(len(old.get(name, ())), len(new.get(name, ()))) > 1}
    if not names:
        return set()
    out = {f'{rid[:1].lower()}:{normalize_id(rid)}'
           for name in names for rid in old.get(name, set()) | new.get(name, set())}
    pages_of = _pages_showing_words(builder, records)
    for name, rel in builder.conn.execute('SELECT name, path FROM names_in_links'):
        if name in names:
            out |= pages_of(rel)
    out |= {f'l:{lid}' for lid, _tokens, asked in _links_in_place_notes(builder)
            if names & asked}
    for pages, _tokens, asked in _links_in_questions(builder):
        if names & asked:
            out |= pages
    return out


@dataclass
class Plan:
    """The pages a `--changed` build rebuilds, and the last build's record
    of every other page."""
    rebuild: set[str]
    units: dict[str, dict]
    static_files: list[str]
    changed_files: list[str] = field(default_factory=list)
    # (record ID or path, reason) this build leaves for the next full one.
    deferred: list[tuple[str, str]] = field(default_factory=list)
    # A build carrying on from a stopped one (`site_journal`): a full build
    # whose finished pages are read back from the journal, written into the
    # staging folder.
    resume: bool = False
    # The photo pages and galleries (`site_shared`): every one is written
    # again when a privacy change or a change to every page waits, or a file
    # changed that the build cannot place; `shared` is the last build's
    # fingerprints, `menu` its menu, `outside_changed` the pages (record,
    # photo or gallery) that read an outside file that changed, came or went.
    all_shared: bool = True
    shared: dict = field(default_factory=dict)
    menu: dict | None = None
    outside_changed: set[str] = field(default_factory=set)
    # Record pages the last build could not build but kept the last good
    # files of ({key: files}): not in `units`, so built again; their files
    # are kept again if they fail again (`_remove_stale_files`).
    kept: dict = field(default_factory=dict)
    # The last build's photo and gallery pages (`after:photo`,
    # `after:gallery`), kept by a build whose photo catalog is out of date
    # (`site._SiteBuilder._hold_photo_section`).
    photo_decisions: dict = field(default_factory=dict)
    # A page a photo page or gallery is made for or links (a person, place,
    # event or source page, a story) came, went, or changed its name or what
    # it shows (`_SHOWN_ON_PHOTO_PAGES`, a link alias, a story file): a
    # photo section is then never kept as it was.
    photo_links_changed: bool = False
    # The catch-up after a build that could not read the photo catalog
    # (`photos_back`): the record pages built without it that the catalog
    # now changes, put back with their photos; None when no page waits for
    # one, or the catalog cannot be read now (then as before: the build
    # notes a changed catalog for the next full build).
    photos_back: set[str] | None = None
    # Every record page of the last build was built without the catalog, so
    # none can show or link anything the catalog decides (`after_changes`).
    catalog_free: bool = False
    # The preview: a privacy decision changed, its pages rebuilt at once
    # rather than noted (`_preview_privacy_seeds`). A shared page that went
    # meanwhile is then noted, as when a privacy change waits.
    privacy_changed: bool = False
    # The workbench, whose photo catalog went out of date since the last
    # build: the pages that show anything from it, built again without it
    # as a full build would (`photos_gone`); None otherwise.
    photos_gone: set[str] | None = None
    # A new photo scan was compared with the last build's, photo by photo,
    # and the pages that use a changed photo are in `rebuild`
    # (`_pages_with_changed_photos`).
    photos_compared: bool = False
    # The records whose facts can read differently now
    # (`_records_reading_differently`).
    facts_moved: frozenset[str] = frozenset()
    # Every record page the site has once this build is done.
    expected: set[str] = field(default_factory=set)
    # `fha site page` (`site_page.Asked`): build only `rebuild` and the new
    # pages it links, and none of the shared pages.
    only: object = None
    # Every page out of date before `fha site page` cut `rebuild` down; None
    # when `rebuild` is all of them.
    waiting: frozenset[str] | None = None
    # What an update of the tools changed since the last build; None when the
    # last build was made by these tools.
    update: site_updates.Changed | None = None

    def previous_unit(self, key: str) -> dict:
        return self.units[key]


def plan_changed_build(builder, manifest: dict | None, inputs: dict, *,
                       mode: str, tools: str, decisions: dict,
                       out_dir: Path, archive_root: Path, resume: bool = False,
                       photos_state: tuple | None = None) -> Plan | str:
    """The `--changed` plan, or the plain reason a full build is needed.

    `resume`: the plan of a build carrying on from a stopped one
    (`site_journal`), whose staging folder was still being written, so it
    has no folder listing to check, and no pending-rebuild log of its own.
    `photos_state`: the photo catalog's size and time and contents now
    (`photo_catalog_state`, the pair the build's journal keeps), worked out
    here when not given."""
    if manifest is None:
        return 'there is no record of the last build of this folder'
    if manifest.get('version') != MANIFEST_VERSION:
        return 'the last build was made by an older version of the tools'
    if manifest.get('mode') != mode:
        return f"the last build of this folder was a {manifest.get('mode')} build"
    update = site_updates.Changed(())
    if manifest.get('tools') != tools:
        # An update names the pages it changes; without that, every page.
        found = None if resume else site_updates.pages_changed_since(manifest.get('tools'), tools)
        if found is None:
            return 'the tools have changed since the last build'
        update = found
    if not resume:
        touched = site_touched.read(archive_root, out_dir)
        if touched is None or _changed_by_others(manifest.get('outputs') or {}, out_dir, touched):
            return 'the site folder is not as the last build left it'
        log_header, _waiting = pending_rebuild_read(
            pending_rebuild_path(archive_root, log_target(out_dir)))
        if log_header.get(PENDING_REBUILD_DAMAGED):
            return 'the list of pages waiting for a full build could not be read'
    old = manifest.get('decisions') or {}

    def changed_in(category: str) -> set[str]:
        before, now = old.get(category) or {}, decisions.get(category) or {}
        return {k for k in set(before) | set(now) if before.get(k) != now.get(k)}

    workbench = mode == 'workbench'
    if workbench and changed_in('row:year'):
        return 'a new year has begun since the last build'
    units = manifest.get('units') or {}
    deferred: list[tuple[str, str]] = []
    people: set[str] = set()
    sources: set[str] = set()
    places: set[str] = set()
    events: set[str] = set()
    extra: set[str] = set()          # unit keys to rebuild as they are
    all_people = False

    # Privacy (SPEC §21): never decided here, only noted. The pages these
    # records touch keep their old wording until the next full build; until
    # then the shared folder carries a file saying it is not ready to share
    # (`not_ready_file`), and `fha lint` says so too. A page that must go
    # (a person or record newly withheld) is gone at once, below.
    private = set()
    for category in decisions:
        if category.startswith('privacy:'):
            private |= changed_in(category)
    # The owner's preview withholds nothing but says on its pages what the
    # family site holds back (a restricted place's "Not on the shared
    # site", a person marked living): a privacy decision changes its words,
    # never which pages exist. Those pages are rebuilt now, as for a changed
    # record (`_preview_privacy_seeds`); only a decision about no record
    # page it can place waits for `fha site --linked --full`.
    privacy_extra: set[str] = set()
    private_seen = bool(private)
    if mode != 'standalone':
        private = _preview_privacy_seeds(builder, private, people, sources, privacy_extra)
    deferred += [(rid, PENDING_REBUILD_PRIVACY) for rid in sorted(private)]
    # The last build could not read the photo catalog for some pages and this
    # one can: those pages it changes are rebuilt (`photos_back`).
    back = None if resume else photos_back(builder, units)
    catalog_free = back is not None and all('no_catalog' in rec for rec in units.values())
    if photos_state is None:
        photos_state = photo_catalog_state(archive_root, manifest)
    photos_sig, photos_digest = photos_state
    said, says = manifest.get('photo_facts'), builder.photo_facts
    compared = bool(not resume and builder.photos_conn is not None and said and says)
    if manifest.get('photos') != photos_sig:
        # Face tags and "share this photo" marks live in the photo catalog,
        # and a strip on any page may show a photo: every page, noted. A
        # rescan that found nothing new changes the file's time only. When
        # no page of the last build read the catalog, the catch-up above
        # rebuilds every page it changes, checking their pictures against
        # its tags: nothing waits.
        # Otherwise the scan is compared photo by photo, and the pages that
        # use a photo that changed are built now, below.
        if ((photos_digest is None or manifest.get('photos_digest') != photos_digest)
                and not catalog_free and not compared):
            deferred.append(('*', PENDING_REBUILD_PRIVACY))
    gone = photos_gone(builder, units) if workbench else None

    # Files outside the records a page read, copied or looked for: rebuild
    # exactly the pages that used one that changed, came or went.
    changed_outside = {path for path, sig in (manifest.get('external') or {}).items()
                       if _file_sig(path) != sig}
    changed_walks = {ref for ref, found in (manifest.get('photo_names') or {}).items()
                     if builder._photo_name_walk(ref) != found}
    # Recordings left off for want of ffmpeg count as changed once it is
    # installed: the build told the owner to install it and run again.
    left_off = [rec for rec in units.values() if rec.get('recordings')]
    if left_off and builder._ffmpeg_path():
        changed_outside.update(path for rec in left_off for path in rec.get('reads') or ()
                               if Path(path).suffix.lower() in RECORDING_SUFFIXES)
    if changed_outside or changed_walks:
        for key, rec in units.items():
            if (changed_outside.intersection(rec.get('reads') or ())
                    or changed_walks.intersection(rec.get('walks') or ())):
                extra.add(key)
    if not resume and touched:
        # A quick build that stopped, or `fha site page`, changed these files
        # after the build this plans from: their pages are built again.
        extra |= {key for key, rec in units.items() if touched.intersection(rec.get('files') or ())}
    outside_changed = set(extra)
    # A photo he put on the list of a set-aside folder, or of somebody whose
    # record there says now that they are living, leaves every page at once,
    # whatever the page read (`site_decisions`, 'privacy:held_photos').
    if changed_in('privacy:held_photos'):
        extra |= {key for key, rec in units.items()
                  if rec.get('reads') or rec.get('seen') or rec.get('walks')}

    # Pages that appear or go, and records whose own facts changed: rebuilt,
    # with every page that shows them, so no page links to one that is gone
    # or names a record the old way.
    for category, into in (('page:person', people), ('row:person', people),
                           ('row:person_variant', people),
                           ('page:source', sources), ('row:source', sources),
                           ('page:place', places), ('row:place', places),
                           ('row:place_name', places), ('row:place_history', places),
                           # What a private address takes out of a public
                           # place's trail: a new name for the private one
                           # changes it, with nothing changed on the public one.
                           ('row:place_words', places),
                           ('page:event', events), ('row:event', events)):
        into |= changed_in(category)
    # A registry change that makes a claim's place a different town (a
    # newly registered town, a new alt name) changes the place boxes on the
    # page of everyone named on that claim, whatever the claim's own place
    # id: those pages are rebuilt as they are. (A build record from before
    # it kept towns compares nothing.)
    moved = [key.split('|', 1) for key in changed_in('row:town')
             if key in (decisions.get('row:town') or {})] if 'row:town' in old else []
    if moved:
        for lid, text in moved:
            for (pid,) in builder.conn.execute(
                    "SELECT DISTINCT cp.person_id FROM claims c "
                    "JOIN claim_persons cp ON cp.claim_id = c.id "
                    "WHERE COALESCE(c.place_id, '') = ? AND COALESCE(c.place_text, '') = ?",
                    (lid, text)):
                extra.update(f'p:{one}' for one in _both_ids(builder, pid))
    # A place whose name, alternate names, hierarchy, `within:` or history
    # changed can read differently beside the other records of a fact, even
    # a record that only writes the place in words: the pages of everyone
    # on a vital claim whose place reads differently now, and of every
    # record of the same vital of theirs, are rebuilt as they are. Where
    # another record leads the fact now, the family's charts and lists show
    # its date too, so the person counts as changed.
    people |= changed_in('row:vital_lead')
    read_differently = _place_reading_pages(builder, changed_in('row:place_read'))
    extra |= read_differently
    if places or moved:
        # A place read as another town, or as no home at all, also starts or
        # ends a stay on the page of every other place those people lived.
        extra |= _pages_with_people_of(builder, _people_at(
            builder, places | changed_in('row:within'), {tuple(key) for key in moved}))
    renamed = changed_in('alias')
    for rid in renamed:
        {'p': people, 's': sources, 'l': places, 'e': events}.get(rid[:1].lower(), set()).add(rid)
    # A clipping that joins or leaves the newspaper list is on the page of
    # everyone it is about, as a changed record's are.
    sources |= changed_in('row:newspapers')
    # A story is on the page of everyone and every place it mentions, before
    # the edit and after it (every event page is rebuilt anyway).
    stories = [old.get('row:story') or {}, decisions.get('row:story') or {}]
    for slug in changed_in('row:story'):
        for told in stories:
            if slug in told:
                extra |= {f'p:{pid}' for pid in told[slug]['people']}
                extra |= {f'l:{lid}' for lid in told[slug]['places']}

    # A family tie reaches the two people it joins and their family, like an
    # edit of both, so adding one person rebuilds the pages that show them
    # and not everybody's. What a tie can change far from it is compared for
    # itself: each person's family-tree number and family names (below), and
    # how each "who shares records" chart says its people are related
    # (`swarm_ties`). Another home person renumbers the whole tree. No
    # record page says how anyone is related to the home person; the
    # relationship page, which does when asked, is always rebuilt.
    tied = changed_in('kin:edge')
    people |= tied
    if changed_in('kin:anchor'):
        all_people = True

    # A family guess names two people (the workbench only,
    # `_SiteBuilder.workbench_decisions`); a page shows its family name's own
    # page above its title, and a place page groups its people by it.
    guesses = [old.get('row:guess') or {}, decisions.get('row:guess') or {}]
    for pid in changed_in('row:guess'):
        people.update(other for ties in guesses for _group, other in ties.get(pid, ()))
    extra |= {f'p:{one}' for pid in changed_in('row:search_log') | changed_in('row:family_number')
              for one in _both_ids(builder, pid)}
    extra |= _pages_with_people_of(builder, changed_in('row:surname_groups'))
    extra |= {f'p:{pid}' for pid in builder.charts_parted(old.get('row:life') or {},
                                                          changed_in('row:life'))}
    # A place moved out of a larger one: that one's page, and every place
    # above it then, no longer counts its people and records.
    was_in = old.get('row:within') or {}
    for lid in changed_in('row:within'):
        above: list[str] = []
        while lid in was_in and was_in[lid] not in above:
            lid = was_in[lid]
            above.append(lid)
        extra.update(f'l:{up}' for up in above)

    old_inputs = manifest.get('inputs') or {}
    changed = sorted(rel for rel in set(inputs) | set(old_inputs)
                     if inputs.get(rel) != old_inputs.get(rel))
    old_reach = manifest.get('reach') or {}
    new_reach = record_reach(builder)
    records = {**old_reach.get('records', {}), **new_reach['records']}
    attached = {**old_reach.get('attached', {}), **new_reach['attached']}
    own_files = set(old.get('page:own') or ()) | set(decisions.get('page:own') or ())
    generated = set(old_reach.get('generated', ())) | set(new_reach['generated'])
    extra |= _pages_of_shared_names(builder, old.get('alias') or {}, decisions.get('alias') or {},
                                    new_reach['records'])
    # A record that names its people or places by name: a second holder of
    # the name, or one gone, changes whom it is about, not its own file.
    sources |= {sid for sid in set(old_reach.get('sources') or {}) | set(new_reach['sources'])
                if (old_reach.get('sources') or {}).get(sid) != new_reach['sources'].get(sid)}
    # The open questions. One that says a birth or death may be another
    # person's takes its year off the relatives' pages too, so that person
    # counts as changed; any other can show only on the pages of the people
    # it names (`_SiteBuilder._question_decisions`).
    if 'row:identity' in old:
        people |= changed_in('row:identity')
        extra |= {f'p:{pid}' for pid in changed_in('row:identity_words') | changed_in('row:question')}
    else:
        # A build record from before it kept them: everyone the changed
        # files' questions name, then and now.
        for rel in changed:
            people.update((old_reach.get('questions') or {}).get(rel) or ())
            people.update(builder.people_in_questions(rel))
    for rel in changed:
        rid = records.get(rel)
        old_rid = (old_reach.get('records') or {}).get(rel)
        if rid or old_rid:
            for one in {rid, old_rid} - {None}:
                (sources if one.lower().startswith('s-') else people).add(one)
            continue
        if rel in generated or rel == _HOME_NOTE:
            continue
        if rel in attached:
            sources.add(attached[rel])
            continue
        if rel in own_files:
            continue              # a page of the owner's own: copied by every build
        if rel.startswith('notes/'):
            # The stories and the research log ("searched on …" lines on
            # person pages) are compared by whom they name, above.
            # Every other note the site reads feeds a shared page only (the
            # discoveries, questions, surname pages), rebuilt every time; the
            # questions on people's pages are compared above.
            continue
        if rel == _PLACES_YAML or rel.startswith('events/'):
            continue              # read through the index: compared above
        if rel.startswith('places/'):
            lid = _id_in_name(rel, 'l')
            if lid:
                places.add(lid)
                continue
        if rel in _INPUT_FILES:
            # fha.yaml: site settings (what is shared, titles, the menu) can
            # reach every page and what may be shown.
            deferred.append(('*', PENDING_REBUILD_PRIVACY))
            continue
        deferred.append((rel, 'unknown'))

    # Ancestry tree numbers read from the source records (person pages link
    # a bare Ancestry person number to the tree a source names for it): read
    # back from the last build, and read again only from the sources that
    # changed. Whoever's number has another tree now has their page rebuilt.
    known = None
    old_trees = manifest.get('ancestry')
    if old_trees is not None:
        known = {sid: trees for sid, trees in old_trees.items() if sid not in sources}
        for sid in sorted(sources):
            trees = builder._ancestry_trees_of(sid) if sid in builder.source_meta else {}
            if trees:
                known[sid] = trees
        extra |= _pages_with_ancestry_numbers(builder, old_trees, known)

    rebuild = _expand(builder, people, sources, old_reach, new_reach,
                      places=places, events=events, guesses=guesses,
                      all_people=all_people, units=units)
    # A photo strip's pop-up names the people in each photo it shows and
    # the places it was taken (its `RELATED:` places and its record's), with
    # links: a person or place renamed, or whose page came or went, and a
    # changed photo record, reach every record page that showed such a
    # photo last build.
    named = (changed_in('row:person') | changed_in('page:person')
             | changed_in('row:person_variant') | {r for r in renamed if r[:2].lower() == 'p-'}
             | places | sources)
    if named:
        groups = _photo_groups_naming(builder, named)
        for key, rec in units.items():
            if key[:2] in ('s:', 'p:', 'l:', 'e:') and (
                    groups is None or groups.intersection(rec.get('seen') or ())):
                rebuild.add(key)
    if builder.photos_conn is not None:
        rebuild |= _pages_of_moved_photos(builder, units, old)
    if compared and said.get('digest') != says.get('digest'):
        rebuild |= _pages_with_changed_photos(builder, units, said['groups'], says['groups'])
    # A source page ends with its main person's records before and after it
    # in date order: a changed record's own neighbours, and every page that
    # steps to it, last build or now, are rebuilt with it (the main person
    # of each record decides its list, so a page can step to a record that
    # does not step back to it). The pages that might list it under "Related
    # sources" are not (that would be every record of a place or period):
    # they are noted for the next full build.
    steps = old_reach.get('steps') or {}
    # Who listed a record last build (each page's own list of related
    # records, kept in the build record): a page must not keep a link to a
    # record that is gone or that a shared build now withholds, so those
    # pages are rebuilt at once; for any other change the count or title
    # they show may be stale, which waits for the next full build.
    listed_by: dict[str, set[str]] = {}
    for key, rec in units.items():
        if key.startswith('s:'):
            for other in rec.get('related') or ():
                listed_by.setdefault(other, set()).add(key[2:])
    stepped_from: dict[str, set[str]] = {}
    for other, ids in steps.items():
        for target in ids:
            if target:
                stepped_from.setdefault(target, set()).add(other)
    for other in builder.source_pages:
        for target in builder.source_step_ids(other):
            if target:
                stepped_from.setdefault(target, set()).add(other)

    def restep(sid: str) -> None:
        for other in (*steps.get(sid, ()), *builder.source_step_ids(sid),
                      *sorted(stepped_from.get(sid, ()))):
            if other and other in builder.source_pages:
                rebuild.add(f's:{other}')
    # A record that comes into or leaves the records kept for the dead
    # while naming a living person (SPEC 21) keeps its own page but may
    # join or leave its neighbours' Earlier and Later: they are rebuilt.
    for sid in sorted(changed_in('privacy:naming_living')):
        restep(sid)
    for sid in sorted(sources):
        restep(sid)
        left = (sid not in builder.source_pages
                or (not builder.linked and sid in builder._sources_naming_living))
        for lister in sorted(set(listed_by.get(sid, ())) - {sid}):
            if lister not in builder.source_pages:
                continue
            if left or workbench:
                rebuild.add(f's:{lister}')
            elif f's:{lister}' not in rebuild:
                deferred.append((lister, 'related'))
        if workbench:
            # Nothing waits here: the pages that listed it (above) and the
            # ones that would list it now are built again.
            rebuild.update(f's:{other}' for other in builder.sources_that_would_list(sid))
        elif sid in builder.source_pages:
            deferred += [(other, 'related') for other in sorted(builder.sources_that_may_list(sid))
                         if f's:{other}' not in rebuild]
    # Prose that links a record by name or ID ([[p-…]]) shows its name, or
    # stops linking when its page goes.
    cited = {**(old_reach.get('cited_by') or {})}
    for rid, keys in new_reach['cited_by'].items():
        cited[rid] = sorted(set(cited.get(rid, ())) | set(keys))
    linking = {key for rid in people | sources | places | events for key in cited.get(rid, ())}
    rebuild |= linking
    # A person's page says of a record that does not name them whom it is
    # about, and keeps whom it named (`_about_others`).
    rebuild |= {key for key, rec in units.items() if people.intersection(rec.get('about') or ())}
    # A record's page leaves out a link to another site's page about someone
    # not shown here (`_shown_web_links`): built again when that changes.
    profiles = changed_in('row:private_profile')
    rebuild |= {key for key, rec in units.items() if profiles.intersection(rec.get('profiles') or ())}
    rebuild |= extra | privacy_extra | update.record_pages(builder)
    # A place's page lists the places inside it with their years and people,
    # so it is built again with any of them, and when what is inside it, or
    # which places its trail links, is not what it was.
    rebuild |= {f'l:{up}' for lid in places | {key[2:] for key in rebuild if key.startswith('l:')}
                for up in builder.places_around(lid)}
    rebuild |= {f'l:{lid}' for lid in changed_in('row:place_inside')}
    # A record page built while the photo catalog was out of date has no row
    # of photos (`site._SiteBuilder._hold_photo_section`): built again once
    # the catalog can be read.
    if builder.photos_conn is not None:
        rebuild |= {key for key, rec in units.items() if rec.get('photos_held')}
    rebuild |= (back or set()) | (gone or set())
    if tied:
        rebuild |= {key for key, rec in units.items()
                    if key not in rebuild and rec.get('swarm') and key[2:] in builder.person_pages
                    and builder.swarm_ties(key[2:], rec['swarm']) != rec.get('swarm_ties')}
    if workbench and deferred:
        # The other sites note these for the next full build. The workbench
        # has no command of its own to run for one, so it builds it now.
        return _WORKBENCH_FULL.get(deferred[0][1], 'a file changed that the build cannot place')
    expected = ({f's:{s}' for s in builder.source_pages} | {f'p:{p}' for p in builder.person_pages}
                | {f'l:{p}' for p in builder.place_pages} | {f'e:{e}' for e in builder.event_views})
    # A page that is new has no record to read back: it is built.
    rebuild = (rebuild & expected) | (expected - set(units))
    # The pages not rebuilt still show what they read last time (checked
    # unchanged above), so their files stay in this build's record. A file
    # that changed is left for the pages rebuilt from it to note afresh, so
    # the record holds its size and time now, not the old ones.
    builder.external_reads.update({path: sig for path, sig in (manifest.get('external') or {}).items()
                                   if path not in changed_outside})
    builder.photo_name_walks.update(manifest.get('photo_names') or {})
    if known is not None:
        builder.ancestry_by_source = known
    # Every photo page and gallery is written again when a privacy change,
    # or a change that reaches every page, waits (`site_shared`).
    # A privacy decision the preview rebuilt at once counts too: what a photo
    # page or gallery reads includes every privacy decision.
    privacy_changed = mode != 'standalone' and private_seen
    all_shared = privacy_changed or update.photos or any(entry == '*' or reason in (PENDING_REBUILD_PRIVACY, 'unknown')
                                        for entry, reason in deferred)
    return Plan(rebuild=rebuild, units=units, static_files=manifest.get('static') or [],
                changed_files=changed, deferred=deferred, all_shared=all_shared,
                shared=manifest.get('shared') or {},
                update=update if manifest.get('tools') != tools else None,
                menu=(manifest.get('decisions') or {}).get('after:menu'),
                outside_changed=outside_changed, kept=manifest.get('kept') or {},
                photo_decisions={cat: dict(old.get(cat) or {})
                                 for cat in ('after:photo', 'after:gallery')},
                photo_links_changed=(any(changed_in(cat) for cat in _SHOWN_ON_PHOTO_PAGES)
                                     or any(rel.startswith(_NARRATIVES) for rel in changed)),
                photos_back=None if back is None else back & expected,
                catalog_free=catalog_free, privacy_changed=privacy_changed, photos_gone=gone,
                photos_compared=compared,
                facts_moved=frozenset(
                    _records_reading_differently(builder, sources, places, changed_in('row:vital_lead'),
                                                 old_reach, new_reach)
                    # `linking`: its words link a changed record by its name.
                    | {key[2:] for key in read_differently | linking if key[0] == 's'}), expected=expected)


# Why the workbench builds every page where the other sites leave a note.
_WORKBENCH_FULL = {PENDING_REBUILD_PRIVACY: 'the settings changed, or the photo scan could not be compared with the last one'}


def workbench_needs_every_page(manifest: dict, after: dict, plan: Plan,
                               patched_menu: frozenset | set) -> bool:
    """After a quick build of the workbench: may a page it left as it was
    still show an old menu, or link or miss a photo page? Then every page is
    built. No other shared page needs asking: whoever links a family,
    surname, story or gallery page that came or went is rebuilt by the
    change that made it so (`plan_changed_build`). The same holds for the
    photo pages when the photo catalog went out of date or came back, and
    when a new scan was compared photo by photo."""
    old = manifest.get('decisions') or {}

    def moved(category: str) -> set:
        return set(old.get(category) or {}) ^ set(after.get(category) or {})
    return bool(moved('after:menu') - set(patched_menu)
                or (moved('after:photo') and plan.photos_back is None and plan.photos_gone is None
                    and not plan.photos_compared))


def _pages_with_people_of(builder, pids: set[str]) -> set[str]:
    """The people's own pages and the pages of every place their records
    name, with the larger places those are in."""
    out = {f'p:{pid}' for pid in pids}
    if not pids:
        return out
    for pid, lid in builder.conn.execute(
            'SELECT DISTINCT cp.person_id, c.place_id FROM claims c '
            'JOIN claim_persons cp ON cp.claim_id = c.id WHERE c.place_id IS NOT NULL'):
        about = bool(pids & _both_ids(builder, pid))
        while about and lid and f'l:{lid}' not in out:
            lid = normalize_id(str(lid))
            out.add(f'l:{lid}')
            lid = builder.place_meta[lid]['within'] if lid in builder.place_meta else None
    return out


def _pages_with_ancestry_numbers(builder, before: dict[str, dict], now: dict[str, dict]) -> set[str]:
    """The pages of the people whose own Ancestry number (`external_ids:`)
    links another tree now. `before` and `now` are what each record names
    ({source id: {person number: tree}}); of two records naming one number,
    the first by id decides (`_SiteBuilder._ancestry_url_trees`)."""
    def trees(by_source: dict[str, dict]) -> dict[str, str]:
        found: dict[str, str] = {}
        for sid in sorted(by_source):
            for number, tree in by_source[sid].items():
                found.setdefault(number, tree)
        return found
    was, is_now = trees(before), trees(now)
    moved = {n for n in set(was) | set(is_now) if was.get(n) != is_now.get(n)}
    if not moved:
        return set()
    return {f'p:{one}' for pid, value in builder.conn.execute(
                "SELECT person_id, ext_id FROM person_external WHERE LOWER(TRIM(system)) = 'ancestry'")
            if (parts := ancestry_id_parts(value)) and parts[1] in moved
            for one in _both_ids(builder, pid)}


def _both_ids(builder, pid: str) -> set[str]:
    """A person's id and, merged into another record, that one's: what the
    old id's facts and ties say is on both their pages."""
    return {pid, builder._merge_survivor(pid)}


def _with_merged(builder, pids: set[str]) -> set[str]:
    """`pids` and everyone merged into one of them, whose facts still name
    the old id and show on the survivor's page."""
    return pids | {pid for pid, row in builder.person_meta.items()
                   if row['merged_into'] and builder._merge_survivor(pid) in pids}


def _records_of(builder, pids: set[str]) -> set[str]:
    """Every record with a fact about one of `pids`, or that names them in
    its `people:` or as a speaker."""
    pids = _with_merged(builder, pids)
    out = {sid for pid in pids for sid in builder.speaker_sources.get(pid, ())}
    out |= {normalize_id(str(sid)) for sid, _cid, pid, _role in open_name_people(builder.conn)
            if pid in pids}
    marks = ','.join('?' * len(pids))
    for sql in ('SELECT DISTINCT c.source_id FROM claims c JOIN claim_persons cp '
                'ON cp.claim_id = c.id WHERE cp.person_id',
                'SELECT DISTINCT source_id FROM source_people WHERE person_id'):
        out.update(normalize_id(str(sid)) for (sid,) in builder.conn.execute(
            f'{sql} IN ({marks})', sorted(pids)))
    return out


def _people_at(builder, places: set[str], written: set[tuple[str, str]]) -> set[str]:
    """Everyone on a claim at one of `places` or a place inside one, or at
    one written as in `written` ((l-id, words) pairs)."""
    def inside(lid: str | None) -> bool:
        seen: set[str] = set()
        while lid and lid not in seen:
            if lid in places:
                return True
            seen.add(lid)
            row = builder.place_meta.get(lid)
            lid = normalize_id(str(row['within'])) if row is not None and row['within'] else None
        return False
    return {one for pid, lid, text in builder.conn.execute(
        "SELECT DISTINCT cp.person_id, COALESCE(c.place_id, ''), COALESCE(c.place_text, '') "
        'FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id')
        if (lid, text) in written or inside(normalize_id(str(lid)))
        for one in _both_ids(builder, pid)}


def _place_reading_pages(builder, keys: set[str]) -> set[str]:
    """The person and record pages on which a birth, marriage, death,
    baptism or burial at one of these places ("l-id|words", as
    `site_decisions` keys 'row:place_read') is held against another record
    of the same person's."""
    facts: set[tuple[str, str]] = set()
    for key in keys:
        lid, text = key.split('|', 1)
        facts.update((one, ctype) for pid, ctype in builder.conn.execute(
            "SELECT DISTINCT cp.person_id, c.type FROM claims c "
            "JOIN claim_persons cp ON cp.claim_id = c.id "
            "WHERE COALESCE(c.place_id, '') = ? AND COALESCE(c.place_text, '') = ? "
            "AND c.type IN ('birth', 'death', 'marriage', 'baptism', 'burial')", (lid, text))
            for one in _both_ids(builder, pid))
    out = {f'p:{pid}' for pid, _ctype in facts}
    if facts:
        out.update(f's:{normalize_id(str(sid))}' for sid, pid, ctype in builder.conn.execute(
            'SELECT DISTINCT c.source_id, cp.person_id, c.type FROM claims c '
            'JOIN claim_persons cp ON cp.claim_id = c.id '
            "WHERE c.type IN ('birth', 'death', 'marriage', 'baptism', 'burial')")
            if any((one, ctype) in facts for one in _both_ids(builder, pid)))
    return out


def _preview_privacy_seeds(builder, private: set[str], people: set[str], sources: set[str],
                           extra: set[str]) -> set[str]:
    """On the preview, the records a privacy decision changed for, turned
    into pages to rebuild at once: a person (marked living, restricted, a
    face tag, a recording of them) joins `people` and a record joins
    `sources`, so every page that shows them is rebuilt as for an edit of
    their file (`_expand`); a place's own page and the places inside it
    (a restricted place's note names the place it inherits from) and a
    claim's record, people and place go into `extra`. A record or claim
    that is gone needs nothing here: the change that removed it rebuilds
    the pages that showed it. Returns the ids it could not place, which
    wait for the full build as before.

    `private` holds plain ids: `site_decisions` keys every `privacy:`
    category by the record it is about."""
    left: set[str] = set()
    inside: dict[str, set[str]] = {}
    for lid, row in builder.place_meta.items():
        if row['within']:
            inside.setdefault(normalize_id(str(row['within'])), set()).add(lid)

    def place_and_below(lid: str) -> None:
        stack = [lid]
        while stack:
            one = stack.pop()
            if f'l:{one}' not in extra:
                extra.add(f'l:{one}')
                stack.extend(inside.get(one, ()))
    metas = {'p-': builder.person_meta, 's-': builder.source_meta, 'l-': builder.place_meta}
    for rid in private:
        one = normalize_id(str(rid))
        kind = one[:2]
        if kind in metas and one not in metas[kind]:
            # The record is gone: its page went with it, and the pages that
            # showed it are rebuilt through the `page:*` and `row:*`
            # decisions. Nothing is left to say about it.
            continue
        if kind == 'p-':
            people.add(one)
        elif kind == 's-':
            sources.add(one)
        elif kind == 'l-':
            place_and_below(one)
        elif kind == 'c-':
            row = builder.conn.execute('SELECT source_id, place_id FROM claims WHERE id = ?',
                                       (rid,)).fetchone()
            if row is None:
                # A claim no longer in the index: its record file changed,
                # which rebuilds every page that showed it.
                continue
            extra.add(f's:{normalize_id(str(row[0]))}')
            up, seen = row[1], set()
            while up and up not in seen and up in builder.place_meta:
                seen.add(up)
                extra.add(f'l:{up}')
                up = builder.place_meta[up]['within']
            people.update(r[0] for r in builder.conn.execute(
                'SELECT person_id FROM claim_persons WHERE claim_id = ?', (rid,)))
        else:
            left.add(rid)
    return left


def photos_back(builder, units: dict) -> set[str] | None:
    """The record pages a build made without the photo catalog (`no_catalog`
    in their build record: it was out of date, missing or unreadable) that
    the catalog, now that it can be read, would change, so the quick build
    puts their photos back. None when no page waits for the catalog or it
    cannot be read now: the build then does what it always did.

    A page is caught up when it held a picture back, or when the catalog
    now has something for what it asked or showed:
      - a picture the out-of-date catalog held back (`held:` and its path,
        `site._SiteBuilder._note_held_picture`): the fresh tags may let it
        through, and a page that held one back recorded nothing else of it;
      - a record it asked about (`site._SiteBuilder._ask_catalog`): a
        person, place or event whose photos its strip or gallery link would
        show, a person whose portrait is a face cut from a photo (on their
        page, every tree and every list row that shows them), a person in
        the "who shares records" chart, a record whose photo has a page, a
        place's records with photos; "has something" means the catalog ties
        a photo to it (a face, a `p-` keyword, a `SOURCE:`, a `RELATED:`);
      - a picture it named by path or file name (`name:` and the file
        name), which the catalog finds by name even after it moved;
      - a picture it published or weighed (`reads`: a portrait, a scan, an
        embed) that the catalog holds: its living-person check was made
        against out-of-date tags or none, so it is made again, and the
        picture may now link its photo page or be cut to its marked faces;
      - a photo it looked for by file name (`walks`) that the catalog has.
    The catalog is read once for all pages (`_catalog_ties`,
    `_catalog_files`); each page is then a few set lookups. Every other page
    built without the catalog asked about nothing the catalog has and held
    no picture back, so it comes out as a full build would make it: it
    keeps its build record (`site._SiteBuilder._build_unit` drops its stale
    photo warnings)."""
    waiting = {key: rec for key, rec in units.items() if 'no_catalog' in rec}
    if not waiting or builder.photos_conn is None:
        return None
    try:
        tied = builder._catalog_ties()
        held = builder._catalog_files()
    except sqlite3.DatabaseError:
        return None
    out: set[str] = set()
    for key, rec in waiting.items():
        asked = rec['no_catalog']
        if (any(str(a).startswith(CATALOG_HELD) for a in asked)
                or _uses_catalog(rec, asked, tied, held)):
            out.add(key)
    return out


def photos_gone(builder, units: dict) -> set[str] | None:
    """The other way round (`photos_back`): the last build read the photo
    catalog and now it is out of date, as after any edit of a person's
    record until the next `fha photoindex`. A full build of the workbench
    then shows no photos from it, so every page that shows any is built
    again: one that asked about a record (`asked`) or read a picture the
    catalog has something for, or that has a row of photos. The catalog
    itself has not changed (`plan_changed_build` checks its contents), so it
    still says which. None when nothing went out of date."""
    waiting = {key: rec for key, rec in units.items() if 'no_catalog' not in rec}
    if not waiting or builder.photos_conn is not None:
        return None
    if builder.photos_gate_conn is None:
        return set(waiting)
    try:
        tied = builder._catalog_ties()
        held = builder._catalog_files()
    except sqlite3.DatabaseError:
        return set(waiting)
    return {key for key, rec in waiting.items()
            if rec.get('seen') or _uses_catalog(rec, rec.get('asked') or (), tied, held)}


def _uses_catalog(rec: dict, asked, tied: set[str], held: set[str]) -> bool:
    """Does the catalog have something for this record page: for what it
    `asked` about, a picture it read, or a photo it looked for by name?"""
    return bool(tied.intersection(asked)
                or any(os.path.normcase(os.path.abspath(p)) in held for p in rec.get('reads') or ())
                or any(catalog_name_key(ref) in tied for ref in rec.get('walks') or ()))


def catalog_name_key(ref: str) -> str:
    """How a page built without the photo catalog notes a picture it named
    by path or file name, and how `photos_back` finds the catalog's files:
    `name:` and the file name, lower case, since the catalog finds a moved
    file by its name."""
    return 'name:' + str(ref).strip().replace('\\', '/').rsplit('/', 1)[-1].lower()


def photos_back_note(plan: 'Plan') -> str | None:
    """The line a catch-up prints: how many pages got their photos back."""
    n = len(plan.photos_back or ())
    if not n:
        return None
    return (f'Put the photos back on {n} page{"s" if n != 1 else ""} built without the '
            'photo catalog.')


def _pages_with_changed_photos(builder, units: dict, before: dict, now: dict) -> set[str]:
    """The record pages that use a photo the new scan says something else of
    (`site_shared.photo_facts` then and now): the owner tagged his aunt's
    face, corrected a caption, marked a picture for the family site or took
    the mark off. They are the pages that show the photo, that asked the
    catalog about somebody or something it is tied to, then or now, and that
    print a file of its group, or held one back (whose tags decide whether
    it may be shown). So a photo that must go is off every page in this
    build, and one that may show again is back."""
    moved = {key for key in before.keys() | now.keys()
             if (before.get(key) or [None])[0] != (now.get(key) or [None])[0]}
    if not moved:
        return set()
    tied: set[str] = set()
    paths: set[str] = set()
    for key in moved:
        for _hash, files, ids in filter(None, (before.get(key), now.get(key))):
            paths.update(files)
            for rid in ids:
                tied |= {rid, normalize_id(builder._merge_survivor(rid))}
    files, names = builder._photo_files(paths)
    tied |= names
    return {key for key, rec in units.items()
            if moved.intersection(rec.get('seen') or ())
            or _uses_catalog(rec, rec.get('asked') or rec.get('no_catalog') or (), tied, files)}


def _pages_of_moved_photos(builder, units: dict, old: dict) -> set[str]:
    """The record pages that should now show or link a photo they did not:
    the person, place or event whose gallery came, went or changed, and
    every page that prints a picture (in its writing, a portrait, a scan)
    which has a photo page of its own now and had none last build. A page's
    `seen` cannot say so: it lists only the photos that had a page then.
    Read from the catalog and the records, so it is known before any page
    is written."""
    before, now = old.get('after:gallery') or {}, builder._galleries()
    moved = {gid for gid in set(before) | set(now)
             if gid not in now or before.get(gid) != builder._gallery_decision(now[gid])}
    out = {f'{gid[:1]}:{gid}' for gid in moved if re.fullmatch(r'[pel]-[0-9a-z]+', str(gid))}
    came = set(builder._photo_page_groups()) - set(old.get('after:photo') or {})
    if came:
        files, names = builder._photo_group_files(came)
        out |= {key for key, rec in units.items()
                if any(os.path.normcase(os.path.abspath(p)) in files for p in rec.get('reads') or ())
                or any(catalog_name_key(ref) in names for ref in rec.get('walks') or ())}
    return out & set(units)


def _records_reading_differently(builder, sources: set[str], places: set[str], people: set[str],
                                 old_reach: dict, new_reach: dict) -> set[str]:
    """The records whose facts can read differently on the pages that show
    them: the changed `sources`; those naming one of the same people, since
    a fact corrected in one can make another's "differ" or agree, as can
    another record leading a fact of `people`; and those at a changed place
    or a place inside it, whose name stands beside the fact."""
    inside: dict[str, set[str]] = {}
    for lid, row in builder.place_meta.items() if places else ():
        if row['within']:
            inside.setdefault(normalize_id(str(row['within'])), set()).add(lid)
    below, stack = set(places), list(places)
    while stack:
        new = inside.get(stack.pop(), set()) - below
        below |= new
        stack.extend(new)
    reaches = [reach.get('sources') or {} for reach in (old_reach, new_reach)]
    people = people.union(*(reach[sid][0] for reach in reaches for sid in sources if sid in reach))
    return sources | {sid for reach in reaches for sid, (named, held_at) in reach.items()
                      if people.intersection(named) or below.intersection(held_at)}


def _photo_groups_naming(builder, ids: set[str]) -> set[str] | None:
    """The photo groups whose pop-up shows any of `ids`: a person the
    catalog ties to the photo (a keyword, face or name), the photo's own
    record and the places that record names, or anything its `RELATED:`
    mark names; merged ids followed. None when the catalog cannot be read,
    which reaches every page that showed a photo."""
    pids = {normalize_id(str(p)) for p in ids}
    pids |= {builder._merge_survivor(p) for p in pids}
    conn = builder.photos_conn
    if conn is None:
        return set()
    places = sorted(p for p in pids if p.startswith('l-'))
    records = {p for p in pids if p.startswith('s-')}
    if places:
        try:
            records |= {normalize_id(str(r[0])) for r in builder.conn.execute(
                'SELECT DISTINCT source_id FROM source_places WHERE place_id IN ('
                + ','.join('?' * len(places)) + ')', places) if r[0]}
        except sqlite3.DatabaseError:
            return None
    out: set[str] = set()
    try:
        for path, group, ref in conn.execute(
                'SELECT ph.path, ph.group_id, pp.person_ref FROM photo_people pp '
                'JOIN photos ph ON ph.path = pp.path'):
            if ref and normalize_id(str(ref)) in pids:
                out.add(group or path)
        if records:
            for path, group, sid in conn.execute('SELECT path, group_id, source_id FROM photos'):
                if sid and normalize_id(str(sid)) in records:
                    out.add(group or path)
    except Exception:  # noqa: BLE001 - an unreadable catalog reaches every such page
        return None
    for key, mark in builder._photo_marks().items():
        if pids.intersection(normalize_id(str(t)) for t in mark.get('related', ())):
            out.add(key)
    return out


def _id_in_name(rel: str, kind: str) -> str | None:
    """The record ID a file name ends in (`…_l-7c1a9f4e22.md`), or None."""
    m = re.search(rf'_({kind}-[0-9a-z]+)\.md$', rel, re.IGNORECASE)
    return normalize_id(m.group(1)) if m else None


def reach_of(builder, manifest: dict, keys: set[str]) -> set[str]:
    """The record pages that show any of the records whose pages are `keys`:
    their relatives' and the like (`_expand`), a page whose words link one,
    a record's Earlier and Later neighbours, the pages of the places around
    a place now or at the last build (`places_around`), a page that names one in a photo
    or says a record is about them, last build or now."""
    of = {kind: {key[2:] for key in keys if key[0] == kind} for kind in 'spel'}
    now = record_reach(builder)
    found = _expand(builder, of['p'], of['s'], manifest.get('reach') or {}, now,
                    places=of['l'], events=of['e'], units=manifest.get('units') or {})
    # A quick build makes every event page again; here, those that name one,
    # or did last build: a record taken off an event leaves its page.
    named = of['p'] | of['s'] | of['l']
    held = [(manifest.get('reach') or {}).get('events') or {}, now['events']]
    found = {key for key in found if key[0] != 'e' or key in keys
             or any(named.intersection(ids) for events in held for ids in events.get(key[2:]) or ())}
    ids = named | of['e']
    for reach in (manifest.get('reach') or {}, now):
        cited, steps = reach.get('cited_by') or {}, reach.get('steps') or {}
        for rid in ids:
            found.update(cited.get(rid) or ())
        for sid, around in steps.items():
            if sid in of['s']:
                found.update(f's:{other}' for other in around if other)
            elif of['s'].intersection(around):
                found.add(f's:{sid}')
    # A place's page lists the places inside it with their figures; the page
    # a place has left since the last build listed it then.
    listed = (manifest.get('decisions') or {}).get('row:place_inside') or {}
    found |= {f'l:{up}' for key in found | keys if key.startswith('l:')
              for up in (*builder.places_around(key[2:]), *listed.get(key[2:], ())[1:])}
    photos = _photo_groups_naming(builder, named) if named else set()
    return found | {key for key, rec in (manifest.get('units') or {}).items()
                    if of['p'].intersection(rec.get('about') or ())
                    or rec.get('seen') and (photos is None or photos.intersection(rec['seen']))}


def _expand(builder, changed_people: set[str], changed_sources: set[str],
            old_reach: dict, new_reach: dict, *, places: set[str] = frozenset(),
            events: set[str] = frozenset(), guesses: list[dict] = (), all_people: bool = False,
            units: dict | None = None) -> set[str]:
    """The unit keys ('s:'/'p:'/'l:'/'e:' + id) of the record pages the
    changed people, sources, places and events reach (see the module
    docstring)."""
    conn = builder.conn
    units = units or {}
    people = set(changed_people)
    changed_sources = set(changed_sources)
    changed_places = {normalize_id(str(lid)) for lid in places}
    places = set(changed_places)
    for eid in events:
        for reach in ((old_reach.get('events') or {}).get(eid), new_reach['events'].get(eid)):
            if reach:
                people.update(reach[0])
                changed_sources.update(reach[1])
                places.update(reach[2])
    # A record's page names its other copies (`copy_of:`), and pages count
    # the copies once: a changed source reaches every copy of its record,
    # as the index has them now and as the last build had them, so a copy
    # link removed or pointed elsewhere still reaches the old partner.
    touched = set(changed_sources)
    for copy_map in (builder._source_copy_map(), old_reach.get('copies') or {}):
        copy_groups: dict[str, set[str]] = {}
        for sid, key in copy_map.items():
            copy_groups.setdefault(key, set()).add(sid)
        for sid in touched:
            changed_sources |= copy_groups.get(copy_map.get(sid, ''), set())
    old_sources = old_reach.get('sources') or {}
    for sid in changed_sources:
        for reach in (old_sources.get(sid), new_reach['sources'].get(sid)):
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

    neighbours: dict[str, set[str]] = {}

    def tie(a: str, b: str) -> None:
        # A merged person's ties are drawn as the survivor's too.
        for x in _both_ids(builder, a):
            for y in _both_ids(builder, b):
                neighbours.setdefault(x, set()).add(y)
                neighbours.setdefault(y, set()).add(x)
    for a, b in conn.execute('SELECT person_id, other_id FROM relationships'):
        tie(a, b)
    # The owner's own guesses, which the workbench draws as family too.
    for ties in guesses:
        for a, found in ties.items():
            for _group, b in found:
                tie(a, b)

    def with_family(pids: set[str]) -> set[str]:
        found = frontier = set(pids)
        for _step in range(_KIN_REACH):
            frontier = {n for p in frontier for n in neighbours.get(p, ())} - found
            found = found | frontier
        return found
    persons = with_family(people)
    # A person's "who shares records" chart names people on the same
    # records and photographs, however far apart in the family. Every chart
    # that named a changed person last build is rebuilt (the page's build
    # record, `units[...]['swarm']`), whatever that person shares now: a
    # merged-away, deleted or newly withheld person shares nothing now but
    # must leave those charts. A person who is shown before and after and
    # shares the same people (a rename) reaches only the charts that name
    # them now as well (`_swarm_rows`, the page's own order and cap). Any
    # other change (a merge, a page that came or went, different records)
    # reaches every chart of everyone they shared with before or share with
    # now, since it can move people in or out of the cap and change "and N
    # more". A page with no such record is rebuilt.
    if changed_people:
        people_of, sources_of = builder._shared_record_people()
        cap = getattr(sys.modules[type(builder).__module__], '_SWARM_CAP', None)
        old_sources = old_reach.get('sources') or {}
        named_by: dict[str, set[str]] = {}
        for key, rec in units.items():
            if key.startswith('p:'):
                for other in rec.get('swarm') or ():
                    named_by.setdefault(other, set()).add(key[2:])
        seeds = set(changed_people) | {builder._merge_survivor(p) for p in changed_people}
        for pid in seeds:
            persons |= named_by.get(pid, set())
            now = set(builder._shared_photo_counts(pid))
            for sid in sources_of.get(pid, ()):
                now.update(people_of.get(sid, ()))
            before: set[str] = set()
            for reach in old_sources.values():
                if pid in reach[0]:
                    before.update(reach[0])
            now.discard(pid)
            before.discard(pid)
            row = builder.person_meta.get(pid)
            steady = (cap is not None and pid in builder.person_pages
                      and f'p:{pid}' in units and before == now
                      and row is not None and not row['merged_into'])
            for other in (now | before) - persons:
                stored = (units.get(f'p:{other}') or {}).get('swarm')
                if (not steady or stored is None
                        or pid in {r[0] for r in builder._swarm_rows(other)[:cap]}):
                    persons.add(other)
    if all_people:
        persons |= builder.person_pages

    sources = set(changed_sources)
    # An event's line on its guests' pages and on its place's page names its
    # people, lists its records and counts their facts.
    told = changed_sources | _records_of(builder, changed_people)
    event_places: set[str] = set()

    def events_of(reaches) -> None:
        for guests, _records, held_at in reaches:
            persons.update(one for p in guests for one in _both_ids(builder, p))
            event_places.update(held_at)
    all_events = [*(old_reach.get('events') or {}).values(), *new_reach['events'].values()]
    events_of([e for e in all_events
               if changed_people.intersection(e[0]) or told.intersection(e[1])])
    # A place's name shows wherever a claim or record is at it, or at a place
    # inside it, and its page lists the places inside it.
    born_there: set[str] = set()
    if changed_places:
        inside: dict[str, set[str]] = {}
        for lid, row in builder.place_meta.items():
            if row['within']:
                inside.setdefault(normalize_id(str(row['within'])), set()).add(lid)
        renamed, stack = set(changed_places), list(changed_places)
        while stack:
            below = inside.get(stack.pop(), set()) - renamed
            renamed |= below
            stack.extend(below)
        places |= renamed
        marks = ','.join('?' * len(renamed))
        args = sorted(renamed)
        for sid, pid, ctype in conn.execute(
                'SELECT c.source_id, cp.person_id, c.type FROM claims c LEFT JOIN claim_persons cp '
                f'ON cp.claim_id = c.id WHERE c.place_id IN ({marks})', args):
            sources.add(normalize_id(str(sid)))
            if pid:
                persons |= _both_ids(builder, pid)
                if ctype in _FAMILY_FACTS:
                    born_there |= _both_ids(builder, pid)
        for (sid,) in conn.execute(
                f'SELECT DISTINCT source_id FROM source_places WHERE place_id IN ({marks})', args):
            sources.add(normalize_id(str(sid)))
        # "Daughter Ethel born in Easton", on her parents' pages; a wedding or
        # reunion there, on its guests'. "Born in Easton" is also beside her
        # name on every record and place that lists her (`told_of` below).
        persons |= with_family(born_there)
        events_of([e for e in all_events if renamed.intersection(e[2])])
    told_of = _with_merged(builder, people | born_there)
    if told_of:
        marks = ','.join('?' * len(told_of))
        sources |= _records_of(builder, told_of)
        for (lid,) in conn.execute(
                'SELECT DISTINCT c.place_id FROM claims c JOIN claim_persons cp '
                f'ON cp.claim_id = c.id WHERE cp.person_id IN ({marks}) '
                'AND c.place_id IS NOT NULL', sorted(told_of)):
            places.add(lid)
    # Every larger place counts what the ones inside it hold.
    places = {up for lid in places | event_places for up in _with_larger_places(builder, lid)}

    return ({f's:{s}' for s in sources if s in builder.source_pages}
            | {f'p:{p}' for p in persons if p in builder.person_pages}
            | {f'l:{p}' for p in places if p in builder.place_pages}
            | {f'e:{e}' for e in builder.event_views})


def load_manifest(archive_root: Path, out_dir: Path) -> dict | None:
    """The record of the last finished build of `out_dir`, read from its
    journal, or None when its last build did not finish in place."""
    return site_journal.build_record(
        site_journal.read_journal(manifest_path(archive_root, out_dir)))


def photo_catalog_sig(archive_root: Path) -> list[int] | None:
    """The photo catalog's size and time, kept in the journal's first line."""
    return _photo_catalog_sig(archive_root)


def photo_catalog_state(archive_root: Path,
                        manifest: dict | None = None) -> tuple[list[int] | None, str | None]:
    """(the photo catalog's size and time, a hash of its contents), both kept
    in the journal's first line; (None, None) with no catalog. The size and
    time are read first, so a rescan that writes the catalog while the hash
    is made leaves a pair the next build sees as changed, never a new time
    beside an old hash. The hash is read from the last build's record
    (`manifest`) when the size and time are as they were then."""
    path = Path(archive_root) / '.cache' / 'photos.sqlite'
    sig = _file_sig(str(path))
    if sig is None:
        return None, None
    if manifest and manifest.get('photos') == sig and manifest.get('photos_digest'):
        return sig, manifest['photos_digest']
    import site_shared   # noqa: PLC0415 - site_shared needs nothing from here
    return sig, site_shared.catalog_digest(path)


def read_photo_catalog(builder, archive_root: Path, manifest: dict | None = None) -> None:
    """Give `builder` the photo catalog's state for the build's record:
    `photos_sig` and `photos_digest` (`photo_catalog_state`) and
    `photo_facts`, what it says of each photo (`site_shared.photo_facts`).

    `photo_facts` are of the scan the pages were built from. While the
    catalog is out of date no page is built from it, so a quick build keeps
    the last build's, and the first build that can read a new scan compares
    it with those."""
    import site_shared   # noqa: PLC0415 - site_shared needs nothing from here
    builder.photos_sig, builder.photos_digest = photo_catalog_state(archive_root, manifest)
    kept = (manifest or {}).get('photo_facts')
    if builder.photos_conn is None:
        builder.photo_facts = kept if manifest else {'digest': None, 'groups': {}}
    elif kept and builder.photos_digest and kept.get('digest') == builder.photos_digest:
        builder.photo_facts = kept
    else:
        builder.photo_facts = site_shared.photo_facts(Path(archive_root) / '.cache' / 'photos.sqlite')
        if builder.photo_facts:
            builder.photos_digest = builder.photo_facts['digest']


# - what a quick build leaves for the next full one -

def log_target(out_dir: Path) -> str:
    """The pending-rebuild log name of a site folder (`_lib.pending_rebuild_*`),
    `site-<hash>`, the same hash as its journal's name."""
    return 'site-' + site_journal.folder_key(out_dir)


def privacy_waiting(archive_root: Path, out_dir: Path, deferred=()) -> bool:
    """Is a privacy change waiting for a full build of this folder, in its
    log or among `deferred`?"""
    if any(reason == PENDING_REBUILD_PRIVACY for _entry, reason in deferred):
        return True
    _header, entries = pending_rebuild_read(pending_rebuild_path(archive_root, log_target(out_dir)))
    return any(reason == PENDING_REBUILD_PRIVACY for _entry, reason in entries)


def full_build_waits(archive_root: Path, out_dir: Path, left, *, mode: str) -> bool:
    """Once a quick build that leaves `left` is done, will the folder need a
    full build? For the shared site, before it is shared (`finish_build`
    keeps `NOT_READY_FILE` there while the log holds anything); for the
    preview, when this build leaves something or a privacy change waits."""
    if left or mode != 'standalone':
        return bool(left) or privacy_waiting(archive_root, out_dir)
    header, entries = pending_rebuild_read(pending_rebuild_path(archive_root, log_target(out_dir)))
    return bool(entries) or bool(header.get(PENDING_REBUILD_DAMAGED))


def full_build_command(mode: str) -> str:
    """The command that builds this kind of folder in full."""
    return 'fha site --linked --full' if mode == 'linked' else 'fha site --full'


def site_command(archive_root: Path, out_dir: Path, *, linked: bool, both: bool = False,
                 full: bool = False, page: str = '') -> str:
    """The command that builds the site in `out_dir`, as the owner types it:
    `--linked` for the preview, `--out` for a folder that is not the usual one,
    `--both` for both usual ones. `page`: the words after `fha site page`."""
    words = 'fha site' + (f' page {page}' if page else '')
    if both:
        words += ' --both'
    elif linked:
        words += ' --linked'
    if full:
        words += ' --full'
    root, out = os.path.abspath(archive_root), os.path.abspath(out_dir)
    usual = os.path.join(root, 'generated', 'site-linked' if linked else 'site')
    if not both and os.path.normcase(out) != os.path.normcase(usual):
        try:
            shown = Path(out).relative_to(root).as_posix()
        except ValueError:
            shown = out
        words += f' --out {shell_quote(shown)}'
    return words


def _remove_not_ready(out_dir: Path) -> None:
    for name in (NOT_READY_FILE, *OLD_NOT_READY_FILES):
        site_touched.before(out_dir / name)
        try:
            (out_dir / name).unlink()
        except FileNotFoundError:
            pass


def _write_not_ready(out_dir: Path, why: str, *, run: str = 'fha site --full',
                     full: bool = True) -> None:
    for name in (NOT_READY_FILE, *OLD_NOT_READY_FILES):
        site_touched.before(out_dir / name)
    for name in OLD_NOT_READY_FILES:
        try:
            (out_dir / name).unlink()
        except FileNotFoundError:
            pass
    (out_dir / NOT_READY_FILE).write_text(
        'This copy of the family site is not ready to share.\n\n' + why + '\n\n'
        f'Run `{run}` before you copy, upload or send this folder.\n'
        + ('That full build removes this file.\n' if full else
           'It removes this file, or says what is still to do.\n'),
        encoding='utf-8', newline='\n')


def mark_quick_build_started(out_dir: Path, mode: str) -> None:
    """A quick build writes in place: before it writes a page into a shared
    (standalone) folder, the folder says it is not ready to share, so a
    quick build that stops half way never leaves a folder that looks
    finished. `finish_build` takes the file away again when nothing waits."""
    if mode != 'standalone' or not out_dir.is_dir():
        return
    _write_not_ready(out_dir, 'A quick update of these pages was started and has not finished,\n'
                              'so some pages may be out of date.')


def mark_pages_updated(archive_root: Path, out_dir: Path, mode: str, deferred=()) -> str | None:
    """`fha site page` is about to write a few pages of a shared folder: it
    is not ready to share until `fha site` has done the rest, or a full build
    when pages wait for one, from an earlier build or among what the next
    quick build would leave (`deferred`). The command that is needed, or None
    for the preview."""
    if mode != 'standalone':
        return None
    header, entries = pending_rebuild_read(
        pending_rebuild_path(archive_root, log_target(out_dir)))
    full = bool(entries) or bool(deferred) or bool(header.get(PENDING_REBUILD_DAMAGED))
    run = site_command(archive_root, out_dir, linked=False, full=full)
    _write_not_ready(out_dir, 'Some pages were updated on their own (`fha site page`). The lists, the\n'
                              'charts and other pages may be out of date.', run=run, full=full)
    return run


def skipped_entries(skipped: list[dict]) -> list[tuple[str, str]]:
    """The pending-rebuild entries for pages a build written in place could
    not build (`_SiteBuilder.skipped`): the record for a record page, `*`
    for a shared page (any page may link it)."""
    out: list[tuple[str, str]] = []
    for entry in skipped:
        key = str(entry.get('key') or '')
        kind, _sep, rid = key.partition(':')
        out.append((rid if kind in ('s', 'p', 'l', 'e') and rid else '*', SKIPPED))
    return out


def finish_build(archive_root: Path, out_dir: Path, *, mode: str, deferred) -> list[str]:
    """Bring the folder's pending-rebuild log and its "not ready to share"
    file up to date after a build, and return the plain lines to print.

    A full build (`deferred` None) clears both. A quick build adds what it
    left out to the log; while the log holds anything, a shared
    (standalone) folder carries `NOT_READY_FILE`, since publishing the site
    means handing over that folder, which must be complete and current:
    the pages left as they were may still show what a privacy change
    withholds, or miss a link or a change. Nothing here starts the full
    build; the file and the last line say to run it. The linked preview and
    the workbench are never shared, so they never get the file; the
    preview's last line names its own full build (`PREVIEW_WAITING`)."""
    target = log_target(out_dir)
    if mode == 'standalone' and site_own_pages.left_behind(archive_root, out_dir):
        # A file in `pages/` that the build did not write has the name of a
        # page he keeps off the shared site. Nothing is deleted for him, so
        # the folder says so until he has looked.
        why, words = site_own_pages.NOT_READY_WHY, [site_own_pages.LEFT_BEHIND_WAITING]
    else:
        why, words = '', []
    if deferred is None:
        pending_rebuild_clear(archive_root, target)
        _remove_not_ready(out_dir)
        if why:
            _write_not_ready(out_dir, why)
        return words
    count = pending_rebuild_add(archive_root, target, deferred,
                                header={'out': str(out_dir), 'mode': mode})
    header, entries = pending_rebuild_read(pending_rebuild_path(archive_root, target))
    privacy = any(reason == PENDING_REBUILD_PRIVACY for _e, reason in entries)
    waiting = bool(entries) or bool(header.get(PENDING_REBUILD_DAMAGED))
    if privacy and mode == 'standalone':
        _write_not_ready(out_dir,
                         'A privacy change (someone marked living or private, a record or a\n'
                         'claim restricted, a photo of a record tagged) is waiting for a full build,\n'
                         'and some pages here may still show what it keeps private.')
    elif waiting and mode == 'standalone':
        _write_not_ready(out_dir,
                         'Quick updates left some pages for a full build: they may miss a\n'
                         'recent change, or a link to a new page.')
    elif why:
        _write_not_ready(out_dir, why)
    else:
        _remove_not_ready(out_dir)
    full = full_build_command(mode)
    lines: list[str] = words
    if count:
        lines.append(f'{count} record(s) changed in ways this quick build left for the next '
                     f'full build; run `{full}` to bring every page up to date.')
    if any(reason == 'related' for _e, reason in entries):
        lines.append('"Related sources" on some record pages may be out of date until the next '
                     f'full build (`{full}`).')
    if any(reason == SKIPPED for _e, reason in deferred):
        lines.append('Some pages could not be built this time (named in the warnings). The '
                     f'next `fha site` tries them again; `{full}` is needed before sharing '
                     'the site.')
    if any(reason == 'kin' for _e, reason in entries):
        lines.append('Relationship wording on some pages may be out of date until the next '
                     f'full build (`{full}`).')
    if privacy and mode == 'linked':
        lines.append(PREVIEW_WAITING)
    elif privacy:
        lines.append(PRIVACY_WAITING)
    elif waiting and mode == 'standalone':
        lines.append(FULL_BUILD_WAITING)
    return lines


def _places_that_may_hold(conn) -> dict[str, set[str]]:
    """{place: every place whose page may list it}, read from the index alone:
    the places it sits `within:`, and every place whose name, other name or
    first `hierarchy:` part is a word of its trail, wherever that place is.
    Never fewer than the site builder's `places_around`, which goes by the
    whole path."""
    def fold(word: object) -> str:
        plain = ' '.join(fold_accents(str(word or '')).lower().split())
        return _written_country(plain) or plain

    def parts(hierarchy: object) -> list[str]:
        return [fold(x) for x in str(hierarchy or '').split(',') if x.strip()]
    rows = {normalize_id(str(lid)): (name, hierarchy, normalize_id(str(up)) if up else None)
            for lid, name, hierarchy, up in conn.execute('SELECT id, name, hierarchy, within FROM places')}
    called: dict[str, set[str]] = {}
    for lid, (name, hierarchy, _up) in rows.items():
        for word in (fold(name), fold(str(name or '').split(',')[0]), *parts(hierarchy)[:1]):
            called.setdefault(word, set()).add(lid)
    for lid, name in conn.execute('SELECT place_id, alt_name FROM place_names'):
        called.setdefault(fold(name), set()).add(normalize_id(str(lid)))
    out: dict[str, set[str]] = {}
    for lid in rows:
        chain: list[str] = []
        up = lid
        while up in rows and up not in chain:
            chain.append(up)
            up = rows[up][2]
        words = {word for one in chain for word in parts(rows[one][1])}
        out[lid] = (set(chain) | {x for word in words for x in called.get(word, ())}) - {lid}
    return out


def pages_naming(conn, ids) -> set[str]:
    """The record pages (site-relative files) that can show any of `ids`:
    for a person, their own page, the pages of their family within
    `_KIN_REACH` steps, the sources whose claims or `people:` name them, and
    the places of those claims with every place that may list them; for a
    claim, its source and the people on it; for a source, its own page and its people's and places';
    for a place, its own page, the places around and inside it, and the
    people and sources of the claims there; for an event, its own page and
    its people and sources. Read from the index alone, for checking a
    `--changed` folder against a full build (`pending_pages`)."""
    people: set[str] = set()
    sources: set[str] = set()
    places: set[str] = set()
    files: set[str] = set()
    for rid in ids:
        rid = normalize_id(str(rid))
        kind = rid[:1]
        if kind == 'p':
            people.add(rid)
        elif kind == 'c':
            for sid, pid in conn.execute(
                    'SELECT c.source_id, cp.person_id FROM claims c LEFT JOIN claim_persons cp '
                    'ON cp.claim_id = c.id WHERE c.id = ?', (rid,)):
                sources.add(normalize_id(str(sid)))
                if pid:
                    people.add(pid)
        elif kind == 's':
            sources.add(rid)
        elif kind == 'l':
            places.add(rid)
        elif kind == 'e':
            files.add(f'events/{rid}.html')
            people.update(r[0] for r in conn.execute(
                'SELECT person_id FROM event_people WHERE event_id = ?', (rid,)))
            sources.update(normalize_id(str(r[0])) for r in conn.execute(
                'SELECT source_id FROM event_sources WHERE event_id = ?', (rid,)))
    within = dict(conn.execute('SELECT id, within FROM places').fetchall())
    inside: dict[str, set[str]] = {}
    for lid, up in within.items():
        if up:
            inside.setdefault(normalize_id(str(up)), set()).add(lid)
    stack = list(places)
    while stack:
        for child in inside.get(stack.pop(), ()):
            if child not in places:
                places.add(child)
                stack.append(child)
    for lid in list(places):
        for sid, pid in conn.execute(
                'SELECT c.source_id, cp.person_id FROM claims c LEFT JOIN claim_persons cp '
                'ON cp.claim_id = c.id WHERE c.place_id = ?', (lid,)):
            sources.add(normalize_id(str(sid)))
            if pid:
                people.add(pid)
    for sid in list(sources):
        for (pid,) in conn.execute(
                'SELECT cp.person_id FROM claims c JOIN claim_persons cp ON cp.claim_id = c.id '
                'WHERE c.source_id = ? UNION SELECT person_id FROM source_people '
                'WHERE source_id = ?', (sid, sid)):
            people.add(pid)
        for (lid,) in conn.execute(
                'SELECT place_id FROM claims WHERE source_id = ? AND place_id IS NOT NULL '
                'UNION SELECT place_id FROM source_places WHERE source_id = ?', (sid, sid)):
            places.add(lid)
    neighbours: dict[str, set[str]] = {}
    for a, b in conn.execute('SELECT person_id, other_id FROM relationships'):
        neighbours.setdefault(a, set()).add(b)
        neighbours.setdefault(b, set()).add(a)
    shown = set(people)
    frontier = set(people)
    for _step in range(_KIN_REACH):
        frontier = {n for p in frontier for n in neighbours.get(p, ())} - shown
        shown |= frontier
    for pid in people:
        for sid, lid in conn.execute(
                'SELECT c.source_id, c.place_id FROM claims c JOIN claim_persons cp '
                'ON cp.claim_id = c.id WHERE cp.person_id = ? '
                'UNION SELECT source_id, NULL FROM source_people WHERE person_id = ?', (pid, pid)):
            sources.add(normalize_id(str(sid)))
            if lid:
                places.add(lid)
    around = _places_that_may_hold(conn) if places else {}
    for lid in list(places):
        places |= around.get(lid, set())
    files |= {f'persons/{p}.html' for p in shown}
    files |= {f'sources/{s}.html' for s in sources}
    files |= {f'places/{lid}.html' for lid in places}
    return files


def pending_pages(archive_root: Path, out_dir: Path, conn) -> set[str] | None:
    """The record pages the folder's log says may still be out of date (for
    checking a `--changed` folder against a full build), or None when any
    page may be: a `*` entry, a damaged log, or a file the build could not
    place. A `kin` entry stands for the source pages that name the person;
    any other entry for the pages that can show the record (`pages_naming`)."""
    header, entries = pending_rebuild_read(pending_rebuild_path(archive_root, log_target(out_dir)))
    if header.get(PENDING_REBUILD_DAMAGED):
        return None
    files: set[str] = set()
    named: list[str] = []
    for entry, reason in entries:
        if entry == '*' or reason == 'unknown':
            return None
        if reason == 'related':
            files.add(f'sources/{normalize_id(entry)}.html')
            continue
        if reason == 'kin':
            for (sid,) in conn.execute(
                    'SELECT DISTINCT c.source_id FROM claims c JOIN claim_persons cp '
                    'ON cp.claim_id = c.id WHERE cp.person_id = ? '
                    'UNION SELECT source_id FROM source_people WHERE person_id = ?',
                    (entry, entry)):
                files.add(f'sources/{normalize_id(str(sid))}.html')
            continue
        named.append(entry)
    return files | pages_naming(conn, named)
