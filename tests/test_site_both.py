"""
test_site_both.py - `fha site --both`: the family site and the private
preview in one run (#746, item 4c).

What the owner gains: one command builds both folders. Each comes out
exactly as it would built on its own, byte for byte, so nothing private can
reach the family site through the preview, and the preview is never missing
anything. A record page the family site's build finds the same on both sites
is handed to the preview's build instead of being worked out again
(`tools/site_both.py`); any page that reads something private is not.

The rules these tests hold:
- each site from `--both` equals that site built alone, in a full build and
  in a quick build after an edit, with and without a photo catalog;
- a person who becomes living, or private, takes every page that reaches
  them out of the hand-over, and the family site still equals its own build;
- a page handed over is written exactly as the preview builds it (the
  hand-over itself: files, held "Related sources", the build record);
- `--both` refuses what it cannot do, in a plain sentence.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import index as index_mod  # noqa: E402
import site_background  # noqa: E402
import site_both  # noqa: E402
import site_own_pages  # noqa: E402
import site_shared  # noqa: E402
import site_status  # noqa: E402
from fha import _load_site_module  # noqa: E402
from site_equivalence import full_build_files, site_differences, site_files  # noqa: E402
from test_site_changed import (  # noqa: E402
    INTERVIEW, INTERVIEW_AUDIO, THOMAS, _fake_remux, _interview, write_photo_catalog)

site = _load_site_module()

# A person who has died, named on several pages of the example archive.
IDA = 'p-agg57k0gwy'
IDA_FILE = 'people/connections/castle__ida_mae_p-agg57k0gwy.md'
HAROLD = 'p-rmmj9y23wm'
HAROLD_FILE = 'people/connections/lindqvist__harold_p-rmmj9y23wm.md'


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


def _as_written(data: bytes, newline: str | None) -> str:
    """A page's text as the build holds it before writing it with
    `newline`."""
    text = data.decode('utf-8')
    if newline == '':
        return text
    text = text.replace(newline or os.linesep, '\n')
    assert site_shared.page_bytes(text, newline) == data
    return text


class _BothCase(unittest.TestCase):
    """A fresh, indexed copy of the example archive; `--both` builds into
    its usual two folders."""

    photos = False

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        self.prepare_archive()
        _quiet(index_mod.build_index, self.root, {})
        if self.photos:
            write_photo_catalog(self.root)
        self.shared_out = self.root / 'generated' / 'site'
        self.linked_out = self.root / 'generated' / 'site-linked'

    def prepare_archive(self) -> None:
        """Changes to the archive before its index."""

    def set_field(self, rel: str, old: str, new: str) -> None:
        path = self.root / rel
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='\n')

    def both(self, **kw) -> dict:
        out = _quiet(site.run_both, self.root, self.shared_out, self.linked_out, **kw)
        self.assertEqual(out['status'], 'ok', [out['shared'] and out['shared']['messages'],
                                              out['linked'] and out['linked']['messages']])
        return out

    def assert_each_site_as_alone(self) -> None:
        """Each folder equals its site built alone, beside it (the same
        depth, so links to the archive's files read the same)."""
        for out, linked in ((self.shared_out, False), (self.linked_out, True)):
            got = site_files(out)
            want = full_build_files(site, self.root, out, linked=linked)
            self.assertEqual(site_differences(got, want), [],
                             f'{"preview" if linked else "family site"} differs from its own build')


class BothEqualsAloneTests(_BothCase):

    def test_a_full_build_of_both_sites_equals_each_built_alone(self):
        out = self.both()
        counts = out['both']
        self.assertIsNone(counts['refused'])
        self.assertEqual(counts['same'] + counts['different'],
                         sum(1 for _ in (self.shared_out / 'persons').glob('*.html'))
                         + sum(1 for _ in (self.shared_out / 'sources').glob('*.html'))
                         + sum(1 for _ in (self.shared_out / 'places').glob('*.html'))
                         + sum(1 for _ in (self.shared_out / 'events').glob('*.html')))
        # Some record pages read the same on both sites and are handed over
        # (a source whose files, scans and lines need no difference), and
        # none of them links a picture only the family site makes.
        self.assertGreater(counts['taken'], 0)
        # Person pages of a family all dead hand over, and so does the page
        # of a place whose records hold nothing back (Easton).
        kinds = {key.split(':', 1)[0] for key in counts['taken_keys']}
        self.assertTrue({'s', 'p', 'l'} <= kinds, kinds)
        self.assertIn('l:l-hs0wwyd15z', counts['taken_keys'])
        folders = {'s': 'sources', 'p': 'persons', 'l': 'places', 'e': 'events'}
        for key in counts['taken_keys']:
            kind, stem = key.split(':', 1)
            page = self.linked_out / folders[kind] / f'{stem}.html'
            self.assertNotIn('media/', page.read_text(encoding='utf-8'), key)
        self.assert_each_site_as_alone()

    def test_a_quick_build_of_both_after_an_edit_equals_each_built_alone(self):
        self.both()
        self.set_field(IDA_FILE, 'name: Ida Mae Castle', 'name: Ida Mae Castle\nnickname: Mae')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        self.assert_each_site_as_alone()


class TitleLinkTests(_BothCase):
    CLIPPING = 'sources/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p.md'

    def prepare_archive(self) -> None:
        path = self.root / self.CLIPPING
        lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
        at = next(i for i, ln in enumerate(lines) if ln.startswith('title:'))
        lines[at] = f'title: "Hunters return, lent by [[{IDA}]] (TODO ask where)"\n'
        path.write_text(''.join(ln for ln in lines if not ln.startswith('display_title:')),
                        encoding='utf-8', newline='\n')

    def test_a_title_follows_the_person_it_links(self):
        # Nothing but the title ties Ida to this clipping, so only the title
        # can tell a quick build that the pages listing it are out of date.
        self.both()
        self.assert_each_site_as_alone()
        page = Path('sources/s-ge9ac9h64p.html')
        self.assertIn('lent by Ida Mae Castle<', (self.shared_out / page).read_text(encoding='utf-8'))
        self.assertIn('lent by Ida Mae Castle (TODO ask where)', (self.linked_out / page).read_text(encoding='utf-8'))
        self.set_field(IDA_FILE, 'name: Ida Mae Castle', 'name: Ida May Castle')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.both(changed=True)
        self.assert_each_site_as_alone()
        self.assertIn('lent by Ida May Castle<', (self.shared_out / page).read_text(encoding='utf-8'))
        self.set_field(IDA_FILE, 'living: false', 'living: true')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        self.both()
        self.assert_each_site_as_alone()
        self.assertEqual([rel for rel, data in site_files(self.shared_out).items() if b'lent by Ida' in data], [])
        self.assertIn('lent by [Living Person]', (self.shared_out / page).read_text(encoding='utf-8'))


class FastReadTests(_BothCase):
    """A value the two sites decided differently, read whole the quick way
    (`set(x)`), still keeps the page that read it from being handed over:
    otherwise the preview would get the family site's answer."""

    def test_a_set_read_whole_the_quick_way_keeps_the_page_from_the_hand_over(self):
        out = self.both()
        taken = {k for k in out['both']['taken_keys'] if k.startswith('s:')}
        self.assertTrue(taken, 'no record page is handed over on the example archive')
        real = site._SiteBuilder.build_source_page
        read: list[str] = []

        def build_source_page(builder, sid, *a, **kw):
            pages = builder.__dict__.get('person_pages')
            if isinstance(pages, site_both.DualSet):
                # The family site and the preview list different people.
                read.append(sid)
                set(pages)
            return real(builder, sid, *a, **kw)
        with unittest.mock.patch.object(site._SiteBuilder, 'build_source_page',
                                        build_source_page):
            out = self.both(fresh=True)
        self.assertTrue(read)
        self.assertEqual([k for k in out['both']['taken_keys'] if k.startswith('s:')], [])
        self.assert_each_site_as_alone()


class WatchedValueTests(unittest.TestCase):
    """The watchers themselves: every way of reading a value the two sites
    see differently counts, so no page that read it is handed over."""

    def setUp(self) -> None:
        import site_slots
        self.table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        self.watch = site_both.Watch(self.table)

    def test_every_way_of_reading_a_differing_set_counts(self):
        reads = {
            'set()': lambda s: set(s), 'frozenset()': lambda s: frozenset(s),
            'sorted': sorted, 's -= x': lambda s: _isub({'b'}, s),
            's |= x': lambda s: _ior({'z'}, s), 'update': lambda s: {'z'}.update(s),
            'union': lambda s: {'z'}.union(s), 'isdisjoint': lambda s: {'z'}.isdisjoint(s),
            'issubset': lambda s: {'a'}.issubset(s), 'x | y': lambda s: s | {'z'},
            # Asked one member at a time: counts when a member asked differs.
            'y - x': lambda s: {'b', 'z'} - s, 'copy': lambda s: s.copy(),
            '==': lambda s: s == {'a'}, 'len': len,
        }
        for name, read in reads.items():
            with self.subTest(name):
                dual = site_both.DualSet({'a', 'b'}, {'a'}, self.watch, 'test')
                before = self.table.counted
                read(dual)
                self.assertGreater(self.table.counted, before)

    def test_a_differing_set_answers_as_the_family_sites(self):
        dual = site_both.DualSet({'a', 'b'}, {'a'}, self.watch, 'test')
        self.assertEqual(set(dual), {'a', 'b'})
        self.assertEqual(sorted(dual | {'c'}), ['a', 'b', 'c'])
        self.assertEqual({'a', 'c'} - dual, {'c'})
        self.assertIn('b', dual)

    def test_emptying_a_kept_set_ends_in_either_sites_words(self):
        import site_slots
        import threading

        def run(fn) -> None:
            done: list = []
            t = threading.Thread(target=lambda: done.append(fn()), daemon=True)
            t.start()
            t.join(5)
            self.assertTrue(done, f'{fn} never ended')

        def kept() -> site_both.TaintSet:
            s = site_both.TaintSet({'a', 'b'}, self.watch, 'kept')
            self.table.within(site_slots.LINKED, lambda: s.add('c'))
            return s

        for name, empty in (('clear', lambda s: s.clear()),
                            ('s -= s', lambda s: _isub(s, s))):
            with self.subTest(name):
                s = kept()
                run(lambda: self.table.within(site_slots.LINKED, lambda: empty(s)) or True)
                # The family site's members are never taken out for the preview.
                self.assertEqual(set(s._s), {'a', 'b'})
                s = kept()
                run(lambda: empty(s) or True)
                self.assertEqual(set(s._s), set())
        s = kept()
        with self.assertRaises(RuntimeError):
            self.table.within(site_slots.LINKED, s.pop)
        self.assertIn(s.pop(), {'a', 'b'})

    def test_a_memo_kept_empty_and_filled_in_after_a_miss_is_marked(self):
        memo = site_both.TaintDict({}, self.watch, 'memo')
        memo['k'] = out = []
        self.table.count('a page read something private')
        out.append('filled in from it')
        self.watch.segment()
        before = self.table.counted
        memo.get('k')
        self.assertGreater(self.table.counted, before)

    def test_a_value_set_whole_and_filled_in_after_a_miss_is_marked(self):
        class Builder:
            _cache = site_both.GuardAttr('_cache')
        b = Builder()
        b.__dict__['_both'] = self.watch
        b._cache = out = {}
        self.table.count('a page read something private')
        out['x'] = 1
        self.watch.segment()
        before = self.table.counted
        b._cache
        self.assertGreater(self.table.counted, before)


class PersonAndPlaceWatchTests(unittest.TestCase):
    """The watchers person and place pages read through: the family graph,
    a mapping of mappings, a memo entry vouched for, memos made on first
    use, and a claim filter asked one row at a time. Each counts a miss for
    exactly what differs, so a person page next to a living cousin is
    "different" and the page of a great-grandfather whose family is all
    dead is not."""

    def setUp(self) -> None:
        import site_slots
        self.table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        self.watch = site_both.Watch(self.table)

    def counts(self, read) -> bool:
        before = self.table.counted
        read()
        return self.table.counted > before

    def test_a_mapping_inside_a_mapping_is_compared_entry_by_entry(self):
        dual = site_both.DualDict({'p': {'name': 'Ida', 'kin': 'a'}, 'q': {'name': 'Ed'}},
                                  {'p': {'name': 'Ida', 'kin': 'b'}, 'q': {'name': 'Ed'}},
                                  self.watch, 'chart')
        self.assertFalse(self.counts(lambda: dual['q']['name']))
        self.assertFalse(self.counts(lambda: dual['p']['name']))
        self.assertTrue(self.counts(lambda: dual['p']['kin']))
        self.assertEqual(dual['p']['kin'], 'a')
        self.assertFalse(self.counts(lambda: 'p' in dual))
        self.assertTrue(self.counts(lambda: 'r' in site_both.DualDict({}, {'r': 1},
                                                                      self.watch, 'x')))

    def test_the_family_graph_counts_only_a_person_whose_family_differs(self):
        import _lib
        people = {p: {'name': p, 'sex': ''} for p in ('kid', 'mum', 'dad', 'cousin', 'aunt')}
        mine = _lib.KinshipGraph.from_edges(
            people, parent_edges=[('kid', 'mum', None), ('kid', 'dad', None)])
        theirs = _lib.KinshipGraph.from_edges(
            people, parent_edges=[('kid', 'mum', None), ('kid', 'dad', None),
                                  ('cousin', 'aunt', None)])
        graph = site_both.dual_kin(mine, theirs, self.watch)
        self.assertFalse(self.counts(lambda: graph.ancestors('kid')))
        self.assertFalse(self.counts(lambda: graph.genetic_children('mum')))
        # The preview knows the cousin's mother; the family site does not.
        self.assertTrue(self.counts(lambda: graph.ancestors('cousin')))
        self.assertTrue(self.counts(lambda: graph.genetic_children('aunt')))
        # Answers are not remembered, so asking again counts again.
        self.assertTrue(self.counts(lambda: graph.ancestors('cousin')))
        self.assertEqual(graph.ancestors('cousin'), {'cousin': 0})

    def test_an_entry_vouched_for_no_longer_marks_its_readers(self):
        memo = site_both.TaintDict({}, self.watch, 'memo')
        self.table.count('a page read something private')
        memo['k'] = 'worked out on that page'
        memo['j'] = 'also'
        self.watch.segment()
        site_both.vouch(memo, 'k')
        self.assertFalse(self.counts(lambda: memo['k']))
        self.assertTrue(self.counts(lambda: memo['j']))

    def test_a_memo_made_on_first_use_marks_only_entries_written_after_a_miss(self):
        class Builder:
            pass
        builder, twin = Builder(), Builder()
        builder.slots = self.table
        site_both.watch_builder(builder, twin)
        for name in site_both.LAZY_MEMOS:
            self.assertIsInstance(builder.__dict__[name], site_both.TaintDict, name)
        watch = builder.__dict__['_both']
        memo = builder.__dict__.setdefault('_claim_row_cache', {})
        memo['clean'] = 'worked out before the miss'
        self.table.count('a page read something private')
        memo['marked'] = 'worked out after it'
        watch.segment()
        self.assertFalse(self.counts(lambda: memo['clean']))
        self.assertTrue(self.counts(lambda: memo['marked']))

    def test_a_value_one_side_has_not_needed_yet_is_worked_out_before_comparing(self):
        # A large archive: the family site held back a merged record before
        # its first page, so it knows which survivors a living tombstone
        # holds back; the preview had not asked yet. Every person page read
        # the two as different and none was handed over.
        class Builder:
            def _living_survivors(self):
                if self._living_carried is None:
                    self._living_carried = {'p-survivor'}
                return self._living_carried
        builder, twin = Builder(), Builder()
        builder.slots = self.table
        builder._living_carried = {'p-survivor'}
        twin._living_carried = None
        found = site_both.watch_builder(builder, twin)
        self.assertNotIn('_living_carried', found.differing)
        self.assertFalse(self.counts(lambda: 'p-other' in builder._living_carried))
        self.assertTrue('p-survivor' in builder._living_carried)

    def test_a_claim_filter_asked_by_row_counts_only_the_rows_it_holds_back(self):
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.__dict__.update({'_both': self.watch, 'slots': self.table,
                                 '_cut_claim_ids': set(),
                                 '_claim_verdicts': {'c-held': site.CLAIM_WITHHELD}})
        self.assertTrue(builder._sql_filters_by_row())
        self.assertFalse(self.counts(lambda: builder._claim_withheld_here('c-shown')))
        self.assertTrue(self.counts(lambda: self.assertTrue(
            builder._claim_withheld_here('c-held'))))
        import site_slots
        # The preview keeps the claim, and asks nothing of the family site's filter.
        self.assertFalse(self.table.within(site_slots.LINKED,
                                           lambda: builder._sql_filters_by_row()))


def _isub(a: set, b) -> set:
    a -= b
    return a


def _ior(a: set, b) -> set:
    a |= b
    return a


class HeldBackScanTests(_BothCase):
    """A record with two scans, one of which the family site keeps home (it
    shows a living person): the preview's scans are worked out apart from
    the family site's, and nothing worked out for them is written into the
    family site's folder, not even a small copy nothing links to."""

    photos = True
    SCAN_DIR = 'documents/vital-record/calvin-hartley-marriage-1898_s-fb2345678c'
    SCAN = 'calvin-hartley-marriage-1898_s-fb2345678c'

    def prepare_archive(self) -> None:
        folder = self.root / self.SCAN_DIR
        shutil.copy2(folder / f'{self.SCAN}.jpg', folder / f'{self.SCAN}-back.jpg')
        self.set_field(
            'sources/vital-record/calvin-hartley-marriage-1898_s-fb2345678c.md',
            '    original_filename: calvin-harriet-marriage-1898.jpg\n',
            '    original_filename: calvin-harriet-marriage-1898.jpg\n'
            f'  - file: {self.SCAN_DIR}/{self.SCAN}-back.jpg\n'
            '    role: back\n')

    def setUp(self) -> None:
        super().setUp()
        import sqlite3
        rel = f'{self.SCAN_DIR}/{self.SCAN}-back.jpg'
        st = (self.root / rel).stat()
        conn = sqlite3.connect(str(self.root / '.cache' / 'photos.sqlite'))
        conn.execute('INSERT INTO photos(path, mtime, size, caption, edtf, source_id, group_id, '
                     'is_primary, variant_role) VALUES (?,?,?,?,?,?,?,?,?)',
                     (rel, st.st_mtime, st.st_size, None, None, 's-fb2345678c',
                      'STEM:back', 1, None))
        conn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                     (rel, 'p-c3erm9dtf3'))
        conn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                     (rel, 'p-c3erm9dtf3', 'keyword'))
        conn.commit()
        conn.close()

    def test_a_scan_kept_home_leaves_nothing_in_the_family_site(self):
        self.both()
        self.assert_each_site_as_alone()


class NestedWordsTests(unittest.TestCase):
    """The family site's words of a slot worked out inside the preview's
    words are the preview's work: nothing they do reaches the family site."""

    def test_a_family_site_write_inside_the_previews_words_is_refused(self):
        import site_slots
        table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        watch = site_both.Watch(table)
        self.assertFalse(watch.other())

        def write():
            self.assertTrue(watch.other())
            builder = site._SiteBuilder.__new__(site._SiteBuilder)
            builder.__dict__.update({'_both': watch, 'slots': table})
            with self.assertRaises(site_slots.CrossedSites):
                builder._no_preview_writes(Path('media/thumbs/x.jpg'))
        table.within(site_slots.LINKED, lambda: table.within(site_slots.SHARED, write))

    def test_a_slot_inside_one_sites_words_is_worked_out_for_that_site_only(self):
        import site_slots
        table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        ran: list[str] = []

        def text(site):
            def fn():
                ran.append(site)
                return site
            return fn
        inner = lambda: table.slot({s: text(s) for s in table.sites})  # noqa: E731
        self.assertEqual(table.within(site_slots.LINKED, inner), site_slots.LINKED)
        self.assertEqual(ran, [site_slots.LINKED])

    def test_preview_words_that_cross_into_the_family_site_are_a_miss(self):
        import site_slots
        table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))

        table.why = []

        def crosses():
            raise site_slots.CrossedSites('x')
        out = table.slot({site_slots.SHARED: lambda: 'family words', site_slots.LINKED: crosses})
        self.assertEqual(table.fill(out, site_slots.SHARED), 'family words')
        self.assertEqual(table.counted, 1)
        self.assertEqual(table.why, ['slot: crossed sites'])
        with self.assertRaises(site_slots.MissingSlotText):
            table.fill(out, site_slots.LINKED)


class PhotoInWritingTests(unittest.TestCase):
    """A picture the preview's words show in a life story is not noted as
    shown on the family site: the family site's photo page would otherwise
    name a story that does not show it there."""

    def test_the_previews_words_note_no_photo_in_the_writing(self):
        import site_slots
        table = site_slots.SlotTable(site_slots.SHARED, (site_slots.LINKED,))
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.__dict__.update({'_both': site_both.Watch(table), 'slots': table,
                                 '_page_label': 'persons/p-x.html', '_photo_seen_on': {}})
        builder._resolve_photo_ref = lambda ref: Path('photos/a.jpg')
        builder._path_group_key = lambda path: 'STEM:photos:a'
        builder._photo_page_groups = lambda: {'STEM:photos:a': []}
        table.within(site_slots.LINKED, lambda: builder._note_photo_in_writing('a.jpg'))
        self.assertEqual(builder._photo_seen_on, {})
        builder._note_photo_in_writing('a.jpg')
        self.assertEqual(builder._photo_seen_on, {'STEM:photos:a': ['persons/p-x.html#life-story']})


class BothWithPhotoCatalogTests(_BothCase):
    photos = True

    def test_with_a_photo_catalog_both_sites_equal_each_built_alone(self):
        out = self.both()
        # Photos marked as connected to a person are worked out once for
        # the whole site and checked against the preview's, so person
        # pages still hand over with a catalog.
        self.assertTrue(any(k.startswith('p:') for k in out['both']['taken_keys']))
        self.assert_each_site_as_alone()


class BothWithARecordingTests(_BothCase):
    """The page of a man heard on an interview plays it: a copy on the
    family site, the archive's own file in the preview. The players are made
    with the interview's page; built again without it, his page keeps each
    site's own."""

    def prepare_archive(self) -> None:
        which = shutil.which
        for patch in (
                unittest.mock.patch.object(site.shutil, 'which', lambda name, *a, **k: (
                    '/fake/bin/ffmpeg' if name == 'ffmpeg' else which(name, *a, **k))),
                unittest.mock.patch.object(site._SiteBuilder, '_remux_audio', _fake_remux)):
            patch.start()
            self.addCleanup(patch.stop)
        for rel, text in ((INTERVIEW_AUDIO, 'not really audio'),
                          (INTERVIEW, _interview(['p-2b3c4d5e6f'], recording_ok=True))):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text, encoding='utf-8', newline='\n')

    def test_a_speakers_page_keeps_each_sites_own_player(self):
        self.both()
        self.set_field('notes/research-log.md', '- date: 2026-06-12\n',
                       '- date: 2026-06-11\n  question: "[[p-2b3c4d5e6f]] at the mill"\n'
                       '  repository: FamilySearch\n  result: nil\n\n- date: 2026-06-12\n')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        done = self.both(changed=True)
        for result, out, src in ((done['shared'], self.shared_out, '../media/s-zz33333333/'),
                                 (done['linked'], self.linked_out, INTERVIEW_AUDIO)):
            self.assertIn('p:p-2b3c4d5e6f', result['rebuilt'])
            self.assertNotIn('s:s-zz33333333', result['rebuilt'])
            page = (out / 'persons' / 'p-2b3c4d5e6f.html').read_text(encoding='utf-8')
            player = page.partition('<audio id="rec-s-zz33333333-1"')[2].partition('</audio>')[0]
            self.assertIn(src, player)
        self.assert_each_site_as_alone()


class BothWithAStalePhotoCatalogTests(_BothCase):
    """The family site keeps its photo pages on an out-of-date catalog (a
    quick build after an edit), while the preview, built for the first
    time, has none: no page is handed to the preview with the family site's
    Photos link, which would lead to a page the preview does not have."""

    photos = True

    def test_the_preview_never_links_a_photos_page_it_does_not_have(self):
        _quiet(site.run_site, self.root, self.shared_out)
        self.assertTrue((self.shared_out / 'photos.html').is_file())
        self.set_field(THOMAS, 'He spent most of his adult life',
                       'He spent nearly all of his adult life')
        _quiet(index_mod.update_index, self.root, {}, changed=True)
        catalog = self.root / '.cache' / 'photos.sqlite'
        when = time.time() - 10_000
        os.utime(catalog, (when, when))
        out = self.both(changed=True)
        self.assertTrue(any('left as the last build made them' in m
                            for m in out['shared']['messages']), out['shared']['messages'])
        self.assertTrue((self.shared_out / 'photos.html').is_file())
        self.assertFalse((self.linked_out / 'photos.html').exists())
        got = site_files(self.linked_out)
        self.assertEqual([rel for rel, data in got.items()
                          if rel.endswith('.html') and b'photos.html' in data], [])
        want = full_build_files(site, self.root, self.linked_out, linked=True)
        self.assertEqual(site_differences(got, want), [], 'preview differs from its own build')


class PhotosMenuLinkTests(unittest.TestCase):
    """The menu's Photos link is one of the links each site works out for
    itself (`_menu_links_here`), so a family site that keeps its photo
    pages on an out-of-date catalog hands no page to a preview that has
    none: the two sites' links differ, and that is a miss."""

    def links(self, held: bool) -> dict:
        builder = site._SiteBuilder.__new__(site._SiteBuilder)
        builder.show_questions = False
        builder._shared_questions_cache = []
        builder._records_differ_cache = []
        builder._stories_page_built = lambda: False
        builder._photos_held = held
        builder._held_photos_in_menu = held
        builder._galleries = lambda: {}
        builder.own_pages = site_own_pages.OwnPages(ROOT / 'example-archive', Path('no-site'), linked=False)
        return builder._menu_links_here()

    def test_the_photos_link_is_compared_by_site(self):
        self.assertTrue(self.links(True)['has_photos'])
        self.assertFalse(self.links(False)['has_photos'])
        self.assertNotIn('has_photos', site._SiteBuilder._FOOTER_LINKS)


class MenuLinksTests(_BothCase):
    """The menu and footer links that hang on a whole-site list (Questions,
    Records differ, Stories) keep a page from the hand-over only when the
    two sites show them differently. On a large archive every record page
    read them as different, and none was handed over."""

    def assert_pages_handed_over(self, out: dict) -> None:
        counts = out['both']
        self.assertIsNone(counts['refused'])
        kinds = {key.split(':', 1)[0] for key in counts['taken_keys']}
        self.assertTrue({'s', 'p', 'l'} <= kinds, kinds)
        self.assertIn('l:l-hs0wwyd15z', counts['taken_keys'])
        self.assert_each_site_as_alone()


class QuestionsPageOnTests(MenuLinksTests):

    def prepare_archive(self) -> None:
        # The Questions page is on, but no question is marked to share: the
        # menu has no Questions link on either site.
        self.set_field('fha.yaml', 'site:\n', 'site:\n  questions_page: true\n')

    def test_the_questions_page_switch_alone_keeps_no_page_from_the_hand_over(self):
        self.assert_pages_handed_over(self.both())


class SharedQuestionTests(MenuLinksTests):

    def prepare_archive(self) -> None:
        # One question marked to share: the family site's footer links the
        # Questions page; the preview has no Questions page.
        self.set_field('fha.yaml', 'site:\n', 'site:\n  questions_page: true\n')
        self.set_field('notes/questions.md', '- refs: [p-s5a8g87at3, p-cd795c61e0]\n',
                       '- refs: [p-s5a8g87at3, p-cd795c61e0]\n- share: family\n')

    def test_a_footer_link_only_the_family_site_has_keeps_no_page_from_the_hand_over(self):
        out = self.both()
        self.assertTrue((self.shared_out / 'questions.html').is_file())
        self.assert_pages_handed_over(out)
        key = next(k for k in out['both']['taken_keys'] if k.startswith('s:'))
        rel = f'sources/{key[2:]}.html'
        self.assertIn('questions.html', (self.shared_out / rel).read_text(encoding='utf-8'))
        self.assertNotIn('questions.html', (self.linked_out / rel).read_text(encoding='utf-8'))


class WholeSiteListsWithMissesTests(MenuLinksTests):

    def test_lists_worked_out_from_private_records_keep_no_page_from_the_hand_over(self):
        # On a large archive the Records differ list and the newspapers
        # list read withheld claims and people while they are worked out,
        # and the preview's lists hold more (unreviewed claims), so the two
        # are never found equal after (`site_both.TWIN_CHECKS`).
        unequal = {k: v for k, v in site_both.TWIN_CHECKS.items()
                   if k not in ('_records_differ_cache', '_newspapers_cache')}

        def private_read(real):
            def read(builder, *a, **kw):
                if builder._both_watching():
                    builder._held_back('read a withheld claim')
                return real(builder, *a, **kw)
            return read
        with unittest.mock.patch.object(
                site._SiteBuilder, '_records_differ',
                private_read(site._SiteBuilder._records_differ)), \
            unittest.mock.patch.object(
                site._SiteBuilder, '_public_newspapers',
                private_read(site._SiteBuilder._public_newspapers)), \
            unittest.mock.patch.dict(site_both.TWIN_CHECKS, unequal, clear=True):
            out = self.both()
        self.assert_pages_handed_over(out)


class HandOverTests(_BothCase):
    """The hand-over itself: writing what was handed over, and the build
    record that lets the next quick build carry on. To cover more pages
    than the example archive hands over on its own, the preview's own copy
    of each page is put in what the family site's build hands over, and
    every page without "Related sources" is handed over."""

    def test_pages_handed_over_are_written_and_recorded_as_the_preview_builds_them(self):
        # The preview's own build, made beside the family site it links to.
        self.both()
        alone = self.root / 'generated' / 'site-linked-alone'
        recs: dict = {}
        real_journal = site._SiteBuilder._journal_unit

        def journal_unit(builder, key, rec):
            recs[key] = copy.deepcopy(rec)
            return real_journal(builder, key, rec)
        with unittest.mock.patch.object(site._SiteBuilder, '_journal_unit', journal_unit):
            _quiet(site.run_site, self.root, alone, linked=True)
        want = site_files(alone)
        shutil.rmtree(alone)
        real_give = site._SiteBuilder._give_page

        def give_page(builder, key, raw, problem, start):
            unit, rec = builder._both_unit, recs.get(key)
            pages = [r for r in (rec or {}).get('files', ())
                     if not r.startswith(site_both.COPIED_FOLDERS)]
            if (problem is not None or rec is None or not unit or set(pages) != set(unit['texts'])
                    or any(b'<!--fha-related-->' in want.get(r, b'<!--fha-related-->')
                           for r in pages)):
                return real_give(builder, key, raw, problem, start)
            with unittest.mock.patch.object(site._SiteBuilder, '_why_not_same',
                                            lambda *a: None):
                real_give(builder, key, raw, problem, start)
            given = builder._both_donations.pages.get(key)
            if given is not None:
                given.rec = copy.deepcopy(rec)
                given.texts = {r: (site_both.pack(_as_written(want[r], n)), n)
                               for r, (_t, n) in given.texts.items()}
        with unittest.mock.patch.object(site._SiteBuilder, '_give_page', give_page):
            out = self.both(fresh=True)
        self.assertGreater(out['both']['taken'], 0)
        self.assertEqual(out['both']['taken'], len(out['both']['taken_keys']))
        self.assert_each_site_as_alone()
        # The record of the handed-over pages lets a quick build carry on
        # (one that builds, not one that stops at once with nothing to do).
        self.both(changed=True, early_exit=False)
        self.assert_each_site_as_alone()

    def test_nothing_is_handed_over_when_the_folders_are_not_side_by_side(self):
        out = _quiet(site.run_both, self.root, self.shared_out,
                     self.root / 'elsewhere' / 'deeper' / 'site-linked')
        self.assertEqual(out['status'], 'ok')
        self.assertEqual(out['both']['taken'], 0)
        self.assertIn('side by side', out['both']['refused'])

    def test_nothing_is_handed_over_when_the_records_change_between_the_builds(self):
        real = site._site_payload

        def payload(root, out_dir, **kw):
            if kw.get('linked'):
                self.set_field(HAROLD_FILE, 'name: Harold', 'name: Harold')
                (self.root / HAROLD_FILE).touch()
                path = self.root / HAROLD_FILE
                st = path.stat()
                import os
                os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            return real(root, out_dir, **kw)
        with unittest.mock.patch.object(site, '_site_payload', payload):
            out = _quiet(site.run_both, self.root, self.shared_out, self.linked_out)
        self.assertEqual(out['both']['taken'], 0)
        self.assertIn('changed', out['both']['refused'])


class FlipTests(_BothCase):
    """A person who becomes living, or private: every page that reaches
    them is "different" (never handed over), and the family site still
    equals its own build."""

    def _pages_reaching(self, pid: str) -> set[str]:
        keys = set()
        for kind, folder in (('p', 'persons'), ('s', 'sources'), ('l', 'places'), ('e', 'events')):
            for page in (self.linked_out / folder).glob('*.html'):
                if pid in page.read_text(encoding='utf-8'):
                    keys.add(f'{kind}:{page.stem}')
        return keys


class FlipToLivingTests(FlipTests):

    def prepare_archive(self) -> None:
        self.set_field(IDA_FILE, 'living: false', 'living: true')

    def test_every_page_reaching_a_living_person_is_different(self):
        out = self.both()
        reaching = self._pages_reaching(IDA)
        self.assertTrue(reaching)
        self.assertFalse(reaching & set(out['both']['taken_keys']))
        self.assertNotIn(IDA, ''.join(p.read_text(encoding='utf-8')
                                      for p in (self.shared_out / 'persons').glob('*.html')))
        self.assert_each_site_as_alone()


class FlipToPrivateTests(FlipTests):

    def prepare_archive(self) -> None:
        self.set_field(HAROLD_FILE, 'living: false', 'living: false\nrestricted: true')

    def test_every_page_reaching_a_private_person_is_different(self):
        out = self.both()
        reaching = self._pages_reaching(HAROLD)
        self.assertTrue(reaching)
        self.assertFalse(reaching & set(out['both']['taken_keys']))
        self.assert_each_site_as_alone()


class CalendarOnTests(_BothCase):
    """With the calendar on, each site gets its own thirteen calendar pages."""

    def prepare_archive(self) -> None:
        self.set_field('fha.yaml', '  timeline_record_pictures: true',
                       '  calendar: true\n  timeline_record_pictures: true')

    def test_both_sites_get_the_calendar_each_builds_alone(self):
        self.both()
        for out in (self.shared_out, self.linked_out):
            self.assertTrue((out / 'calendar.html').is_file())
            self.assertEqual(len(list((out / 'calendar').glob('*.html'))), 12)
        self.assert_each_site_as_alone()


class TranscriberNotesTests(_BothCase):
    """A transcript with working notes under `## Transcriber's notes`: the
    preview shows them and the family site does not, so its record page is
    "different" (never handed over) and each site equals its own build."""

    SID = 's-ge9ac9h64p'
    REL = ('documents/newspaper/1883-hunters-return-fairview_s-ge9ac9h64p/'
           '1883-hunters-return-fairview_s-ge9ac9h64p.txt')

    def prepare_archive(self) -> None:
        path = self.root / self.REL
        text = path.read_text(encoding='utf-8')
        path.write_text(text.rstrip('\n') + "\n\n## Transcriber's notes\n\n"
                        'Claim c-0000000001 was re-read; zz-working-note.\n',
                        encoding='utf-8', newline='\n')

    def test_the_notes_page_is_never_handed_over(self):
        out = self.both()
        self.assertNotIn(f's:{self.SID}', out['both']['taken_keys'])
        shared = (self.shared_out / 'sources' / f'{self.SID}.html').read_text(encoding='utf-8')
        linked = (self.linked_out / 'sources' / f'{self.SID}.html').read_text(encoding='utf-8')
        self.assertNotIn('zz-working-note', shared)
        self.assertIn('zz-working-note', linked)
        self.assert_each_site_as_alone()


class CommandTests(unittest.TestCase):
    """What `fha site --both` refuses, and how it runs in the background and
    shows in the status view."""

    def args(self, **kw) -> argparse.Namespace:
        base = dict(both=True, linked=False, out=None, swap=False, dry_run=False, step=None,
                    full=False, changed=False, fresh=False)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_both_refuses_what_it_cannot_do_in_plain_words(self):
        for kw, word in (({'linked': True}, '--linked'), ({'out': 'x'}, '--out'),
                         ({'swap': True}, '--swap'),
                         ({'step': 'pictures'}, 'pictures')):
            with self.subTest(kw=kw):
                said = site._both_refusal(self.args(**kw))
                self.assertIsNotNone(said)
                self.assertIn(word, said)
                self.assertNotIn('—', said)
        self.assertIsNone(site._both_refusal(self.args()))
        self.assertIsNone(site._both_refusal(self.args(both=False, linked=True)))
        # A dry run of both answers for each site in turn (test_site_dry_run).
        self.assertIsNone(site._both_refusal(self.args(dry_run=True)))

    def test_the_cli_refuses_before_building(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = site._cmd_site(self.args(linked=True, background=False, stop=False,
                                            status=False, watch=False))
        self.assertEqual(code, site.EXIT_FAILURE)
        self.assertIn('--both', err.getvalue())

    def test_the_background_build_keeps_both(self):
        flags = site_background.child_flags(Path('.'), self.args(full=True))
        self.assertIn('--both', flags)
        self.assertNotIn('--linked', flags)
        self.assertNotIn('--standalone', flags)
        self.assertIn('--full', flags)

    def test_the_status_view_shows_the_two_sites_as_parts_of_one_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            reporter = site_status.StatusReporter(Path(tmp), mode='standalone', view='none',
                                                  ticker=False, both=True)
            self.assertIn('part 1 of 2', reporter.title)
            self.assertIn('family site', reporter.title)
            reporter.next_site('linked')
            self.assertIn('part 2 of 2', reporter.title)
            self.assertIn('preview', reporter.title)
            self.assertEqual(reporter.mode, 'linked')

    def test_the_end_note_says_how_many_pages_were_worked_out_once(self):
        note = site._both_note({'same': 3, 'different': 5, 'taken': 3, 'refused': None})
        self.assertIn('3 record pages', note)
        self.assertIn('5 differ', note)
        self.assertIn('side by side', site._both_note({'refused': 'the two folders are not side by side'}))


if __name__ == '__main__':
    unittest.main()
