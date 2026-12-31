"""
site_both.py - one run that builds the family site and the owner's preview
(`fha site --both`, issue #746 item 4c).

What the owner gains: one command builds both folders, and every record page
that shows nothing the family site leaves out is worked out once. The family
site is built first, exactly as it is built alone; each of its record pages
that is "the same" on both sites hands the preview a filled-in copy, and the
preview's build, run right after, writes that copy instead of working the
page out again. Every other page the preview works out itself.

The rule that keeps both sites right is fail closed: a page is "the same"
only when everything it read that can differ between the two sites was
watched and none of it did differ. Anything not watched, or not sure, makes
the page "different", and the preview works it out on its own. Slower is
fine; a wrong page is not.

What is watched while the family site builds (a "miss" is a read that differs
between the two sites, and one miss makes the page "different"):

- `self.linked`: every question a page asks "is this the preview?" outside
  the slots (`site_slots.SiteFlag`).
- Slots that could not be made, choices the two sites make differently, and
  words read back out of slots (`site_slots`).
- Everything the build decided before the first page (who is withheld, which
  pages exist, which claims are held back, restricted places, the cut dates
  of a hidden birth's record, and every other value) is compared with the
  same decisions made for the preview by a second builder (`Twin`). Each
  value that differs is replaced, for the family site's builder, by a
  watcher (`DualSet`, `DualDict`, `CountedAttr`) that gives the family
  site's answer and counts a miss whenever the preview's answer for that
  read would be different.
- The SQL filters the index reads with (`fha_person_redacted`,
  `fha_claim_withheld`): a row they hold back counts a miss. A few busy
  reads ask the same filters row by row instead, of the rows they kept
  (`_claim_withheld_here`), since SQLite may ask an SQL filter of rows the
  query then rejects for another reason.
- The family graph (`dual_kin`): read person by person against the
  preview's, so a person page counts a miss only when it reaches someone
  whose family differs (a living cousin), not because one exists.
- Values the build works out as it goes and keeps (memos and lists made on
  first use) are watched too (`TaintDict`, `TaintSet`, `GuardAttr`): a
  value worked out while a miss was counted is marked, and every later page
  that reads it counts a miss of its own.
- The preview's words of a slot are worked out by the family site's builder,
  but whatever they keep (a memo, a cached lookup) goes into a layer of its
  own that only the preview's words read, so nothing worked out for the
  preview can reach a family site page. Warnings made while working out the
  preview's words are put aside, and a file written into the family site
  while working them out stops that page.

A page that is "the same" is handed to the preview as a `Donation`: the files
it wrote, filled in with the preview's words, and its record for the build
journal. The preview's build takes it only if nothing it reads changed since
the family site's build began (the records, the index, the photo catalog,
`fha.yaml`).
"""

from __future__ import annotations

import contextlib
import zlib
from collections.abc import MutableSet
from dataclasses import dataclass, field
from pathlib import Path

import site_slots

_MISSING = object()

# Instance values of a builder that are not what a page shows, or that are
# handled on their own, and so are neither compared with the preview's nor
# watched. Each with why.
NOT_WATCHED = frozenset({
    # Handled on their own: the slot table, the "is this the preview?" flag,
    # the warnings (put aside while the preview's words are worked out).
    'slots', 'linked', 'messages',
    # The index and the photo catalog: each builder opens its own; what
    # they hold is the same for both.
    'conn', 'photos_conn', 'photos_gate_conn',
    # Where the pages go: every link between pages is relative, and links
    # that leave the site are made from `opened_from`, which `run_both`
    # checks sit side by side.
    'out_dir', 'opened_from', 'persons_dir', 'sources_dir', 'places_dir', 'surnames_dir',
    'tags_dir', 'events_dir', 'families_dir', 'photos_dir', 'galleries_dir', 'born_dir', 'by_decade_dir',
    'whats_new_dir', 'differ_dir', 'calendar_dir', 'stories_dir', 'media_dir', 'data_dir', 'vendor_dir', 'assets_dir',
    # The templates: one set for both, loaded by each builder.
    'env',
    # The preview's saved small pictures: the same folder for both builders,
    # read only by the preview's words.
    'preview_cache',
    # Whether to start picture helpers: not on any page.
    '_pool_wanted',
    # Watching, reporting and the build journal: not on any page.
    'status', 'between_pages', 'timings', 'journal', 'journal_decisions', 'unit_log', '_leavings',
    '_memo_effects', 'external_reads', 'photo_name_walks', 'shared_files', 'skipped',
    '_page_failures', '_journal_held', '_journal_links_done', '_related_filled',
    '_menu_worked_out', '_placeholders', '_placeholder_text', 'early_look',
    'cache_notes', 'place_notes', 'question_notes', '_switch_warnings',
    '_picture_setting_warning', '_living_photo_warnings_sent', '_hand_pick',
    '_hand_pick_warned', '_hand_pick_reasons', '_page_label', '_moved_sealed_warned',
    '_by_request_no_profile_warned', 'question_refs', 'pictures_result',
    'photos_digest', 'photos_sig', 'photo_facts', 'ancestry_by_source', 'shared_pages', '_shared_refs',
    # The record page being built, and what it leaves for the pages after
    # it: swapped out and back by `_build_unit`, and handed over in the
    # page's record (`Donation`), which is checked on its own.
    '_unit', '_photo_seen_on', '_face_name_notes', '_face_name_placed',
    '_unmarked_left_out', '_recordings_without_ffmpeg',
    # A page's own footnote numbering: set as a page begins and cleared as it
    # ends, so nothing in it outlives the page. A page that failed can leave
    # it set; the page after one is never handed over (`_build_unit`).
    '_footnotes', '_footnote_seq', '_fn_on_page',
    # The family site's own picture work (`_derive`): only the family site's
    # words of a slot reach it.
    '_derived_dests', '_failed_pictures', '_stepped_keys', 'derivative_cache',
    # Where a list row's round face sits: the preview never asks
    # (`_row_face_focus` answers '' first), and a place the family site
    # gives counts a miss each time it is read.
    '_row_focus_cache',
    # This module's own watcher, and what it hands over (`Donations`).
    '_both', '_both_donations', '_both_unit', '_both_setup', '_both_take',
    '_both_records_same',
    # The menu and footer links each site shows, worked out once and
    # compared with the preview's (`_menu_links`).
    '_both_menu',
    # The owner's own pages (`site_own_pages`): no record page reads them but
    # for the menu and footer links above.
    'own_pages',
    # Which town a place is in (`_town_of`): made on first use from index
    # rows that are the same for both sites, and its answers depend only on
    # what it is asked. What the family site may not name is checked where
    # it is asked, and counted there.
    '_town_reader',
    # Whether two places are one (`_place_reader`): made on first use from
    # index rows that are the same for both sites, and its answers depend
    # only on what it is asked. It compares places and names none on a page.
    '_place_reader_cache',
})


# Values a builder works out on first use and keeps, by the builder method
# that works each out, from what is the same for both sites (the index).
# When the family site's build has worked one out before the first page and
# the preview builder has not needed it yet, the preview builder works out
# its own before the two are compared (`watch_builder`). Otherwise the value would differ only
# because one side had not asked yet, and every page that reads it would
# count a miss.
TWIN_FILLS = {
    '_living_carried': '_living_survivors',
}


# Values a page works out once for the whole site (a list of galleries, the
# family pages), by the builder method that works each out. Worked out while
# a miss was counted, such a value would make every later page that reads it
# "different"; instead the preview builder (`Twin`) works out the same value
# by its own rules, and when the two are equal the value is the same for both
# sites after all (`Watch.verify`). Anything not listed stays marked.
TWIN_CHECKS = {
    '_stories_cache': '_story_views',
    '_gallery_cache': '_galleries',
    '_chart_cache': '_chart_people',
    '_family_cache': '_family_pages',
    '_records_differ_cache': '_records_differ',
    '_map_cache': '_map_data',
    '_map_done': '_map_data',
    '_photo_pages': '_photo_page_groups',
    '_record_steps': '_record_step_lists',
    '_newspapers_cache': '_public_newspapers',
    '_kinship': '_kinship_context',
    '_rows_by_key': '_catalog_rows_by_key',
    '_family_steps_cache': '_family_steps',
    '_place_parents': '_place_parent_ids',
    '_surname_cache': '_surname_groups',
    '_related_index': '_related_photo_keys',
    '_place_nesting_cache': '_place_nesting',
    '_places_within_cache': '_places_directly_within',
}


# Memos whose key names the site (a portrait, `(pid, linked)`) or that only
# the family site's own picture work fills (`_derived_from`, keyed by its own
# web copies): what the family site's words keep in them is not marked as
# that site's alone (`Watch.tag_for_write`, `own_as_page`), since the key
# already says whose it is. Every reader of the family site's entry at a page's own
# level compares it with the preview's (`_profile_photo_file`), or reads from
# it only what the preview reads from the original itself (a portrait's
# shape, from `_derived_from`).
SITE_KEYED = frozenset({'_profile_photo_cache', '_derived_from'})


# Memos kept per key, by the builder method whose answer for that key each
# entry is (`memo[k] == method(k)`). An entry marked when it was worked out
# (on a page that had a miss) is checked against the preview builder's
# answer for the same key the first time a page reads it, and unmarked when
# the two are equal: the entry is then the same for both sites after all.
# The same idea as `TWIN_CHECKS`, one key at a time.
MEMO_TWIN = {
    '_obtained_cache': '_source_obtained',
    '_picked_vitals_cache': '_person_picked_vitals',
    '_key_facts_cache': '_person_picked_vitals',
    '_place_spans_cache': '_place_spans_of',
    '_town_boxes_cache': '_town_boxes_of',
    '_place_figures_cache': '_place_figures',
}


# Memos a builder makes on first use (`self.__dict__.setdefault(name, {})`)
# rather than when it starts: made, empty and watched, before the first page.
LAZY_MEMOS = ('_recording_records', '_picked_vitals_cache', '_obtained_cache',
              '_claim_row_cache', '_key_facts_cache', '_person_tags_memo')


def _same(a, b) -> bool:
    """Do two values read the same? Anything that cannot say is not."""
    if a is b:
        return True
    try:
        return bool(a == b)
    except Exception:  # noqa: BLE001 (not comparable counts as not the same)
        return False


# -- the watcher --------------------------------------------------------------

class Watch:
    """What one family-site build in `--both` watches. `table` is its slot
    table, which keeps both sites' words and counts the misses."""

    def __init__(self, table: site_slots.SlotTable) -> None:
        self.table = table
        self.own = table.own
        # Values the preview's words keep (`GuardAttr`), apart from the
        # family site's own, by name.
        self.attr_overlay: dict[str, object] = {}
        self.attr_tags: dict[str, str] = {}
        self.attr_pending: dict[str, int] = {}
        # The miss count when the stretch of work going on now began: a
        # record page, or the work between two of them (`segment`).
        self.segment_mark: int = table.counted
        # The names watched, and the preview builder whose values a marked
        # whole-site value is checked against (`verify`).
        self.known: set[str] = set()
        self.twin = None
        self.unverified: set[str] = set()
        # Values kept this stretch that can still be filled in after they
        # are kept (`self._x = out`, then `out[...] = ...`), with the miss
        # count when each was kept (`segment`).
        self.kept_open: list[tuple[object, object, int]] = []

    def kept(self, where, key, value) -> None:
        """A value kept as the family site's (an attribute when `where` is
        None, else a `TaintDict` entry, kept empty) that a page could still
        fill in."""
        if isinstance(value, (dict, list, set)):
            self.kept_open.append((where, key, self.table.counted))

    def close_kept(self) -> None:
        """At the end of a stretch: a value kept during it, with a miss
        counted after it was kept, may have been filled in from what
        differs, so it is marked as if worked out then."""
        open_, self.kept_open = self.kept_open, []
        for where, key, at in open_:
            if self.table.counted <= at:
                continue
            if where is None:
                if self.attr_tags.get(key) is None:
                    self.attr_tags[key] = 'tainted'
                    if key in TWIN_CHECKS:
                        self.unverified.add(key)
            elif (dict.__contains__(where, key) and where._tags.get(key) is None
                  and dict.__getitem__(where, key)):
                # Kept empty and filled in since.
                where._tags[key] = 'tainted'

    def context(self) -> str | None:
        ctx = self.table.context
        return ctx[-1] if ctx else None

    def other(self) -> bool:
        """Are the preview's words being worked out right now? Also when the
        family site's words are worked out inside them: that is still the
        preview's work, and nothing it does may reach the family site."""
        return any(site != self.own for site in self.table.context)

    def counting(self) -> bool:
        return self.table.counting()

    def count(self, why: str) -> None:
        if self.table.counting():
            self.table.count(why)

    def mark(self) -> int:
        return self.table.counted

    def segment(self) -> None:
        """A record page begins or ends: a value worked out from here on is
        judged by the misses counted from here on."""
        self.close_kept()
        self.segment_mark = self.table.counted

    def tag_for_write(self, since: int | None, own_as_page: bool = False) -> str | None:
        """How a value just worked out is marked: 'own' when worked out for
        the family site's words alone, 'tainted' when a miss was counted
        while it was worked out, else None (the same for both sites).
        Worked out means since `since`, when it was looked for and not
        found (a memo: what it is worked out from is read after that), or
        else since the page, or the work between pages, began.
        `own_as_page`: for a memo whose key names the site (`SITE_KEYED`),
        the family site's words are judged as the page's own are."""
        ctx = self.context()
        if ctx == self.own and not own_as_page:
            return 'own'
        # A value looked for on an earlier page and worked out on this one is
        # worked out from what this page read: misses of the pages between
        # do not mark it.
        start = self.segment_mark if since is None else max(since, self.segment_mark)
        return 'tainted' if self.table.counted > start else None

    def read_tag(self, tag: str | None, why: str) -> None:
        """A read of a value marked `tag`."""
        if tag is not None:
            self.count(why)

    def verify(self, builder) -> None:
        """Whole-site values marked since the last look (`TWIN_CHECKS`):
        each worked out by the preview builder too, and unmarked when the two
        are equal. Run between pages, once a page has finished with them."""
        if not self.unverified or self.twin is None:
            return
        names, self.unverified = self.unverified, set()
        done: set[str] = set()
        for name in sorted(names):
            # Worked out while a miss counted, or as the family site's words.
            if self.attr_tags.get(name) not in ('tainted', 'own'):
                continue
            method = TWIN_CHECKS[name]
            try:
                if method not in done:
                    done.add(method)
                    getattr(self.twin, method)()
                theirs = self.twin.__dict__.get(name, _MISSING)
            except Exception:  # noqa: BLE001 (not worked out counts as not the same)
                continue
            mine = builder.__dict__.get(name, _MISSING)
            if theirs is _MISSING:
                continue
            # A watched set is compared as it stands, which is no page's read.
            if _same(mine._s if isinstance(mine, _WatchedSet) else mine, theirs):
                self.attr_tags[name] = None
            elif type(mine) is dict and isinstance(theirs, dict):
                # Equal for most keys: from now on each key read is
                # compared on its own (`DualDict`).
                builder.__dict__[name] = DualDict(mine, theirs, self, name)
                self.attr_tags[name] = None
            elif type(mine) in (set, frozenset) and isinstance(theirs, (set, frozenset)):
                builder.__dict__[name] = DualSet(mine, theirs, self, name)
                self.attr_tags[name] = None


# -- values decided before the first page, that differ between the sites ------

class _WatchedSet(MutableSet):
    """A set the builder keeps, watched. Not a Python `set`, on purpose:
    Python reads a real set's members straight from memory wherever one set
    meets another (`set(x)`, `s -= x`, `s.update(x)`, `s.union(x)`), and
    such a read could not be counted. Every read of this one goes through
    `__iter__` or `__contains__`, which count. A set worked out from one
    (`x | y`, `x - y`, `x.copy()`) is a plain set."""

    __slots__ = ()
    __hash__ = None

    @classmethod
    def _from_iterable(cls, it):
        return set(it)

    def copy(self) -> set:
        return set(self)

    def union(self, *others) -> set:
        out = set(self)
        for o in others:
            out.update(o)
        return out

    def intersection(self, *others) -> set:
        out = set(self)
        for o in others:
            out.intersection_update(o)
        return out

    def difference(self, *others) -> set:
        out = set(self)
        for o in others:
            out.difference_update(o)
        return out

    def symmetric_difference(self, other) -> set:
        return set(self) ^ set(other)

    def issubset(self, other) -> bool:
        return self <= set(other)

    def issuperset(self, other) -> bool:
        return self >= set(other)

    def update(self, *others) -> None:
        for o in others:
            for x in o:
                self.add(x)

    def difference_update(self, *others) -> None:
        for o in others:
            for x in list(o):
                self.discard(x)

    def intersection_update(self, *others) -> None:
        keep = self.intersection(*others)
        for x in list(self):
            if x not in keep:
                self.discard(x)

    def symmetric_difference_update(self, other) -> None:
        for x in set(other):
            if x in self:
                self.discard(x)
            else:
                self.add(x)

    def __reduce__(self):
        # Copied or pickled, it is the plain set it reads as.
        return (set, (list(self),))


class DualSet(_WatchedSet):
    """A set the family site's build decided (before its first page, or a
    whole-site value it worked out, `Watch.verify`) whose preview twin
    differs. It answers with the family site's set, so everything that
    reads it gets the family site's answer; membership counts a miss when
    the preview's answer differs, and reading the whole set counts one when
    the two sets differ at all."""

    __slots__ = ('_s', '_l', '_w', '_why', '_differ')

    def __init__(self, shared, linked, watch: Watch, name: str) -> None:
        self._s = set(shared)
        self._l, self._w, self._why = frozenset(linked), watch, f'differs: {name}'
        self._differ: bool | None = None

    def _whole(self) -> None:
        if self._w.counting():
            if self._differ is None:
                self._differ = self._s != self._l
            if self._differ:
                self._w.count(self._why)

    def __contains__(self, x) -> bool:
        a = x in self._s
        if self._w.counting() and a != (x in self._l):
            self._w.count(self._why)
        return a

    def __iter__(self):
        self._whole()
        return iter(self._s)

    def __len__(self) -> int:
        self._whole()
        return len(self._s)

    def __bool__(self) -> bool:
        # Only whether it is empty is read: a miss only when that differs.
        a = len(self._s) > 0
        if self._w.counting() and a != bool(self._l):
            self._w.count(self._why)
        return a

    # Changing the set changes the family site's; the preview's stays as it
    # was decided, so a read after may differ (fail closed).
    def add(self, x) -> None:
        self._differ = None
        self._s.add(x)

    def discard(self, x) -> None:
        self._differ = None
        self._s.discard(x)

    def __repr__(self) -> str:
        return f'DualSet({self._s!r})'


class DualDict(dict):
    """`DualSet` for a mapping: a key's value answers for the family site
    and counts a miss when the preview's value for that key differs."""

    def __init__(self, shared, linked, watch: Watch, name: str) -> None:
        super().__init__(shared)
        self._l, self._w, self._why = dict(linked), watch, f'differs: {name}'
        self._name = name
        self._differ: bool | None = None
        # A value that is itself a mapping on both sites is read as itself
        # when the two are equal, else as a `DualDict` of the two, so only
        # what a page reads inside it is compared (a person's entry in the
        # Charts page's data, not the whole family) (`_value`).

    def _key(self, k) -> None:
        if self._w.counting() and not _same(dict.get(self, k, _MISSING),
                                            self._l.get(k, _MISSING)):
            self._w.count(self._why)

    def _value(self, k, default=_MISSING):
        """The family site's value for `k` (a read of one key)."""
        mine = dict.get(self, k, _MISSING)
        if type(mine) is dict:
            theirs = self._l.get(k, _MISSING)
            if type(theirs) is dict or isinstance(theirs, DualDict):
                # Compared on every read, not remembered: an entry changed
                # in place since the last read is compared as it is now.
                if _same(mine, theirs):
                    return mine
                return DualDict(mine, theirs, self._w, f'{self._name}[]')
        self._key(k)
        if mine is _MISSING:
            if default is _MISSING:
                raise KeyError(k)
            return default
        return mine

    def _whole(self) -> None:
        if self._w.counting():
            if self._differ is None:
                self._differ = not _same(dict(dict.items(self)), self._l)
            if self._differ:
                self._w.count(self._why)

    def __getitem__(self, k):
        return self._value(k)

    def get(self, k, default=None):
        return self._value(k, default)

    def __contains__(self, k) -> bool:
        # Only whether the key is there is read: a miss only when that
        # differs (its value is compared when it is read).
        a = dict.__contains__(self, k)
        if self._w.counting() and a != (k in self._l):
            self._w.count(self._why)
        return a

    def __eq__(self, other):
        self._whole()
        return dict.__eq__(self, other)

    def __ne__(self, other):
        self._whole()
        return dict.__ne__(self, other)

    __hash__ = None

    def _read(name):
        def read(self, *args):
            self._whole()
            return getattr(dict, name)(self, *args)
        read.__name__ = name
        return read

    def __bool__(self) -> bool:
        # Only whether it is empty is read: a miss only when that differs.
        a = dict.__len__(self) > 0
        if self._w.counting() and a != bool(self._l):
            self._w.count(self._why)
        return a

    for _name in ('__iter__', '__len__', 'keys', 'values', 'items', 'copy',
                  '__or__', '__ror__', '__reversed__', '__reduce__'):
        if hasattr(dict, _name):
            locals()[_name] = _read(_name)
    del _name, _read

    def _changed(name):
        def change(self, *args, **kw):
            self._differ = None
            return getattr(dict, name)(self, *args, **kw)
        change.__name__ = name
        return change

    for _name in ('__setitem__', '__delitem__', 'update', 'clear', 'popitem', '__ior__'):
        locals()[_name] = _changed(_name)
    del _name, _changed

    def setdefault(self, k, default=None):
        self._key(k)
        self._differ = None
        return dict.setdefault(self, k, default)

    def pop(self, k, *default):
        self._key(k)
        self._differ = None
        return dict.pop(self, k, *default)

    def __repr__(self) -> str:
        return f'DualDict({dict(dict.items(self))!r})'


class CountedAttr:
    """A value decided before the first page that differs between the
    sites and is not a set or a mapping: every read counts a miss."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.why = f'differs: {name}'

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        obj.__dict__['_both'].count(self.why)
        try:
            return obj.__dict__[self.name]
        except KeyError:
            raise AttributeError(self.name) from None

    def __set__(self, obj, value) -> None:
        obj.__dict__[self.name] = value


class _NoMemo(dict):
    """A memo that keeps nothing: every answer is worked out again from the
    watched values, so each read is compared again (`dual_kin`)."""

    def __setitem__(self, k, v) -> None:
        pass

    def setdefault(self, k, default=None):
        return default


def dual_kin(mine, theirs, watch: Watch, name: str = '_family_kin'):
    """`mine`, the family site's family graph (`_lib.KinshipGraph`), read
    through watchers: every value in it answers as the family site's and
    counts a miss when `theirs`, the preview's graph, holds another value
    for the same person (`DualDict`, `DualSet`). Its remembered answers
    (who a person's ancestors and children are) are not kept, so each is
    worked out again through the watchers on every read."""
    inverse_mine = _graph_children(mine)
    inverse_theirs = _graph_children(theirs)
    for part in ('people', 'genetic_parents', 'other_parents', 'spouses', 'adjacency'):
        setattr(mine, part, DualDict(getattr(mine, part), getattr(theirs, part), watch,
                                     f'{name}.{part}'))
    mine.half_sibling_pairs = DualSet(mine.half_sibling_pairs, theirs.half_sibling_pairs,
                                      watch, f'{name}.half_sibling_pairs')
    mine._ancestor_memo = _NoMemo()
    mine._children_memo = DualDict(inverse_mine, inverse_theirs, watch, f'{name}.children')
    return mine


def _graph_children(graph) -> dict:
    """Who each person in `graph` is a genetic parent of
    (`KinshipGraph.genetic_children`, for every person at once)."""
    out: dict = {}
    for child, parents in dict.items(graph.genetic_parents):
        for p in parents:
            out.setdefault(p, set()).add(child)
    return out


# -- values worked out as the build goes --------------------------------------

class TaintDict(dict):
    """A memo or a list worked out on first use (a dict the builder keeps).
    It answers as the dict it replaces. A value worked out while a miss was
    counted (or for the family site's words alone) is marked, and reading
    it counts a miss. A value kept while the preview's words are worked out
    goes into a layer of its own, read only by the preview's words, so the
    family site's builder reads exactly what it reads when built alone."""

    def __init__(self, data, watch: Watch, name: str) -> None:
        super().__init__(data)
        self._w = watch
        self._why = f'kept: {name}'
        self._site_keyed = name in SITE_KEYED
        self._twin_method = MEMO_TWIN.get(name)
        self._tags: dict = {}
        self._pending: dict = {}
        self._over: dict = {}
        self._over_tags: dict = {}

    # - reads -

    def _seen(self, k, found: bool, layer: str) -> None:
        w = self._w
        if not found:
            self._pending[k] = w.mark()
            return
        tags = self._over_tags if layer == 'over' else self._tags
        tag = tags.get(k)
        if tag is not None and layer == 'base' and self._twin_method and w.counting() \
                and self._twin_agrees(k):
            self._tags[k] = tag = None
        if tag is not None:
            w.read_tag(tag, self._why)

    def _twin_agrees(self, k) -> bool:
        """Does the preview builder's answer for `k` (`MEMO_TWIN`) equal
        the family site's entry?"""
        twin = self._w.twin
        if twin is None:
            return False
        try:
            theirs = getattr(twin, self._twin_method)(k)
        except Exception:  # noqa: BLE001 (not worked out counts as not the same)
            return False
        return _same(dict.get(self, k, _MISSING), theirs)

    def _lookup(self, k):
        """(layer, value) for `k` as the current words see it."""
        if self._w.other():
            v = self._over.get(k, _MISSING)
            if v is not _MISSING:
                return 'over', v
        v = dict.get(self, k, _MISSING)
        return ('base', v) if v is not _MISSING else (None, _MISSING)

    def __getitem__(self, k):
        layer, v = self._lookup(k)
        self._seen(k, layer is not None, layer)
        if layer is None:
            raise KeyError(k)
        return v

    def get(self, k, default=None):
        layer, v = self._lookup(k)
        self._seen(k, layer is not None, layer)
        return default if layer is None else v

    def __contains__(self, k) -> bool:
        layer, _v = self._lookup(k)
        self._seen(k, layer is not None, layer)
        return layer is not None

    def _whole(self) -> None:
        """A read of the whole mapping: a miss when any value in it is
        marked."""
        w = self._w
        if any(t is not None for t in self._tags.values()) or (
                w.other() and any(t is not None for t in self._over_tags.values())):
            w.count(self._why)

    def _merged(self):
        if self._w.other() and self._over:
            return {**dict(self), **self._over}
        return None

    def __iter__(self):
        self._whole()
        m = self._merged()
        return iter(m) if m is not None else dict.__iter__(self)

    def __len__(self) -> int:
        self._whole()
        m = self._merged()
        return len(m) if m is not None else dict.__len__(self)

    def keys(self):
        self._whole()
        m = self._merged()
        return m.keys() if m is not None else dict.keys(self)

    def values(self):
        self._whole()
        m = self._merged()
        return m.values() if m is not None else dict.values(self)

    def items(self):
        self._whole()
        m = self._merged()
        return m.items() if m is not None else dict.items(self)

    # Python's own ways of reading a whole dict that skip the above.
    def copy(self) -> dict:
        return dict(self.items())

    def __or__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        out = self.copy()
        out.update(other)
        return out

    def __ror__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        out = dict(other)
        out.update(self.items())
        return out

    def __reversed__(self):
        return reversed(list(self.keys()))

    def __reduce__(self):
        return (dict, (self.copy(),))

    # - writes -

    def __setitem__(self, k, v) -> None:
        w = self._w
        since = self._pending.pop(k, None)
        tag = w.tag_for_write(since)
        if tag == 'own' and self._site_keyed:
            tag = w.tag_for_write(since, own_as_page=True)
        if w.other():
            self._over[k] = v
            self._over_tags[k] = tag
            return
        dict.__setitem__(self, k, v)
        self._tags[k] = tag
        if tag is None and isinstance(v, (dict, list, set)) and not v:
            # Kept empty, to be filled in: `memo[k] = out`, then `out[...]`.
            w.kept(self, k, v)

    def setdefault(self, k, default=None):
        layer, v = self._lookup(k)
        if layer is not None:
            self._seen(k, True, layer)
            return v
        self[k] = default
        return default

    def pop(self, k, *default):
        if self._w.other():
            if k in self._over:
                self._seen(k, True, 'over')
                self._over_tags.pop(k, None)
                return self._over.pop(k)
            # The family site's layer is never changed for the preview.
            found = dict.__contains__(self, k)
            self._seen(k, found, 'base')
            return dict.get(self, k, *default) if default else dict.__getitem__(self, k)
        layer, _v = self._lookup(k)
        self._seen(k, layer is not None, layer)
        self._tags.pop(k, None)
        return dict.pop(self, k, *default)

    def __delitem__(self, k) -> None:
        if self._w.other():
            self._over.pop(k, None)
            self._over_tags.pop(k, None)
            return
        self._tags.pop(k, None)
        dict.__delitem__(self, k)

    def update(self, *a, **kw) -> None:
        for k, v in dict(*a, **kw).items():
            self[k] = v

    def __ior__(self, other):
        self.update(other)
        return self

    def popitem(self):
        k = next(reversed(self))
        return k, self.pop(k)

    def clear(self) -> None:
        if self._w.other():
            self._over.clear()
            self._over_tags.clear()
            return
        self._tags.clear()
        self._pending.clear()
        dict.clear(self)


class TaintSet(_WatchedSet):
    """`TaintDict` for a set the builder keeps and adds to as it goes."""

    __slots__ = ('_s', '_w', '_why', '_tags', '_pending', '_over', '_over_tags')

    def __init__(self, data, watch: Watch, name: str) -> None:
        self._s = set(data)
        self._w = watch
        self._why = f'kept: {name}'
        self._tags: dict = {}
        self._pending: dict = {}
        self._over: set = set()
        self._over_tags: dict = {}

    def __contains__(self, x) -> bool:
        w = self._w
        if w.other() and x in self._over:
            w.read_tag(self._over_tags.get(x), self._why)
            return True
        if x in self._s:
            w.read_tag(self._tags.get(x), self._why)
            return True
        self._pending[x] = w.mark()
        return False

    def _whole(self) -> None:
        if any(t is not None for t in self._tags.values()) or (
                self._w.other() and any(t is not None for t in self._over_tags.values())):
            self._w.count(self._why)

    def _seen_whole(self) -> set:
        self._whole()
        if self._w.other() and self._over:
            return self._s | self._over
        return self._s

    def __iter__(self):
        return iter(self._seen_whole())

    def __len__(self) -> int:
        return len(self._seen_whole())

    def add(self, x) -> None:
        w = self._w
        tag = w.tag_for_write(self._pending.pop(x, None))
        if w.other():
            if x not in self._s:
                self._over.add(x)
                self._over_tags[x] = tag
            return
        if x not in self._s:
            self._tags[x] = tag
        self._s.add(x)

    def discard(self, x) -> None:
        if self._w.other():
            self._over.discard(x)
            return
        self._tags.pop(x, None)
        self._s.discard(x)

    def remove(self, x) -> None:
        if self._w.other():
            self._over.remove(x)
            return
        self._tags.pop(x, None)
        self._s.remove(x)

    def __repr__(self) -> str:
        return f'TaintSet({self._s!r})'

    # Emptying: the inherited ways loop until the set is empty, which in the
    # preview's words it never is (the family site's members stay).
    def clear(self) -> None:
        if self._w.other():
            # As `TaintDict.clear`: only what the preview's words added.
            self._over.clear()
            self._over_tags.clear()
            return
        self._tags.clear()
        self._pending.clear()
        self._s.clear()

    def __isub__(self, other):
        if other is self:
            self.clear()
            return self
        for x in list(other):
            self.discard(x)
        return self

    def pop(self):
        if self._w.other():
            raise RuntimeError(f'{self._why}: a member cannot be taken out of the family '
                               "site's set while the preview's words are worked out")
        x = next(iter(self))
        self.discard(x)
        return x


class GuardAttr:
    """A builder value worked out on first use and set as a whole
    (`self._x = ...`): marked like a `TaintDict` key, and kept apart when set
    while the preview's words are worked out."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.why = f'kept: {name}'

    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        d = obj.__dict__
        w: Watch = d['_both']
        name = self.name
        if w.other() and name in w.attr_overlay:
            tag = w.attr_tags.get('over:' + name)
            w.read_tag(tag, self.why)
            return w.attr_overlay[name]
        try:
            value = d[name]
        except KeyError:
            w.attr_pending[name] = w.mark()
            raise AttributeError(name) from None
        if value is None or value is False:
            w.attr_pending[name] = w.mark()
        w.read_tag(w.attr_tags.get(name), self.why)
        return value

    def __set__(self, obj, value) -> None:
        d = obj.__dict__
        w: Watch = d['_both']
        name = self.name
        tag = w.tag_for_write(w.attr_pending.pop(name, None))
        if w.other():
            w.attr_overlay[name] = value
            w.attr_tags['over:' + name] = tag
            return
        d[name] = value
        w.attr_tags[name] = tag
        if tag is None:
            w.kept(None, name, value)
        if tag in ('tainted', 'own') and name in TWIN_CHECKS:
            w.unverified.add(name)

    def __delete__(self, obj) -> None:
        obj.__dict__.pop(self.name, None)


def vouch(memo, key) -> None:
    """`memo[key]`, which the family site's words wrote on a page that read
    something that differs, is the same on both sites after all: its caller
    worked out the preview's value by the preview's own rules and found it
    equal. A later page that reads it is not "different" for its sake.
    Nothing else changes: the entry keeps the family site's value."""
    if isinstance(memo, TaintDict) and not memo._w.other() and dict.__contains__(memo, key):
        memo._tags[key] = None


def _wrap(value, watch: Watch, name: str):
    """A value the builder keeps, as its watched kind."""
    if type(value) is dict:
        return TaintDict(value, watch, name)
    if type(value) is set:
        return TaintSet(value, watch, name)
    return value


# -- setting a family-site builder up to watch --------------------------------

@dataclass
class Setup:
    """What `watch_builder` found: the values that differ between the two
    sites' decisions (for the report and the tests)."""
    differing: list[str] = field(default_factory=list)


def watch_builder(builder, twin) -> Setup:
    """Watch `builder` (a family-site build keeping both sites' words, set
    up by `_keep_both_sites`) against `twin`, a preview builder prepared on
    the same records. Called once, after both have prepared, before the
    first page."""
    table = builder.slots
    watch = Watch(table)
    cls = type(builder)
    sub = type(f'{cls.__name__}Both', (cls,), {})
    builder.__class__ = sub
    d = builder.__dict__
    d['_both'] = watch
    watch.twin = twin
    found = Setup()
    theirs = twin.__dict__
    watch.known = set(d)
    for name in sorted(d):
        if name in NOT_WATCHED or name.startswith('__'):
            continue
        mine = d[name]
        other = theirs.get(name, _MISSING)
        if name in TWIN_FILLS and other is None and mine is not None:
            # Only the preview builder is filled in: the family site's build
            # is never changed for the watching.
            try:
                getattr(twin, TWIN_FILLS[name])()
                other = theirs.get(name, _MISSING)
            except Exception:  # noqa: BLE001 (not worked out counts as not the same)
                pass
        if other is _MISSING or not _same(mine, other):
            found.differing.append(name)
            if type(mine) in (set, frozenset) and isinstance(other, (set, frozenset)):
                d[name] = DualSet(mine, other, watch, name)
            elif type(mine) is dict and isinstance(other, dict):
                d[name] = DualDict(mine, other, watch, name)
            else:
                setattr(sub, name, CountedAttr(name))
            continue
        d[name] = _wrap(mine, watch, name)
        setattr(sub, name, GuardAttr(name))
    for name in LAZY_MEMOS:
        if name not in d:
            # Watched from the start, one entry at a time, rather than found
            # after the first page that made one (`watch_new_values`), which
            # would mark every entry that page wrote.
            d[name] = TaintDict({}, watch, name)
            setattr(sub, name, GuardAttr(name))
            watch.known.add(name)
    return found


def watch_new_values(builder) -> None:
    """Values a page added to the builder that `watch_builder` never saw
    (`self.__dict__.setdefault(...)`): watched from now on, and marked when
    a miss was counted on the page that made them."""
    d = builder.__dict__
    watch: Watch = d['_both']
    sub = type(builder)
    for name in list(d):
        if name in watch.known or name in NOT_WATCHED or name.startswith('__'):
            continue
        watch.known.add(name)
        tag = watch.tag_for_write(None)
        value = d[name]
        if isinstance(value, (TaintDict, TaintSet)):
            continue
        d[name] = _wrap(value, watch, name)
        if isinstance(d[name], TaintDict):
            d[name]._tags = {k: tag for k in d[name]}
        elif isinstance(d[name], TaintSet):
            d[name]._tags = {k: tag for k in d[name]._s}
        setattr(sub, name, GuardAttr(name))
        watch.attr_tags[name] = tag
        if tag in ('tainted', 'own') and name in TWIN_CHECKS:
            watch.unverified.add(name)


@contextlib.contextmanager
def other_site(builder, site: str):
    """Around the preview's words of a slot (`SlotTable.enter`): their
    warnings are put aside (the preview's own build gives its own)."""
    if site == builder.slots.own:
        yield
        return
    d = builder.__dict__
    kept = d['messages']
    d['messages'] = []
    try:
        yield
    finally:
        d['messages'] = kept


# -- what a page that is the same hands the preview ---------------------------

@dataclass
class Donation:
    """A record page the family site's build found "the same": the preview's
    copy of each file the page wrote, and the page's record, filled in with
    the preview's words."""
    key: str
    texts: dict[str, tuple[bytes, str | None]]       # site-relative path -> (packed text, newline)
    copies: dict[str, bytes]                        # site-relative path -> the file's bytes
    rec: dict
    reads: dict[str, object]                        # outside file -> (time, size) as read
    walks: dict[str, object]
    related: list | None = None                      # `_related_pending` entry, if any
    held: str | None = None                          # site-relative path of a held page


def pack(text: str) -> bytes:
    return zlib.compress(text.encode('utf-8'), 1)


def unpack(data: bytes) -> str:
    return zlib.decompress(data).decode('utf-8')


class Donations:
    """The pages a family-site build hands the preview's build, with what
    the family site's build began from (`started`), which the preview's
    must match to take any of them."""

    def __init__(self) -> None:
        self.pages: dict[str, Donation] = {}
        self.started: dict | None = None
        self.same = 0
        self.different = 0
        self.why: dict[str, int] = {}
        self.taken = 0
        # Which pages the preview's build took (for the tests and the report).
        self.taken_keys: list[str] = []
        self.refused: str | None = None

    def counts(self) -> dict:
        return {'same': self.same, 'different': self.different, 'taken': self.taken,
                'refused': self.refused, 'why': dict(sorted(self.why.items())),
                'taken_keys': sorted(self.taken_keys)}

    def start_over(self) -> None:
        """The family site's build starts its pages again (a quick build that
        turns into a full one): what the first pass handed over is dropped."""
        self.pages.clear()
        self.same = self.different = 0
        self.why.clear()

    def note(self, why: str | None) -> None:
        """Count one record page: the same on both sites, or why not."""
        if why is None:
            self.same += 1
        else:
            self.different += 1
            self.why[why] = self.why.get(why, 0) + 1

    def check(self, started: dict) -> None:
        """The preview's build began from `started`: unless it is what the
        family site's build began from, nothing is handed over."""
        if self.started is None or self.started != started:
            # An earlier reason (the family site was up to date, so it
            # handed nothing over) is the one to say.
            self.refused = self.refused or 'the records changed between the two builds'
            self.pages.clear()


@dataclass
class BothRun:
    """One site's part in `fha site --both`: the family site's build
    `gives` its pages that are the same; the preview's build takes them.
    `other_out` is the other site's folder."""
    gives: bool
    donations: Donations
    other_out: Path


# Which file of a page is which: the folders a record page's files go in.
PAGE_FOLDERS = ('persons/', 'sources/', 'places/', 'events/', 'data/')
COPIED_FOLDERS = ('assets/symbols/', 'assets/placeholders/')
FAMILY_SITE_ONLY = ('media/',)


def page_files_ok(files: list[str], texts: dict, copies: dict) -> str | None:
    """Why a page's files cannot be handed over as they are, or None: every
    file it wrote must be a page or data file whose words were kept for the
    preview, a tools' drawing copied as it is, or a family site picture."""
    for rel in files:
        if rel in texts or rel in copies:
            continue
        if rel.startswith(FAMILY_SITE_ONLY):
            continue
        return f'file not kept: {rel.split("/", 1)[0]}'
    return None


def shared_only_media_in(text: str) -> bool:
    """Does the preview's copy of a page link a family site picture?"""
    return 'media/' in text

