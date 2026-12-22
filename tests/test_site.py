"""
test_site.py - fha site (TOOLING §12: source, person, place, home pages and trees).

Builds a synthetic .cache/index.sqlite (and, where needed, .cache/photos.sqlite)
directly from index.py's / photoindex.py's DDL - the same pattern as
tests/test_packet.py - so the publication generator can be exercised without a
full archive fixture, exiftool, or a network. The prose/citation that `fha site`
reads from the record .md files is written to disk alongside the index rows.

`site.py`'s module stem collides with Python's stdlib `site`, so it is loaded by
path under the private name `fha_site` (the same trick fha.py uses).
"""

import argparse
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'tests'))

import _lib
import chart_cases
import site_pictures
from index import _DDL as INDEX_DDL
from photoindex import _DDL as PHOTOS_DDL
from _lib import (
    edtf_bounds, index_manifest_path, path_to_alias, photoindex_manifest_path,
    photoindex_record_manifest, record_path_manifest, render_person_body_scaffold,
    write_path_manifest,
)

_spec = importlib.util.spec_from_file_location('fha_site', ROOT / 'tools' / 'site.py')
site = importlib.util.module_from_spec(_spec)
sys.modules['fha_site'] = site
_spec.loader.exec_module(site)


def _tl_row_says(row: str, value: str) -> bool:
    """Whether a place timeline's line is the claim written `value`: its
    words (of three letters or more) and its year are all on the line,
    the year in the date column and the words in the line (plan W2)."""
    words = set(re.sub(r'<[^>]+>', ' ', row).split())
    return all(w in words for w in value.split() if len(w) > 2)


def _scandir_denying(unreadable: Path):
    """An os.scandir stand-in that refuses to list `unreadable`.

    The fault goes in at `os.scandir` because `os.walk` resolves it at call
    time on every supported Python - that is what makes the `onerror` seam
    observable here. chmod cannot produce this: CI runs as root, which ignores
    mode bits, and Windows has no equivalent.

    What this deliberately does NOT rely on: that pathlib's `rglob` reaches the
    disk the same way. It does on 3.11/3.12/3.14, but NOT on 3.10
    (pathlib routes through an accessor object that bound `os.scandir` at
    import time, so a later patch is invisible) and not on 3.13. So the
    injection does not reproduce the pre-fix `rglob` behaviour on every version
    we support - a regression back to `rglob` is still caught everywhere, but
    on 3.10 it is caught by the warning going missing rather than by the
    folder reading as empty.
    """
    real_scandir = os.scandir
    target = unreadable.resolve()

    def scandir(path='.'):
        try:
            denied = Path(path).resolve() == target
        except (TypeError, ValueError, OSError):
            denied = False
        if denied:
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


# Owner decision on #622: "Hand picked photos should show no matter what."
# A photo placed by hand (an embed, a profile_photo:, site.hero) ships where
# it was put, with a build warning naming the photo, the place and why.
HAND_PICKED_WARNING = 'because you placed it there'


def hand_picked_warnings(res, photo: str, why: str = '') -> list[str]:
    return [m for m in res['messages']
            if HAND_PICKED_WARNING in m and photo in m and why in m]


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        cache = self.archive_root / '.cache'
        cache.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(cache / 'index.sqlite'))
        self.conn.executescript(INDEX_DDL)
        self.conn.row_factory = sqlite3.Row
        self.out_dir = self.archive_root / '.cache' / 'site'

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    # - seeding -

    def _seed_person(self, pid, name='Test Person', *, living='false', tier='curated',
                     surname='Person', body='# Test Person\n', frontmatter_extra='', sex='M'):
        rel = f'people/{surname.lower()}__test_{pid}.md'
        path = self.archive_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        extra = f'{frontmatter_extra}\n' if frontmatter_extra else ''
        # newline='' - write the string's bytes exactly as given. Without it,
        # Python's own universal-newline translation on Windows would
        # re-translate a body that ALREADY contains literal '\r\n' (as the
        # Windows-editor placeholder test below constructs) into '\r\r\n' -
        # a corrupted sequence no real editor ever writes, and not what
        # these fixtures mean to test.
        path.write_text(f'---\nid: {pid}\nname: {name}\n{extra}---\n{body}',
                         encoding='utf-8', newline='')
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, path) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (pid, name, surname, sex, living, tier, 'active', rel),
        )

    def _seed_source(self, sid, title='A Source', *, source_type='census', restricted=0,
                     publication_ok=None, citation='A citation.', people=(), frontmatter=None):
        rel = f'sources/{source_type}/src_{sid}.md'
        path = self.archive_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if frontmatter is None:
            frontmatter = f'---\nid: {sid}\ntitle: {title}\nsource_type: {source_type}\ncitation: "{citation}"\n---\n\n## Claims\n'
        path.write_text(frontmatter, encoding='utf-8')
        self.conn.execute(
            'INSERT INTO sources(id, title, source_type, restricted, publication_ok, status, path) '
            'VALUES (?,?,?,?,?,?,?)',
            (sid, title, source_type, restricted, publication_ok, 'active', rel),
        )
        for pid in people:
            self.conn.execute(
                'INSERT INTO source_people(source_id, person_id) VALUES (?,?)', (sid, pid))

    def _keep_for_the_dead(self, sid):
        """Make `sid` a document kept for a dead woman's fact (SPEC §21): a
        record whose picture tags a living person names him, so without a
        kept fact it would stay out whole; with one its page stays, and its
        picture alone is held back by the living-tagged gate."""
        self.conn.execute("UPDATE sources SET source_type = 'vital-record' WHERE id = ?", (sid,))
        if self.conn.execute("SELECT 1 FROM persons WHERE id = 'p-dddddddddd'").fetchone() is None:
            self._seed_person('p-dddddddddd', 'Dora Dennis', surname='Dennis', sex='F')
        self._seed_claim('c-' + sid[2:], sid, 'residence', 'Dora lived here', date_edtf='1880',
                         persons=('p-dddddddddd',))

    def _seed_claim(self, cid, sid, ctype, value, *, status='accepted', date_edtf=None,
                    place_text=None, persons=(), confidence=None, reviewed=None, negated=0,
                    roles=None, date_min=None, subtype=None):
        """Seed one claim. `roles` is {person_id: role}, the `roles:` map as
        `fha index` stores it - which of the people a claim names plays which
        part (SPEC §8.3). Omit it for the legacy/unroled claim.

        date_min defaults to the naive January-1 widening of date_edtf (matches
        what real claims carry for a plain year), but a test can override it to
        construct the #128 shape - an uncertain/ranged date_edtf whose widened
        date_min lands in a different decade than the display date reads as.

        `subtype` is the relationship claim's nature (SPEC §8.2/§12.2 -
        `adoptive`/`step`/`foster`/`guardian`/... for a non-genetic parent-
        child edge, `biological` or unset for a genetic one)."""
        if date_min is None:
            date_min = (date_edtf or '')[:4] + '-01-01' if date_edtf else None
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, subtype, value, status, date_edtf, date_min, '
            'place_text, confidence, reviewed, negated) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            (cid, sid, ctype, subtype, value, status, date_edtf, date_min, place_text,
             confidence, reviewed, negated),
        )
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
                (cid, pid, pos, (roles or {}).get(pid)))

    def _seed_rel(self, pid, rel, other, *, claim_id='c-rrrrrrrrrr'):
        self.conn.execute(
            'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
            (pid, rel, other, claim_id))

    def _run(self, *, linked=False, dry_run=False, workbench=False):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        # #48: this synthetic index.sqlite is hand-built via raw DDL/INSERTs,
        # bypassing build_index/upsert_source - the only two places that
        # write the #48 path manifest - so without this, open_index_db's
        # additive manifest check finds no manifest at all and (correctly,
        # per the bootstrapping rule) reads every real file _seed_person/
        # _seed_source already wrote as newly "added", i.e. stale. Called
        # here, right before every call to run_site, so the manifest always
        # matches whatever real files that test actually created.
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        return site.run_site(self.archive_root, self.out_dir, linked=linked, dry_run=dry_run,
                             workbench=workbench)

    def _read(self, relpath):
        return (self.out_dir / relpath).read_text(encoding='utf-8')

    @staticmethod
    def _timeline_part(html):
        """Just the timeline's own lines: the place strip beside it and the
        life story's chapters repeat places and lines from it."""
        start = html.index('<div class="timeline">')
        # Up to the note under it, else up to Records, whose panel repeats
        # what each record says.
        ends = [e for e in (html.find('<p class="note glance-note', start),
                            html.find('<section id="records"', start)) if e != -1]
        part = html[start:min(ends) if ends else len(html)]
        # The places run down the timeline's edge, inside it (plan A).
        return re.sub(r'<p class="tl-place[^"]*"[^>]*>.*?</p>', '', part, flags=re.S)



def _run_with_tree_data(self, *, linked=False, dry_run=False, workbench=False):
    """Build the site, then write the family explorer's tree data the way
    person pages once did (`data/tree_{p}_descendants.json` and
    `_hourglass.json` for each person with a page and a family), straight
    from the engine (`_build_tree_data`). No page draws the explorer now;
    these tests keep its privacy rules proved for the page that will."""
    result = _Base._run(self, linked=linked, dry_run=dry_run, workbench=workbench)
    conn = site.open_index_db(self.archive_root, site._REQUIRED_TABLES, strict=False)
    try:
        builder = site._SiteBuilder(conn, self.archive_root,
                                    site.load_fha_yaml(self.archive_root, strict=False),
                                    self.out_dir, linked=linked)
        builder.prepare()
        data = self.out_dir / 'data'
        data.mkdir(parents=True, exist_ok=True)
        for pid in sorted(builder.person_pages):
            trees = {mode: builder._build_tree_data(pid, mode, site._DESCENDANT_TREE_MAX_HOPS,
                                                    builder.persons_dir)
                     for mode in ('descendants', 'hourglass')}
            if any(e['type'] in ('parent', 'child') for e in trees['descendants']['edges']):
                for mode, tree in trees.items():
                    (data / f'tree_{pid}_{mode}.json').write_text(
                        json.dumps(tree, indent=2, ensure_ascii=False), encoding='utf-8')
    finally:
        conn.close()
    return result


class SourcePageTests(_Base):
    def test_source_page_has_citation_claims_and_status(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', '1880 Census', citation='1880 U.S. Census, Kansas.',
                          people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived in Kansas',
                         status='accepted', date_edtf='1880', place_text='Kansas',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'Bookkeeper',
                         status='suggested', persons=('p-aaaaaaaaaa',))
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        html = self._read('sources/s-1111111111.html')
        self.assertIn('1880 U.S. Census, Kansas.', html)         # citation from .md
        self.assertIn('Lived in Kansas', html)
        self.assertIn('status-accepted', html)
        self.assertIn('status-suggested', html)                  # all statuses shown w/ badge
        self.assertIn('../persons/p-aaaaaaaaaa.html', html)      # person link in People column

    def test_standalone_shows_accepted_only_linked_shows_everything(self):
        # Owner decision 2026-07-22: the public snapshot publishes settled
        # facts only - accepted claims. a parked claim (looked at, not settled,
        # SPEC §8.1) is research state, withheld along with suggested and
        # rejected. --linked (developer preview / workbench) shows every
        # status with its badge.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Mixed Source', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Accepted fact',
                         status='accepted', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'Under review',
                         status='suggested', reviewed='2026-03-01', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'occupation', 'AI draft guess',
                         status='suggested', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-4444444444', 's-1111111111', 'occupation', 'Known wrong',
                         status='rejected', persons=('p-aaaaaaaaaa',))
        self._run(linked=False)
        public = self._read('sources/s-1111111111.html')
        self.assertIn('Accepted fact', public)
        self.assertNotIn('Under review', public)           # parked withheld (parked, not fact)
        self.assertNotIn('AI draft guess', public)         # suggested withheld
        self.assertNotIn('Known wrong', public)            # rejected withheld
        self._run(linked=True)
        dev = self._read('sources/s-1111111111.html')
        self.assertIn('Under review', dev)                 # linked shows everything
        self.assertIn('AI draft guess', dev)
        self.assertIn('Known wrong', dev)

    def test_accepted_low_confidence_claim_flagged_on_source_page(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Thin Source', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'Maybe a miller',
                         status='accepted', confidence='low', persons=('p-aaaaaaaaaa',))
        self._run(linked=False)
        public = self._read('sources/s-1111111111.html')
        self.assertIn('Maybe a miller', public)             # accepted-low still publishes
        self.assertIn('flag-low', public)                   # ...flagged, not silent
        self.assertIn('low confidence', public)

    def test_workbench_marks_parked_rows(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Mixed Source', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'Under review',
                         status='suggested', reviewed='2026-03-01',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        wb = self._read('sources/s-1111111111.html')
        self.assertIn('wb-parked', wb)                      # tinted row
        self.assertIn('status-suggested', wb)               # status word badge
        self.assertIn('status-suggested">not sure yet</span>', wb)  # status cell

    def test_parked_claims_are_not_promised_as_waiting_for_review(self):
        # The review queue lists only drafts nobody has looked at, so the
        # source and person pages must not count a parked claim as waiting.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Mixed Source', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'Under review',
                         status='suggested', reviewed='2026-03-01',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        self.assertNotIn('wait for', self._read('sources/s-1111111111.html'))
        self.assertNotIn('wb-pointer', self._read('persons/p-aaaaaaaaaa.html'))

    def test_missing_asset_listed_not_linked(self):
        self._seed_source('s-1111111111', 'Has Asset')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'documents/census/ghost.txt', 'page-1'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('file not available', html)

    def test_file_entry_note_adds_copy_letter_when_present(self):
        # #123: one continuous document with several same-role entries (a
        # household ledger, say) reads as indistinguishable when every
        # entry's note is the bare 'role: entry'. Once the indexer stops
        # dropping `copy:` on the floor (the source_files.copy fix, same
        # issue), the site's file-list note names the variant too - 'role:
        # entry · copy: b' - so same-role entries of one item are told apart
        # without needing per-file dates.
        self._seed_source('s-1111111111', 'Household Ledger', source_type='other')
        ledger_dir = self.archive_root / 'documents' / 'ledger'
        ledger_dir.mkdir(parents=True, exist_ok=True)
        (ledger_dir / 'entry-a.pdf').write_bytes(b'not a real pdf')
        (ledger_dir / 'entry-b.pdf').write_bytes(b'not a real pdf')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy) VALUES (?,?,?,?)',
            ('s-1111111111', 'documents/ledger/entry-a.pdf', 'entry', None))
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy) VALUES (?,?,?,?)',
            ('s-1111111111', 'documents/ledger/entry-b.pdf', 'entry', 'b'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('role: entry · copy: b', html)
        # The un-lettered sibling keeps the original, shorter note - no
        # 'copy: None' leaking through, and the two entries stay distinct.
        self.assertIn('role: entry</span>', html)

    def test_file_entry_note_includes_human_date_when_present(self):
        # #123, the schema's own worked example: a source whose files are
        # still facets of one piece of evidence (SPEC §7) but were not all
        # written on the same day - a household ledger whose entries span
        # months - can now give each `files:` entry its own `date:`
        # (SPEC §14), distinct from the source's own `source_date:`. Once
        # that value round-trips into source_files.date_edtf (tools/index.py),
        # the site's file note renders it human-readable and FIRST - '26
        # February 1916 · role: entry · copy: b' - so two same-role entries
        # of one ledger read as distinct by DATE, not just by an opaque copy
        # letter.
        self._seed_source('s-1111111111', 'Household Ledger', source_type='other')
        ledger_dir = self.archive_root / 'documents' / 'ledger'
        ledger_dir.mkdir(parents=True, exist_ok=True)
        (ledger_dir / 'entry-a.pdf').write_bytes(b'not a real pdf')
        (ledger_dir / 'entry-b.pdf').write_bytes(b'not a real pdf')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy, date_edtf) VALUES (?,?,?,?,?)',
            ('s-1111111111', 'documents/ledger/entry-a.pdf', 'entry', None, '1916-02-26'))
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy, date_edtf) VALUES (?,?,?,?,?)',
            ('s-1111111111', 'documents/ledger/entry-b.pdf', 'entry', 'b', '1916-06-03'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        # Undated-copy sibling: date first, no copy letter.
        self.assertIn('26 February 1916 · role: entry</span>', html)
        # Dated + copy-lettered sibling: date, then role, then copy - the two
        # files read as distinct on both axes at once.
        self.assertIn('3 June 1916 · role: entry · copy: b</span>', html)

    def test_file_entry_note_distinguishes_uncertain_date_from_approximate(self):
        # Codex review on PR #149 (P2): a `date: 1916?` (uncertain - "not sure
        # this is the right year") used to render through the same "about
        # {year}" prefix as `date: 1916~` (approximate - "this is a rough
        # guess"), misstating what the archive actually recorded on the
        # source page. The two markers must read as the two different things
        # they record - matching base.html's own date-notation legend, which
        # already explains `~` as "about this year" and `?` as "the year is
        # probably right but has not been confirmed".
        self._seed_source('s-1111111111', 'Uncertain Date Source', source_type='newspaper')
        clip_dir = self.archive_root / 'documents' / 'newspaper'
        clip_dir.mkdir(parents=True, exist_ok=True)
        (clip_dir / 'clipping-a.pdf').write_bytes(b'not a real pdf')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, date_edtf) VALUES (?,?,?,?)',
            ('s-1111111111', 'documents/newspaper/clipping-a.pdf', 'clipping', '1916?'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('1916 (unconfirmed) · role: clipping</span>', html)
        self.assertNotIn('about 1916', html)

    def test_missing_asset_note_keeps_date_and_role(self):
        # Codex review on PR #149 (P2): a dated file missing on disk used to
        # have its ENTIRE role_note (date/role/copy) replaced by the fixed
        # 'file not available in this build' message, discarding facts the
        # index still has even though only the FILE's presentability is
        # degraded, not the record of what it was.
        self._seed_source('s-1111111111', 'Has Asset', source_type='newspaper')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy, date_edtf) VALUES (?,?,?,?,?)',
            ('s-1111111111', 'documents/newspaper/ghost.pdf', 'clipping', 'b', '1916-02-26'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn(
            '26 February 1916 · role: clipping · copy: b · file not available in this build',
            html)

    def test_no_pillow_note_keeps_date_and_role(self):
        # Codex review on PR #149 (P2): a standalone build with Pillow
        # unavailable used to replace a dated photo's note with the fixed
        # 'image omitted (Pillow not installed)' message alone - a common,
        # supported configuration, not an edge case - dropping the date/role
        # the index still carries for it.
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, date_edtf) VALUES (?,?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front', '1916-02-26'))
        original = site._PIL_AVAILABLE
        site._PIL_AVAILABLE = False
        try:
            self._run(linked=False)
        finally:
            site._PIL_AVAILABLE = original
        html = self._read('sources/s-1111111111.html')
        # The family site names the file in words ('Front') and keeps the
        # date in the note; the `role:` key itself never shows there.
        self.assertIn(
            '26 February 1916 · image omitted (Pillow not installed)',
            html)
        self.assertIn('Front', html)
        self.assertNotIn('role: front', html)

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_failed_derivative_note_keeps_date_and_role(self):
        # Codex review on PR #149 (P2): the other standalone-image fallback -
        # Pillow present but the derivative fails (corrupt image, unsupported
        # format, locked file) - had the same bug: 'image could not be
        # processed' replaced the whole note instead of joining it.
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')   # not a decodable image
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, date_edtf) VALUES (?,?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front', '1916-02-26'))
        res = self._run(linked=False)
        self.assertTrue(
            any('could not build a web image' in m for m in res['messages']), res['messages'])
        html = self._read('sources/s-1111111111.html')
        self.assertIn(
            '26 February 1916 · image could not be processed',
            html)
        self.assertNotIn('role: front', html)

    def test_claims_table_value_scrubbed_but_workbench_prefill_keeps_raw(self):
        # #144 review finding 4: build_source_page passed the raw claim
        # value straight into the claims table - a source page could
        # publish a bare (C-xxxxxxxxxx) parenthetical the prose/timeline
        # scrub already keeps off every other page. The workbench "edit &
        # accept" prefill still needs the UNscrubbed original so a human
        # editing the claim sees exactly what is stored, not a lossy
        # display copy.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Lived in Kansas (C-4kx9m2p7qr) per the deed',
                         status='suggested', persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('Lived in Kansas per the deed', html)          # reader-facing cell: scrubbed
        self.assertIn('Lived in Kansas (C-4kx9m2p7qr) per the deed', html)  # wb prefill: raw


class SourceRedactionTests(_Base):
    def _setup_redactable(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                           body='# Jane\n## Biography\nSee [S-2222222222].\n')
        self._seed_source('s-1111111111', 'Public Source', people=('p-aaaaaaaaaa',))
        self._seed_source('s-2222222222', 'Restricted Source', restricted=1, people=('p-aaaaaaaaaa',))

    def test_restricted_source_no_page_standalone(self):
        self._setup_redactable()
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'sources' / 's-2222222222.html').exists())
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        bio = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn(site._RESTRICTED_LABEL, bio)               # reference redacted, not linked
        self.assertNotIn('sources/s-2222222222.html', bio)

    def test_restricted_source_page_in_linked(self):
        self._setup_redactable()
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'sources' / 's-2222222222.html').exists())
        bio = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('sources/s-2222222222.html', bio)          # linked, not redacted

    def test_publication_ok_false_redacted_standalone(self):
        self._seed_source('s-3333333333', 'No-Pub Source', publication_ok=0)
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'sources' / 's-3333333333.html').exists())

    def test_dna_source_redacted_standalone(self):
        self._seed_source('s-4444444444', 'DNA Source', source_type='dna')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'sources' / 's-4444444444.html').exists())


class PersonPageTests(_Base):
    def _setup_thomas(self):
        bio = ('# Thomas\n## Biography\n'
               'Thomas worked as a bookkeeper [S-1111111111] and married [P-bbbbbbbbbb].\n'
               'See also [S-9999999999].\n\n'
               '## Stories\nA tale worth keeping.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=bio)
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', tier='stub')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='other')
        self._seed_source('s-2222222222', 'Marriage Record', source_type='vital-record',
                          people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born about 1840',
                         status='accepted', date_edtf='1840', place_text='New York',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-2222222222', 'marriage', 'Married Margaret',
                         status='accepted', date_edtf='1871', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'residence', 'Lived in Fairview',
                         status='suggested', reviewed='2026-03-01', date_edtf='1880', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-4444444444', 's-1111111111', 'occupation', 'Bookkeeper (unreviewed)',
                         status='suggested', date_edtf='1880', persons=('p-aaaaaaaaaa',))
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')

    def test_person_page_all_sections(self):
        self._setup_thomas()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Life story</h2>', html)
        self.assertIn('Life at a glance</h2>', html)
        self.assertIn('Husband of', html)        # the family sentences
        self.assertIn('Records</h2>', html)
        # Summary block from accepted vitals
        self.assertIn('Born', html)
        self.assertIn('Married', html)
        # Stories section rendered
        self.assertIn('A tale worth keeping.', html)

    def test_ephemera_source_with_only_a_claim_link_still_surfaces(self):
        # SPEC #14 (round-3 Codex finding, PR #191 follow-up): an ephemera
        # source is invisible on person-scoped surfaces "as long as its
        # `## Claims` block also stays person-free too" - not unconditionally
        # just because frontmatter `people:` is empty. `_person_sources`
        # selects through claim_persons (any claim's own `persons:`) UNION
        # source_people (the frontmatter `people:` list) - so a source with
        # no source_people row (empty `people:`, the ephemera shape) but one
        # claim naming the person still shows up in that person's Sources
        # list. This documents the actual mechanism, not a bug: W134 only
        # flags a non-empty `people:` and cannot see this case; only a
        # `people:`-empty AND claims-empty ephemera source (the ordinary,
        # expected shape) is truly unreachable from any person's page.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Old Clipping', source_type='ephemera')  # people=() by default
        self._seed_claim('c-1111111111', 's-1111111111', 'note', 'Mentions Thomas in passing',
                         status='accepted', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Old Clipping', html)

    def test_negated_vital_not_rendered_as_positive_summary(self):
        # A --negated birth ("not born 1900") is a confirmed absence, not a
        # settled headline fact: `_person_summary` must not render it as
        # `Born 1900`, which would assert the very thing the claim denies.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'not born 1900',
                         status='accepted', date_edtf='1900', persons=('p-aaaaaaaaaa',),
                         negated=1)
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Born</dt>', html)

    def test_biography_token_swap(self):
        self._setup_thomas()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('../sources/s-1111111111.html', html)      # cited source appears (footnote list)
        self.assertIn('class="fn-ref"', html)                    # [S-id] in prose -> superscript footnote
        self.assertIn('Margaret Cole', html)                     # [P-id] -> name (stub, no link)
        self.assertNotIn('9999999999', html)                     # unresolved source id hidden, never shown raw

    def test_biography_strips_bare_claim_id_parenthetical(self):
        # #140: a bare `(C-xxxxxxxxxx)` parenthetical is an internal claim id
        # - meaningless and unlinked for a reader, and not the sanctioned
        # `[[C-xxxx]]` citation form - so it must never reach rendered prose.
        bio = ('# Thomas\n## Biography\n'
               'This session corroborates her birth on 9 September 1899 '
               '(C-4kx9m2p7qr); the family, then in Krakow, later emigrated.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=bio)
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('corroborates her birth on 9 September 1899', html)
        self.assertNotIn('C-4kx9m2p7qr', html)

    def test_biography_embed_caption_claim_id_is_scrubbed(self):
        # P2 (PR #158 follow-up): `_prose_to_html` routes a prose embed
        # (`![[S-id|Caption]]`) through `render_embed` BEFORE `_inline_html`
        # (and its per-span scrub) ever runs, so `_render_embed`'s caption
        # handling only HTML-escaped the caption - a claim id embedded in
        # it leaked into both the visible <figcaption> text and the image's
        # alt attribute. The embed TARGET (the S-id) is unaffected.
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not a real image - linked mode never decodes it')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        bio = ('# Thomas\n## Biography\n'
               '![[S-1111111111|Old photo (C-4kx9m2p7qr)]]\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=bio)
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('C-4kx9m2p7qr', html)
        self.assertIn('<figcaption>Old photo</figcaption>', html)
        self.assertIn('alt="Old photo"', html)

    def test_biography_wikilink_display_label_claim_id_is_scrubbed(self):
        # P2 (PR #158 follow-up): a labeled wikilink's display text
        # (`[[S-id|label]]`) reaches `render_token` via `_inline_html`'s
        # `wdisp` group, which the per-span scrub fix (#144 finding 3)
        # never covered - `render_token`'s source/person/place renderers
        # only HTML-escape the display text, so a claim id embedded in the
        # label leaked straight onto the reader-facing page. The link
        # TARGET (the S-id) must stay untouched so the citation still
        # resolves.
        bio = ('# Thomas\n## Biography\n'
               'See [[S-1111111111|the record (C-4kx9m2p7qr)]] for details.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=bio)
        self._seed_source('s-1111111111', 'Census')
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('C-4kx9m2p7qr', html)
        self.assertIn('>the record</a>', html)
        self.assertIn('../sources/s-1111111111.html', html)    # citation still resolves

    def test_biography_translates_before_date_bracket_in_prose(self):
        # #140: a raw `[..YYYY]` "before" bracket (SPEC §11) embedded mid-
        # sentence in a claim/biography's free text must render as the same
        # plain phrase the footer legend already uses for it (#131), not the
        # bracket/dot encoding verbatim.
        bio = ('# Thomas\n## Biography\n'
               'The family had emigrated [..1905], settling near Fairview.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=bio)
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('before 1905', html)
        self.assertNotIn('[..1905]', html)

    def test_timeline_excludes_unreviewed_includes_parked(self):
        # Linked/workbench timelines keep parked claims - clearly marked
        # as unconfirmed (owner decision 2026-07-22).
        self._setup_thomas()
        # A parked residence opens no town (place boxes read accepted
        # records), so a parked job carries the flag here (TOOLING §12,
        # "Life at a glance: one row per fact").
        self.conn.execute("UPDATE claims SET type = 'occupation', value = 'farmer' "
                          "WHERE id = 'c-3333333333'")
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Worked as a farmer', html)                  # parked present
        self.assertIn('flag-unconfirmed', html)                  # ...and marked
        self.assertNotIn('Bookkeeper (unreviewed)', html)        # suggested excluded from timeline
        self.assertIn('<span class="tl-date">1840</span>', html)  # each line dated
        self.assertIn('<span class="tl-date">1880</span>', html)

    def test_public_timeline_is_accepted_only_with_low_confidence_flag(self):
        # The published standalone timeline shows settled facts only; an
        # accepted low-confidence fact publishes with its flag (owner decision
        # 2026-07-22: "sometimes that's the best we ever get").
        self._setup_thomas()
        self._seed_claim('c-5555555555', 's-1111111111', 'occupation', 'Perhaps a miller',
                         status='accepted', confidence='low', date_edtf='1885',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Lived in Fairview', html)              # parked withheld publicly
        self.assertNotIn('flag-unconfirmed', html)
        self.assertIn('Perhaps a miller', html)                  # accepted-low publishes
        self.assertIn('flag-low', html)                          # ...flagged

    def _badge_legend_present(self, html):
        return 'class="note badge-legend-note"' in html

    def test_badge_legend_absent_when_no_badges_on_page(self):
        # #130: a family member reading a page with neither mark present must
        # not be handed an explanation for vocabulary that page never uses -
        # the legend is gated on has_qa_badges (site.py), not printed
        # unconditionally the way base.html's date-notation legend is.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived quietly',
                         status='accepted', date_edtf='1900', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('flag-low', html)
        self.assertNotIn('flag-unconfirmed', html)
        self.assertFalse(self._badge_legend_present(html))

    def test_badge_legend_appears_with_low_confidence_only(self):
        # An accepted low-confidence vital carries its flag in the Born/Died/
        # Married SUMMARY block too (#130's summary surface), which renders
        # ABOVE the legend (the legend sits by the Timeline heading, further
        # down the page) - so the legend's wording must not assume the flag
        # it explains is always below it on the page. This also confirms the
        # legend fires from a summary-only page even in a standalone build.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born about 1900',
                         status='accepted', confidence='low', date_edtf='1900',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('flag-unconfirmed', html)
        self.assertTrue(self._badge_legend_present(html))
        summary_idx = html.index('class="summary"')
        flag_idx = html.index('flag-low')
        legend_idx = html.index('class="note badge-legend-note"')
        self.assertTrue(summary_idx < flag_idx < legend_idx,
                        'the low-confidence flag must sit in the summary block, ABOVE the legend')
        legend = html[legend_idx:]
        self.assertIn('low confidence', legend)
        # Only the marks this page uses are explained: no "unconfirmed" here.
        self.assertNotIn('unconfirmed', legend)
        self.assertNotIn('below', legend)      # the wording must not assume the flag sits below it

    def test_badge_legend_appears_with_unconfirmed_only(self):
        # parked/"unconfirmed" only ever reaches linked or workbench
        # pages (never standalone), so this exercises that surface.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        # A parked job is a row of its own; a parked residence opens no
        # town (TOOLING §12, "Life at a glance: one row per fact").
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'farmer',
                         status='suggested', date_edtf='1900', reviewed='2026-08-20',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('flag-unconfirmed', html)
        self.assertIn('parked 2026-08-20', html)
        self.assertNotIn('flag-low', html)
        self.assertTrue(self._badge_legend_present(html))

    def test_badge_legend_appears_with_both_badges(self):
        self._setup_thomas()   # already carries a parked claim, made a job here
        self.conn.execute("UPDATE claims SET type = 'occupation', value = 'farmer' "
                          "WHERE id = 'c-3333333333'")
        self._seed_claim('c-5555555555', 's-1111111111', 'occupation', 'Perhaps a miller',
                         status='accepted', confidence='low', date_edtf='1885',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('flag-unconfirmed', html)
        self.assertIn('flag-low', html)
        self.assertTrue(self._badge_legend_present(html))
        # Exactly one legend, even though both marks appear (matches the
        # date-notation legend's own one-per-page posture, #131).
        self.assertEqual(html.count('class="note badge-legend-note"'), 1)

    def test_timeline_place_tag_omitted_when_sentence_already_states_it(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #127: the timeline was appending a bare "@ Place" tag even when the
        # claim's own sentence already named that place naturally moments
        # earlier ("moved to Millbrook to farm @ Millbrook"). Only append the
        # tag when the sentence does NOT already contain the place text.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved to Millbrook to farm', status='accepted',
                         date_edtf=None, place_text='Millbrook',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Moved to Millbrook to farm', html)
        self.assertNotIn('@ Millbrook', html)
        # Not duplicated as a second, separate mention either.
        self.assertEqual(html.count('Millbrook'), 1)

    def test_timeline_place_tag_rendered_as_prose_when_not_already_stated(self):
        # A place that genuinely differs from what the sentence already says
        # still needs to render (it may be a real field-selection bug worth
        # its own follow-up, but the timeline should still show it) - just as
        # natural prose ("at Placename"), not a bare "@ Placename" suffix.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'death',
                         'Died at Fairview, Illinois, on 5 July 1891',
                         status='accepted', date_edtf='1891',
                         place_text='Lexington, Missouri', persons=('p-aaaaaaaaaa',))
        # The workbench keeps every section; a shared page with this one fact
        # is the short layout, which leaves the timeline to Key facts.
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Died at Fairview, Illinois, on 5 July 1891', html)
        self.assertIn('in Lexington', html)   # the short name, after the word a town takes
        self.assertNotIn('@ Lexington, Missouri', html)

    def test_timeline_place_tag_omitted_when_only_punctuation_differs(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #127 again, the shape the archive actually produces: the registry
        # writes "Millbrook, NY" and the sentence writes "Millbrook NY". The
        # place is the same one said twice, so the trailing mention still has
        # to go - the comma is not a second fact.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved to Millbrook NY to farm', status='accepted',
                         date_edtf=None, place_text='Millbrook, NY',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Moved to Millbrook NY to farm', html)
        self.assertNotIn('at Millbrook, NY', html)

    def test_timeline_place_tag_omitted_when_sentence_states_only_the_leading_name(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #127 reopened (reopening comment example 1, paraphrased/genericized
        # per this project's convention of never using real family data in
        # test fixtures): PR #134's fix only changed the connector from "@"
        # to "at" - it never touched the underlying rule that the WHOLE
        # place label had to appear before the trailing tag was suppressed.
        # A sentence naming just a place's leading/common name (here, the
        # city) while the registry's fuller label adds a state qualifier
        # still read as "...in Millbrook at Millbrook, New York" - the city
        # named twice.
        #
        # Finding 1 follow-up: this claim carries no place_id (the common
        # case - most one-off claims never get a place registered), so
        # fully suppressing the trailing tag would delete "New York" from
        # the page with no link anywhere to recover it. The fix instead
        # prints the label's own remainder - everything from its first
        # comma onward - as a plain continuation of the sentence, not a
        # second "at Millbrook, New York" repeat.
        # ctype is deliberately NOT one of the vital types (_person_summary's
        # 'birth'/'death'/'marriage'/'baptism'/'burial') - those get their own
        # separate, structured summary row that also prints the place, which
        # would double-count "Millbrook" for a reason unrelated to this bug.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'event',
                         'The birth certificate was delivered at the Grange Hall '
                         'in Millbrook', status='accepted', date_edtf=None,
                         place_text='Millbrook, New York', persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('The birth certificate was delivered at the Grange Hall '
                      'in Millbrook, New York', html)     # remainder appended, not dropped
        self.assertNotIn('at Millbrook, New York', html)  # never a second, separate "at" tag
        self.assertEqual(html.count('Millbrook'), 1)      # named once, not doubled

    def test_timeline_place_tag_shows_remainder_for_unlinked_hierarchy_place(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # Finding 1 (P1, #127 reopened round-3 review): a genealogist writes
        # "Moved to Millbrook to farm" for a claim whose actual place is
        # "Millbrook, Dutchess County, New York" - but most one-off
        # residence/travel claims never get a place formally registered
        # (SPEC.md), so this claim carries `place_text` only, no
        # `place_id`. Before this fix, the prior commit's suppression
        # logic dropped the trailing tag entirely once it recognized
        # "Millbrook" in the sentence - Dutchess County and New York
        # vanished from the page with no link anywhere to recover them,
        # a real loss of information the record actually contains. The
        # fix prints the label's own remainder as a continuation of the
        # sentence instead.
        #
        # #180 post-merge follow-up, finding 2: the remainder is spliced in
        # right after "Millbrook" - the word it actually qualifies - not
        # tacked onto the very end of the sentence (after "to farm"), which
        # used to read as though "to farm" were somewhere in Dutchess
        # County rather than the county being a fact about Millbrook.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved to Millbrook to farm', status='accepted',
                         date_edtf=None, place_text='Millbrook, Dutchess County, New York',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Moved to Millbrook, Dutchess County, New York to farm', html)
        self.assertNotIn('Moved to Millbrook to farm, Dutchess County, New York', html)  # not appended past "to farm"
        self.assertNotIn('at Millbrook, Dutchess County, New York', html)  # not a second "at" repeat
        self.assertEqual(html.count('Millbrook'), 1)      # named once, not doubled

    def test_timeline_place_tag_omitted_when_sentence_states_the_home_name(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #127 reopened (reopening comment example 2, paraphrased): a
        # sentence already naming "the family home" still grew a trailing
        # "at the family home, Cook County, Illinois" - the home named
        # twice, once naturally and once as the leading words of the
        # "new" fact being appended.
        #
        # Finding 1 follow-up: no place_id here either, so the county/state
        # qualifier is not simply dropped.
        #
        # #180 post-merge follow-up, finding 2: the qualifier is spliced in
        # right after "the family home" itself, not tacked onto the very
        # end of the sentence (after "at age 79") - the old placement would
        # have made "at age 79" read as part of the Cook County qualifier.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Resided at the family home as of the 1920 census, at age 79',
                         status='accepted', date_edtf=None,
                         place_text='the family home, Cook County, Illinois',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Resided at the family home, Cook County, Illinois as of the '
                      '1920 census, at age 79', html)             # remainder sits right after the mention
        self.assertNotIn('at age 79, Cook County, Illinois', html)  # not appended past the whole sentence
        self.assertEqual(html.count('the family home'), 1)       # named once, not doubled

    def test_timeline_place_tag_omitted_for_reordered_compound_place_list(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #127 reopened (reopening comment example 3, paraphrased): a
        # "traveled through" sentence already spells out both countries and
        # all their cities, but the trailing tag repeated the exact same
        # place list verbatim - "...and France (Paris, Lyon) in 1920 ... at
        # Italy and France (Rome, Milan, Paris, Lyon)". This is not the
        # punctuation-only gap #127's original fix handled (a real word,
        # "and", separates the two countries in the sentence, and the two
        # sides are in different positions relative to their city lists), so
        # the old whole-label contiguous match could never bridge it. Once
        # the sentence already states the label's leading name ("Italy"),
        # the whole tag - reordering and all - is redundant. (Finding 1
        # follow-up: an "and"-coordinated compound has no natural
        # "remainder" the way a hierarchy does, so this shape keeps its
        # full-suppress-when-matched behavior even with no place_id here.)
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'event',
                         'Traveled through Italy (Rome, Milan) and France (Paris, Lyon) '
                         'in 1920', status='accepted', date_edtf=None,
                         place_text='Italy and France (Rome, Milan, Paris, Lyon)',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        # The line's own year sits beside it, so the sentence drops it.
        self.assertIn('Traveled through Italy (Rome, Milan) and France (Paris, Lyon)', html)
        self.assertNotIn('at Italy and France (Rome, Milan, Paris, Lyon)', html)
        self.assertEqual(html.count('Italy'), 1)   # named once, not doubled

    def test_timeline_place_tag_not_omitted_for_and_conjoined_place_name(self):
        # Adversarial-review follow-up to #127 reopened: the leading-component
        # fallback above treats a comma and the word "and" as the same kind of
        # split, both marking a droppable trailing qualifier. That is right for
        # a hierarchy (a county, a state - broader, so dropping it only loses
        # precision) but wrong for a coordinate pair like "Trinidad and
        # Tobago", where the two names TOGETHER are one country's name -
        # "Trinidad" alone is a different, ambiguous place (there is also a
        # Trinidad, Colorado and a Trinidad, Cuba). A sentence that only says
        # "Born in Trinidad" does not already name "Trinidad and Tobago", so
        # the trailing tag must still print in full rather than silently
        # narrowing the record's own country of origin down to one island.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'immigration',
                         'Born in Trinidad', status='accepted', date_edtf='1900',
                         place_text='Trinidad and Tobago', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Born in Trinidad', html)
        self.assertIn('in Trinidad and Tobago', html)   # full tag still prints
        self.assertIn('Tobago', html)                   # never silently dropped

    def test_timeline_place_tag_not_omitted_when_and_conjoined_part_unmentioned(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # Same root cause as the Trinidad/Tobago case above, on the exact
        # shape #127 reopened's own compound-list fix
        # (test_timeline_place_tag_omitted_for_reordered_compound_place_list,
        # above) was designed for: that test's sentence names BOTH countries
        # ("...Italy (Rome, Milan) and France (Paris, Lyon)..."), which was
        # the only shape it ever exercised. A sentence naming only ONE side
        # of an "and"-joined label ("Traveled to Italy", nothing about
        # France) must not have "France" suppressed along with the
        # already-stated "Italy" - only when EVERY coordinate part is
        # actually found in the sentence is the whole tag safe to drop.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'event',
                         'Traveled to Italy in 1920', status='accepted', date_edtf=None,
                         place_text='Italy and France', persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Traveled to Italy', html)
        self.assertIn('in Italy and France', html)   # full tag still prints
        self.assertIn('France', html)                # never silently dropped

    def test_timeline_place_tag_not_omitted_for_scattered_and_conjoined_mentions(self):
        # Codex's adversarial follow-up to #127 reopened (finding 2): the
        # coordinate-part check above only required each part of an
        # "and"-joined label to be found SOMEWHERE in the sentence
        # independently, with no requirement that they name the SAME event's
        # place together. "Born in Trinidad; a witness later traveled to
        # Tobago" satisfies two independent searches for "Trinidad" and
        # "Tobago" even though the sentence never once identifies the
        # compound country "Trinidad and Tobago" as the birthplace - it
        # names one island as the birthplace and a wholly different,
        # unrelated island in an unrelated later clause. The parts must
        # form one coordinated "part1 ... and ... part2" mention, not two
        # scattered, unrelated ones, before the trailing tag is safe to
        # suppress.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'immigration',
                         'Born in Trinidad; a witness later traveled to Tobago',
                         status='accepted', date_edtf='1900',
                         place_text='Trinidad and Tobago', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Born in Trinidad; a witness later traveled to Tobago', html)
        self.assertIn('in Trinidad and Tobago', html)   # full tag still prints, not suppressed

    def test_timeline_place_tag_omitted_for_oxford_comma_and_conjoined_mention(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # Adversarial review, round 4 audit: an ordinary Oxford-style comma
        # before "and" ("Trinidad, and Tobago") already matched fine against
        # a BARE compound label with no trailing qualifier - the whole-label
        # matcher joins words with a loose "any punctuation" gap. But the
        # identical phrasing, against a label carrying a trailing qualifier
        # ("Trinidad and Tobago, Caribbean" - falling through to the
        # coordinate-parts matcher since the whole label is never fully
        # stated), used to be silently rejected: the connective regex
        # allowed an elaborating parenthetical before "and" but not a plain
        # comma, so the tag never suppressed and the compound name printed
        # twice for no reason the sentence's own wording explains.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'immigration',
                         'Born in Trinidad, and Tobago', status='accepted', date_edtf=None,
                         place_text='Trinidad and Tobago, Caribbean', persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Born in Trinidad, and Tobago', html)
        self.assertNotIn('at Trinidad and Tobago, Caribbean', html)
        self.assertEqual(html.count('Trinidad'), 1)   # named once, not doubled

    def test_timeline_place_tag_not_omitted_when_leading_name_matches_an_unrelated_word(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #180 post-merge follow-up, finding 1 (P1, THE serious one): the
        # leading-component fallback above only ever tested whether the
        # place's leading name's WORDS occurred somewhere in the sentence -
        # with no check that the occurrence was actually functioning as a
        # PLACE there. Codex's concrete, real failure: a place's leading
        # name can just as easily be a person's SURNAME. "Washington" is
        # both the leading name of "Washington, D.C." and an ordinary
        # surname, so "Met George Washington while visiting" satisfied the
        # old bare word search on "George Washington" even though the
        # sentence never names any place at all - the claim's real
        # (different, unstated) location would be silently suppressed with
        # nothing printed in its place. (The sibling failure - a place-page
        # link wrongly wrapped around the person's own name when the place
        # is registered - is pinned in PlacePageTests below, where a
        # registered place is available to link.) Requiring a
        # place-indicating preposition ("in"/"at"/"to"/"from"/etc.)
        # immediately before the match closes this: "George Washington" has
        # no such word before "Washington" (it is "George", not "in"), so
        # the match must not count as a place mention - the full trailing
        # place tag has to print, exactly as if no leading-component match
        # had ever been found.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'event',
                         'Met George Washington while visiting', status='accepted',
                         date_edtf=None, place_text='Washington, D.C.',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Met George Washington while visiting', html)
        self.assertIn('visiting in Washington', html)   # the place still prints - never silently suppressed

    def test_timeline_place_tag_still_omitted_when_leading_name_has_real_place_context(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # Companion to the test above, pinning that finding 1's fix does not
        # over-tighten: a genuine place-indicating preposition right before
        # the same leading name still counts as a real mention, exactly as
        # every other test in this class already established for "to
        # Millbrook"/"at the family home"/etc. shaped sentences. No place_id
        # here (unlinkable), so "D.C." - the label's own droppable qualifier
        # - still has to survive as a spliced-in remainder (finding 2) right
        # after "Washington", not vanish and not print as a second, separate
        # "at Washington, D.C." tag.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'event',
                         'Attended a ceremony in Washington while visiting',
                         status='accepted', date_edtf=None,
                         place_text='Washington, D.C.', persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Attended a ceremony in Washington, D.C. while visiting', html)
        self.assertNotIn('while visiting at Washington, D.C.', html)  # not a second, separate trailing tag
        self.assertEqual(html.count('Washington'), 1)

    def test_timeline_place_remainder_spliced_after_mention_not_after_a_later_place(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #180 post-merge follow-up, finding 2 (P1, the other serious one):
        # Codex's concrete, real failure - a claim's sentence names the
        # claim's own (unlinked) place and THEN a second, unrelated place
        # later in the same sentence. The old code appended the unlinkable
        # place's remainder after the WHOLE rendered sentence rather than
        # after the mention it actually describes, so a value like "She
        # moved from Millbrook to Boston" with unlinked place_text
        # "Millbrook, Dutchess County, New York" rendered "...to Boston,
        # Dutchess County, New York" - read naturally, that says BOSTON is
        # in Dutchess County, New York, a wrong and misleading attribution
        # of a qualifier that was only ever about Millbrook. (Codex's own
        # example phrased this as "She left Millbrook for Boston" - adapted
        # here to "moved from ... to ..." so the claim's sentence still
        # carries the "from"-context finding 1 above now requires before a
        # leading-component match counts as a place mention at all; the
        # misattribution bug itself is identical either way.) The fix
        # splices the remainder in immediately after "Millbrook".
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'She moved from Millbrook to Boston', status='accepted',
                         date_edtf=None, place_text='Millbrook, Dutchess County, New York',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('She moved from Millbrook, Dutchess County, New York to Boston', html)
        self.assertNotIn('to Boston, Dutchess County, New York', html)  # never misattributed to Boston
        self.assertEqual(html.count('Millbrook'), 1)

    def test_timeline_place_remainder_keeps_a_genuine_parenthetical(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # #180 post-merge follow-up, finding 3 (P2): the remainder used to
        # be built from the SAME blanket parenthetical-stripping regex that
        # keeps a coordinated compound's own elaboration list ("(Rome,
        # Milan, Paris, Lyon)") from being mistaken for a hierarchy's
        # top-level comma - but a parenthetical sitting right in a place's
        # OWN leading name can be genuine, meaningful historical
        # information, not internal encoding to scrub (that is
        # `_scrub_internal_encoding`'s separate, unrelated job, and it has
        # already run on this text by the time the remainder is computed).
        # "Millbrook (formerly Oakville)" used to lose "(formerly Oakville)"
        # from the rendered remainder entirely, with no link anywhere on an
        # unlinkable claim to recover it.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved to Millbrook', status='accepted', date_edtf=None,
                         place_text='Millbrook (formerly Oakville), Dutchess County, New York',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Moved to Millbrook (formerly Oakville), Dutchess County, New York', html)
        self.assertEqual(html.count('Millbrook'), 1)   # named once, not doubled

    def test_timeline_place_text_internal_encoding_is_scrubbed_from_the_trailing_remainder(self):
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        # Adversarial review, round 4 audit (#140's own concern, extended):
        # every OTHER reader-facing free-text field on this page already
        # runs through `_scrub_internal_encoding` before it can reach a
        # rendered page - a claim's `value` text does, a source's prose
        # does - but `place_text` reached the trailing-remainder text (the
        # unlinkable-hierarchy continuation this branch's own earlier round
        # introduced) completely unscrubbed. A bare citation-id
        # parenthetical or an unedited `[..YYYY]` date bracket accidentally
        # left in place_text used to leak straight onto the page.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved to Millbrook to farm', status='accepted',
                         date_edtf=None,
                         place_text='Millbrook (C-4kx9m2p7qr), Dutchess County, [..1900]',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Dutchess County, before 1900', html)
        self.assertNotIn('C-4kx9m2p7qr', html)
        self.assertNotIn('[..1900]', html)

    def test_place_cell_internal_encoding_is_scrubbed(self):
        # Same leak, the OTHER reader-facing surface `_place_html` feeds
        # (the claims-table "place" cell, distinct from the timeline's
        # remainder text above) - a claim whose place is linkable (so the
        # timeline tag suppresses instead of printing a remainder) still
        # shows its place in the source's own claims table.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Moved somewhere to farm', status='accepted', date_edtf='1900',
                         place_text='Somewhere (C-4kx9m2p7qr)', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('C-4kx9m2p7qr', html)
        self.assertIn('Somewhere', html)

    def test_timeline_strips_bare_claim_id_parenthetical(self):
        # #140: same rendering bug as the Biography case, on the Timeline's
        # separate render path (_timeline_value_html) - a bare `(C-xxxxxxxxxx)`
        # parenthetical in a claim's value text must not reach the page.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth',
                         'Disputes her birth on 9 September 1899 (C-4kx9m2p7qr); '
                         'the family then in Krakow.', status='accepted',
                         date_edtf='1899', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Disputes her birth on 9 September 1899', html)
        self.assertNotIn('C-4kx9m2p7qr', html)

    def test_timeline_translates_before_date_bracket_in_prose(self):
        # #140: same bracket-translation bug as the Biography case, on the
        # Timeline's separate render path - a raw `[..YYYY]` "before" bracket
        # in a claim's value text must render as plain English, matching the
        # footer legend's own wording (#131), not the bracket/dot encoding.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'immigration',
                         'The family had emigrated [..1905], settling near Fairview.',
                         status='accepted', date_edtf='1900', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('before 1905', html)
        self.assertNotIn('[..1905]', html)

    def test_timeline_decades_stay_contiguous_despite_date_min_divergence(self):
        # #128: decade grouping reads the DISPLAY date (date_edtf, via
        # _decade_header), but sort order reads date_min - a different,
        # widened field (site.py:559's documented reason: an approximate date
        # would otherwise sort into the wrong decade). An uncertain date_edtf
        # ('193X') can widen to a date_min that sorts far from its own
        # decade's other entries, which used to split one decade into two
        # non-contiguous groups with another decade's heading between them.
        # Here date_min order is 1930, 1945, 1950 but decade order is
        # 1930s, 1940s, 1930s - exactly that shape.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        # Three jobs, each a row (TOOLING §12, "Life at a glance: one row
        # per fact").
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'miller',
                         status='accepted', date_edtf='1930', date_min='1930-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'clerk',
                         status='accepted', date_edtf='1945', date_min='1945-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'occupation', 'farmer',
                         status='accepted', date_edtf='193X', date_min='1950-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        start = html.index('<div class="timeline">')
        timeline_html = html[start:html.find('<h2', start)]
        # The timeline has no decade headings now (plan A), but the order
        # still reads the shown date: both 1930s lines come before 1945.
        self.assertEqual(re.findall(r'<h3>([^<]*)</h3>', timeline_html), [])
        self.assertLess(timeline_html.index('Worked as a miller'), timeline_html.index('Worked as a farmer'))
        self.assertLess(timeline_html.index('Worked as a farmer'), timeline_html.index('Worked as a clerk'))

    def test_timeline_undated_entries_get_their_own_heading(self):
        # #129: undated entries rendered directly beneath the most recent
        # decade heading with no heading of their own, so a reader scanning
        # by decade could mistake one for belonging to that decade. The
        # Python grouping already tags an undated group `decade: None`
        # (verified separately) - the gap is template-side: give that group
        # its own explicit "Undated" heading.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'miller',
                         status='accepted', date_edtf='1930', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'Worked as a farmer',
                         status='accepted', date_edtf=None, persons=('p-aaaaaaaaaa',))
        # Only the workbench keeps undated lines now (plan A4), after the
        # dated ones under their own heading.
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        start = html.index('<div class="timeline">')
        timeline_html = html[start:]
        self.assertIn('<h3>Undated</h3>', timeline_html)
        self.assertLess(timeline_html.index('Worked as a miller'), timeline_html.index('<h3>Undated</h3>'))
        self.assertLess(timeline_html.index('<h3>Undated</h3>'), timeline_html.index('Worked as a farmer'))
        # The shared and linked pages carry no undated line at all: not in
        # the timeline, and no "Also recorded, with no date" list under it.
        for linked in (True, False):
            self._run(linked=linked)
            page = self._read('persons/p-aaaaaaaaaa.html')
            self.assertNotIn('<h3>Undated</h3>', page)
            self.assertNotIn('Also recorded', page)
            self.assertNotIn('also-recorded', page)
            self.assertNotIn('Worked as a farmer', page[:page.index('id="records"')])

    def test_timeline_collects_every_undated_entry_under_one_heading(self):
        # The other half of #128, and the one #129's heading made visible: a
        # claim whose date the archive cannot read ('circa 1870' - the loose
        # hand-edit AGENTS.md says the tools must tolerate) has no decade but
        # DOES have a date_min, so it sorted with the 1870s while a genuinely
        # undated claim sorted last. The linear pass then opened an undated
        # group, closed it for the 1930s, and opened a second one - two
        # "Undated" headings on one page. Every dateless entry belongs to one
        # group, at the end.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'Unreadable date entry',
                         status='accepted', date_edtf='circa 1870', date_min='1870-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'residence', 'Dated entry',
                         status='accepted', date_edtf='1930', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'note', 'No date at all',
                         status='accepted', date_edtf=None, persons=('p-aaaaaaaaaa',))
        self._run(linked=True, workbench=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        start = html.index('<div class="timeline">')
        timeline_html = html[start:html.find('<h2', start)]
        self.assertEqual(re.findall(r'<h3>([^<]*)</h3>', timeline_html), ['Undated'])
        # A job whose year reads from its widened date is a row by that
        # year (TOOLING §12, "Life at a glance: one row per fact"); the
        # claim with no date at all is in the one Undated group.
        self.assertLess(timeline_html.index('Worked as an unreadable date entry'),
                        timeline_html.index('<h3>Undated</h3>'))
        self.assertLess(timeline_html.index('<h3>Undated</h3>'),
                        timeline_html.index('No date at all'))

    def test_timeline_keeps_date_order_within_a_decade(self):
        # #128 sorts a copy of the rows by decade before grouping; the sort
        # must be STABLE or it would trade a heading bug for an ordering bug.
        # Within one decade the rows keep the SQL's date_min order (January
        # before June), and an interval date groups by the decade it starts
        # in.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        # Jobs, each a row (TOOLING §12, "Life at a glance: one row per
        # fact"); a note makes none.
        self._seed_claim('c-1111111111', 's-1111111111', 'occupation', 'grocer',
                         status='accepted', date_edtf='1923-06', date_min='1923-06-01',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'occupation', 'baker',
                         status='accepted', date_edtf='1923-01', date_min='1923-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'occupation', 'farmer',
                         status='accepted', date_edtf='1852/1883', date_min='1852-01-01',
                         persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        start = html.index('<div class="timeline">')
        timeline_html = html[start:html.index('</div>', start)]
        self.assertEqual(re.findall(r'<h3>([^<]*)</h3>', timeline_html), [])
        self.assertLess(timeline_html.index('Worked as a farmer'), timeline_html.index('Worked as a baker'))
        self.assertLess(timeline_html.index('Worked as a baker'), timeline_html.index('Worked as a grocer'))

    def test_family_and_source_footnotes(self):
        self._setup_thomas()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Husband of', html)
        self.assertIn('Margaret Cole', html)
        # Records are a numbered list of human names, not raw [S-id] chips,
        # and inline citations are superscript refs into it.
        self.assertIn('<ul class="rrows rrows-person">', html)
        self.assertIn('id="fn-1"', html)
        self.assertIn('>Census</a>', html)                       # source shown by name
        self.assertIn('class="fn-ref"', html)                    # inline superscript ref
        self.assertNotIn('[S-1111111111]', html)                 # backend id never shown inline
        self.assertNotIn('<h3>census</h3>', html)                # no longer grouped by type
        self.assertNotIn('class="ids"', html)                    # person id line removed

    def test_summary_vitals_are_separate_dt_dd_pairs(self):
        # Win 3: Born / Married / Died must each read on its own line. The
        # `.summary` block has no dt/dd display override in design/styles.css
        # (dl/dt/dd default to block), so this is a markup check - one dt/dd
        # PAIR per vital, never two labels or two values sharing an element -
        # which is what actually makes each line separate on the page.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born',
                         status='accepted', date_edtf='1840', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-2222222222', 's-1111111111', 'marriage', 'Married',
                         status='accepted', date_edtf='1871', persons=('p-aaaaaaaaaa',))
        self._seed_claim('c-3333333333', 's-1111111111', 'death', 'Died',
                         status='accepted', date_edtf='1910', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Born</dt>', html)
        self.assertIn('Married</dt>', html)
        self.assertIn('Died</dt>', html)
        born_idx = html.index('Born</dt>')
        married_idx = html.index('Married</dt>')
        died_idx = html.index('Died</dt>')
        self.assertTrue(born_idx < married_idx < died_idx)
        # Each <dd> holds exactly its own vital's value - the next label never
        # bleeds into the previous value, which would read as one run-on line.
        self.assertIn('1840', html[born_idx:married_idx])
        self.assertNotIn('1871', html[born_idx:married_idx])

    def test_summary_vital_without_date_scrubs_claim_id_paren_in_free_text_value(self):
        # #144 review finding 4: a vital claim with no date_edtf falls back
        # to its free-text value for the Born/Died/Married summary line -
        # the one place a bare (C-xxxxxxxxxx) parenthetical could reach the
        # person summary unscrubbed, since every OTHER vital display uses
        # the structured date_edtf instead (in words on the shared site,
        # as stored in this linked preview).
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth',
                         'Born about harvest time (C-4kx9m2p7qr)',
                         status='accepted', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Born about harvest time', html)
        self.assertNotIn('C-4kx9m2p7qr', html)

    def _legend(self, html):
        """The date-notation legend paragraph on dates.html, tag to tag.

        Sliced exactly, rather than by a fixed character window, so a longer
        legend cannot quietly push a notation out of what the assertions can
        see.
        """
        self.assertIn('<p class="date-notation-note">', html)
        start = html.index('<p class="date-notation-note">')
        self.assertNotIn('<p class="date-notation-note">', html[start + 1:])
        # The note and the table of marks under it, up to the end of the article.
        return html[start:html.index('</article>', start)]

    def _date_link_target(self, relpath):
        """The page a built page's "How to read the dates" line opens,
        resolved from that page's own folder the way a browser opening the
        site from a folder would. Exactly one such line per page."""
        import re
        html = self._read(relpath)
        links = re.findall(r'<span class="footer-item date-notation-link"><a href="([^"]+)">How to read the dates</a></span>', html)
        self.assertEqual(len(links), 1, relpath)
        page = (self.out_dir / relpath).parent / links[0]
        self.assertTrue(page.resolve().is_file(), f'{relpath} links to a missing {links[0]}')
        return page.resolve()

    def test_ordinary_pages_link_the_date_notation_instead_of_repeating_it(self):
        # #489: the full paragraph used to fill the foot of every page. Each
        # page now carries one short line that opens the explanation, and the
        # link works from every folder depth.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'death', 'Died',
                         status='accepted', date_edtf='1891~', persons=('p-aaaaaaaaaa',))
        self._run()
        dates = (self.out_dir / 'dates.html').resolve()
        for rel in ('index.html', 'persons/p-aaaaaaaaaa.html', 'sources/s-1111111111.html'):
            html = self._read(rel)
            self.assertNotIn('date-notation-note', html, rel)
            self.assertNotIn('how certain they are', html, rel)
            self.assertEqual(self._date_link_target(rel), dates, rel)
        self.assertIn('id="how-to-read-the-dates"', self._read('dates.html'))

    def test_date_notation_legend_on_its_own_page_explains_the_marks(self):
        # #131: a person page that actually shows the shorthand (~ / X / /)
        # links to a page that explains it.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'death', 'Died',
                         status='accepted', date_edtf='1891~', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('1891~', html)          # the notation really is on this page, as written
        self._date_link_target('persons/p-aaaaaaaaaa.html')
        legend = self._legend(self._read('dates.html'))
        self.assertIn('~', legend)
        self.assertIn('193X', legend)         # the decade form, shown by example
        self.assertIn('decade', legend)
        self.assertIn('range', legend)

    def test_date_notation_legend_covers_every_spec_11_notation(self):
        # SPEC.md 11 is the list of date forms a record may hold, and `fha site`
        # prints date_edtf exactly as stored - so every mark in that table is a
        # mark a visitor can meet on a page. Derived from the table, not from
        # the legend's current wording: a notation the archive can store and the
        # legend cannot explain is the bug #131 reported, one form later.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_source('s-1111111111', 'Record', people=('p-aaaaaaaaaa',))
        # One claim per SPEC 11 row that carries a mark a reader must decode.
        for n, (cid, edtf) in enumerate((
                ('c-1111111111', '1850~'),            # Circa
                ('c-2222222222', '1850?'),            # Uncertain
                ('c-3333333333', '185X'),             # Decade
                ('c-4444444444', '[..1920]'),         # Before
                ('c-5555555555', '1871-02/1871-03'),  # Interval
        )):
            self._seed_claim(cid, 's-1111111111', 'event', f'Event {n}',
                             status='accepted', date_edtf=edtf, persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        legend = self._legend(self._read('dates.html'))
        for edtf, mark in (('1850~', '~'), ('1850?', '?'), ('185X', 'X'),
                           ('[..1920]', '[..'), ('[1920..]', '..]'),
                           ('1871-02/1871-03', '/')):
            # The page shows the stored form as written ...
            if edtf != '[1920..]':
                self.assertIn(edtf, html, f'{edtf} is not rendered on the page')
            # ... so the legend has to account for its mark.
            self.assertIn(mark, legend, f'the legend never explains {mark!r} ({edtf})')
        # The two hedges mean different things (SPEC 11 lists Circa and
        # Uncertain as separate rows); the legend must not collapse them.
        self.assertIn('confirmed', legend)
        self.assertIn('before', legend)
        self.assertIn('after', legend)

    def test_date_notation_link_reaches_source_home_and_workbench_pages(self):
        # The link is shared footer markup (base.html), so it travels to every
        # page that extends base.html, the workbench's included.
        self._seed_source('s-1111111111', 'A Source')
        self._run(linked=True)
        self._date_link_target('sources/s-1111111111.html')
        self._date_link_target('index.html')
        # The explanation page does not link to itself.
        self.assertNotIn('date-notation-link', self._read('dates.html'))
        self._run(workbench=True)
        self._date_link_target('sources/s-1111111111.html')

    def test_alt_names_and_tags_in_header(self):
        self._seed_person(
            'p-aaaaaaaaaa', 'Margaret Hartley', surname='Hartley',
            frontmatter_extra='name_at_birth: Margaret Cole\nalso_known_as: [Peggy]\ntags: [Civil War widow, Quilter]')
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('class="alt-names person-line"', html)
        self.assertIn('né Margaret Cole', html)                  # birth name keeps its word
        self.assertIn('also recorded as Peggy', html)            # also_known_as
        self.assertIn('Peggy', html)                             # also_known_as
        self.assertIn('class="tag-pill"', html)
        self.assertIn('Civil War widow', html)
        self.assertIn('Quilter', html)

    def test_research_notes_private_fence(self):
        body = ('# P\n## Research Notes\nPublic research note.\n\n'
                '<!-- private -->\nSecret hunch.\n<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'P', body=body)
        self._run(linked=True)
        linked = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Research notes</h2>', linked)
        self.assertIn('Public research note', linked)
        self.assertIn('Secret hunch', linked)                    # kept in the preview
        self._run(linked=False)
        standalone = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Public research note', standalone)
        self.assertNotIn('Secret hunch', standalone)             # dropped from the shared build
        self.assertNotIn('private -->', standalone)              # no raw marker leak

    def test_fencing_a_drafts_last_paragraph_keeps_the_whole_draft_off_the_site(self):
        # Round-1 review of #305: a fence around a draft's last paragraph,
        # marker included, erased the marker before the draft pass, and the
        # draft's first paragraph was published as accepted prose.
        body = ('# P\n## Biography\nHuman text.\n<!-- AI-ACCEPTED 2026-06-01 -->\n\n'
                'DRAFT-PARA-1.\n\n<!-- private -->\nDRAFT-PARA-2.\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x -->\n<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'P', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Human text.', html)
        self.assertNotIn('DRAFT-PARA-1', html)
        self.assertNotIn('DRAFT-PARA-2', html)

    def test_fence_opened_above_a_heading_holding_a_draft_keeps_his_biography(self):
        # Round-2 review of #305 (same input as the wikitree/packet tests).
        body = ('# P\n## Biography\nHe was born in 1875.\n\n'
                'HUMAN-LAST-BIO-PARA he kept bees.\n\n'
                '<!-- private -->\n## Research Notes\nDraft hunch.\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - v1 -->\n<!-- /private -->\n\n'
                '## Stories\nHUMAN-STORY.\n')
        self._seed_person('p-aaaaaaaaaa', 'P', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('HUMAN-LAST-BIO-PARA', html)
        self.assertIn('HUMAN-STORY', html)
        self.assertNotIn('Draft hunch', html)

    def test_fence_opened_above_the_stories_heading_holds_on_the_site(self):
        # Stories used to be fenced on its own, so an opener written above
        # its heading was not seen and the fenced story was published.
        body = ('# P\n## Biography\nHe kept bees.\n\n<!-- private -->\n## Stories\n'
                'FENCED-STORY about a living cousin.\n<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'P', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('He kept bees.', html)
        self.assertNotIn('FENCED-STORY', html)

    def test_nested_private_fence_stays_off_the_shared_site(self):
        body = ('# P\n## Research Notes\nPublic note.\n\n<!-- private -->\nouter\n'
                '<!-- private -->\ninner\n<!-- /private -->\nOUTER-TAIL-SECRET\n'
                '<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'P', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Public note.', html)
        self.assertNotIn('OUTER-TAIL-SECRET', html)

    def test_cp1252_person_record_in_linked_mode_degrades_and_names_the_cause(self):
        # Linked mode skips `prepare()`'s privacy pre-pass (standalone-only),
        # so this is the one mode where the page-building reads themselves -
        # `_person_prose` and `_person_header_meta` - are what meet a person
        # record saved in another codepage. Both must degrade (no crash, no
        # traceback) and both must say WHY in plain language, not raise
        # `UnicodeDecodeError` up through the page build.
        self._seed_person('p-aaaaaaaaaa', 'Margaret Hartley', surname='Hartley')
        broken = self.archive_root / 'people' / 'hartley__test_p-aaaaaaaaaa.md'
        broken.write_bytes(
            ('---\nid: p-aaaaaaaaaa\nname: Margaret Hartley\n'
             'name_at_birth: Margaret Cole\n---\n\n## Biography\n\nBorn in Kraków.\n')
            .encode('cp1252'))
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Born in', html)                 # prose withheld, not garbled
        self.assertNotIn('Margaret Cole', html)            # alt name withheld too
        messages = res['messages']
        self.assertTrue(
            any('hartley__test_p-aaaaaaaaaa.md' in m and "isn't saved as UTF-8 text" in m
                and 'skipping its prose' in m for m in messages), messages)
        self.assertTrue(
            any('hartley__test_p-aaaaaaaaaa.md' in m and "isn't saved as UTF-8 text" in m
                and 'alternate names and editorial tags' in m for m in messages), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)


class PersonRedactionTests(_Base):
    def test_living_person_no_page_standalone(self):
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Dead Dan', living='false',
                          body='# Dan\n## Biography\nKnew [P-aaaaaaaaaa] well.\n')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
        self.assertTrue((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists())
        dan = self._read('persons/p-bbbbbbbbbb.html')
        self.assertIn(site._LIVING_LABEL, dan)
        self.assertNotIn('persons/p-aaaaaaaaaa.html', dan)

    def test_unknown_living_treated_as_living(self):
        self._seed_person('p-aaaaaaaaaa', 'Unknown Ursula', living='unknown')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())

    def test_living_person_has_page_in_linked(self):
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())

    def test_stub_person_gets_a_page_like_anyone(self):
        # A stub follows the same rules as a curated person: a page when
        # dead, none when living (tests/test_site_stub_pages.py).
        self._seed_person('p-aaaaaaaaaa', 'Stubby', tier='stub')
        self._seed_person('p-bbbbbbbbbb', 'Living Stubby', tier='stub', living='true')
        for linked in (True, False):
            self._run(linked=linked)
            self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
            self.assertEqual((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists(), linked)

    def test_linked_shows_living_person_data(self):
        # Inverse of redaction: in --linked, a living person keeps their real
        # name and a working link (developer preview is unredacted).
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Dead Dan', living='false',
                          body='# Dan\n## Biography\nKnew [P-aaaaaaaaaa] well.\n')
        self._run(linked=True)
        dan = self._read('persons/p-bbbbbbbbbb.html')
        self.assertIn('Living Larry', dan)                       # real name, not redacted
        self.assertIn('href="p-aaaaaaaaaa.html"', dan)           # real link (sibling page)
        self.assertNotIn(site._LIVING_LABEL, dan)


class FamilyStripTests(_Base):
    """The compact parents/spouses/siblings/children list with its "+ add"
    links (`_person_family_strip`), now the workbench's alone: every other
    build says the family in sentences (FamilySentenceTests). Redaction here
    must mirror what `_build_family_wings`'s pedigree columns already do."""

    def test_family_strip_is_the_workbench_only(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley', living='false')
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', surname='Cole', living='false')
        self._seed_source('s-1111111111', 'Marriage Record', source_type='vital-record',
                          people=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Married Margaret Cole',
                         status='accepted', date_edtf='1871',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')

        self._run(linked=True, workbench=True)
        bench = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('class="family-strip"', bench)
        self.assertRegex(bench, r'<span class="fs-label">(<svg[^>]*>.*?</svg>)? ?Spouse</span>')
        strip = bench[bench.index('class="family-strip"'):]
        self.assertIn('Margaret Cole', strip[:strip.index('</nav>')])

        for linked in (True, False):
            self._run(linked=linked)
            page = self._read('persons/p-aaaaaaaaaa.html')
            self.assertNotIn('class="family-strip"', page)
            self.assertIn('Husband of <a href="p-bbbbbbbbbb.html">Margaret Cole</a>.', page)

    def test_family_strip_redacts_living_spouse_same_as_living_child(self):
        # The non-negotiable case: a living spouse must be redacted from
        # the standalone page exactly as a living child already is - both
        # omitted outright, both restored in --linked.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', living='false')
        self._seed_person('p-bbbbbbbbbb', 'Living Spouse', living='true')
        self._seed_person('p-cccccccccc', 'Living Child', living='true')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._seed_rel('p-aaaaaaaaaa', 'child', 'p-cccccccccc')

        self._run(linked=False)
        standalone = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Living Spouse', standalone)
        self.assertNotIn('Living Child', standalone)
        # Nobody survives redaction, so the family block is absent (not
        # shown empty), as the pedigree chart's all-redacted case is.
        self.assertNotIn('family-sentences', standalone)

        self._run(linked=True)
        linked = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Living Spouse', linked)
        self.assertIn('Living Child', linked)


class FamilySentenceTests(_Base):
    """The family at the head of a person page, written as sentences
    (`_person_family_sentences`, #606): "Son of ...", "Half-brother of ...",
    "Wife of A (first marriage; he died) and B (second marriage).", "Mother
    of N with A, and of D with B.", "Stepmother of W." On the shared site a
    living, unknown or restricted relative is in no sentence, and nothing
    counts them (SPEC §21)."""

    def _spouses(self, a, b, date=None, claim_id='c-rrrrrrrrrr'):
        for x, y in ((a, b), (b, a)):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                'VALUES (?,?,?,?,?)', (x, 'spouse', y, claim_id, date))

    def _parent(self, child, parent, claim_id='c-rrrrrrrrrr'):
        self._seed_rel(child, 'parent', parent, claim_id=claim_id)
        self._seed_rel(parent, 'child', child, claim_id=claim_id)

    def _died(self, pid, date, cid):
        self._seed_source('s-' + cid[2:], 'Death record', source_type='vital-record')
        self._seed_claim(cid, 's-' + cid[2:], 'death', 'Died', date_edtf=date,
                         persons=(pid,), roles={pid: 'deceased'})

    def _family(self, page):
        start = page.index('class="section section-family-in-brief family-sentences"')
        return page[start:page.index('</div>', start)]

    def _two_marriages(self):
        """Louisa married Edwin (1895; he died 1901), then Calvin (1903).
        Nora is hers with Edwin, Ada hers with Calvin, and Warren is
        Calvin's son by his first wife Harriet, recorded as her stepson."""
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-2222222222', 'Edwin Pryor', surname='Pryor')
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-4444444444', 'Nora Pryor', surname='Pryor', sex='F')
        self._seed_person('p-5555555555', 'Ada Hartley', surname='Hartley', sex='F')
        self._seed_person('p-6666666666', 'Warren Hartley', surname='Hartley')
        self._seed_person('p-7777777777', 'Harriet Webb', surname='Webb', sex='F')
        self._spouses('p-1111111111', 'p-2222222222', '1895-01-01')
        self._spouses('p-1111111111', 'p-3333333333', '1903-09-10')
        self._spouses('p-3333333333', 'p-7777777777', '1898-04-22')
        self._died('p-2222222222', '1901', 'c-d000000001')
        for kid, parents in (('p-4444444444', ('p-1111111111', 'p-2222222222')),
                             ('p-5555555555', ('p-1111111111', 'p-3333333333')),
                             ('p-6666666666', ('p-3333333333', 'p-7777777777'))):
            for par in parents:
                self._parent(kid, par)
        self._seed_source('s-5555555555', 'Obituary', source_type='newspaper')
        self._seed_claim('c-5555555555', 's-5555555555', 'relationship', 'Her stepson Warren',
                         subtype='step', persons=('p-6666666666', 'p-1111111111'),
                         roles={'p-6666666666': 'child', 'p-1111111111': 'parent'})
        self._parent('p-6666666666', 'p-1111111111', claim_id='c-5555555555')

    def test_two_marriages_children_by_each_and_a_stepson(self):
        self._two_marriages()
        self._run(linked=False)
        fam = self._family(self._read('persons/p-1111111111.html'))
        self.assertIn('Wife of <a href="p-2222222222.html">Edwin Pryor</a> (first marriage; '
                      'he died) and <a href="p-3333333333.html">Calvin Hartley</a> '
                      '(second marriage).', fam)
        self.assertIn('Mother of <a href="p-4444444444.html">Nora Pryor</a> with '
                      '<a href="p-2222222222.html">Edwin Pryor</a>, and of '
                      '<a href="p-5555555555.html">Ada Hartley</a> with '
                      '<a href="p-3333333333.html">Calvin Hartley</a>.', fam)
        self.assertIn('Stepmother of <a href="p-6666666666.html">Warren Hartley</a>.', fam)
        # The stepson is not also one of her own children.
        mother = fam[fam.index('Mother of'):]
        self.assertNotIn('Warren', mother[:mother.index('.</p>')])

    def test_half_siblings_by_one_shared_parent(self):
        """Ada and Warren share only Calvin, and each has another parent
        recorded: half-sisters and half-brothers. Calvin's own page says
        plain father."""
        self._two_marriages()
        self._run(linked=False)
        ada = self._family(self._read('persons/p-5555555555.html'))
        self.assertIn('Half-sister of <a href="p-4444444444.html">Nora Pryor</a> and '
                      '<a href="p-6666666666.html">Warren Hartley</a>.', ada)
        warren = self._family(self._read('persons/p-6666666666.html'))
        self.assertIn('Half-brother of <a href="p-5555555555.html">Ada Hartley</a>.', warren)
        self.assertIn('Son of <a href="p-3333333333.html">Calvin Hartley</a> and '
                      '<a href="p-7777777777.html">Harriet Webb</a>.', warren)
        self.assertIn('Stepson of <a href="p-1111111111.html">Louisa Denton</a>.', warren)

    def test_one_parent_unrecorded_stays_a_plain_brother(self):
        # Tom has both parents recorded, Sam only the father: the records do
        # not show they share exactly one parent, so "brother", not "half".
        self._seed_person('p-aaaaaaaaaa', 'Tom Lane', surname='Lane')
        self._seed_person('p-bbbbbbbbbb', 'Sam Lane', surname='Lane')
        self._seed_person('p-cccccccccc', 'Abel Lane', surname='Lane')
        self._seed_person('p-dddddddddd', 'Ruth Moss', surname='Moss', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._parent('p-aaaaaaaaaa', 'p-dddddddddd')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        self._run(linked=False)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Brother of <a href="p-bbbbbbbbbb.html">Sam Lane</a>.', fam)
        self.assertNotIn('Half', fam)

    def test_living_relatives_are_in_no_sentence_and_no_count(self):
        """A living wife and a living son: not named, not "a living child",
        and the marriage to the wife who died gets no number, since "first
        marriage" would say there was another."""
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Ann Bell', surname='Bell', sex='F')
        self._seed_person('p-cccccccccc', 'Living Wife', surname='Bell', sex='F', living='true')
        self._seed_person('p-dddddddddd', 'Living Son', surname='Bell', living='unknown')
        self._seed_person('p-eeeeeeeeee', 'Dora Bell', surname='Bell', sex='F')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1950-01-01')
        self._spouses('p-aaaaaaaaaa', 'p-cccccccccc', '1970-01-01')
        self._parent('p-dddddddddd', 'p-aaaaaaaaaa')
        self._parent('p-dddddddddd', 'p-cccccccccc')
        self._parent('p-eeeeeeeeee', 'p-aaaaaaaaaa')
        self._parent('p-eeeeeeeeee', 'p-bbbbbbbbbb')
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        fam = self._family(page)
        self.assertIn('Husband of <a href="p-bbbbbbbbbb.html">Ann Bell</a>.', fam)
        self.assertNotIn('marriage', fam)
        # One child shown, so no "with" grouping that would hint at a second.
        self.assertIn('Father of <a href="p-eeeeeeeeee.html">Dora Bell</a>.', fam)
        for leak in ('Living Wife', 'Living Son', 'p-cccccccccc', 'p-dddddddddd',
                     'living', 'Living Person'):
            self.assertNotIn(leak, fam)
        self.assertNotIn('Living Wife', page)
        self.assertNotIn('Living Son', page)

        self._run(linked=True)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('(first marriage)', fam)
        self.assertIn('Living Son', fam)

    def test_a_restricted_relative_is_left_out(self):
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Hidden Sister', surname='Bell', sex='F',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-cccccccccc', 'Abel Bell', surname='Bell')
        self._parent('p-aaaaaaaaaa', 'p-cccccccccc')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Son of <a href="p-cccccccccc.html">Abel Bell</a>.', page)
        self.assertNotIn('Hidden Sister', page)
        self.assertNotIn('Brother of', page)

    def test_a_husbands_child_from_before_the_marriage_is_a_stepchild(self):
        """No step record, but Calvin's son Warren was born in 1900 and his
        father married Louisa in 1903, so the dates prove she was his
        stepmother (the rule `fha relate` uses). With the marriage undated,
        nothing is said."""
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-6666666666', 'Warren Hartley', surname='Hartley')
        self._spouses('p-1111111111', 'p-3333333333', '1903-09-10')
        self._parent('p-6666666666', 'p-3333333333')
        self._seed_source('s-b000000001', 'Birth', source_type='vital-record')
        self._seed_claim('c-b000000001', 's-b000000001', 'birth', 'Born', date_edtf='1900-05-01',
                         persons=('p-6666666666',), roles={'p-6666666666': 'child'})
        # The index stores both ends of a date; the step rule reads them.
        self.conn.execute("UPDATE claims SET date_min = '1900-05-01', date_max = '1900-05-01' "
                          "WHERE id = 'c-b000000001'")
        self._run(linked=False)
        fam = self._family(self._read('persons/p-1111111111.html'))
        self.assertIn('Stepmother of <a href="p-6666666666.html">Warren Hartley</a> '
                      '(born 1900).', fam)

        self.conn.execute("UPDATE relationships SET date_start = NULL WHERE rel = 'spouse'")
        self._run(linked=False)
        fam = self._family(self._read('persons/p-1111111111.html'))
        self.assertNotIn('Stepmother', fam)

    def test_a_tie_with_no_claim_behind_it_follows_the_records_naming_the_pair(self):
        """A tie written straight into a record is shown, unless every record
        naming the pair is withheld: then the daughter is in no sentence, as
        she is on no family chart (`_tie_row_shown`)."""
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Ethel Hartley', surname='Hartley', sex='F')
        self._parent('p-bbbbbbbbbb', 'p-aaaaaaaaaa', claim_id='c-0000000000')
        self._run(linked=False)
        self.assertIn('Father of <a href="p-bbbbbbbbbb.html">Ethel Hartley</a>.',
                      self._read('persons/p-aaaaaaaaaa.html'))

        self._seed_source('s-9999999999', 'Sealed letter', source_type='letter', restricted=1)
        self._seed_claim('c-9999999999', 's-9999999999', 'note', 'Thomas and Ethel',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Father of', page)

    def test_a_sealed_marriage_record_gives_no_order(self):
        """Both husbands are shown through other records, but the second
        marriage's own record is restricted: its date may not number the
        marriages."""
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-2222222222', 'Edwin Pryor', surname='Pryor')
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_source('s-a000000001', 'Register', source_type='vital-record')
        self._seed_claim('c-a000000001', 's-a000000001', 'marriage', 'Married Edwin',
                         date_edtf='1895', persons=('p-1111111111', 'p-2222222222'))
        self._seed_source('s-a000000002', 'Sealed register', source_type='vital-record',
                          restricted=1)
        self._seed_claim('c-a000000002', 's-a000000002', 'marriage', 'Married Calvin',
                         date_edtf='1903', persons=('p-1111111111', 'p-3333333333'))
        self._seed_source('s-a000000003', 'Letter', source_type='letter')
        self._seed_claim('c-a000000003', 's-a000000003', 'relationship', 'Husband and wife',
                         persons=('p-1111111111', 'p-3333333333'))
        self._spouses('p-1111111111', 'p-2222222222', '1895-01-01', claim_id='c-a000000001')
        self._spouses('p-1111111111', 'p-3333333333', '1903-01-01', claim_id='c-a000000002')
        self._spouses('p-1111111111', 'p-3333333333', None, claim_id='c-a000000003')
        self._run(linked=False)
        fam = self._family(self._read('persons/p-1111111111.html'))
        self.assertIn('Calvin Hartley', fam)
        self.assertNotIn('marriage', fam)
        self._run(linked=True)
        self.assertIn('(second marriage)', self._family(self._read('persons/p-1111111111.html')))

    def test_a_remarried_father_names_each_childs_own_mother(self):
        """Calvin's son Warren is Harriet's; Louisa is his stepmother. His
        page must not call Louisa Warren's mother."""
        self._two_marriages()
        self._run(linked=False)
        fam = self._family(self._read('persons/p-3333333333.html'))
        self.assertIn('Father of <a href="p-6666666666.html">Warren Hartley</a> with '
                      '<a href="p-7777777777.html">Harriet Webb</a>, and of '
                      '<a href="p-5555555555.html">Ada Hartley</a> with '
                      '<a href="p-1111111111.html">Louisa Denton</a>.', fam)

    def _bell(self):
        self._seed_person('p-aaaaaaaaaa', 'Arthur Bell', surname='Bell')
        self._seed_person('p-bbbbbbbbbb', 'Ann Bell', surname='Bell', sex='F')
        self._seed_person('p-cccccccccc', 'Beth Bell', surname='Bell', sex='F')
        self._seed_person('p-dddddddddd', 'Living Cora', surname='Bell', sex='F', living='true')
        self._spouses('p-aaaaaaaaaa', 'p-bbbbbbbbbb', '1950-01-01')
        self._spouses('p-aaaaaaaaaa', 'p-cccccccccc', '1960-01-01')

    def test_a_hidden_third_marriage_takes_the_numbers_away(self):
        """Two marriages shown and dated, a third to a living wife left out:
        "first" and "second" would tell a cousin there is a third."""
        self._bell()
        self._spouses('p-aaaaaaaaaa', 'p-dddddddddd', '1970-01-01')
        self._run(linked=False)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Husband of <a href="p-bbbbbbbbbb.html">Ann Bell</a> and '
                      '<a href="p-cccccccccc.html">Beth Bell</a>.', fam)
        self.assertNotIn('marriage', fam)

    def test_a_living_mother_is_never_the_with(self):
        self._bell()
        self._seed_person('p-eeeeeeeeee', 'Dora Bell', surname='Bell', sex='F')
        self._seed_person('p-ffffffffff', 'Ed Bell', surname='Bell')
        for kid, mom in (('p-eeeeeeeeee', 'p-bbbbbbbbbb'), ('p-ffffffffff', 'p-dddddddddd')):
            self._parent(kid, 'p-aaaaaaaaaa')
            self._parent(kid, mom)
        self._run(linked=False)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Father of <a href="p-eeeeeeeeee.html">Dora Bell</a> with '
                      '<a href="p-bbbbbbbbbb.html">Ann Bell</a>, and of '
                      '<a href="p-ffffffffff.html">Ed Bell</a>.', fam)
        self.assertNotIn('Living', fam)
        self.assertNotIn('p-dddddddddd', fam)

    def test_a_sealed_mother_tie_is_never_the_with(self):
        self._bell()
        self._seed_person('p-eeeeeeeeee', 'Dora Bell', surname='Bell', sex='F')
        self._seed_person('p-ffffffffff', 'Ed Bell', surname='Bell')
        self._seed_source('s-5e00000001', 'Sealed birth', source_type='vital-record',
                          restricted=1)
        self._seed_claim('c-5e00000001', 's-5e00000001', 'relationship', 'Beth is his mother',
                         persons=('p-ffffffffff', 'p-cccccccccc'),
                         roles={'p-ffffffffff': 'child', 'p-cccccccccc': 'parent'})
        self._parent('p-eeeeeeeeee', 'p-aaaaaaaaaa')
        self._parent('p-eeeeeeeeee', 'p-bbbbbbbbbb')
        self._parent('p-ffffffffff', 'p-aaaaaaaaaa')
        self._parent('p-ffffffffff', 'p-cccccccccc', claim_id='c-5e00000001')
        self._run(linked=False)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn(', and of <a href="p-ffffffffff.html">Ed Bell</a>.', fam)
        self.assertNotIn('Ed Bell</a> with', fam)

    def test_a_proven_stepchild_must_be_shown_and_tied_publicly(self):
        """Louisa married Calvin in 1903; his sons were born before. A
        living son is in no sentence, and neither is one whose tie to Calvin
        rests only on a sealed record. The third, public son is her stepson."""
        self._seed_person('p-1111111111', 'Louisa Denton', surname='Denton', sex='F')
        self._seed_person('p-3333333333', 'Calvin Hartley', surname='Hartley')
        self._seed_person('p-6666666666', 'Warren Hartley', surname='Hartley')
        self._seed_person('p-7777777777', 'Living Son', surname='Hartley', living='true')
        self._seed_person('p-8888888888', 'Sealed Son', surname='Hartley')
        self._spouses('p-1111111111', 'p-3333333333', '1903-09-10')
        self._seed_source('s-5e00000002', 'Sealed register', source_type='vital-record',
                          restricted=1)
        self._seed_claim('c-5e00000002', 's-5e00000002', 'relationship', 'his son',
                         persons=('p-8888888888', 'p-3333333333'),
                         roles={'p-8888888888': 'child', 'p-3333333333': 'parent'})
        self._parent('p-6666666666', 'p-3333333333')
        self._parent('p-7777777777', 'p-3333333333')
        self._parent('p-8888888888', 'p-3333333333', claim_id='c-5e00000002')
        self._seed_source('s-b000000003', 'Births', source_type='vital-record')
        for n, kid in enumerate(('p-6666666666', 'p-7777777777', 'p-8888888888')):
            cid = f'c-b00000000{n + 3}'
            self._seed_claim(cid, 's-b000000003', 'birth', 'Born', date_edtf='1900-05-01',
                             persons=(kid,), roles={kid: 'child'})
            self.conn.execute("UPDATE claims SET date_min = '1900-05-01', "
                              "date_max = '1900-05-01' WHERE id = ?", (cid,))
        self._run(linked=False)
        fam = self._family(self._read('persons/p-1111111111.html'))
        self.assertIn('Stepmother of <a href="p-6666666666.html">Warren Hartley</a> '
                      '(born 1900).', fam)
        self.assertNotIn('Living Son', fam)
        self.assertNotIn('Sealed Son', fam)

    def test_a_childs_years_follow_the_name(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Ethel Hartley', surname='Hartley', sex='F')
        self._parent('p-bbbbbbbbbb', 'p-aaaaaaaaaa')
        self._seed_source('s-b000000002', 'Birth', source_type='vital-record')
        self._seed_claim('c-b000000002', 's-b000000002', 'birth', 'Born', date_edtf='1872',
                         persons=('p-bbbbbbbbbb',), roles={'p-bbbbbbbbbb': 'child'})
        self._died('p-bbbbbbbbbb', '1949', 'c-d000000002')
        self._run(linked=False)
        fam = self._family(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Father of <a href="p-bbbbbbbbbb.html">Ethel Hartley</a> '
                      '(1872 to 1949).', fam)


class UnreadableRecordPrivacyTests(_Base):
    """A record this build could not read is treated as restricted.

    The `restricted:` marker lives ONLY in the record file - the index carries
    `restricted` for sources and nothing at all for persons - so the exclusion
    set is built by reading files. That makes a failed read fail OPEN: no
    marker read exactly like no marker written, and a person carrying
    `restricted: by-request` whose file would not open got a page on the
    PUBLIC snapshot, with their name on it. The only sign was a warning about
    missing prose, which reads as less content, not as a privacy marker lost.

    The docstring's stated mitigation - "the standalone audit catches any
    leak" - could not: what it named is the page-set design, which promises
    only that no link points at a page that was not built. The missing marker
    corrupts the page set itself.
    """

    def _all_output_text(self) -> str:
        return '\n'.join(
            p.read_text(encoding='utf-8', errors='replace')
            for p in sorted(self.out_dir.rglob('*'))
            if p.is_file() and p.suffix in ('.html', '.json')
        )

    def _seed_trio(self):
        # One restricted person whose file reads (the control - already
        # withheld today), one restricted person whose file will not, and one
        # ordinary person whose biography links to both.
        self._seed_person(
            'p-aaaaaaaaaa', 'Public Pat', surname='Pat',
            body='# Public Pat\n\n## Biography\n\n'
                 'Worked with [[p-bbbbbbbbbb]] and [[p-cccccccccc]].\n')
        self._seed_person('p-bbbbbbbbbb', 'Quiet Quinn', surname='Quinn',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-cccccccccc', 'Hidden Hollis', surname='Hollis',
                          frontmatter_extra='restricted: by-request')

    def test_a_person_record_that_is_gone_is_withheld_not_published(self):
        self._seed_trio()
        gone = self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md'
        gone.unlink()
        res = self._run(linked=False)

        # The control: restricted and readable, correctly no page.
        self.assertFalse((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists())
        # The fix: restricted and unreadable, also no page.
        self.assertFalse((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())

        text = self._all_output_text()
        self.assertNotIn('Hidden Hollis', text)
        self.assertNotIn('Hollis', text)
        self.assertNotIn('Quiet Quinn', text)
        self.assertIn('Living Person', self._read('persons/p-aaaaaaaaaa.html'))

        # And the message says what actually happened, naming the file.
        self.assertTrue(
            any('hollis__test_p-cccccccccc.md' in m and 'withheld' in m
                for m in res['messages']), res['messages'])
        self.assertTrue(
            any('left out of public output' in m for m in res['messages']),
            res['messages'])

    def test_a_person_record_with_no_frontmatter_block_is_withheld(self):
        # #267 review: the opening `---` gone. `read_record` reports nothing,
        # the marker just reads as absent, and the page used to be built.
        self._seed_trio()
        path = self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md'
        path.write_text(path.read_text(encoding='utf-8').split('---\n', 1)[1],
                        encoding='utf-8')
        res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        self.assertNotIn('Hidden Hollis', self._all_output_text())
        self.assertTrue(
            any('hollis__test_p-cccccccccc.md' in m and 'no frontmatter block' in m
                for m in res['messages']), res['messages'])

    def test_a_source_whose_claims_block_alone_breaks_keeps_its_page(self):
        # #267 review P3-1: the source's own marker reads fine, so the record
        # is not withheld - only its claims are, since their per-claim markers
        # cannot be read.
        self._seed_person('p-aaaaaaaaaa', 'Public Pat', surname='Pat')
        self._seed_source(
            's-1111111111', 'Census page', people=('p-aaaaaaaaaa',),
            frontmatter='---\nid: s-1111111111\ntitle: Census page\n'
                        'source_type: census\ncitation: "A citation."\n---\n\n'
                        '## Claims\n```yaml\n- id: c-1111111111\n  value: "unclosed\n```\n')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence',
                         'Lived on Secret Lane', persons=('p-aaaaaaaaaa',))
        res = self._run(linked=False)
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        self.assertNotIn('Secret Lane', self._all_output_text())
        self.assertTrue(
            any('src_s-1111111111.md' in m and 'claims' in m for m in res['messages']),
            res['messages'])

    def test_a_person_record_whose_read_raises_is_withheld_too(self):
        # `read_record` normally reports a bad file through `parse_errors`
        # rather than raising, so both routes have to land in the same place.
        self._seed_trio()
        real = site.read_record
        target = self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md'

        def boom(path, *a, **kw):
            if Path(path) == target:
                raise RuntimeError('injected read failure')
            return real(path, *a, **kw)

        with unittest.mock.patch.object(site, 'read_record', new=boom):
            res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        self.assertNotIn('Hidden Hollis', self._all_output_text())
        self.assertTrue(
            any('injected read failure' in m for m in res['messages']),
            res['messages'])

    def test_a_person_record_saved_as_cp1252_is_withheld_with_a_plain_cause(self):
        # #68's actual failure mode, not a mocked exception: a file saved in
        # another codepage (cp1252, a Windows editor's default) raises
        # UnicodeDecodeError out of `read_record` unless a caller opts in to
        # `on_decode_error`. Before this fix the broad `except Exception`
        # already caught it (so the person was already withheld, correctly -
        # this is a wording fix, not a privacy fix), but the message showed
        # the raw exception text (byte offsets, codec names). It must now
        # name the real, fixable cause instead.
        self._seed_trio()
        broken = self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md'
        broken.write_bytes(
            ('---\nid: p-cccccccccc\nname: Hidden Hollis\nrestricted: by-request\n'
             '---\n\n## Biography\n\nBorn in Kraków.\n').encode('cp1252'))
        res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        self.assertNotIn('Hidden Hollis', self._all_output_text())
        messages = res['messages']
        self.assertTrue(
            any('hollis__test_p-cccccccccc.md' in m and "isn't saved as UTF-8 text" in m
                for m in messages), messages)
        # The old wording (a raw UnicodeDecodeError's `str()`) must be gone.
        self.assertFalse(any('codec' in m for m in messages), messages)

    def test_a_source_record_saved_as_cp1252_is_withheld_with_a_plain_cause(self):
        self._seed_person('p-aaaaaaaaaa', 'Public Pat', surname='Pat')
        self._seed_source('s-1111111111', 'Sealed Adoption File',
                          people=('p-aaaaaaaaaa',))
        broken = self.archive_root / 'sources' / 'census' / 'src_s-1111111111.md'
        broken.write_bytes(
            ('---\nid: s-1111111111\ntitle: Sealed Adoption File\n'
             'source_type: census\n---\n\n## Claims\n\nFound in Kraków.\n').encode('cp1252'))
        res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'sources' / 's-1111111111.html').exists())
        messages = res['messages']
        self.assertTrue(
            any('src_s-1111111111.md' in m and "isn't saved as UTF-8 text" in m
                for m in messages), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)

    def test_malformed_person_frontmatter_is_withheld(self):
        # A hand-edit that breaks the YAML empties `meta` without raising,
        # which loses the marker just as completely as a deleted file.
        self._seed_trio()
        broken = self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md'
        broken.write_text(
            '---\nid: p-cccccccccc\nname: "unterminated\n  : : :\n---\n# H\n',
            encoding='utf-8')
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())
        self.assertNotIn('Hidden Hollis', self._all_output_text())

    def test_linked_mode_is_unchanged(self):
        # The developer preview applies no redaction at all and never reads
        # these markers; withholding there would be a behaviour change for a
        # mode that has no privacy contract to keep.
        self._seed_trio()
        (self.archive_root / 'people' / 'hollis__test_p-cccccccccc.md').unlink()
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists())
        self.assertTrue((self.out_dir / 'persons' / 'p-cccccccccc.html').exists())

    def test_an_unreadable_source_withholds_its_page_and_its_facts(self):
        # The per-claim `restricted:` markers live in the source file too, so
        # an unreadable source record means an unknown number of withheld
        # facts. The whole source is withheld, and its claims with it.
        self._seed_person('p-aaaaaaaaaa', 'Public Pat', surname='Pat')
        self._seed_source('s-1111111111', 'Sealed Adoption File',
                          people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth',
                         'A private detail', status='accepted', date_edtf='1901',
                         persons=('p-aaaaaaaaaa',))
        (self.archive_root / 'sources' / 'census' / 'src_s-1111111111.md').unlink()
        res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'sources' / 's-1111111111.html').exists())
        text = self._all_output_text()
        self.assertNotIn('A private detail', text)
        self.assertNotIn('Sealed Adoption File', text)
        self.assertTrue(
            any('src_s-1111111111.md' in m and 'withheld' in m
                for m in res['messages']), res['messages'])

    def test_a_readable_person_record_still_publishes(self):
        # The guard on the guard: fail-closed must not become closed-always.
        self._seed_person('p-aaaaaaaaaa', 'Public Pat', surname='Pat')
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
        self.assertIn('Public Pat', self._read('persons/p-aaaaaaaaaa.html'))


class ResilienceTests(_Base):
    def test_malformed_source_yaml_warns_and_continues(self):
        # Broken frontmatter YAML in one source; another source is fine.
        self._seed_source('s-1111111111', 'Broken Source',
                          frontmatter='---\nid: s-1111111111\ntitle: "unterminated\n  : : :\n---\n\n## Claims\n')
        self._seed_source('s-2222222222', 'Good Source')
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        self.assertTrue(any('formatting problem' in m or 'could not read' in m for m in res['messages']))
        # Both pages still built; broken one falls back to its index title.
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        self.assertIn('Broken Source', self._read('sources/s-1111111111.html'))
        self.assertTrue((self.out_dir / 'sources' / 's-2222222222.html').exists())

    def test_cp1252_source_record_falls_back_to_title_with_a_plain_cause(self):
        # Linked mode skips the privacy pre-pass entirely (`_load_restriction_
        # markers` is standalone-only), so this is the one mode where
        # `build_source_page`'s own read - not `prepare()`'s - is what meets
        # the bad decode. Before the fix the fallback still worked (a bare
        # `except Exception` already caught `UnicodeDecodeError`), but named
        # the raw codec exception instead of a fixable cause.
        self._seed_source('s-1111111111', 'Broken Source')
        broken = self.archive_root / 'sources' / 'census' / 'src_s-1111111111.md'
        broken.write_bytes(
            ('---\nid: s-1111111111\ntitle: Broken Source\nsource_type: census\n'
             'citation: "Found in Kraków"\n---\n\n## Claims\n').encode('cp1252'))
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        html = self._read('sources/s-1111111111.html')
        self.assertIn('Broken Source', html)              # index title still shown
        self.assertNotIn('Found in Kraków', html)          # citation could not be read
        messages = res['messages']
        self.assertTrue(
            any('src_s-1111111111.md' in m and "isn't saved as UTF-8 text" in m
                and 'showing the title only' in m for m in messages), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)

    def test_dry_run_writes_nothing(self):
        self._seed_source('s-1111111111', 'A Source')
        res = self._run(dry_run=True)
        self.assertEqual(res['status'], 'dry-run')
        self.assertFalse((self.out_dir / 'sources').exists())
        self.assertFalse((self.out_dir / 'index.html').exists())

    def test_rebuild_drops_now_redacted_page(self):
        self._seed_person('p-aaaaaaaaaa', 'Was Dead', living='false')
        self._run(linked=False)
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
        # Person becomes living; a rebuild must remove the stale page.
        self.conn.execute("UPDATE persons SET living='true' WHERE id='p-aaaaaaaaaa'")
        self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())

    def test_refuses_archive_root_as_output(self):
        # The site clears its sources/ subtree on rebuild; the archive's own
        # sources/ must never be the target.
        self._seed_source('s-1111111111', 'A Source')
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        (self.archive_root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        res = site.run_site(self.archive_root, self.archive_root, linked=True)
        self.assertEqual(res['status'], 'bad-output')
        self.assertTrue((self.archive_root / 'sources').exists())   # records untouched

    def test_refuses_output_inside_record_tree(self):
        # Building into the archive's own sources/ would scatter pages among the
        # record .md files; refuse before any write.
        self._seed_source('s-1111111111', 'A Source')
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        res = site.run_site(self.archive_root, self.archive_root / 'sources', linked=True)
        self.assertEqual(res['status'], 'bad-output')

    def test_no_index_status(self):
        # Remove the index file entirely.
        self.conn.close()
        (self.archive_root / '.cache' / 'index.sqlite').unlink()
        res = site.run_site(self.archive_root, self.out_dir, linked=True)
        self.assertEqual(res['status'], 'no-index')
        # reopen so tearDown's close() doesn't error
        self.conn = sqlite3.connect(':memory:')

    def test_old_schema_index_rejected(self):
        # P2-4: an index built before the publication_ok three-state fix (older
        # schema version) must be refused, not trusted, so a rebuild applies the
        # corrected redaction. Overwrite with a v1-shaped index.
        self.conn.close()
        db = self.archive_root / '.cache' / 'index.sqlite'
        db.unlink()
        conn = sqlite3.connect(str(db))
        conn.executescript(
            "PRAGMA user_version=1;"
            "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "INSERT INTO meta(key, value) VALUES ('schema_version', '1');"
            "CREATE TABLE persons(id TEXT, name TEXT, surname TEXT, sex TEXT, living TEXT,"
            " tier TEXT, status TEXT, merged_into TEXT, path TEXT);"
            "CREATE TABLE sources(id TEXT, title TEXT, source_type TEXT, date_edtf TEXT,"
            " repository TEXT, source_class TEXT, restricted INTEGER, publication_ok INTEGER,"
            " status TEXT, path TEXT);"
        )
        conn.commit()
        conn.close()
        future = time.time() + 5
        os.utime(db, (future, future))
        res = site.run_site(self.archive_root, self.out_dir, linked=True)
        self.assertEqual(res['status'], 'no-index')   # old schema → refused, prompt to rebuild
        self.conn = sqlite3.connect(':memory:')


def _small_picture() -> bytes:
    """A small real JPEG: the person strip shows a file it cannot read as a
    picture as the drawn stand-in, so a test about the strip's links needs
    a picture. Without Pillow any bytes do (nothing is read)."""
    if not site._PIL_AVAILABLE:
        return b'not-a-real-image-but-exists'
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (40, 30), (120, 110, 90)).save(buf, 'JPEG')
    return buf.getvalue()


class AssetTests(_Base):
    def _make_photos_db(self):
        conn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        conn.executescript(PHOTOS_DDL)
        conn.row_factory = sqlite3.Row
        return conn

    def _make_photos_fresh(self):
        far_future = time.time() + 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (far_future, far_future))
        # #48: this synthetic photos.sqlite is hand-built via raw DDL,
        # bypassing run_scan - the only place that writes the #48 photo
        # manifest - so without this, photoindex_status's additive manifest
        # check finds no manifest at all and (correctly, per the
        # bootstrapping rule) reads any real photo file already written to
        # `photos/`, plus any real person/sources-photos file _seed_person
        # already wrote, as newly "added", i.e. stale.
        photos_dir = self.archive_root / 'photos'
        manifest = {
            path_to_alias(p, 'photos', {}, self.archive_root): p.stat().st_mtime
            for p in (photos_dir.rglob('*') if photos_dir.is_dir() else []) if p.is_file()
        }
        manifest.update(photoindex_record_manifest(self.archive_root))
        write_path_manifest(photoindex_manifest_path(self.archive_root), manifest)

    def test_linked_photo_strip(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        # A small real picture on disk; linked mode links the file itself.
        img = self.archive_root / 'photos' / '1880' / 'jane.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(_small_picture())
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/jane.jpg', 'g1', 1, 'Jane in 1880'))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('photos/1880/jane.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Photos &amp; media', html)
        self.assertIn('Jane in 1880', html)
        self.assertIn('jane.jpg', html)

    def test_photo_strip_opens_the_photos_page_and_the_page_the_file(self):
        # A strip tile opens the photo's own page on this site (its back,
        # versions and people), in the same tab like any link between pages;
        # that page's "Full size" opens the picture itself.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        img = self.archive_root / 'photos' / '1880' / 'jane.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(_small_picture())
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/jane.jpg', 'g1', 1, 'Jane in 1880'))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('photos/1880/jane.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        # Just the strip: slicing to the end of the document would let any
        # target="_blank" further down the page satisfy the assertion.
        strip_start = html.index('class="pcards pcards-strip"')
        strip = html[strip_start:html.index('</li>', strip_start)]
        self.assertIn('jane.jpg', strip)
        page = 'photos/' + site.photo_page_name('g1')
        self.assertRegex(strip, f'<a class="pcard is-strip[^"]*" href="../{page}"[^>]* data-popup="')
        self.assertNotIn('target="_blank"', strip)
        photo = self._read(page)
        self.assertRegex(photo, r'<a class="ib ib-dark" href="[^"]*jane\.jpg" aria-label="Download this picture"')

    def test_missing_photo_row_does_not_hide_its_live_variant(self):
        # `fha photoindex reconcile` re-keys a vanished photo 'MISSING:…' and
        # leaves its is_primary flag alone, so the photo strip's
        # one-entry-per-group pick would choose the row that cannot be
        # rendered and drop the whole physical photo - back scan included -
        # off the person page.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        back = self.archive_root / 'photos' / '1880' / 'jane-back.jpg'
        back.parent.mkdir(parents=True, exist_ok=True)
        back.write_bytes(_small_picture())
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('MISSING:photos/1880/jane.jpg', 'g1', 1, 'Jane in 1880'))
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/jane-back.jpg', 'g1', 0, 'Reverse of the 1880 portrait'))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('MISSING:photos/1880/jane.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('photos/1880/jane-back.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('jane-back.jpg', html)
        self.assertNotIn('MISSING:', html)

    def test_living_tagged_gate_reads_missing_keyed_tags(self):
        # The file came back (a reconnected drive) but the catalog has not
        # been rescanned, so the living person's tag still sits on the
        # 'MISSING:' key while source_files names the plain path. The gate
        # must still fire - a stale catalog may not publish a living person.
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        self._keep_for_the_dead('s-1111111111')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('MISSING:photos/1880/pic.jpg', 'g1', 1, ''))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('MISSING:photos/1880/pic.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('image kept in the archive', html)

    def test_a_photo_folder_that_will_not_open_stops_the_bare_name_guess(self):
        # The bare-filename guess is allowed to publish a photo ONLY when
        # exactly one file in the library answers to that name - one match is
        # the whole guard. A folder that will not list hides the second match,
        # so the site would publish, on a page it may hand to the family, a
        # photo picked by which folder happened to open. Under-seeing here
        # fails the guard OPEN, and a published photo cannot be unpublished.
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n', encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                          frontmatter_extra='profile_photo: mystery.jpg')
        # The second copy sits one level below the folder that will not
        # open. (`rglob('mystery.jpg')` stats a literal name rather than
        # listing the folder holding it, so a file directly inside the shut
        # folder is still found - it is the subtree below it that vanishes.)
        for rel in ('1890/mystery.jpg', '1975/summer/mystery.jpg'):
            stray = self.archive_root / 'photos' / rel
            stray.parent.mkdir(parents=True, exist_ok=True)
            stray.write_bytes(b'not-a-real-image-but-exists')
        shut = self.archive_root / 'photos' / '1975'
        with unittest.mock.patch('os.scandir', new=_scandir_denying(shut)):
            res = self._run(linked=True)
        self.assertNotIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertTrue(
            any('could not be opened' in m and 'mystery.jpg' in m
                for m in res['messages']), res['messages'])
        self.assertTrue(
            any('<year>/mystery.jpg' in m for m in res['messages']),
            res['messages'])

    def test_a_shut_folder_inside_an_ignored_subtree_does_not_stop_the_guess(self):
        # The guard is "publish a bare filename only when exactly ONE file in
        # the library answers to it". A folder under `photos_ignore:` holds no
        # candidate the guess would ever have accepted, so it can hide no
        # second match and the count is not in doubt. Refusing over it is a
        # refusal the guard has not earned - and photos_ignore: is there to
        # name bulk exports, which are exactly the folders that live on drives
        # that come and go.
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\nphotos_ignore:\n  - "Flickr Export"\n',
            encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                          frontmatter_extra='profile_photo: mystery.jpg')
        real = self.archive_root / 'photos' / '1890' / 'mystery.jpg'
        real.parent.mkdir(parents=True, exist_ok=True)
        real.write_bytes(b'not-a-real-image-but-exists')
        shut = self.archive_root / 'photos' / 'Flickr Export' / '2019'
        shut.mkdir(parents=True, exist_ok=True)
        (shut / 'filler.jpg').write_bytes(b'x')
        with unittest.mock.patch('os.scandir', new=_scandir_denying(shut)):
            res = self._run(linked=True)
        self.assertIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertFalse(
            [m for m in res['messages'] if 'could not be opened' in m],
            res['messages'])

    def test_a_shut_folder_outside_the_ignored_subtree_still_stops_the_guess(self):
        # The other half of the same rule: a folder the setting says nothing
        # about can still be hiding the second copy, so the refusal stands.
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\nphotos_ignore:\n  - "Flickr Export"\n',
            encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                          frontmatter_extra='profile_photo: mystery.jpg')
        for rel in ('1890/mystery.jpg', '1975/summer/mystery.jpg'):
            stray = self.archive_root / 'photos' / rel
            stray.parent.mkdir(parents=True, exist_ok=True)
            stray.write_bytes(b'not-a-real-image-but-exists')
        shut = self.archive_root / 'photos' / '1975'
        with unittest.mock.patch('os.scandir', new=_scandir_denying(shut)):
            res = self._run(linked=True)
        self.assertNotIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertTrue(
            any('could not be opened' in m for m in res['messages']),
            res['messages'])

    def test_photos_ignore_excludes_bare_filename_guess(self):
        # A bare `profile_photo: mystery.jpg` is answered by scanning the
        # photos root. photos_ignore: marks a subtree as not part of the
        # family library, so the scan must not answer out of it (#35).
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\nphotos_ignore:\n  - "Flickr Export"\n',
            encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                          frontmatter_extra='profile_photo: mystery.jpg')
        stray = self.archive_root / 'photos' / 'Flickr Export' / 'mystery.jpg'
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_bytes(b'not-a-real-image-but-exists')
        res = self._run(linked=True)
        self.assertTrue(any('matched no photo' in m for m in res['messages']))
        self.assertNotIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))

        # Same file, same reference, with the setting removed: it resolves.
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n', encoding='utf-8')
        res = self._run(linked=True)
        self.assertIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))

    def test_cp1252_person_record_skips_profile_photo_with_a_warning(self):
        # `_resolve_profile_photo` used to read `profile_photo:` through a
        # bare `except Exception: return None` - safe (no crash) but
        # perfectly silent, unlike every other miss this method already
        # warns about ("matched no photo", "could not build a web image").
        # Linked mode is needed so the read is reached at all - standalone's
        # privacy pre-pass would withhold this person's page outright.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe',
                          frontmatter_extra='profile_photo: mystery.jpg')
        broken = self.archive_root / 'people' / 'person__test_p-aaaaaaaaaa.md'
        broken.write_bytes(
            ('---\nid: p-aaaaaaaaaa\nname: Jane Doe\n'
             'profile_photo: mystery.jpg\n---\n\n## Biography\n\nBorn in Kraków.\n')
            .encode('cp1252'))
        real = self.archive_root / 'photos' / '1890' / 'mystery.jpg'
        real.parent.mkdir(parents=True, exist_ok=True)
        real.write_bytes(b'not-a-real-image-but-exists')
        res = self._run(linked=True)
        self.assertNotIn('mystery.jpg', self._read('persons/p-aaaaaaaaaa.html'))
        messages = res['messages']
        self.assertTrue(
            any('person__test_p-aaaaaaaaaa.md' in m and "isn't saved as UTF-8 text" in m
                and 'profile photo' in m for m in messages), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_standalone_image_derivative(self):
        from PIL import Image
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (2000, 1500), (120, 90, 60)).save(img)
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.png', 'front'))
        self._run(linked=False)
        # An EXIF-stripped, resized derivative is created under media/ and linked.
        derivs = list((self.out_dir / 'media').rglob('*.jpg'))
        self.assertTrue(derivs, 'expected a media derivative to be written')
        with Image.open(derivs[0]) as im:
            self.assertLessEqual(max(im.size), site._DERIVATIVE_MAX_PX)
            self.assertEqual(im.info.get('exif'), None)
        self.assertIn('media/', self._read('sources/s-1111111111.html'))

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_same_stem_photos_get_distinct_derivatives(self):
        # Two photos sharing a filename stem in different folders must not
        # overwrite each other's derivative (P2-1).
        from PIL import Image
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        pconn = self._make_photos_db()
        for i, (group, sub) in enumerate(((1, '1880'), (2, '1890'))):
            img = self.archive_root / 'photos' / sub / 'scan.jpg'
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (300, 200), (10 * i, 20, 30)).save(img)
            pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                          (f'photos/{sub}/scan.jpg', f'g{group}', 1, f'Scan {sub}'))
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          (f'photos/{sub}/scan.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
            # Marked for the family site: a shared build shows no other photo (SPEC §21).
            pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                          (f'photos/{sub}/scan.jpg', 'PUBLISH: Family Site'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        derivs = [p for p in (self.out_dir / 'media' / 'people').glob('*.jpg')
                  if p.name in {site.media_file_name('photos/1880/scan.jpg'),
                                site.media_file_name('photos/1890/scan.jpg')}]
        self.assertEqual(len(derivs), 2, 'both same-stem photos should get distinct derivatives')

    def test_standalone_non_image_kept_in_archive(self):
        self._seed_source('s-1111111111', 'Doc Source', source_type='letter')
        doc = self.archive_root / 'documents' / 'letters' / 'note_s-1111111111.txt'
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text('a letter', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'documents/letters/note_s-1111111111.txt', 'notes'))
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('original kept in the archive', html)      # not copied out of the archive

    def test_source_portrait_honors_living_tagged_gate(self):
        # Win 2's record-head thumbnail reuses the Files section's own file
        # entry, so it must inherit the same living-tagged-photo gate rather
        # than re-resolving (and re-publishing) the image on its own.
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        self._keep_for_the_dead('s-1111111111')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/pic.jpg', 'g1', 1, ''))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('photos/1880/pic.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        # The living-tagged gate is a standalone-only redaction (linked is an
        # unredacted developer preview, like every other asset rule here).
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('data-viewer', html)
        self.assertIn('image kept in the archive', html)

    def test_living_tagged_note_keeps_date_and_role(self):
        # Same bug shape as PR #149 finding 4 (see _with_role_note), but in a
        # fallback branch that fix never touched: the living-tagged-photo gate
        # in _source_file_entries builds its 'note' straight from a fixed
        # string, even though the very source_files row it is iterating
        # (role/copy/date_edtf) is right there. Only the FILE's presentability
        # is degraded (it names a living person) - the indexed date/role/copy
        # facts should still show, exactly as they do on the other degraded
        # paths this same function calls into (_file_entry/
        # _standalone_image_entry).
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        self._keep_for_the_dead('s-1111111111')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, copy, date_edtf) VALUES (?,?,?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front', 'b', '1916-02-26'))
        pconn = self._make_photos_db()
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/pic.jpg', 'g1', 1, ''))
        pconn.execute(
            'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
            ('photos/1880/pic.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('Front, copy b', html)
        self.assertIn('26 February 1916 · image kept in the archive', html)
        self.assertNotIn('pic.jpg', html.split('<ul class="files">', 1)[1].split('</ul>', 1)[0])


def _age(path: Path, seconds: int = 3600) -> None:
    """Backdate a file, so it reads as an original nobody is still editing
    (`_DERIVATIVE_SETTLE_SECONDS`)."""
    then = time.time() - seconds
    os.utime(path, (then, then))


def _no_record_row_pictures(test: unittest.TestCase) -> None:
    """Leave out the Sources list's small copy of each scan (`_record_thumb`),
    a second picture made from every scan, so a test counting the pictures
    one scan makes for its own page counts those alone. The small copy goes
    through the same saved-picture cache; tests/test_site_shared_parts.py
    holds it to that."""
    patcher = unittest.mock.patch.object(site._SiteBuilder, '_record_thumb',
                                         lambda self, sid, page_dir: None)
    patcher.start()
    test.addCleanup(patcher.stop)
    # The Pictures step makes that small copy ahead too; leave it out as well.
    wanted = site_pictures.wanted
    ahead = unittest.mock.patch.object(
        site_pictures, 'wanted', lambda *a, **kw: wanted(*a, **{**kw, 'source_thumbs': False}))
    ahead.start()
    test.addCleanup(ahead.stop)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class DerivativeCacheTests(_Base):
    """Rebuilding the site used to re-make every picture from the full-size
    scans - minutes of decoding on a real archive for pictures identical to
    the last build's. The build now saves each web picture in
    `.cache/site-derivatives/` and copies it back while the original is
    unchanged. These tests hold it to four promises: an unchanged original is
    not decoded again; a changed one always is; a withheld picture never
    reaches the snapshot just because a copy is saved; and the site is the
    same, byte for byte, with or without the saved copies."""

    _make_photos_db = AssetTests._make_photos_db
    _make_photos_fresh = AssetTests._make_photos_fresh

    def setUp(self) -> None:
        super().setUp()
        _no_record_row_pictures(self)

    def _image(self, rel: str, colour=(120, 90, 60), size=(2000, 1500)) -> Path:
        from PIL import Image
        img = self.archive_root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', size, colour).save(img)
        _age(img)
        return img

    def _photo_source(self, sid: str, rel: str, **kw) -> None:
        self._seed_source(sid, 'Photo Source', source_type='photo', **kw)
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            (sid, rel, 'front'))

    def _cache_dir(self) -> Path:
        return self.archive_root / '.cache' / 'site-derivatives'

    def _cache_notes(self) -> list[Path]:
        d = self._cache_dir()
        return sorted(d.glob('*.json')) if d.is_dir() else []

    def _media(self) -> dict[str, bytes]:
        media = self.out_dir / 'media'
        return {p.relative_to(media).as_posix(): p.read_bytes()
                for p in media.rglob('*') if p.is_file()} if media.is_dir() else {}

    def _run_spied(self, **kw):
        """Build once, recording every original the build had to decode."""
        with unittest.mock.patch.object(
                site, '_picture_bytes', wraps=site._picture_bytes) as spy:
            res = self._run(**kw)
        return res, [Path(c.args[0]).name for c in spy.call_args_list]

    @staticmethod
    def _header_markers(data: bytes) -> list[int]:
        """The marker of every segment before a JPEG's picture data."""
        found, pos = [], 2
        while data[pos + 1] != 0xDA:
            found.append(data[pos + 1])
            pos += 2 + int.from_bytes(data[pos + 2:pos + 4], 'big')
        return found

    def test_no_words_inside_a_photo_reach_its_web_copy(self):
        # A scanning program or an old photo editor writes a caption, a name or
        # a file path into the photo itself. JPEG alone has a Comment field
        # beside its Exif, XMP and IPTC; the other kinds have blocks of their own.
        from PIL import Image, PngImagePlugin
        words = 'SECRETWORDS'
        exif = Image.Exif()
        exif[0x010E] = exif[0x013B] = words
        xmp = f'<x:xmpmeta xmlns:x="adobe:ns:meta/">{words}</x:xmpmeta>'.encode()
        text = PngImagePlugin.PngInfo()
        for key in ('comment', 'Comment', 'Description', 'exif', 'dpi'):
            text.add_text(key, words)
        text.add_itxt('XML:com.adobe.xmp', xmp.decode())
        self.archive_root.joinpath('photos').mkdir(exist_ok=True)
        picture = Image.effect_noise((900, 700), 40).convert('RGB')
        for name, options in (
                ('a.jpg', {'comment': words, 'exif': exif, 'xmp': xmp}),
                ('a.png', {'pnginfo': text, 'exif': exif}),
                ('a.gif', {'comment': words.encode()}),
                ('a.webp', {'exif': exif, 'xmp': xmp}),
                ('a.tif', {'exif': exif, 'description': words, 'software': words}),
                ('a.jp2', {'comment': words}),
                ('a.bmp', {})):
            src = self.archive_root / 'photos' / name
            picture.save(src, **options)
            if name != 'a.bmp':
                self.assertIn(words.encode(), src.read_bytes(), f'{name} holds the words to begin with')
            for px, crop in ((site._DERIVATIVE_MAX_PX, None), (site._THUMB_MAX_PX, None),
                             (site._FACE_MAX_PX, (0.5, 0.5, 0.3, 0.3))):
                with self.subTest(name=name, px=px):
                    data = site._picture_bytes(src, px, '.jpg', crop)
                    self.assertNotIn(words.encode(), data)
                    self.assertEqual([m for m in self._header_markers(data)
                                      if m == 0xFE or 0xE1 <= m <= 0xEF], [])

    def _save_as_recipe_2(self, note: Path, data: bytes) -> Path:
        """Rewrite a saved picture as a build before the Comment fix left it."""
        meta = json.loads(note.read_text(encoding='utf-8'))
        meta['fields']['recipe'] = 2
        meta['bytes'], meta['sha256'] = len(data), hashlib.sha256(data).hexdigest()
        old = note.with_name(site._DerivativeCache.entry_key(meta['fields']) + '.json')
        note.unlink()
        note.with_suffix('.jpg').unlink()
        old.write_text(json.dumps(meta), encoding='utf-8')
        old.with_suffix('.jpg').write_bytes(data)
        return old

    def test_a_saved_copy_with_a_comment_is_made_again_once_and_the_rest_are_kept(self):
        for n, name in enumerate(('noted', 'plain'), 1):
            self._image(f'photos/1880/{name}.png', colour=(n * 40, 90, 60))
            self._photo_source(f's-{str(n) * 10}', f'photos/1880/{name}.png')
        self._run(linked=False)
        good = self._media()
        old = []
        for note in self._cache_notes():
            data = note.with_suffix('.jpg').read_bytes()
            if 'noted' in json.loads(note.read_text(encoding='utf-8'))['fields']['path']:
                data = data[:2] + b'\xff\xfe\x00\x0dSECRETWORDS' + data[2:]
            old.append(self._save_as_recipe_2(note, data))

        res, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['noted.png'], 'only the copy with words in it')
        self.assertEqual(self._media(), good)
        self.assertEqual(res['notes'], [])
        self.assertEqual([p.name for p in old if p.exists()], [], 'the old copies are cleared away')
        self.assertFalse([p for p in self._cache_dir().iterdir() if b'SECRETWORDS' in p.read_bytes()])
        self.assertEqual(self._run_spied(linked=False)[1], [], 'once, not on every build')

    def _two_photos_saved_as_recipe_2(self) -> list[Path]:
        """Build with a photo whose original holds a comment and one whose
        original holds none, then age the saved copies to recipe 2."""
        for n, name in enumerate(('noted', 'plain'), 1):
            self._image(f'photos/drive/{name}.png', colour=(n * 40, 90, 60))
            self._photo_source(f's-{str(n) * 10}', f'photos/drive/{name}.png')
        self._run(linked=False)
        old = []
        for note in self._cache_notes():
            data = note.with_suffix('.jpg').read_bytes()
            if 'noted' in json.loads(note.read_text(encoding='utf-8'))['fields']['path']:
                data = data[:2] + b'\xff\xfe\x00\x0dSECRETWORDS' + data[2:]
            old.append(self._save_as_recipe_2(note, data))
        return old

    def test_an_update_with_the_photo_drive_unplugged_keeps_the_saved_copies(self):
        old = self._two_photos_saved_as_recipe_2()
        drive = self.archive_root / 'photos' / 'drive'
        away = self.archive_root / 'photos-away'
        drive.rename(away)
        self._run(linked=False)
        self.assertEqual([p.name for p in old if not (p.exists() and p.with_suffix('.jpg').exists())],
                         [], 'the first build after the update lost saved copies')
        self.assertFalse([n for n, data in self._media().items() if b'SECRETWORDS' in data])

        away.rename(drive)
        _res, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['noted.png'], 'only the copy with words in it')
        self.assertEqual(len(self._media()), 2)
        self.assertFalse([n for n, data in self._media().items() if b'SECRETWORDS' in data])
        self.assertEqual([p.name for p in old if p.exists()], [], 'the old copies are cleared away')

    def test_a_shared_build_keeps_the_old_copy_of_a_picture_it_does_not_show(self):
        # Only the owner's preview shows this one, and it still reads the copy.
        old = self._two_photos_saved_as_recipe_2()
        self.conn.execute('DELETE FROM source_files')
        self._run(linked=False)
        self.assertEqual([p.name for p in old if not p.exists()], [])
        self.assertEqual(self._media(), {})
        # A changed original still lets its old copy go.
        self._image('photos/drive/plain.png', colour=(1, 2, 3), size=(1500, 900))
        self._run(linked=False)
        self.assertEqual(len([p for p in old if p.exists()]), 1)

    def test_second_build_reuses_the_saved_picture_without_decoding_the_original(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        first, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['pic.png'])
        media_first = self._media()
        page_first = self._read('sources/s-1111111111.html')
        self.assertEqual(len(media_first), 1)

        second, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, [], 'the unchanged original was decoded again')
        self.assertEqual(self._media(), media_first)
        self.assertEqual(self._read('sources/s-1111111111.html'), page_first)
        self.assertEqual(second['messages'], first['messages'])

    def test_a_changed_or_touched_original_is_made_again(self):
        from PIL import Image
        changed = self._image('photos/1880/changed.png', colour=(10, 10, 10))
        touched = self._image('photos/1880/touched.png', colour=(20, 20, 20))
        self._image('photos/1880/steady.png', colour=(30, 30, 30))
        for sid, name in (('s-1111111111', 'changed'), ('s-2222222222', 'touched'),
                          ('s-3333333333', 'steady')):
            self._photo_source(sid, f'photos/1880/{name}.png')
        self._run(linked=False)
        self.assertEqual(len(self._cache_notes()), 3)

        # A re-scan saved over the old file (same size on disk, new picture),
        # and a file whose modified-time moved with nothing else changed.
        Image.new('RGB', (2000, 1500), (250, 0, 0)).save(changed)
        _age(changed, 1800)
        _age(touched, 1800)
        res, decoded = self._run_spied(linked=False)
        self.assertEqual(sorted(decoded), ['changed.png', 'touched.png'])

        # The published picture is the new scan's, not the saved old one.
        expected = self.archive_root / 'expected.jpg'
        self.assertTrue(site._make_derivative(changed, expected))
        published = [data for rel, data in self._media().items() if rel.endswith('/' + site.media_file_name('photos/1880/changed.png'))]
        self.assertEqual(published, [expected.read_bytes()])
        # The saved copies of the two old versions are gone: no build could use them.
        self.assertEqual(len(self._cache_notes()), 3)

    def test_a_withheld_picture_never_reaches_media_even_when_a_copy_is_saved(self):
        # One source the owner restricts after the first build, and one photo
        # whose person turns out to be living (the living-tagged-photo gate).
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._image('photos/1880/private.png', colour=(1, 2, 3))
        self._image('photos/1890/jane.png', colour=(4, 5, 6))
        self._image('photos/1900/public.png', colour=(7, 8, 9))
        self._photo_source('s-1111111111', 'photos/1880/private.png')
        self._photo_source('s-2222222222', 'photos/1890/jane.png')
        self._keep_for_the_dead('s-2222222222')
        # One picture stays public, so the rebuild below really runs through
        # the cache: withholding has to happen with saved copies in play.
        self._photo_source('s-3333333333', 'photos/1900/public.png')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1890/jane.png', 'g1', 1, ''))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1890/jane.png', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        self.assertTrue(any(rel.endswith(site.media_file_name('photos/1880/private.png'))
                            for rel in self._media()))
        self.assertTrue(any(rel.endswith(site.media_file_name('photos/1890/jane.png'))
                            for rel in self._media()))
        saved = self._cache_notes()
        # The three web pictures, and the small picture of Jane's photo's
        # tile in her gallery.
        self.assertEqual(len(saved), 4, 'expected all four pictures saved for reuse')

        self.conn.execute("UPDATE sources SET restricted = 1 WHERE id = 's-1111111111'")
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = 'p-aaaaaaaaaa'")
        res, decoded = self._run_spied(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(decoded, [], 'the public picture should have come from the cache')
        self.assertEqual([rel.split('/')[-1] for rel in self._media()],
                         [site.media_file_name('photos/1900/public.png')],
                         'a withheld picture was published')
        self.assertIn('image kept in the archive',
                      self._read('sources/s-2222222222.html'))
        # Still saved (the originals did not change) - just not published.
        self.assertEqual(self._cache_notes(), saved)

    def test_pages_are_identical_with_and_without_saved_pictures(self):
        # The example archive: portraits, photo strips, profile photos, the
        # home hero and a source whose image fails - every derivative path.
        import shutil
        import index as index_mod
        root = self.archive_root / 'example'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        for p in root.rglob('*'):
            if p.is_file() and p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.tif', '.tiff'}:
                _age(p)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})

        def build(out: Path):
            with unittest.mock.patch.object(
                    site, '_picture_bytes', wraps=site._picture_bytes) as spy:
                res = site.run_site(root, out, linked=False)
            self.assertEqual(res['status'], 'ok', res['messages'])
            files = {p.relative_to(out).as_posix(): p.read_bytes()
                     for p in out.rglob('*') if p.is_file() and p.name != '.fha-site'}
            return files, res['messages'], spy.call_count

        cold, cold_messages, cold_decoded = build(self.archive_root / 'cold')
        self.assertTrue(any(rel.startswith('media/') for rel in cold))
        self.assertGreater(cold_decoded, 0)
        warm, warm_messages, warm_decoded = build(self.archive_root / 'warm')
        self.assertEqual(warm_decoded, 0)
        self.assertEqual(sorted(warm), sorted(cold))
        self.assertEqual([rel for rel in sorted(cold) if cold[rel] != warm[rel]], [])
        self.assertEqual(warm_messages, cold_messages)

    def test_a_damaged_saved_picture_is_made_again_and_reported(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        good = self._media()
        [note] = self._cache_notes()
        note.with_suffix('.jpg').write_bytes(b'half a picture')

        res, decoded = self._run_spied(linked=False)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(decoded, ['pic.png'])
        self.assertEqual(self._media(), good)
        self.assertTrue(any('1 saved web picture' in m and 'made again' in m
                            for m in res['notes']), res['notes'])
        self.assertFalse([m for m in res['messages'] if 'saved web picture' in m])

        # Repaired in passing: the next build copies it, quietly.
        res, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, [])
        self.assertEqual(res['notes'], [])

        # A note that will not parse is damage too.
        note.write_text('{', encoding='utf-8')
        res, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['pic.png'])
        self.assertEqual(self._media(), good)
        self.assertTrue(any('could not be read back' in m for m in res['notes']))

    def _malformed_notes(self, good: dict) -> dict[str, bytes]:
        """Every shape of note `_read_note` must refuse, built from a real one.
        Hand edits, half-written files and other tools' leftovers all land
        here; none may raise out of the build (Codex review on PR #233)."""
        def variant(edit):
            note = json.loads(json.dumps(good))
            edit(note)
            return json.dumps(note).encode('utf-8')

        def drop(*keys):
            return lambda n: [n['fields'].pop(k) for k in keys]

        def put(key, value, top=False):
            return lambda n: (n if top else n['fields']).__setitem__(key, value)

        return {
            'missing size and mtime_ns': variant(drop('size', 'mtime_ns')),
            'missing path': variant(drop('path')),
            'missing root': variant(drop('root')),
            'size is null': variant(put('size', None)),
            'size is a string': variant(put('size', '1234')),
            'size is true': variant(put('size', True)),
            'mtime_ns is a float': variant(put('mtime_ns', 1.5)),
            'recipe is a string': variant(put('recipe', '1')),
            'path is empty': variant(put('path', '')),
            'path has a NUL': variant(put('path', good['fields']['path'] + '\x00')),
            'root has a NUL': variant(put('root', 'photos\x00')),
            'path is a list': variant(put('path', ['a'])),
            'root is a number': variant(put('root', 1)),
            'the shape from before #240': variant(
                lambda n: [n['fields'].pop('root'), n['fields'].pop('path'),
                           n['fields'].__setitem__('source', os.path.abspath('pic.png'))]),
            'format is a path': variant(put('format', '/../x')),
            'an extra field': variant(put('extra', 1)),
            'an extra top-level key': variant(put('extra', 1, top=True)),
            'fields is a string': variant(put('fields', 'x', top=True)),
            'sha256 is a number': variant(put('sha256', 7, top=True)),
            'bytes is negative': variant(put('bytes', -1, top=True)),
            'note is a list': b'[1, 2, 3]',
            'note is null': b'null',
            'empty file': b'',
            'binary garbage': bytes(range(256)) * 4,
            'nested past the parser limit': b'[' * 200_000,
        }

    def test_an_incomplete_unused_note_does_not_break_the_build(self):
        # Codex review on PR #233 (P2): prune read `size`/`mtime_ns` outside
        # its guard, so ONE incomplete note - even for a picture no page uses
        # - raised KeyError and failed every standalone rebuild.
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        [real] = self._cache_notes()
        good = json.loads(real.read_text(encoding='utf-8'))
        for name, raw in self._malformed_notes(good).items():
            with self.subTest(name):
                stray = self._cache_dir() / ('f' * 32 + '.json')
                stray.write_bytes(raw)
                stray.with_suffix('.jpg').write_bytes(real.with_suffix('.jpg').read_bytes())
                res, decoded = self._run_spied(linked=False)
                self.assertEqual(res['status'], 'ok', res['messages'])
                self.assertEqual(decoded, [])            # the real entry is still reused
                self.assertFalse(stray.exists(), 'the malformed note was kept')
                self.assertFalse(stray.with_suffix('.jpg').exists())
                self.assertEqual(self._cache_notes(), [real])

    def test_a_malformed_note_for_a_used_picture_is_made_again(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        good_media = self._media()
        [real] = self._cache_notes()
        good_note = real.read_bytes()
        good = json.loads(good_note)
        cases = self._malformed_notes(good)
        cases['picture file missing'] = None
        for name, raw in cases.items():
            with self.subTest(name):
                if raw is None:
                    real.with_suffix('.jpg').unlink()
                else:
                    real.write_bytes(raw)
                res, decoded = self._run_spied(linked=False)
                self.assertEqual(res['status'], 'ok', res['messages'])
                self.assertEqual(decoded, ['pic.png'])
                self.assertEqual(self._media(), good_media)
                self.assertTrue(any('could not be read back' in m for m in res['notes']),
                                res['notes'])
                # Saved again, whole: the next build reuses it.
                self.assertEqual(real.read_bytes(), good_note)
                _, decoded = self._run_spied(linked=False)
                self.assertEqual(decoded, [])

    def test_a_note_whose_picture_is_gone_is_pruned(self):
        self._image('photos/1880/pic.png')
        self._image('photos/1880/other.png', colour=(9, 9, 9))
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        [real] = self._cache_notes()
        stray = self._cache_dir() / ('e' * 32 + '.json')
        good = json.loads(real.read_text(encoding='utf-8'))
        other = (self.archive_root / 'photos' / '1880' / 'other.png').resolve()
        st = other.stat()
        good['fields'].update(path='1880/other.png', size=st.st_size, mtime_ns=st.st_mtime_ns)
        stray.write_text(json.dumps(good), encoding='utf-8')   # no picture beside it
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertFalse(stray.exists())
        self.assertEqual(self._cache_notes(), [real])

    def _cli(self, *, full=False):
        """Run `fha site` the way the owner does, returning (exit, stdout, stderr).
        `full`: `fha site --full`, every page (plain `fha site` is the quick build)."""
        fha_yaml = self.archive_root / 'fha.yaml'
        if not fha_yaml.exists():
            fha_yaml.write_text('roots:\n  photos: photos\n', encoding='utf-8')
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        args = argparse.Namespace(root=str(self.archive_root), out=str(self.out_dir),
                                  linked=False, dry_run=False, full=full)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._cmd_site(args)
        return code, out.getvalue(), err.getvalue()

    def test_a_cache_note_never_turns_a_clean_build_into_warnings(self):
        # Audit of PR #233: the cache notes say "nothing for you to do", so
        # they must not make `fha site` exit 1 ("finished with warnings") -
        # CI runs it under `bash -e`, and the share-and-export skill reads
        # the exit code the AGENTS.md way.
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1880/pic.png', 'g1', 1, ''))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        code, out, err = self._cli()
        self.assertEqual(code, site.EXIT_CLEAN, err)
        note = self._cache_notes()[0]   # the full-size copy; the small one stays good
        note.write_text('{', encoding='utf-8')

        code, out, err = self._cli(full=True)   # a full build reads every picture again
        self.assertEqual(code, site.EXIT_CLEAN, err)
        self.assertIn('Site built', out)
        self.assertIn('could not be read back', err)
        self.assertNotIn('WARNING', err)

        # Headless callers (fha serve's publish) get the same: a clean exit
        # with the note as an info line, not a warning.
        note.write_text('{', encoding='utf-8')
        res = self._run(linked=False)
        self.assertEqual(res.exit_code, site.EXIT_CLEAN)
        self.assertEqual(res['messages'], [])
        self.assertTrue(any(m.level == 'info' and 'could not be read back' in m.text
                            for m in res.messages), res.messages)

    def test_a_cache_folder_that_cannot_be_opened_never_fails_the_build(self):
        # Codex review on PR #233 (P2): on Python 3.10/3.11 `Path.exists` (and
        # `is_file`/`is_dir`) raise PermissionError for a folder the build may
        # not traverse, where 3.14 answers False - so the lookup's existence
        # probe stopped the whole build. Here every filesystem call that
        # touches the cache folder raises, the way an untraversable folder
        # does on the oldest Python we support.
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        good = self._media()
        cache = str(self._cache_dir())

        def blocked(path) -> bool:
            return os.fspath(path).startswith(cache)

        def deny(real):
            def wrapper(*args, **kwargs):
                if args and blocked(args[0]):
                    raise PermissionError(13, 'Permission denied', os.fspath(args[0]))
                return real(*args, **kwargs)
            return wrapper

        P = Path
        patches = [unittest.mock.patch.object(P, name, deny(getattr(P, name)))
                   for name in ('exists', 'is_file', 'is_dir', 'stat', 'read_bytes',
                                'mkdir', 'unlink', 'open')]
        real_mkstemp = tempfile.mkstemp

        def mkstemp(*args, **kwargs):
            if blocked(kwargs.get('dir') or ''):
                raise PermissionError(13, 'Permission denied', kwargs['dir'])
            return real_mkstemp(*args, **kwargs)

        patches += [unittest.mock.patch.object(os, 'listdir', deny(os.listdir)),
                    unittest.mock.patch.object(os, 'stat', deny(os.stat)),
                    unittest.mock.patch.object(tempfile, 'mkstemp', mkstemp)]
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            res, decoded = self._run_spied(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(res.exit_code, site.EXIT_WARNINGS if res['messages'] else site.EXIT_CLEAN)
        self.assertEqual(set(decoded), {'pic.png'})         # made from the original
        self.assertEqual(self._media(), good)
        self.assertTrue(any('could not open the saved web pictures' in m for m in res['notes']),
                        res['notes'])
        self.assertFalse([m for m in res['messages'] if 'web pictures' in m])
        # Nothing was deleted while it could not be looked at.
        self.assertEqual(len(self._cache_notes()), 1)

    def test_a_cache_folder_that_cannot_be_written_never_fails_the_build(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._cache_dir().write_text('not a folder', encoding='utf-8')
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(len(self._media()), 1)
        notes = [m for m in res['notes'] if 'could not save web pictures' in m]
        self.assertEqual(len(notes), 1, res['notes'])
        self.assertIn('`fha site`', notes[0])
        self.assertFalse([m for m in res['notes'] if 'could not tidy' in m])
        self.assertFalse([m for m in res['messages'] if 'web pictures' in m])

    def test_saved_pictures_of_deleted_originals_are_pruned_but_an_unplugged_folder_is_kept(self):
        gone = self._image('photos/1880/gone.png', colour=(1, 1, 1))
        self._image('photos/1880/kept.png', colour=(2, 2, 2))
        unplugged = self._image('photos/drive/away.png', colour=(3, 3, 3))
        for sid, rel in (('s-1111111111', 'photos/1880/gone.png'),
                         ('s-2222222222', 'photos/1880/kept.png'),
                         ('s-3333333333', 'photos/drive/away.png')):
            self._photo_source(sid, rel)
        self._run(linked=False)
        self.assertEqual(len(self._cache_notes()), 3)
        gone.unlink()
        unplugged.unlink()
        unplugged.parent.rmdir()
        self._run(linked=False)
        sources = sorted(Path(json.loads(n.read_text(encoding='utf-8'))['fields']['path']).name
                         for n in self._cache_notes())
        self.assertEqual(sources, ['away.png', 'kept.png'])
        pictures = sorted(p.stem for p in self._cache_dir().glob('*.jpg'))
        self.assertEqual(pictures, sorted(n.stem for n in self._cache_notes()))

    def test_a_new_recipe_makes_every_picture_again(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        [old] = self._cache_notes()
        with unittest.mock.patch.object(site, '_DERIVATIVE_RECIPE_VERSION',
                                        site._DERIVATIVE_RECIPE_VERSION + 1):
            _, decoded = self._run_spied(linked=False)
            self.assertEqual(decoded, ['pic.png'])
            self.assertNotIn(old, self._cache_notes())
            self.assertEqual(len(self._cache_notes()), 1)

    def test_an_original_still_being_edited_is_not_saved(self):
        img = self._image('photos/1880/pic.png')
        os.utime(img)   # modified just now
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=False)
        self.assertEqual(self._cache_notes(), [])
        _age(img)
        self._run(linked=False)
        self.assertEqual(len(self._cache_notes()), 1)

    def test_one_photo_on_many_pages_is_decoded_once_per_build(self):
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self._seed_person(pid, 'Jane Doe')
        self._image('photos/1880/family.png')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1880/family.png', 'g1', 1, 'Family'))
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          ('photos/1880/family.png', pid, 'pid-keyword'))
        pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                      ('photos/1880/family.png', 'PUBLISH: Family Site'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        _, decoded = self._run_spied(linked=False)
        # Once for its web picture and once for its gallery tile's small
        # picture, however many pages and galleries show it. A person's
        # photo strip shows the small one.
        self.assertEqual(decoded, ['family.png', 'family.png'])
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self.assertIn('media/thumbs/' + site.media_file_name('photos/1880/family.png'),
                          self._read(f'persons/{pid}.html'))

    def test_a_photo_strip_loads_the_small_picture_and_waits_to_load_it(self):
        # A person page with a dozen photos used to load every full-size web
        # picture to draw nine-rem squares; the strip now shows the gallery's
        # small copy, loaded as the reader scrolls to it, and opens the large
        # one only when a photo is clicked.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._image('photos/1880/family.png')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1880/family.png', 'g1', 1, 'Family'))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1880/family.png', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                      ('photos/1880/family.png', 'PUBLISH: Family Site'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        strip = html.split('<ul class="pcards pcards-strip', 1)[1].split('</ul>', 1)[0]
        imgs = re.findall(r'<img [^>]*>', strip)
        self.assertTrue(imgs, strip)
        for img in imgs:
            self.assertIn('media/thumbs/', img)
            self.assertIn('loading="lazy"', img)

    def test_a_strip_photo_with_no_small_copy_shows_the_large_one_and_says_so(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._image('photos/1880/family.png')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1880/family.png', 'g1', 1, 'Family'))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1880/family.png', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                      ('photos/1880/family.png', 'PUBLISH: Family Site'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        real = site._SiteBuilder._derive

        def no_small_copies(builder, src, dest, max_px=site._DERIVATIVE_MAX_PX, *a, **kw):
            if max_px == site._THUMB_MAX_PX:
                return False
            return real(builder, src, dest, max_px, *a, **kw)

        with unittest.mock.patch.object(site._SiteBuilder, '_derive', no_small_copies):
            res = self._run(linked=False)
        warn = [m for m in res['messages'] if 'could not build a small picture' in m]
        self.assertTrue(warn, res['messages'])
        self.assertTrue(all('a photo strip shows the larger picture instead' in m for m in warn), warn)
        strip = self._read('persons/p-aaaaaaaaaa.html').split('<ul class="pcards pcards-strip', 1)[1]
        self.assertIn('media/people/', strip.split('</ul>', 1)[0])

    def test_files_with_no_role_are_named_by_type_and_numbered(self):
        # A record whose files: list gives no role: used to show "Picture",
        # "Picture", "File" with the same description on every picture.
        self._seed_source('s-1111111111', 'Letter bundle', source_type='letter')
        for name in ('letter-a', 'letter-b'):
            self._image(f'documents/letter/{name}_s-1111111111.png', size=(400, 300))
        pdf = self.archive_root / 'documents' / 'letter' / 'letter-c_s-1111111111.pdf'
        pdf.write_bytes(b'%PDF-1.4 not a real pdf')
        for name in ('letter-a_s-1111111111.png', 'letter-b_s-1111111111.png',
                     'letter-c_s-1111111111.pdf'):
            self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                              ('s-1111111111', f'documents/letter/{name}', None))
        self._run(linked=False)
        block = self._read('sources/s-1111111111.html').split('<ul class="files">', 1)[1]
        block = block.split('</ul>', 1)[0]
        # The pictures are the viewer's pages, so Files lists only the PDF.
        self.assertNotIn('Picture', block)
        self.assertRegex(block, r'[>\s]PDF[<\s]')
        self.assertNotIn('letter-', re.sub(r'(href|src)="[^"]*"', '', block))
        stage = self._read('sources/s-1111111111.html')
        alts = re.findall(r'<img src="[^"]*" alt="([^"]*)"', stage[stage.index('data-viewer-stage'):stage.index('class="ws-film"')])
        self.assertEqual(len(alts), len(set(alts)), alts)
        # A scan page already says its number: "Page 2", not "Page 2, picture 2".
        html = self._read('sources/s-1111111111.html')
        self.assertIn('alt="Page 2 of Letter bundle"', html)
        self.assertNotRegex(html, r'alt="Page \d, picture')

    def test_a_held_back_picture_with_no_role_is_named_without_its_file_name(self):
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        self._keep_for_the_dead('s-1111111111')
        self._image('photos/1880/larry-at-the-lake.png', size=(400, 300))
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-1111111111', 'photos/1880/larry-at-the-lake.png', None))
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1880/larry-at-the-lake.png', 'g1', 1, ''))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1880/larry-at-the-lake.png', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        block = html.split('<ul class="files">', 1)[1].split('</ul>', 1)[0]
        self.assertIn('Picture', block)
        self.assertIn('image kept in the archive', block)
        self.assertNotIn('larry', html.lower().replace('living larry', ''))

    def test_the_linked_preview_neither_reads_nor_writes_saved_pictures(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._run(linked=True)
        self.assertFalse(self._cache_dir().exists())

    # - a photo drive or archive that moves (#240) -
    #
    # The saved pictures were keyed on each original's full path, so a photo
    # drive that came back under another letter, or an archive folder moved
    # to a new place, made the next build decode every scan again - the slow
    # first build, all over - and left the old entries in the cache for good.

    def _drive(self, name: str) -> Path:
        """A folder outside the archive standing in for an external photo drive."""
        drive = Path(self._tmp.name).parent / f'{Path(self._tmp.name).name}-{name}'
        self.addCleanup(shutil.rmtree, drive, True)
        return drive

    def _point_photos_at(self, folder: Path) -> None:
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: {json.dumps(folder.as_posix())}\n', encoding='utf-8')

    def _drive_image(self, drive: Path, rel: str, colour) -> Path:
        from PIL import Image
        img = drive / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (2000, 1500), colour).save(img)
        _age(img)
        return img

    def _three_drive_photos(self, drive: Path) -> None:
        self._point_photos_at(drive)
        for i, name in enumerate(('a', 'b', 'c'), 1):
            self._drive_image(drive, f'1895/{name}.png', (i * 40, 60, 90))
            self._photo_source(f's-{i}{i}{i}{i}{i}{i}{i}{i}{i}{i}', f'photos/1895/{name}.png')

    def test_a_photo_drive_under_a_new_letter_reuses_every_saved_picture(self):
        old, new = self._drive('d'), self._drive('e')
        self._three_drive_photos(old)
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(sorted(decoded), ['a.png', 'b.png', 'c.png'])
        media = self._media()
        notes = self._cache_notes()

        # The drive comes back as E: (copied with its modified times kept),
        # and fha.yaml is pointed at it.
        shutil.copytree(old, new, copy_function=shutil.copy2)
        shutil.rmtree(old)
        self._point_photos_at(new)
        res, decoded = self._run_spied(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(decoded, [], 'pictures were made again after the drive letter changed')
        self.assertEqual(self._media(), media)
        self.assertEqual(self._cache_notes(), notes, 'old entries were left behind or renamed')

    def test_a_moved_archive_folder_reuses_every_saved_picture(self):
        self._image('photos/1880/pic.png')
        self._image('documents/letters/letter.png', colour=(5, 50, 150))
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._photo_source('s-2222222222', 'documents/letters/letter.png')
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(sorted(decoded), ['letter.png', 'pic.png'])
        media = self._media()
        self.conn.commit()

        moved = self._drive('moved') / 'Family Archive'
        shutil.copytree(self.archive_root, moved, copy_function=shutil.copy2)
        write_path_manifest(index_manifest_path(moved), record_path_manifest(moved))
        future = time.time() + 5
        os.utime(moved / '.cache' / 'index.sqlite', (future, future))
        with unittest.mock.patch.object(
                site, '_picture_bytes', wraps=site._picture_bytes) as spy:
            res = site.run_site(moved, moved / '.cache' / 'site', linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(spy.call_count, 0, 'pictures were made again after the archive moved')
        out = moved / '.cache' / 'site' / 'media'
        self.assertEqual({p.relative_to(out).as_posix(): p.read_bytes()
                          for p in out.rglob('*') if p.is_file()}, media)

    def test_a_changed_photo_on_a_moved_drive_is_still_made_again(self):
        old, new = self._drive('d'), self._drive('e')
        self._three_drive_photos(old)
        self._run(linked=False)
        shutil.copytree(old, new, copy_function=shutil.copy2)
        shutil.rmtree(old)
        self._point_photos_at(new)
        # A re-scan saved over b.png on the new drive: same size, new picture.
        changed = self._drive_image(new, '1895/b.png', (250, 0, 0))
        _age(changed, 1800)
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['b.png'])
        expected = self.archive_root / 'expected.jpg'
        self.assertTrue(site._make_derivative(changed, expected))
        self.assertEqual([data for rel, data in self._media().items() if rel.endswith('/' + site.media_file_name('photos/1895/b.png'))],
                         [expected.read_bytes()])
        self.assertEqual(len(self._cache_notes()), 3, "b.png's old entry was not pruned")

    def test_an_unplugged_drive_keeps_its_saved_pictures_until_it_returns_elsewhere(self):
        old, new = self._drive('d'), self._drive('e')
        self._three_drive_photos(old)
        self._run(linked=False)
        notes = self._cache_notes()
        self.assertEqual(len(notes), 3)

        # Unplugged: the build cannot find the photos, and must not prune them.
        shutil.move(str(old), str(new))
        self._run(linked=False)
        self.assertEqual(self._cache_notes(), notes, 'an unplugged drive lost its saved pictures')

        # Plugged back in, as E:.
        self._point_photos_at(new)
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, [])
        self.assertEqual(self._cache_notes(), notes)

    @unittest.skipUnless(os.path.normcase('A') == 'a', 'needs a case-blind file system (Windows)')
    def test_one_photo_spelled_two_ways_is_one_saved_picture(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._photo_source('s-2222222222', 'Photos/1880/PIC.png')
        _, decoded = self._run_spied(linked=False)
        self.assertEqual([d.lower() for d in decoded], ['pic.png'])
        self.assertEqual(len(self._cache_notes()), 1)

    # A `roots:` change that gives a file a new key (PR #264 audit, F1): the
    # old entry can never be hit again, so it must go in the same build that
    # remakes the picture - or the cache grows for good, which #240 set out
    # to stop. An unplugged root still keeps everything.

    def _set_roots(self, **aliases: Path) -> None:
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n' + ''.join(f'  {a}: {json.dumps(p.as_posix())}\n'
                                 for a, p in aliases.items()), encoding='utf-8')

    def _saved_places(self) -> list[tuple[str, str]]:
        notes = [json.loads(n.read_text(encoding='utf-8'))['fields'] for n in self._cache_notes()]
        return sorted((f['root'], f['path']) for f in notes)

    def test_a_new_nested_root_leaves_no_orphan_behind(self):
        drive = self._drive('d')
        self._three_drive_photos(drive)
        self._run(linked=False)
        self._set_roots(photos=drive, scans=drive / '1895')
        self._run(linked=False)
        self.assertEqual(self._saved_places(),
                         [('scans', 'a.png'), ('scans', 'b.png'), ('scans', 'c.png')])

    def test_a_new_alias_for_the_same_folder_leaves_no_orphan_behind(self):
        drive = self._drive('d')
        self._three_drive_photos(drive)
        self._run(linked=False)
        self._set_roots(photos=drive, album=drive)   # `album` sorts first
        self._run(linked=False)
        self.assertEqual(self._saved_places(),
                         [('album', '1895/a.png'), ('album', '1895/b.png'), ('album', '1895/c.png')])

    def test_a_renamed_root_leaves_no_orphan_behind(self):
        drive = self._drive('d')
        self._drive_image(drive, '1895/a.png', (40, 60, 90))
        self._set_roots(scans=drive)
        self._photo_source('s-1111111111', 'scans/1895/a.png')
        self._run(linked=False)
        self.assertEqual(self._saved_places(), [('scans', '1895/a.png')])
        self._set_roots(negatives=drive)
        self.conn.execute("UPDATE source_files SET path = 'negatives/1895/a.png'")
        self._run(linked=False)
        self.assertEqual(self._saved_places(), [('negatives', '1895/a.png')])

    def test_an_unplugged_root_of_its_own_still_keeps_its_saved_pictures(self):
        drive = self._drive('d')
        self._drive_image(drive, '1895/a.png', (40, 60, 90))
        self._set_roots(scans=drive)
        self._photo_source('s-1111111111', 'scans/1895/a.png')
        self._run(linked=False)
        shutil.move(str(drive), str(self._drive('away')))
        self._run(linked=False)
        self.assertEqual(self._saved_places(), [('scans', '1895/a.png')])

    def test_where_a_file_sits_is_its_root_and_the_path_inside_it(self):
        drive = self._drive('d')
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: {json.dumps(drive.as_posix())}\n'
            f'  scans: {json.dumps((drive / "scans").as_posix())}\n'
            f'  same: {json.dumps(drive.as_posix())}\n', encoding='utf-8')
        from _lib import load_fha_yaml
        cache = site._DerivativeCache(self.archive_root, load_fha_yaml(self.archive_root))
        outside = self._drive('elsewhere') / 'x.jpg'
        self.assertEqual(cache.location(drive / '1895' / 'x.jpg'), ('photos', '1895/x.jpg'))
        # Nested roots: the most specific wins; two names for one folder: the alphabet.
        self.assertEqual(cache.location(drive / 'scans' / 'x.jpg'), ('scans', 'x.jpg'))
        self.assertEqual(cache.location(self.archive_root / 'notes' / 'hero.jpg'),
                         ('', 'notes/hero.jpg'))
        self.assertEqual(cache.location(self.archive_root / 'documents' / 'a.jpg'),
                         ('documents', 'a.jpg'))
        self.assertEqual(cache.location(outside), ('/', outside.resolve().as_posix()))

    def _make_legacy(self, note: Path, original: Path) -> Path:
        """Rewrite a saved picture's note the way a build before #240 wrote
        it - keyed on the original's full path - as an update would find it."""
        entry = json.loads(note.read_text(encoding='utf-8'))
        fields = {k: v for k, v in entry['fields'].items() if k not in ('root', 'path', 'source')}
        fields['source'] = os.path.abspath(original)
        fields['recipe'] = 2
        key = hashlib.sha256(json.dumps(fields, sort_keys=True).encode('utf-8')).hexdigest()[:32]
        entry['fields'] = fields
        legacy = self._cache_dir() / f'{key}.json'
        picture = note.with_suffix(fields['format'])
        if legacy != note:
            legacy.with_suffix(fields['format']).write_bytes(picture.read_bytes())
            picture.unlink()
            note.unlink()
        legacy.write_text(json.dumps(entry), encoding='utf-8')
        return legacy

    def test_pictures_saved_before_the_update_are_carried_over_not_made_again(self):
        kept = self._image('photos/1880/kept.png', colour=(1, 1, 1))
        changed = self._image('photos/1880/changed.png', colour=(2, 2, 2))
        self._photo_source('s-1111111111', 'photos/1880/kept.png')
        self._photo_source('s-2222222222', 'photos/1880/changed.png')
        self._run(linked=False)
        media = self._media()
        by_name = {}
        for note in self._cache_notes():
            data = json.loads(note.read_text(encoding='utf-8'))['fields']
            by_name[Path(data.get('path') or data.get('source')).name] = note
        legacy_kept = self._make_legacy(by_name['kept.png'], kept)
        legacy_changed = self._make_legacy(by_name['changed.png'], changed)
        # And one that will not parse, left by who knows what.
        (self._cache_dir() / ('d' * 32 + '.json')).write_text('{"fields": {"source": 1}}',
                                                             encoding='utf-8')
        _age(changed, 1800)   # changed since it was saved: not carried over

        res, decoded = self._run_spied(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(decoded, ['changed.png'])
        self.assertEqual(self._media(), media)
        self.assertEqual(res['notes'], [], 'an old saved picture was reported as damaged')
        # Only new-style entries remain, one per picture, and they are reused.
        fields = [json.loads(n.read_text(encoding='utf-8'))['fields'] for n in self._cache_notes()]
        self.assertEqual(sorted((f.get('root'), f.get('path')) for f in fields),
                         [('photos', '1880/changed.png'), ('photos', '1880/kept.png')])
        self.assertFalse(legacy_kept.exists())
        self.assertFalse(legacy_changed.exists())
        self.assertEqual(sorted(p.stem for p in self._cache_dir().glob('*.jpg')),
                         sorted(n.stem for n in self._cache_notes()))
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, [])


def _save_sideways(path: Path) -> None:
    """A photo as a phone held sideways stores it: 400 by 200 stored pixels
    with Exif Orientation 6 (turn a quarter clockwise to view). The stored
    left quarter is red, so the upright picture is 200 by 400 with red at
    the top; the rest is blue. The file's ending picks the format (a `.tif`
    is a TIFF scan)."""
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new('RGB', (400, 200), (0, 0, 255))
    im.paste((255, 0, 0), (0, 0, 100, 200))
    exif = Image.Exif()
    exif[0x0112] = 6
    im.save(path, exif=exif)
    _age(path)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class UprightWebPictureTests(_Base):
    """A photo taken with the phone held sideways shows upright on the
    shared site, as it does in the owner's photo program, wherever the site
    shows it. The web copy carries no Exif, so the build turns the pixels."""

    _make_photos_db = AssetTests._make_photos_db
    _make_photos_fresh = AssetTests._make_photos_fresh
    _media = DerivativeCacheTests._media
    _cache_notes = DerivativeCacheTests._cache_notes
    _cache_dir = DerivativeCacheTests._cache_dir
    _run_spied = DerivativeCacheTests._run_spied

    def assert_media_upright(self):
        from PIL import Image
        media = self._media()
        self.assertTrue(media, 'no web picture was made')
        for rel, data in media.items():
            with Image.open(io.BytesIO(data)) as im:
                im = im.convert('RGB')
                self.assertGreater(im.height, im.width, f'{rel} is lying on its side')
                top = im.getpixel((im.width // 2, im.height // 10))
                bottom = im.getpixel((im.width // 2, im.height * 9 // 10))
                self.assertGreater(top[0], 200, f'{rel}: the top is not the red end')
                self.assertGreater(bottom[2], 200, f'{rel}: the bottom is not the blue end')

    def _one_picture(self, kind):
        """A site whose only picture is a sideways phone photo, shown one way."""
        _save_sideways(self.archive_root / 'photos' / '1950' / 'reunion.jpg')
        cfg = 'roots:\n  photos: photos\n'
        if kind == 'hero':
            cfg += 'site:\n  hero: reunion.jpg\n'
        (self.archive_root / 'fha.yaml').write_text(cfg, encoding='utf-8')
        if kind == 'embed':
            home = self.archive_root / 'notes' / 'home.md'
            home.parent.mkdir(parents=True, exist_ok=True)
            home.write_text('Welcome.\n\n![[reunion.jpg|The reunion]]\n', encoding='utf-8')
        self._seed_person('p-bbbbbbbbbb', 'Grandpa Gone',
                          frontmatter_extra='profile_photo: reunion.jpg' if kind == 'profile' else '')

    def test_a_source_page_scan_is_upright(self):
        _save_sideways(self.archive_root / 'photos' / '1950' / 'reunion.jpg')
        self._seed_source('s-1111111111', 'Reunion photo', source_type='photo')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-1111111111', 'photos/1950/reunion.jpg', 'front'))
        self._run(linked=False)
        self.assertIn('media/', self._read('sources/s-1111111111.html'))
        self.assert_media_upright()

    def test_a_photo_strip_picture_is_upright(self):
        _save_sideways(self.archive_root / 'photos' / '1950' / 'reunion.jpg')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        pconn = self._make_photos_db()
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1950/reunion.jpg', 'g1', 1, 'The reunion'))
        pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                      ('photos/1950/reunion.jpg', 'PUBLISH: Family Site'))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1950/reunion.jpg', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()
        self._run(linked=False)
        self.assertIn('class="pcards pcards-strip"', self._read('persons/p-aaaaaaaaaa.html'))
        self.assert_media_upright()

    def test_a_portrait_is_upright(self):
        self._one_picture('profile')
        self._run(linked=False)
        self.assertIn('media/', self._read('persons/p-bbbbbbbbbb.html'))
        self.assert_media_upright()

    def test_the_hero_is_upright(self):
        self._one_picture('hero')
        self._run(linked=False)
        self.assertIn('media/', self._read('index.html'))
        self.assert_media_upright()

    def test_a_hand_placed_embed_is_upright(self):
        self._one_picture('embed')
        self._run(linked=False)
        self.assertIn('media/', self._read('index.html'))
        self.assert_media_upright()

    def test_a_sideways_tiff_scan_is_turned_once(self):
        # Pillow's TIFF reader turns the picture upright itself as it loads;
        # turning it again would lay it on its other side.
        _save_sideways(self.archive_root / 'photos' / '1950' / 'scan.tif')
        self._seed_source('s-1111111111', 'Scanned photo', source_type='photo')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-1111111111', 'photos/1950/scan.tif', 'front'))
        self._run(linked=False)
        self.assertIn('media/', self._read('sources/s-1111111111.html'))
        self.assert_media_upright()

    def test_a_pictures_size_is_given_upright(self):
        for name in ('phone.jpg', 'scan.tif'):
            path = self.archive_root / 'photos' / name
            _save_sideways(path)
            self.assertEqual(site._picture_size(path), (200, 400), name)

    def test_a_picture_saved_before_pictures_were_turned_is_made_again(self):
        # A build from before pictures were turned upright saved the stored
        # pixels, sideways. The next build must make the picture again, not
        # copy that saved one back onto the site.
        from PIL import Image

        def old_recipe(src, max_px, suffix, crop=None):
            with Image.open(src) as im:
                im = im.convert('RGB')
                im.thumbnail((max_px, max_px))
                buf = io.BytesIO()
                im.save(buf, format=Image.registered_extensions()[suffix.lower()])
            return buf.getvalue()

        self._one_picture('hero')
        with unittest.mock.patch.object(site, '_picture_bytes', old_recipe), \
                unittest.mock.patch.object(site, '_DERIVATIVE_RECIPE_VERSION', 1):
            self._run(linked=False)
        self.assertEqual(len(self._cache_notes()), 1)
        _, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['reunion.jpg'])
        self.assert_media_upright()


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class DamagedAndHugeScanTests(_Base):
    """A big scan of a family photo, or a JPEG cut short by a copy that
    stopped a few bytes early, used to be left off the shared site with no
    word of which file or why (#746). Both are made now; a picture that
    still cannot be made is named in the build's warnings, with the reason,
    so the owner can repair that one file."""

    _image = DerivativeCacheTests._image
    _photo_source = DerivativeCacheTests._photo_source

    def setUp(self) -> None:
        super().setUp()
        _no_record_row_pictures(self)

    def _truncated_jpeg(self, rel: str) -> Path:
        from PIL import Image
        path = self.archive_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        im = Image.new('RGB', (300, 200))
        im.putdata([((x * 7) % 256, (y * 5) % 256, (x * y) % 256)
                    for y in range(200) for x in range(300)])
        im.save(path, format='JPEG', quality=90)
        path.write_bytes(path.read_bytes()[:-200])
        _age(path)
        return path

    def test_a_jpeg_cut_short_is_made(self):
        from PIL import ImageFile
        path = self._truncated_jpeg('photos/1950/cut-short.jpg')
        self.assertIsNotNone(site._picture_bytes(path, 1200, '.jpg'))
        self.assertFalse(ImageFile.LOAD_TRUNCATED_IMAGES, 'the setting leaked past the picture')

    def test_a_scan_over_pillows_size_limit_is_made(self):
        # A real one is a 300-megapixel scan; a low limit stands in for it.
        path = self._image('photos/1950/big-scan.png', size=(100, 100))
        with unittest.mock.patch.object(site.Image, 'MAX_IMAGE_PIXELS', 2000):
            self.assertIsNotNone(site._picture_bytes(path, 1200, '.jpg'))
            self.assertEqual(site.Image.MAX_IMAGE_PIXELS, 2000, 'the limit leaked past the picture')

    def test_a_helper_leaves_a_huge_scan_to_the_build_itself(self):
        # Seven helpers each decoding a 300-megapixel scan at once would ask
        # for more memory than the computer has. A helper gives a scan over
        # Pillow's limit back, and the build makes it, one at a time.
        path = self._image('photos/1950/big-scan.png', size=(100, 100))
        with unittest.mock.patch.object(site.Image, 'MAX_IMAGE_PIXELS', 2000):
            data, _caught = site._picture_job(str(path), 1200, '.jpg')
            self.assertIsNone(data, 'a helper decoded a scan over the limit')
            self.assertIsNotNone(site._picture_bytes(path, 1200, '.jpg'))

    def test_a_scan_over_a_thousand_megapixels_is_left_off_as_too_big(self):
        path = self._image('photos/1950/huge-scan.png', size=(100, 100))
        with unittest.mock.patch.object(site.Image, 'MAX_IMAGE_PIXELS', 2000), \
                unittest.mock.patch.object(site, '_PICTURE_PIXEL_CAP', 5000):
            self.assertIsNone(site._picture_bytes(path, 1200, '.jpg'))
            self.assertEqual(site.Image.MAX_IMAGE_PIXELS, 2000, 'the limit leaked past the picture')
        reason, lasting = site._PICTURE_TROUBLE.pop(str(path))
        self.assertIn('too big', reason)
        self.assertTrue(lasting)

    def test_a_passing_trouble_says_what_to_do_and_is_not_a_fault_of_the_file(self):
        reason, lasting = site._picture_trouble(MemoryError())
        self.assertFalse(lasting)
        self.assertIn('Close other programs and build again', reason)
        reason, lasting = site._picture_trouble(PermissionError(13, 'Permission denied'))
        self.assertFalse(lasting)
        self.assertIn('Close any program that has it open and build again', reason)
        reason, lasting = site._picture_trouble(OSError('broken data stream when reading image file'))
        self.assertTrue(lasting)
        self.assertNotIn('broken data stream', reason)
        reason, lasting = site._picture_trouble(FileNotFoundError(2, 'No such file or directory'))
        self.assertFalse(lasting)
        self.assertIn('the file was not found; it may have been moved or deleted', reason)
        self.assertNotIn('Close any program', reason)
        # Pillow raises these for a damaged file too: it fails the same way
        # every build, so it is a fault of the file.
        for exc in (ValueError('tile cannot extend outside image'), EOFError(),
                    SyntaxError('not a TIFF file')):
            with self.subTest(exc=type(exc).__name__):
                reason, lasting = site._picture_trouble(exc)
                self.assertTrue(lasting)
                self.assertIn('the file is damaged', reason)
                self.assertNotIn('tile', reason)

    def test_a_picture_that_still_fails_is_named_once_with_the_reason(self):
        broken = self.archive_root / 'photos' / '1890' / 'broken.jpg'
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_bytes(b'\xff\xd8 this is not a whole jpeg')
        _age(broken)
        self._photo_source('s-4444444444', 'photos/1890/broken.jpg')
        res = self._run(linked=False)
        named = [m for m in res['messages'] if 'could not make the web copy of photos/1890/broken.jpg' in m]
        self.assertEqual(len(named), 1, res['messages'])
        self.assertIn('damaged', named[0])
        self.assertTrue(named[0].startswith('WARNING:'), named[0])

    def test_a_photo_under_a_photos_folder_elsewhere_is_named_the_archives_way(self):
        # His photos live on another drive. The warning names the file the
        # way his records do (`photos/...`), never by his own folders.
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        photos = Path(outside.name) / 'Family Photos'
        broken = photos / '1890' / 'broken.jpg'
        broken.parent.mkdir(parents=True)
        broken.write_bytes(b'\xff\xd8 this is not a whole jpeg')
        _age(broken)
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: {photos.as_posix()}\n', encoding='utf-8')
        self._photo_source('s-4444444444', 'photos/1890/broken.jpg')
        res = self._run(linked=False)
        named = [m for m in res['messages'] if 'could not make the web copy of' in m]
        self.assertEqual(len(named), 1, res['messages'])
        self.assertIn('could not make the web copy of photos/1890/broken.jpg:', named[0])
        self.assertNotIn('Family Photos', named[0])
        self.assertNotIn(Path(outside.name).name, named[0])


class HomeBannerSizesTests(_Base):
    """The home page's banner photo took half the bytes a relative on a slow
    phone line waited through before the first words. Every phone (a screen
    up to 600px wide, whatever its density) now gets a smaller copy, a wide
    screen the same copy as before, and the picture is asked for only after
    the page is laid out. Both copies are saved for reuse like every other
    picture."""

    _image = DerivativeCacheTests._image
    _media = DerivativeCacheTests._media
    _cache_notes = DerivativeCacheTests._cache_notes
    _cache_dir = DerivativeCacheTests._cache_dir
    _run_spied = DerivativeCacheTests._run_spied

    def banner(self, name='reunion.png', size=(2000, 1500)):
        self._image(f'photos/1950/{name}', size=size)
        (self.archive_root / 'fha.yaml').write_text(
            f'roots:\n  photos: photos\nsite:\n  hero: {name}\n', encoding='utf-8')

    def banner_html(self) -> str:
        html = self._read('index.html')
        return re.search(r'<figure class="home-hero[^"]*"[^>]*>(<picture>.*?</picture>)</figure>', html, re.S).group(1)

    def sizes(self) -> dict:
        from PIL import Image
        return {rel: Image.open(io.BytesIO(data)).size for rel, data in self._media().items()}

    def test_every_phone_gets_the_phone_copy_and_a_wide_screen_the_usual_one(self):
        self.banner()
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        full = site.media_file_name('reunion.png')
        small = full.replace('.jpg', '-800.jpg')
        self.assertEqual(self.sizes(), {f'hero/{full}': (1200, 900), f'hero/{small}': (800, 600)})
        # The wide screen's copy is the one every other picture gets.
        expected = self.archive_root / 'expected.jpg'
        self.assertTrue(site._make_derivative(self.archive_root / 'photos/1950/reunion.png', expected))
        self.assertEqual(self._media()[f'hero/{full}'], expected.read_bytes())
        # Chosen by the screen's width, never its density, each copy with its
        # own size so the page does not move when it arrives.
        self.assertEqual(
            self.banner_html(),
            f'<picture><source media="(max-width: 600px)" srcset="media/hero/{small}" '
            f'width="800" height="600"><img src="media/hero/{full}" width="1200" height="900" '
            'alt="" loading="lazy" fetchpriority="low" decoding="async"></picture>')

    def test_the_phone_copy_is_wide_and_tall_enough_for_the_band(self):
        # Every case: (original, the phone copy or None for one copy).
        cases = {
            'ordinary 3:2': ((3000, 2000), (800, 533)),
            'square': ((1600, 1600), (800, 800)),
            'long strip': ((2850, 500), None),
            'wide 2:1': ((4000, 2000), None),
            'upright': ((1500, 2000), None),
            'small': ((700, 400), None),
        }
        for what, (original, want) in cases.items():
            with self.subTest(what):
                got = site._hero_phone_size(original)
                self.assertEqual(got, want)
                if got:
                    self.assertGreaterEqual(got[0], site._HERO_PHONE_MIN_WIDTH)
                    self.assertGreaterEqual(got[1], site._HERO_PHONE_BAND_CSS * site._HERO_PHONE_DENSITY)

    def test_the_band_sizes_are_the_stylesheets(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        rule = re.search(r'\.home-hero img \{[^}]*\}', css).group(0)
        self.assertIn('min-height: 9rem', rule)
        self.assertEqual(site._HERO_PHONE_BAND_CSS, 9 * 16)

    def test_a_long_strip_upright_or_small_banner_keeps_one_copy(self):
        for name, size in (('strip.png', (2850, 500)), ('upright.png', (1500, 2000)),
                           ('small.png', (700, 400))):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                self.banner(name, size)
                self._run(linked=False)
                self.assertEqual(list(self._media()), [f'hero/{site.media_file_name(name)}'])
                html = self.banner_html()
                self.assertNotIn('<source', html)
                w, h = list(self.sizes().values())[0]
                self.assertIn(f'width="{w}" height="{h}"', html)

    def test_a_second_build_makes_neither_copy_again(self):
        self.banner()
        _first, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['reunion.png', 'reunion.png'])
        self.assertEqual(len(self._cache_notes()), 2)
        media = self._media()
        _second, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, [])
        self.assertEqual(self._media(), media)

    def test_a_new_banner_picture_is_made_and_the_old_one_goes(self):
        self.banner()
        self._run(linked=False)
        self.banner('wedding.png', size=(1800, 1200))
        _res, decoded = self._run_spied(linked=False)
        self.assertEqual(decoded, ['wedding.png', 'wedding.png'])
        full = site.media_file_name('wedding.png')
        self.assertEqual(sorted(self._media()),
                         [f'hero/{full.replace(".jpg", "-800.jpg")}', f'hero/{full}'])

    def test_the_owners_preview_shows_the_original(self):
        self.banner()
        self._run(linked=True)
        html = self.banner_html()
        self.assertIn('reunion.png', html)
        self.assertNotIn('<source', html)
        self.assertFalse((self.out_dir / 'media').exists())


class _InProcessSpy:
    """Counts the pictures decoded in the build's own process: calls to
    `_picture_bytes` made while no inline-worker job is running. It counts
    what the inline stand-in actually runs, so it does not depend on which
    module copy another test file left in `sys.modules`."""

    def __init__(self, real) -> None:
        self._real = real
        self.call_count = 0

    def __call__(self, *args, **kwargs):
        if not _InlineExecutor.running:
            self.call_count += 1
        return self._real(*args, **kwargs)


class _InlineExecutor:
    """A stand-in for ProcessPoolExecutor that runs each job the moment it is
    handed over, in this process, and records what it was given. It keeps the
    logic tests below fast and lets them see every picture handed to the
    workers; the tests that need real worker processes start real ones."""

    submitted: list[str] = []
    running = 0   # jobs being run right now, so a spy can tell them from the build's own decodes

    def __init__(self, *args, **kwargs) -> None:
        pass

    def submit(self, fn, *args):
        import concurrent.futures
        type(self).submitted.append(Path(args[0]).name)
        future = concurrent.futures.Future()
        type(self).running += 1
        try:
            future.set_result(fn(*args))
        except BaseException as e:  # noqa: BLE001 - handed back like a real pool would
            future.set_exception(e)
        finally:
            type(self).running -= 1
        return future

    def shutdown(self, wait=True, cancel_futures=False) -> None:
        pass


class PicturePoolCloseTests(unittest.TestCase):
    """An interrupted build's `close` (#248): it waits for the pool's own
    manager thread as well as the workers. That thread reaps the same workers,
    and while it is still finishing, this process can see a worker that has
    already gone as "still running" - the flake the Ctrl+C test caught."""

    def test_an_interrupted_close_waits_for_the_manager_thread_after_the_workers(self):
        order = []

        class _Proc:
            def __init__(self, name):
                self.name = name

            def terminate(self):
                order.append(('terminate', self.name))

            def join(self, timeout=None):
                order.append(('join', self.name))

        class _Manager:
            def join(self, timeout=None):
                order.append(('join', 'manager'))

        class _Executor:
            def __init__(self):
                self._processes = {1: _Proc('w1'), 2: _Proc('w2')}
                self._executor_manager_thread = _Manager()

            def shutdown(self, wait=True, cancel_futures=False):
                order.append(('shutdown', wait))
                # What the real one does: it forgets its workers and thread.
                self._processes = None
                self._executor_manager_thread = None

        pool = site._PicturePool(2)
        pool._executor = _Executor()
        pool.close(abort=True)
        self.assertIn(('join', 'manager'), order)
        self.assertEqual(order[-1], ('join', 'manager'), order)
        self.assertTrue(pool.broken)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class ParallelPictureTests(_Base):
    """A first `fha site` of a big archive spent most of its ten-odd minutes
    decoding scans one at a time (#239). The build now hands that step to
    worker processes. These tests hold it to the promises that make it safe:
    the site is the same, byte for byte and warning for warning, with or
    without workers; a picture a privacy gate withholds never reaches a
    worker, the cache or media/; `site.picture_workers: 1` turns the workers
    off; workers that cannot start or that fail leave the build finished the
    same; saved pictures are still copied, not made again; and Ctrl+C leaves
    no worker running and no half-written file."""

    _make_photos_db = AssetTests._make_photos_db
    _make_photos_fresh = AssetTests._make_photos_fresh
    _image = DerivativeCacheTests._image
    _photo_source = DerivativeCacheTests._photo_source
    _cache_dir = DerivativeCacheTests._cache_dir
    _cache_notes = DerivativeCacheTests._cache_notes
    _media = DerivativeCacheTests._media

    def setUp(self) -> None:
        super().setUp()
        _no_record_row_pictures(self)
        _InlineExecutor.submitted = []

    def _set_workers(self, value) -> None:
        (self.archive_root / 'fha.yaml').write_text(
            f'site:\n  picture_workers: {value}\n', encoding='utf-8')

    def _site_files(self, out: Path | None = None) -> dict[str, bytes]:
        out = out or self.out_dir
        return {p.relative_to(out).as_posix(): p.read_bytes()
                for p in out.rglob('*') if p.is_file() and p.name != '.fha-site'}

    @contextlib.contextmanager
    def _workers(self, *, inline=True, before_pool=0):
        """Hand pictures to the workers from the first one on. `inline` swaps
        the process pool for `_InlineExecutor`. Yields a spy on in-process
        decodes. `create=True`: on a build without workers the setting does
        not exist, and the test must fail on its assertions, not on setup."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(unittest.mock.patch.object(
                site, '_PICTURES_BEFORE_POOL', before_pool, create=True))
            if inline:
                stack.enter_context(unittest.mock.patch(
                    'concurrent.futures.ProcessPoolExecutor', _InlineExecutor))
            spy = _InProcessSpy(site._picture_bytes)
            stack.enter_context(unittest.mock.patch.object(site, '_picture_bytes', spy))
            yield spy

    def _fresh_build(self, **workers_kw):
        """A first build: nothing saved yet. Returns (site files, messages,
        notes, pictures decoded in this process)."""
        shutil.rmtree(self._cache_dir(), ignore_errors=True)
        with self._workers(**workers_kw) as spy:
            res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        return self._site_files(), res['messages'], res['notes'], spy.call_count

    def _three_sources_and_a_broken_scan(self) -> None:
        for i, colour in enumerate(((200, 10, 10), (10, 200, 10), (10, 10, 200)), start=1):
            self._image(f'photos/1880/pic{i}.png', colour=colour)
            self._photo_source(f's-{i}{i}{i}{i}{i}{i}{i}{i}{i}{i}', f'photos/1880/pic{i}.png')
        broken = self.archive_root / 'photos' / '1890' / 'broken.jpg'
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_bytes(b'\xff\xd8 this is not a whole jpeg')
        _age(broken)
        self._photo_source('s-4444444444', 'photos/1890/broken.jpg')

    # - byte-identical, serial vs parallel -

    def test_the_example_archive_is_identical_with_and_without_workers(self):
        # Real worker processes, on every derivative path the showcase has:
        # source portraits, photo strips, profile photos, embeds, the hero.
        import index as index_mod
        root = self.archive_root / 'example'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        for p in root.rglob('*'):
            if p.is_file():
                _age(p)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(root, {})

        def build(name: str, workers: int):
            shutil.rmtree(root / '.cache' / 'site-derivatives', ignore_errors=True)
            out = self.archive_root / name
            with self._workers(inline=False) as spy, unittest.mock.patch.object(
                    site, '_auto_picture_workers', lambda: workers, create=True):
                res = site.run_site(root, out, linked=False)
            self.assertEqual(res['status'], 'ok', res['messages'])
            return self._site_files(out), res['messages'], res['notes'], spy.call_count

        serial, serial_messages, serial_notes, serial_decoded = build('serial', 1)
        parallel, parallel_messages, parallel_notes, parallel_decoded = build('parallel', 2)
        media = [rel for rel in serial if rel.startswith('media/')]
        self.assertGreater(len(media), 3)
        # The Pictures step makes each web copy once, ahead of the pages (and
        # a few it could not foresee, such as portraits, during them); a
        # photo shown in two spots is one saved copy written twice.
        distinct = len({serial[rel] for rel in media})
        self.assertGreaterEqual(serial_decoded, distinct)
        self.assertLess(parallel_decoded, serial_decoded,
                        'the pictures were not made by the workers')
        self.assertEqual(sorted(parallel), sorted(serial))
        self.assertEqual([rel for rel in serial if serial[rel] != parallel[rel]], [])
        self.assertEqual(parallel_messages, serial_messages)
        self.assertEqual(parallel_notes, serial_notes)
        self.assertGreaterEqual(len(list((root / '.cache' / 'site-derivatives').glob('*.json'))),
                                distinct, 'every picture the workers made should be saved')

    def test_a_picture_the_workers_cannot_make_gives_the_serial_pages_and_warnings(self):
        # Every picture is made before the first page is written, so a
        # picture that fails is known by then: its pages leave it off, with
        # its warning, and the build does not go round again. The pages and
        # warnings equal a build without workers.
        self._three_sources_and_a_broken_scan()
        self._set_workers(1)
        serial, serial_messages, _, _ = self._fresh_build()
        self.assertTrue(any('could not build a web image for photos/1890/broken.jpg' in m
                            for m in serial_messages), serial_messages)

        self._set_workers(2)
        with unittest.mock.patch.object(
                site._SiteBuilder, 'run', autospec=True, side_effect=site._SiteBuilder.run) as run:
            parallel, parallel_messages, _, decoded = self._fresh_build()
        self.assertEqual(run.call_count, 1, 'a failed picture sent the build round again')
        self.assertEqual(sorted(_InlineExecutor.submitted),
                         ['broken.jpg', 'pic1.png', 'pic2.png', 'pic3.png'])
        # Only the broken scan is made here: the step tries it once itself
        # after its helper gave up; the pages copy the rest.
        self.assertEqual(decoded, 1, 'the pages copied what the step made')
        self.assertEqual(len(list(self._cache_dir().glob('*.failed'))), 1)
        self.assertEqual(sorted(parallel), sorted(serial))
        self.assertEqual([rel for rel in serial if serial[rel] != parallel[rel]], [])
        self.assertEqual(parallel_messages, serial_messages)

    def test_pillow_warnings_keep_their_one_at_a_time_order(self):
        # A huge scan makes Pillow print a DecompressionBombWarning. A worker
        # catches it and the build shows it when the picture lands, in the
        # order the pictures were handed over - the serial order.
        self._three_sources_and_a_broken_scan()

        def build(workers):
            self._set_workers(workers)
            with warnings.catch_warnings(record=True) as caught, unittest.mock.patch.object(
                    site.Image, 'MAX_IMAGE_PIXELS', 2_000_000):
                warnings.simplefilter('always')
                self._fresh_build()
            return [str(w.message) for w in caught
                    if issubclass(w.category, site.Image.DecompressionBombWarning)]

        serial = build(1)
        self.assertEqual(len(serial), 3, serial)
        self.assertEqual(build(2), serial)

    # - privacy is decided before a picture is handed over -

    def test_a_withheld_or_living_picture_is_made_ahead_but_never_published(self):
        # The Pictures step saves a copy of every picture, whoever it shows,
        # in the private cache. On the candidate lists: a living person's
        # photo on a published source page, and a restricted source's scan.
        # Their gates still refuse them at the pages, so neither reaches
        # media/ or any page. (A banner placed by hand would ship by the
        # owner's choice, #622, so none is set here.)
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\nsite:\n  picture_workers: 2\n', encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', living='true')
        self._image('photos/1880/private.png', colour=(1, 2, 3))
        self._image('photos/1890/jane.png', colour=(4, 5, 6))
        self._image('photos/1900/public.png', colour=(7, 8, 9))
        self._photo_source('s-1111111111', 'photos/1880/private.png', restricted=1)
        self._photo_source('s-2222222222', 'photos/1890/jane.png')
        self._keep_for_the_dead('s-2222222222')
        self._photo_source('s-3333333333', 'photos/1900/public.png')
        pconn = self._make_photos_db()
        for rel in ('photos/1880/private.png', 'photos/1890/jane.png', 'photos/1900/public.png'):
            pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                          (rel, rel, 1, 'The sealed portrait' if 'private' in rel else ''))
        pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                      ('photos/1890/jane.png', 'p-aaaaaaaaaa', 'pid-keyword'))
        pconn.commit()
        pconn.close()
        self._make_photos_fresh()

        with self._workers():
            res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(sorted(set(_InlineExecutor.submitted)),
                         ['jane.png', 'private.png', 'public.png'])
        self.assertEqual([rel.split('/')[-1] for rel in self._media()],
                         [site.media_file_name('photos/1900/public.png')])
        # The copies made ahead stay in the private cache...
        self.assertGreaterEqual(len(self._cache_notes()), 3)
        # ...and no file of the built site holds a withheld picture's bytes.
        withheld = {p.read_bytes() for p in self._cache_dir().glob('*.jpg')} - {
            data for rel, data in self._media().items()}
        built = {p.read_bytes() for p in self.out_dir.rglob('*') if p.is_file()}
        self.assertTrue(withheld)
        self.assertFalse(withheld & built)
        self.assertIn('image kept in the archive',
                      self._read('sources/s-2222222222.html'))
        # Neither the withheld file's name nor its caption reaches the home page.
        home = self._read('index.html')
        self.assertNotIn('private.png', home)
        self.assertNotIn('The sealed portrait', home)

    # - the switch, and workers that cannot work -

    def test_picture_workers_1_makes_every_picture_here(self):
        self._three_sources_and_a_broken_scan()
        self._set_workers(1)
        _, messages, _, decoded = self._fresh_build()
        self.assertEqual(_InlineExecutor.submitted, [])
        self.assertEqual(decoded, 4)
        self.assertFalse([m for m in messages if 'picture_workers' in m])

    def test_the_setting_is_read_as_a_number_of_workers(self):
        with unittest.mock.patch.object(site, '_auto_picture_workers', lambda: 3):
            for raw, expected in ((None, 3), ('auto', 3), ('', 3), (1, 1), (4, 4), (4.0, 4),
                                  (500, site._PICTURE_WORKERS_LIMIT)):
                with self.subTest(raw=raw):
                    self.assertEqual(site._picture_workers_setting({'picture_workers': raw}),
                                     (expected, None))
            for raw in (0, -2, 2.5, True, 'many', [2]):
                with self.subTest(raw=raw):
                    workers, warning = site._picture_workers_setting({'picture_workers': raw})
                    self.assertEqual(workers, 3)
                    self.assertIn('site.picture_workers', warning)

    def test_a_bad_setting_warns_once_and_the_site_still_builds(self):
        self._image('photos/1880/pic.png')
        self._photo_source('s-1111111111', 'photos/1880/pic.png')
        self._set_workers('lots')
        files, messages, _, _ = self._fresh_build()
        self.assertEqual(len([m for m in messages if 'site.picture_workers' in m]), 1, messages)
        self.assertTrue(any(rel.startswith('media/') for rel in files))

    def test_the_automatic_choice_leaves_room_for_the_build_and_its_memory(self):
        gib = site._PICTURE_WORKER_MEMORY
        cases = ((16, 64 * gib, site._AUTO_PICTURE_WORKERS_MAX), (4, 64 * gib, 3),
                 (16, 3 * gib, 3), (16, None, 2), (16, gib // 2, 1), (1, 64 * gib, 1))
        for cpus, free, expected in cases:
            with self.subTest(cpus=cpus, free=free), \
                    unittest.mock.patch.object(site, '_available_memory', lambda: free), \
                    unittest.mock.patch('os.cpu_count', lambda: cpus), \
                    unittest.mock.patch('os.process_cpu_count', lambda: cpus, create=True):
                self.assertEqual(site._auto_picture_workers(), expected)
        free = site._available_memory()
        self.assertTrue(free is None or free > 0)

    def test_workers_that_cannot_start_leave_the_site_as_a_serial_build(self):
        self._three_sources_and_a_broken_scan()
        self._set_workers(1)
        serial = self._fresh_build()

        class _NoProcesses:
            def __init__(self, *args, **kwargs):
                raise OSError('no new processes here')

        self._set_workers(2)
        for name, patch in (
                ('no processes', unittest.mock.patch('concurrent.futures.ProcessPoolExecutor',
                                                     _NoProcesses)),
                ('packaged program', unittest.mock.patch.object(sys, 'frozen', True, create=True))):
            with self.subTest(name), patch:
                files, messages, notes, decoded = self._fresh_build(inline=False)
                self.assertEqual(decoded, 4)
                self.assertEqual((files, messages, notes), serial[:3])

    def test_workers_that_break_part_way_hand_their_pictures_back(self):
        # A worker killed for memory breaks the whole pool: every picture it
        # held is made here instead, and the pool is not used again.
        import concurrent.futures
        import concurrent.futures.process as cf_process
        self._three_sources_and_a_broken_scan()
        self._set_workers(1)
        serial = self._fresh_build()

        class _BreaksOnFirstUse(_InlineExecutor):
            def submit(self, fn, *args):
                type(self).submitted.append(Path(args[0]).name)
                future = concurrent.futures.Future()
                future.set_exception(cf_process.BrokenProcessPool('a worker died'))
                return future

        self._set_workers(2)
        with unittest.mock.patch('concurrent.futures.ProcessPoolExecutor', _BreaksOnFirstUse), \
                unittest.mock.patch.object(site._SiteBuilder, 'run', autospec=True,
                                           side_effect=site._SiteBuilder.run) as run:
            files, messages, notes, decoded = self._fresh_build(inline=False)
        self.assertEqual(len(_BreaksOnFirstUse.submitted), 1, 'a broken pool was used again')
        # The handed-back picture was made here, and so was every one after
        # it, so each answer was known before its page: no second pass.
        self.assertEqual(run.call_count, 1)
        self.assertEqual(decoded, 4)
        self.assertEqual((files, messages, notes), serial[:3])

    # - saved pictures -

    def test_saved_pictures_are_copied_and_no_worker_is_asked(self):
        self._three_sources_and_a_broken_scan()
        self._set_workers(2)
        first, first_messages, _, _ = self._fresh_build()
        self.assertEqual(len(self._cache_notes()), 3)
        _InlineExecutor.submitted = []
        with self._workers() as spy:
            res = self._run(linked=False)
        # Saved pictures are copied, never handed over. The broken scan
        # (never saved) failed last time, so it is made here, at once, even
        # though this build hands over from the first picture on.
        self.assertEqual(_InlineExecutor.submitted, [])
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(self._site_files(), first)
        self.assertEqual(res['messages'], first_messages)

        # With the real threshold, a rebuild with one miss (a scan that can
        # never be made) makes it here: no workers, and no second pass.
        _InlineExecutor.submitted = []
        with self._workers(before_pool=site._PICTURES_BEFORE_POOL) as spy, \
                unittest.mock.patch.object(site._SiteBuilder, 'run', autospec=True,
                                           side_effect=site._SiteBuilder.run) as run:
            res = self._run(linked=False)
        self.assertEqual(_InlineExecutor.submitted, [], 'a rebuild with one miss started workers')
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(res['messages'], first_messages)

    # - Pillow's warnings, shown once each as Python would (PR #242 audit F1) -

    def _huge_scan(self, rel: str, side: int, *, truncate: bool = False) -> None:
        """A grey scan just over Pillow's DecompressionBombWarning size (about
        89 million pixels): opening it warns, in any process. `truncate` keeps
        only its header, so it warns and then cannot be made."""
        from PIL import Image
        img = self.archive_root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('L', (side, side), 128).save(img, compress_level=1)
        if truncate:
            img.write_bytes(img.read_bytes()[:4000])
        _age(img)

    def _shown_warnings(self, workers: int, before_pool: int) -> list[str]:
        """The Pillow warnings Python actually shows during a first build,
        under its default show-once rule, with real worker processes."""
        self._set_workers(workers)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('default')   # also clears what earlier builds showed
            self._fresh_build(inline=False, before_pool=before_pool)
        return [f'{w.filename}:{w.lineno}: {w.message}' for w in caught
                if issubclass(w.category, site.Image.DecompressionBombWarning)]

    def test_one_warning_from_two_same_size_scans_shows_once_as_one_at_a_time(self):
        # Two scans of the same size give the same warning text. One at a
        # time, Python shows it once. Split between this process and a
        # worker, it was shown twice: the worker's copy was replayed through
        # a registry of its own.
        self._huge_scan('photos/1880/huge1.png', 9500)
        self._huge_scan('photos/1880/huge2.png', 9500)
        self._photo_source('s-1111111111', 'photos/1880/huge1.png')
        self._photo_source('s-2222222222', 'photos/1880/huge2.png')
        serial = self._shown_warnings(1, 1)
        self.assertEqual(len(serial), 1, serial)
        self.assertEqual(self._shown_warnings(2, 1), serial)

    def test_a_broken_scans_warning_shows_once(self):
        # A huge scan that warns and then cannot be made: it warns in the
        # Pictures step. Python must still show it once, as a one-at-a-time
        # build does, however many times a page asks for it.
        self._huge_scan('photos/1880/huge.png', 9600, truncate=True)
        self._photo_source('s-1111111111', 'photos/1880/huge.png')
        serial = self._shown_warnings(1, 0)
        self.assertEqual(len(serial), 1, serial)
        with unittest.mock.patch.object(site._SiteBuilder, 'run', autospec=True,
                                        side_effect=site._SiteBuilder.run) as run:
            parallel = self._shown_warnings(2, 0)
        self.assertEqual(run.call_count, 1, 'the broken scan sent the build round again')
        self.assertEqual(parallel, serial)

    # - scans that can never be made (PR #242 audit F2) -

    def test_scans_that_never_work_are_known_before_any_page_is_written(self):
        # More broken scans than the first few made in-process. The step
        # leaves each a `.failed` note, the pages leave them off with one
        # warning each, no build goes round twice, and the next build tries
        # them here, at once, never in a worker.
        broken = []
        for i in range(10):
            rel = f'photos/1890/broken{i}.jpg'
            img = self.archive_root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(b'\xff\xd8 not a whole jpeg ' + bytes([i]))
            _age(img)
            self._photo_source(f's-{i}{i}{i}{i}{i}bbbbb', rel)
            broken.append(img)
        self._set_workers(1)
        serial, serial_messages, _, _ = self._fresh_build()
        self.assertEqual(len([m for m in serial_messages if 'could not build a web image' in m]), 10)

        self._set_workers(2)
        run_spy = unittest.mock.patch.object(site._SiteBuilder, 'run', autospec=True,
                                             side_effect=site._SiteBuilder.run)
        with run_spy as run:
            self._fresh_build(before_pool=site._PICTURES_BEFORE_POOL)
        self.assertEqual(run.call_count, 1, 'the first build went round twice')
        self.assertEqual(len(list(self._cache_dir().glob('*.failed'))), 10)

        for _ in range(2):
            _InlineExecutor.submitted = []
            with self._workers(before_pool=site._PICTURES_BEFORE_POOL), run_spy as run:
                res = self._run(linked=False)
            self.assertEqual(run.call_count, 1, 'a rebuild went round twice')
            self.assertEqual(_InlineExecutor.submitted, [])
            # A note never makes a failed picture look made.
            self.assertEqual(self._site_files(), serial)
            self.assertEqual(res['messages'], serial_messages)

        # A fixed scan is a new file: no note, back to the workers.
        from PIL import Image
        Image.new('RGB', (800, 600), (10, 120, 30)).save(broken[3], format='JPEG')
        _age(broken[3], 1800)
        _InlineExecutor.submitted = []
        with self._workers(), run_spy as run:
            res = self._run(linked=False)
        self.assertEqual(_InlineExecutor.submitted, ['broken3.jpg'])
        self.assertEqual(run.call_count, 1)
        self.assertTrue(any(rel.endswith(site.media_file_name('photos/1890/broken3.jpg'))
                            for rel in self._media()))
        self.assertEqual(len([m for m in res['messages'] if 'could not build a web image' in m]), 9)
        # Its old note is pruned with the old version of the file.
        self.assertEqual(len(list(self._cache_dir().glob('*.failed'))), 9)

    def test_a_failure_note_never_stands_in_for_a_picture(self):
        # Even a note whose key matches cannot be fetched as a picture, and a
        # picture saved under the same key clears it.
        cache = site._DerivativeCache(self.archive_root, {})
        src = self._image('photos/1880/pic.png')
        fields = cache.entry_fields(src, os.stat(src), 1200, '.jpg')
        key = cache.entry_key(fields)
        cache.save_failure(key, fields)
        self.assertTrue(cache.failed_before(key, fields))
        self.assertIsNone(cache.fetch(key, fields))
        self.assertFalse(cache.damaged, 'a failure note is not a damaged picture')
        other = dict(fields, size=fields['size'] + 1)
        self.assertFalse(cache.failed_before(key, other))
        (self._cache_dir() / f'{key}.failed').write_text('{"fields": 1}', encoding='utf-8')
        self.assertFalse(cache.failed_before(key, fields), 'a malformed note was trusted')
        cache.save_failure(key, fields)
        cache.save(key, fields, b'picture')
        self.assertFalse((self._cache_dir() / f'{key}.failed').exists())

    # - Ctrl+C -

    def test_ctrl_c_leaves_no_worker_running_and_no_half_written_file(self):
        import multiprocessing
        from PIL import Image
        for i in range(8):
            rel = f'photos/1880/big{i}.png'
            img = self.archive_root / rel
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (6000, 4500), (i * 20, 40, 60)).save(img, compress_level=1)
            _age(img)
            self._photo_source(f's-{i}{i}{i}{i}{i}aaaaa', rel)
        self._set_workers(2)

        def interrupted(builder):
            raise KeyboardInterrupt

        closes = []
        real_close = site._PicturePool.close

        def spy_close(pool, *, abort):
            closes.append(abort)
            return real_close(pool, abort=abort)

        with self._workers(inline=False), \
                unittest.mock.patch.object(site._SiteBuilder, 'build_discoveries_page', interrupted), \
                unittest.mock.patch.object(site._PicturePool, 'close', spy_close):
            with self.assertRaises(KeyboardInterrupt):
                self._run(linked=False)
        # The step had finished and let its helpers go before the interrupt.
        self.assertEqual(closes, [False])
        self.assertEqual(multiprocessing.active_children(), [])
        leftovers = [p.name for p in self._cache_dir().glob('*')] if self._cache_dir().is_dir() else []
        self.assertFalse([n for n in leftovers if n.startswith('.tmp-')], leftovers)
        cache = site._DerivativeCache(self.archive_root, {})
        for note in self._cache_notes():
            fields = json.loads(note.read_text(encoding='utf-8'))['fields']
            self.assertIsNotNone(cache.fetch(note.stem, fields), f'{note.name} is damaged')

    def test_ctrl_c_while_waiting_for_the_last_picture_stops_at_once(self):
        # The last picture is the one the build waits on at the very end. A
        # Ctrl+C during that wait used to find the queue already empty, so the
        # workers were shut down politely - which waits for the decode still
        # running, since the workers ignore Ctrl+C (PR #242 review).
        import concurrent.futures
        import multiprocessing
        from PIL import Image
        rel = 'photos/1880/last.png'
        img = self.archive_root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (6000, 4500), (90, 40, 60)).save(img, compress_level=1)
        _age(img)
        self._photo_source('s-1111111111', rel)
        self._set_workers(2)

        waited_on = []

        def interrupted_wait(future, timeout=None):
            waited_on.append(future)
            raise KeyboardInterrupt

        closes = []
        real_close = site._PicturePool.close

        def spy_close(pool, *, abort):
            closes.append(abort)
            return real_close(pool, abort=abort)

        with self._workers(inline=False), \
                unittest.mock.patch.object(concurrent.futures.Future, 'result', interrupted_wait), \
                unittest.mock.patch.object(site._PicturePool, 'close', spy_close):
            with self.assertRaises(KeyboardInterrupt):
                self._run(linked=False)
        self.assertEqual(len(waited_on), 1, 'the interrupt should come in the wait for the last picture')
        self.assertEqual(closes, [True], 'the workers were waited for instead of stopped')
        self.assertEqual(multiprocessing.active_children(), [])
        leftovers = [p.name for p in self._cache_dir().glob('.tmp-*')] if self._cache_dir().is_dir() else []
        self.assertEqual(leftovers, [])
        self.assertFalse((self.out_dir / 'media').is_dir() and any((self.out_dir / 'media').rglob('*.jpg')),
                         'a picture still being made was written')

    # - the linked preview -

    def test_the_linked_preview_starts_no_workers(self):
        self._three_sources_and_a_broken_scan()
        self._set_workers(4)
        with self._workers():
            res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        self.assertEqual(_InlineExecutor.submitted, [])
        self.assertFalse((self.out_dir / 'media').exists())


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class PicturesFirstTests(_Base):
    """`fha site pictures` (TOOLING §12, "Pictures first"): every web copy is
    saved before any page is written, so a first build shows one honest
    Pictures stage, a picture that cannot be made is known before its pages
    are, and no build goes round twice. The pages are the same as ever, and
    a picture reaches media/ only when a page asks for it."""

    _make_photos_db = AssetTests._make_photos_db
    _make_photos_fresh = AssetTests._make_photos_fresh
    _image = DerivativeCacheTests._image
    _photo_source = DerivativeCacheTests._photo_source
    _cache_dir = DerivativeCacheTests._cache_dir
    _cache_notes = DerivativeCacheTests._cache_notes
    _media = DerivativeCacheTests._media
    _site_files = ParallelPictureTests._site_files
    _workers = ParallelPictureTests._workers
    _set_workers = ParallelPictureTests._set_workers
    _three_sources_and_a_broken_scan = ParallelPictureTests._three_sources_and_a_broken_scan

    def setUp(self) -> None:
        super().setUp()
        _no_record_row_pictures(self)
        _InlineExecutor.submitted = []
        (self.archive_root / 'fha.yaml').write_text('roots:\n  photos: photos\n', encoding='utf-8')

    def _pictures(self, **kw):
        """`fha site pictures`, as the library entry point runs it."""
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        return site.run_pictures(self.archive_root, **kw)

    def _two_sources(self) -> None:
        for i, colour in enumerate(((200, 10, 10), (10, 200, 10)), start=1):
            self._image(f'photos/1880/pic{i}.png', colour=colour)
            self._photo_source(f's-{i}{i}{i}{i}{i}{i}{i}{i}{i}{i}', f'photos/1880/pic{i}.png')

    def test_the_command_saves_every_picture_and_writes_no_pages(self):
        self._two_sources()
        out = self._pictures()
        self.assertEqual(out['status'], 'ok', out['messages'])
        self.assertEqual((out['result'].total, out['result'].made, out['result'].saved), (2, 2, 0))
        self.assertEqual(len(self._cache_notes()), 2)
        self.assertFalse(self.out_dir.exists(), 'the command wrote a site')

    def test_the_command_makes_only_what_is_missing_and_can_be_run_again(self):
        self._two_sources()
        self._pictures()
        with unittest.mock.patch.object(site, '_picture_bytes',
                                        wraps=site._picture_bytes) as spy:
            again = self._pictures()
        self.assertEqual(spy.call_count, 0)
        self.assertEqual((again['result'].made, again['result'].saved), (0, 2))
        self._image('photos/1880/pic3.png', colour=(1, 2, 3))
        self._photo_source('s-3333333333', 'photos/1880/pic3.png')
        with unittest.mock.patch.object(site, '_picture_bytes',
                                        wraps=site._picture_bytes) as spy:
            third = self._pictures()
        self.assertEqual([Path(c.args[0]).name for c in spy.call_args_list], ['pic3.png'])
        self.assertEqual((third['result'].made, third['result'].saved), (1, 2))

    def test_a_stopped_run_keeps_what_it_made_and_carries_on(self):
        self._two_sources()
        real = site._picture_bytes
        calls = []

        def stops_on_the_second(src, *a, **kw):
            calls.append(Path(src).name)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(src, *a, **kw)

        with unittest.mock.patch.object(site, '_picture_bytes', stops_on_the_second):
            with self.assertRaises(KeyboardInterrupt):
                self._pictures()
        self.assertEqual(len(self._cache_notes()), 1)
        again = self._pictures()
        self.assertEqual((again['result'].made, again['result'].saved), (1, 1))
        self.assertEqual(len(self._cache_notes()), 2)

    def test_a_full_build_makes_every_picture_before_the_first_page(self):
        self._two_sources()
        seen = []
        real = site._SiteBuilder.build_source_page

        def first_page(builder, sid):
            seen.append(len(self._cache_notes()))
            return real(builder, sid)

        with unittest.mock.patch.object(site._SiteBuilder, 'build_source_page', first_page):
            res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(seen[0], 2, 'a page was written before the pictures were made')
        timing = json.loads((self.archive_root / '.cache' / 'site-builds'
                             / 'last-timings.json').read_text(encoding='utf-8'))
        self.assertIn('pictures', timing['phases'])
        self.assertEqual(timing['phases']['pictures']['group'], 'Pictures')

    def test_a_picture_that_cannot_be_made_is_left_off_with_one_warning_and_no_second_pass(self):
        self._three_sources_and_a_broken_scan()
        # The broken scan is on two source pages' lists: still one warning.
        self._photo_source('s-5555555555', 'photos/1890/broken.jpg')
        with unittest.mock.patch.object(site._SiteBuilder, 'run', autospec=True,
                                        side_effect=site._SiteBuilder.run) as run:
            res = self._run(linked=False)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(list(self._cache_dir().glob('*.failed'))), 1)
        said = [m for m in res['messages'] if 'broken.jpg' in m]
        self.assertEqual(len(said), len(set(said)), said)
        self.assertEqual(len([m for m in said if 'could not build a web image' in m]), 1)
        self.assertIn('image could not be processed', self._read('sources/s-4444444444.html'))
        self.assertFalse(hasattr(site._SiteBuilder, 'needs_serial_rebuild'))

    def test_fha_site_pictures_names_a_picture_it_cannot_make(self):
        self._three_sources_and_a_broken_scan()
        out = self._pictures()
        self.assertEqual(out['status'], 'ok', out['messages'])
        self.assertEqual([m for m in out['messages'] if 'broken.jpg' in m],
                         [site._failed_picture_warning(
                             'photos/1890/broken.jpg',
                             site._picture_trouble(site.Image.UnidentifiedImageError('x')))])

    def test_a_quick_build_and_the_linked_preview_have_no_pictures_step(self):
        self._two_sources()
        self._run(linked=False)
        with unittest.mock.patch.object(site._SiteBuilder, '_pictures_step') as step:
            res = self._run_changed()
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertIsNotNone(res['rebuilt'], 'not a quick build')
        self.assertEqual(step.call_count, 0)
        shutil.rmtree(self._cache_dir())
        self._run(linked=True)
        self.assertFalse(self._cache_dir().exists(), 'the preview made saved pictures')

    def _run_changed(self):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        return site.run_site(self.archive_root, self.out_dir, linked=False, changed=True)

    def test_pictures_made_ahead_are_kept_when_no_page_uses_them(self):
        self._image('photos/1880/sealed.png', colour=(5, 5, 5))
        self._image('photos/1880/open.png', colour=(9, 9, 9))
        self._photo_source('s-1111111111', 'photos/1880/sealed.png', restricted=1)
        self._photo_source('s-2222222222', 'photos/1880/open.png')
        self._pictures()
        self.assertEqual(len(self._cache_notes()), 2)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self.assertEqual(len(self._cache_notes()), 2, 'pruning removed a picture no page used')
        self._run(linked=False)
        self.assertEqual(len(self._cache_notes()), 2)
        # Kept in the private cache, never published.
        self.assertEqual([rel.split('/')[-1] for rel in self._media()],
                         [site.media_file_name('photos/1880/open.png')])

    def test_a_picture_that_changed_since_the_step_is_made_in_the_main_process(self):
        from PIL import Image
        self._two_sources()
        self._pictures()
        changed = self.archive_root / 'photos' / '1880' / 'pic1.png'
        Image.new('RGB', (2000, 1500), (250, 0, 0)).save(changed)
        _age(changed, 1800)
        with unittest.mock.patch.object(site, '_picture_bytes', wraps=site._picture_bytes) as spy:
            res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        # Made once more: by the Pictures step of this very build.
        self.assertEqual([Path(c.args[0]).name for c in spy.call_args_list], ['pic1.png'])
        expected = self.archive_root / 'expected.jpg'
        self.assertTrue(site._make_derivative(changed, expected))
        shown = [d for rel, d in self._media().items()
                 if rel.endswith(site.media_file_name('photos/1880/pic1.png'))]
        self.assertEqual(shown, [expected.read_bytes()])

    def test_the_command_reports_in_plain_words_and_by_exit_code(self):
        self._three_sources_and_a_broken_scan()
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        args = argparse.Namespace(root=str(self.archive_root), step='pictures', quiet=True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._cmd_site(args)
        self.assertEqual(code, site.EXIT_WARNINGS, err.getvalue())
        self.assertIn('4 wanted', out.getvalue())
        self.assertIn('3 made now', out.getvalue())
        self.assertIn('1 could not be made', out.getvalue())

    def _pictures_command(self, **flags):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        args = argparse.Namespace(root=str(self.archive_root), step='pictures', quiet=True,
                                  **flags)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = site._cmd_site(args)
        return code, out.getvalue(), err.getvalue()

    def test_a_dry_run_of_the_pictures_makes_nothing(self):
        self._two_sources()
        code, out, err = self._pictures_command(dry_run=True)
        self.assertEqual(code, site.EXIT_FAILURE)
        self.assertIn('--dry-run', err)
        self.assertFalse(self._cache_dir().exists() and any(self._cache_dir().iterdir()))

    def test_a_picture_folder_that_cannot_be_written_is_a_failure_said_plainly(self):
        self._two_sources()

        def refuse(cache, key, fields, data):
            cache.write_error = 'No space left on device'
        with unittest.mock.patch.object(site._DerivativeCache, 'save', refuse):
            code, out, err = self._pictures_command()
        self.assertEqual(code, site.EXIT_FAILURE, out + err)
        self.assertIn('could not be written', err)
        self.assertIn('No space left on device', err)
        self.assertNotIn('The site is complete', out + err)

    def test_a_stop_is_heard_while_the_helpers_last_pictures_come_in(self):
        import concurrent.futures
        import site_status

        class Late(concurrent.futures.Future):
            def done(self):            # never "done" early: everything waits for the end
                return False

        class Pool:
            broken = False
            queue_limit = 100

            def submit(self, src, px, suffix):
                f = Late()
                f.set_result((b'x', []))
                return f

            def close(self, abort=False):
                self.aborted = abort

        self._two_sources()
        cache = site._DerivativeCache(self.archive_root, {'roots': {'photos': 'photos'}})
        requests = [site_pictures.Request(self.archive_root / f'photos/1880/pic{i}.png', 1200)
                    for i in (1, 2)]
        calls = []

        def check_stop():
            calls.append(1)
            if len(calls) > len(requests):          # the first check after the last request
                raise site_status.BuildStopRequested('stop')
        pool = Pool()
        with self.assertRaises(site_status.BuildStopRequested):
            site_pictures.fill(cache, requests, make_bytes=lambda *a: b'x',
                               settled=lambda src, st: True, pool=pool, made_here_first=0,
                               check_stop=check_stop)
        self.assertTrue(pool.aborted)

    def test_a_picture_a_helper_gives_up_on_is_tried_again_here(self):
        # A helper can fail for a passing reason (no memory while others decode
        # big scans) and hand back nothing for a picture this process can
        # make. That picture must come out as in a clean build: on its page,
        # with no warning and no failure note.
        self._two_sources()
        self._set_workers(1)
        clean = self._run(linked=False)
        expected = self._site_files()
        shutil.rmtree(self._cache_dir())
        self._set_workers(2)

        class _GivesUpOnOne(_InlineExecutor):
            def submit(self, fn, *args):
                future = super().submit(fn, *args)
                if Path(args[0]).name == 'pic2.png':
                    import concurrent.futures
                    future = concurrent.futures.Future()
                    future.set_result((None, []))
                return future

        with unittest.mock.patch('concurrent.futures.ProcessPoolExecutor', _GivesUpOnOne),                 unittest.mock.patch.object(site, '_PICTURES_BEFORE_POOL', 0):
            res = self._run(linked=False)
        self.assertEqual(res['messages'], clean['messages'])
        self.assertEqual(list(self._cache_dir().glob('*.failed')), [])
        self.assertEqual(self._site_files(), expected)

    def test_a_site_cannot_be_built_into_the_saved_pictures(self):
        # The saved-picture folder holds a copy of every picture, withheld
        # ones included: a site built there would publish them all.
        self._two_sources()
        self._pictures()
        for sub in ('', 'sub'):
            out = self._cache_dir() / sub
            self.conn.commit()
            res = site.run_site(self.archive_root, out, linked=False)
            self.assertEqual(res['status'], 'bad-output', res['messages'])
        self.assertFalse(list(self._cache_dir().glob('index.html')))

    def test_the_summary_counts_a_copied_picture_the_step_did_not_ask_for(self):
        self._two_sources()
        real = site_pictures.wanted
        only_first = lambda *a, **kw: real(*a, **kw)[:1]   # noqa: E731
        with unittest.mock.patch.object(site_pictures, 'wanted', only_first):
            self._run(linked=False)
            timings = self.archive_root / '.cache' / 'site-builds' / 'last-timings.json'
            first = json.loads(timings.read_text(encoding='utf-8'))['pictures']
            self._run(linked=False)
            second = json.loads(timings.read_text(encoding='utf-8'))['pictures']
        self.assertEqual(first, {'made': 2, 'reused': 0, 'failed': 0})
        # One saved copy found by the step, one copied by its page.
        self.assertEqual(second, {'made': 0, 'reused': 2, 'failed': 0})

    def test_ctrl_c_in_the_pictures_step_stops_the_helpers_and_keeps_what_was_saved(self):
        import concurrent.futures
        import multiprocessing
        for i in range(3):
            self._image(f'photos/1880/big{i}.png', colour=(i * 40, 40, 60), size=(3000, 2000))
            self._photo_source(f's-{i}{i}{i}{i}{i}aaaaa', f'photos/1880/big{i}.png')
        self._set_workers(2)
        real = concurrent.futures.Future.result
        calls = []

        def second_wait_is_interrupted(future, timeout=None):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            return real(future, timeout)

        closes = []
        real_close = site._PicturePool.close

        def spy_close(pool, *, abort):
            closes.append(abort)
            return real_close(pool, abort=abort)

        with self._workers(inline=False),                 unittest.mock.patch.object(concurrent.futures.Future, 'result',
                                           second_wait_is_interrupted),                 unittest.mock.patch.object(site._PicturePool, 'close', spy_close):
            with self.assertRaises(KeyboardInterrupt):
                self._pictures()
        self.assertEqual(closes, [True])
        self.assertEqual(multiprocessing.active_children(), [])
        self.assertFalse(list(self._cache_dir().glob('.tmp-*')))
        notes = self._cache_notes()
        self.assertEqual(len(notes), 1, 'the picture saved before the stop was lost')
        cache = site._DerivativeCache(self.archive_root, {})
        fields = json.loads(notes[0].read_text(encoding='utf-8'))['fields']
        self.assertIsNotNone(cache.fetch(notes[0].stem, fields))
        # Run again: only the rest is made.
        again = self._pictures()
        self.assertEqual((again['result'].made, again['result'].saved), (2, 1))

    def test_a_stop_request_ends_the_step_between_pictures(self):
        self._two_sources()
        cache = site._DerivativeCache(self.archive_root, {})
        requests = [site_pictures.Request(self.archive_root / 'photos' / '1880' / f'pic{i}.png',
                                          1200) for i in (1, 2)]
        asked = []

        def stop_on_the_second():
            asked.append(1)
            if len(asked) == 2:
                raise site.site_status.BuildStopRequested('stopped on request')

        with self.assertRaises(site.site_status.BuildStopRequested):
            site_pictures.fill(cache, requests, make_bytes=site._picture_bytes,
                               settled=site._settled_and_unchanged, check_stop=stop_on_the_second)
        self.assertEqual(len(self._cache_notes()), 1, 'the picture made before the stop was lost')

    def test_the_site_is_the_same_with_and_without_the_step(self):
        self._three_sources_and_a_broken_scan()
        with_step = self._run(linked=False)
        files = self._site_files()
        shutil.rmtree(self._cache_dir())
        with unittest.mock.patch.object(site._SiteBuilder, '_pictures_step', lambda self: None):
            without = self._run(linked=False)
        self.assertEqual(self._site_files(), files)
        self.assertEqual(without['messages'], with_step['messages'])


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class RecordThumbPictureTests(_Base):
    """The Sources list's small copy of each scan (media/thumbs) is a second
    picture made from every scan, so it keeps the promises the page's own
    pictures keep (ParallelPictureTests leaves it out to count those alone):
    made by the workers, it is the serial build's byte for byte, a picture the
    workers cannot make falls back to the serial build, and a rebuild with no
    saved pictures makes the same bytes again."""

    _make_photos_db = AssetTests._make_photos_db
    _make_photos_fresh = AssetTests._make_photos_fresh
    _image = DerivativeCacheTests._image
    _photo_source = DerivativeCacheTests._photo_source
    _cache_dir = DerivativeCacheTests._cache_dir
    _set_workers = ParallelPictureTests._set_workers
    _site_files = ParallelPictureTests._site_files
    _workers = ParallelPictureTests._workers
    _fresh_build = ParallelPictureTests._fresh_build
    _three_sources_and_a_broken_scan = ParallelPictureTests._three_sources_and_a_broken_scan

    def setUp(self) -> None:
        super().setUp()
        _InlineExecutor.submitted = []

    @staticmethod
    def _thumbs(files: dict[str, bytes]) -> dict[str, bytes]:
        return {rel: data for rel, data in files.items() if rel.startswith('media/thumbs/')}

    def test_workers_make_the_serial_builds_small_pictures_and_a_failure_falls_back(self):
        self._three_sources_and_a_broken_scan()
        self._set_workers(1)
        serial, serial_messages, _, _ = self._fresh_build()
        self.assertEqual(len(self._thumbs(serial)), 3, sorted(serial))
        self._set_workers(2)
        with unittest.mock.patch.object(
                site._SiteBuilder, 'run', autospec=True, side_effect=site._SiteBuilder.run) as run:
            parallel, parallel_messages, _, _ = self._fresh_build()
        self.assertEqual(run.call_count, 1, 'the broken scan sent the build round again')
        self.assertEqual(sorted(parallel), sorted(serial))
        self.assertEqual([rel for rel in serial if serial[rel] != parallel[rel]], [])
        self.assertEqual(parallel_messages, serial_messages)

    def test_a_rebuild_without_the_saved_pictures_makes_the_same_small_pictures(self):
        for i, colour in enumerate(((200, 10, 10), (10, 200, 10)), start=1):
            self._image(f'photos/1880/pic{i}.png', colour=colour)
            self._photo_source(f's-{i}{i}{i}{i}{i}{i}{i}{i}{i}{i}', f'photos/1880/pic{i}.png')
        self._set_workers(1)
        first, _, _, _ = self._fresh_build()
        second, _, _, decoded = self._fresh_build()
        self.assertEqual(len(self._thumbs(first)), 2)
        self.assertGreater(decoded, 0, 'the saved pictures were not cleared')
        self.assertEqual(self._thumbs(second), self._thumbs(first))


class LivingPhotoCheckUnavailableTests(_Base):
    """The living-person photo gate fails OPEN, and the build says so.

    Owner decision, 2026-08-16: `fha site` must build without
    `.cache/photos.sqlite`, so a missing or unreadable catalog publishes the
    source images rather than refusing them - "fine if living photo is
    included. that should be on the researcher to monitor." Monitoring is only
    possible if someone is told, so the one thing that is NOT optional is the
    warning: which check did not run, why, and what to do about it.
    """

    def _seed_photo_source(self, sid='s-1111111111', name='pic.png'):
        """A public source with one real image attached, and nothing else."""
        from PIL import Image
        self._seed_source(sid, 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / name
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            (sid, f'photos/1880/{name}', 'front'))

    def _warnings(self, res):
        return [m for m in res['messages'] if 'tags naming living people' in m]

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_no_catalog_publishes_the_image_and_warns_once(self):
        self._seed_photo_source()
        res = self._run(linked=False)
        # Behaviour is unchanged: the image is published, the build is clean of
        # refusals, and the page shows the picture.
        self.assertIn('media/', self._read('sources/s-1111111111.html'))
        self.assertEqual(res['status'], 'ok')
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        # Cause, and the state it is in.
        self.assertIn('the photo catalog has not been built yet', warnings[0])
        # What did not happen.
        self.assertIn('NOT', warnings[0])
        self.assertIn('someone still living', warnings[0])
        # The next step, and the fallback for a reader who cannot run it now.
        self.assertIn('fha photoindex', warnings[0])
        self.assertIn('fha site', warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_the_warning_is_not_repeated_per_photo(self):
        # A site with a wall of scans must not bury the sentence under copies
        # of itself - one build, one warning.
        for i, sid in enumerate(('s-1111111111', 's-2222222222')):
            self._seed_photo_source(sid, name=f'pic{i}.png')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic1.png', 'back'))
        res = self._run(linked=False)
        self.assertEqual(len(self._warnings(res)), 1, res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_fresh_catalog_raises_no_alarm(self):
        # The other half: a warning that fires when the check DID run is a
        # warning the researcher learns to ignore.
        self._seed_photo_source()
        pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/pic.png', 'g1', 1, ''))
        pconn.commit()
        pconn.close()
        far_future = time.time() + 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (far_future, far_future))
        # #48: hand-built via raw DDL, bypassing run_scan - see AssetTests.
        # _make_photos_fresh's matching comment. The real photo file this
        # test wrote via _seed_photo_source needs a manifest entry too, or
        # the "no alarm" this test is about never gets exercised.
        photo = self.archive_root / 'photos' / '1880' / 'pic.png'
        write_path_manifest(
            photoindex_manifest_path(self.archive_root),
            {path_to_alias(photo, 'photos', {}, self.archive_root): photo.stat().st_mtime,
             **photoindex_record_manifest(self.archive_root)})
        res = self._run(linked=False)
        self.assertEqual(self._warnings(res), [], res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_thumbs_db_beside_the_photo_does_not_switch_the_check_off(self):
        # #202: a real scan over a folder that also holds a Thumbs.db and a
        # scanner PDF. The freshness check used to count those as photos the
        # catalog had never seen, so every shareable build skipped this check
        # and printed the warning, however often `fha photoindex` ran.
        import photoindex
        self._seed_photo_source()
        folder = self.archive_root / 'photos' / '1880'
        (folder / 'Thumbs.db').write_bytes(b'windows thumbnail cache')
        (folder / 'scan-notes.pdf').write_bytes(b'%PDF-1.4')
        orig = photoindex._run_exiftool
        photoindex._run_exiftool = lambda paths: [{'SourceFile': str(p)} for p in paths]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                photoindex.run_scan(self.archive_root, {})
        finally:
            photoindex._run_exiftool = orig
        # `_run` dates index.sqlite a few seconds ahead; keep the catalog newer,
        # as a scan run after indexing would be.
        far_future = time.time() + 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (far_future, far_future))
        res = self._run(linked=False)
        self.assertEqual(self._warnings(res), [], res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_an_unreadable_catalog_names_itself(self):
        # A file that is not a database at all reads as unreadable, and the
        # warning must say that rather than "not built yet" - the two have
        # different fixes.
        self._seed_photo_source()
        (self.archive_root / '.cache' / 'photos.sqlite').write_bytes(b'not a database')
        far_future = time.time() + 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (far_future, far_future))
        res = self._run(linked=False)
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('could not be read', warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_stale_catalog_names_itself(self):
        # Stale is the state a real archive sits in most often: the catalog
        # exists, so "not built yet" would send the reader looking for a file
        # that is right there.
        self._seed_photo_source()
        pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        pconn.commit()
        pconn.close()
        long_ago = time.time() - 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (long_ago, long_ago))
        res = self._run(linked=False)
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('out of date', warnings[0])

    def _stale_catalog_tagging(self, person_ref=None):
        """A catalog that knows pic.png, optionally tagged to `person_ref`,
        dated well before the photo so it reads stale."""
        pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        pconn.execute(
            'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
            ('photos/1880/pic.png', 'g1', 1, ''))
        if person_ref:
            pconn.execute(
                'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                ('photos/1880/pic.png', person_ref, 'pid-keyword'))
        pconn.commit()
        pconn.close()
        long_ago = time.time() - 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (long_ago, long_ago))

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_stale_catalog_still_withholds_a_photo_it_knows_names_someone_living(self):
        # Out of date is not unknown. The catalog tagged this photo to a
        # living person at its last scan; skipping the check because some
        # other file changed since would publish it anyway.
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_photo_source()
        self._keep_for_the_dead('s-1111111111')
        self._stale_catalog_tagging('p-aaaaaaaaaa')
        res = self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('image kept in the archive', html)
        self.assertNotIn('media/', html)
        # Nothing went out unchecked on this page, so there is no warning.
        self.assertEqual(self._warnings(res), [], res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_stale_catalog_check_says_what_it_could_not_see(self):
        # The photo carries no living tag the old catalog knows of, so it
        # publishes. The warning must not claim nothing was checked: it was,
        # against the old tags. It names the gap that remains instead.
        self._seed_photo_source()
        self._stale_catalog_tagging()
        res = self._run(linked=False)
        self.assertIn('media/', self._read('sources/s-1111111111.html'))
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('out of date', warnings[0])
        self.assertIn('only against the tags it held', warnings[0])
        self.assertIn('added since then was NOT seen', warnings[0])
        self.assertIn('someone still living', warnings[0])
        self.assertIn('fha photoindex', warnings[0])

    def _stale_catalog_knowing(self, rows):
        """A stale catalog holding exactly `rows`: (path, person_ref or None)."""
        pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        for path, ref in rows:
            pconn.execute(
                'INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                (path, path, 1, ''))
            if ref:
                pconn.execute(
                    'INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                    (path, ref, 'pid-keyword'))
        pconn.commit()
        pconn.close()
        long_ago = time.time() - 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (long_ago, long_ago))

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_photo_the_stale_catalog_never_saw_is_not_called_checked(self):
        # #204 audit: a photo added since the last scan has no row at all, so
        # the old tags checked nothing. Saying "only tags added since were
        # missed" would read as safe to a researcher who added no tags.
        self._seed_photo_source()
        self._stale_catalog_knowing([('photos/1880/other.png', None)])
        res = self._run(linked=False)
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('NOT checked', warnings[0])
        self.assertIn('never seen', warnings[0])
        self.assertNotIn('only against the tags it held', warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_moved_living_tagged_photo_is_not_called_checked(self):
        # The catalog knew this photo named someone living, under its old
        # folder. At its new path the stale catalog knows nothing.
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true')
        self._seed_photo_source()
        self._stale_catalog_knowing([('photos/1870/pic.png', 'p-aaaaaaaaaa')])
        res = self._run(linked=False)
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('NOT checked', warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_catalog_failing_mid_build_adds_the_unchecked_warning(self):
        # #204 audit: the first photo was checked against the old tags; then
        # the catalog stopped answering ('database is locked'). The second
        # photo published unchecked, and the build must say that too.
        self._seed_photo_source('s-1111111111', name='pic.png')
        self._seed_photo_source('s-2222222222', name='pic2.png')
        self._stale_catalog_knowing([('photos/1880/pic.png', None),
                                     ('photos/1880/pic2.png', None)])
        real = site._SiteBuilder._is_living_tagged_photo
        calls = {'n': 0}

        def flaky(builder, alias_path):
            calls['n'] += 1
            if calls['n'] > 1 and builder.photos_gate_conn is not None:
                builder.photos_gate_conn.close()
            return real(builder, alias_path)
        with unittest.mock.patch.object(site._SiteBuilder, '_is_living_tagged_photo', flaky):
            res = self._run(linked=False)
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 2, res['messages'])
        self.assertTrue(any('only against the tags it held' in w for w in warnings))
        self.assertTrue(any('could not be read' in w for w in warnings))

    def test_a_source_with_no_images_says_nothing(self):
        # Nothing was published that the gate would have looked at, so there is
        # nothing to warn about - the transcript stays in the archive either way.
        self._seed_source('s-1111111111', 'Doc Source', source_type='letter')
        doc = self.archive_root / 'documents' / 'letters' / 'note_s-1111111111.txt'
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text('a letter', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'documents/letters/note_s-1111111111.txt', 'transcript'))
        res = self._run(linked=False)
        self.assertEqual(self._warnings(res), [], res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_the_linked_preview_says_nothing(self):
        # --linked is the unredacted local preview: the gate does not run there
        # by design, so there is no failed check to report and nothing is
        # shared out of it.
        self._seed_photo_source()
        res = self._run(linked=True)
        self.assertEqual(self._warnings(res), [], res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_the_warning_reaches_the_person_who_ran_the_command(self):
        # A warning only in the Result is a warning nobody sees: `fha site`
        # prints these to stderr and finishes with exit 1 (warnings), which is
        # what the human at the terminal actually reads.
        self._seed_photo_source()
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n', encoding='utf-8')
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        # #48: hand-built index, no manifest written yet - see _Base._run's
        # matching comment. This test calls site._cmd_site directly instead
        # of _run, so it needs its own copy of the same resync (fha.yaml,
        # just written above, is a real file the manifest must know about).
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))
        args = argparse.Namespace(root=str(self.archive_root), out=str(self.out_dir),
                                  linked=False, dry_run=False)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = site._cmd_site(args)
        self.assertEqual(code, 1)
        self.assertIn('tags naming living people', err.getvalue())
        self.assertIn('fha photoindex', err.getvalue())

    # - #235: the hero, embeds and profile photos get the same gate -
    #
    # Editing anyone's `living:` makes the catalog out of date (#48), and the
    # pictures a page shows outside the source files used to skip the living-
    # person check whenever the catalog was not fresh. Each kind is tested on
    # its own, with nothing else in the site that could publish an image, so
    # a warning can only have come from the kind under test.

    def _seed_one_picture(self, kind, ref='reunion.png'):
        """A site whose only picture is `photos/1950/reunion.png`, shown one way:
        as the homepage `hero`, an `embed` on the homepage, or a deceased
        person's `profile` photo."""
        from PIL import Image
        img = self.archive_root / 'photos' / '1950' / 'reunion.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        cfg = 'roots:\n  photos: photos\n'
        if kind == 'hero':
            cfg += f'site:\n  hero: {ref}\n'
        (self.archive_root / 'fha.yaml').write_text(cfg, encoding='utf-8')
        if kind == 'embed':
            home = self.archive_root / 'notes' / 'home.md'
            home.parent.mkdir(parents=True, exist_ok=True)
            home.write_text(f'Welcome.\n\n![[{ref}|The reunion]]\n', encoding='utf-8')
        self._seed_person('p-bbbbbbbbbb', 'Grandpa Gone',
                          frontmatter_extra=f'profile_photo: {ref}' if kind == 'profile' else '')
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true', surname='Larry')

    def _picture_published(self):
        """Whether reunion.png reached the snapshot: a derivative in media/ (it
        is the site's only picture, and copies are named by a hash), or any
        page naming it."""
        media = self.out_dir / 'media'
        if media.is_dir() and any(p.is_file() for p in media.rglob('*')):
            return True
        return any('reunion' in p.read_text(encoding='utf-8', errors='replace')
                   for p in self.out_dir.rglob('*')
                   if p.is_file() and p.suffix in ('.html', '.json', '.js'))

    def _check_out_of_date_catalog_ships_by_hand_and_warns(self, kind):
        # The catalog was last built before Larry was marked living, but it
        # already knew the photo shows him. The owner placed this picture by
        # hand, so it ships (owner decision on #622) - and the build says it
        # shows someone living, which proves the out-of-date catalog was read.
        self._seed_one_picture(kind)
        self._stale_catalog_knowing([('photos/1950/reunion.png', 'p-aaaaaaaaaa')])
        res = self._run(linked=False)
        self.assertTrue(self._picture_published(), res['messages'])
        self.assertTrue(hand_picked_warnings(res, 'reunion.png', 'shows someone living'),
                        res['messages'])
        # A picture went out checked only against the old catalog, and the
        # build says that too.
        self.assertEqual(len(self._warnings(res)), 1, res['messages'])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_an_out_of_date_catalog_ships_a_hand_placed_hero_showing_a_living_person(self):
        self._check_out_of_date_catalog_ships_by_hand_and_warns('hero')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_an_out_of_date_catalog_ships_a_hand_placed_embed_showing_a_living_person(self):
        self._check_out_of_date_catalog_ships_by_hand_and_warns('embed')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_an_out_of_date_catalog_ships_a_chosen_portrait_showing_a_living_person(self):
        # The photo is Grandpa's portrait (he died), and Larry is in it too.
        self._check_out_of_date_catalog_ships_by_hand_and_warns('profile')

    def _check_no_catalog_publishes_and_warns(self, kind):
        # Owner decision 2026-08-16, the same as for source files: with no
        # catalog at all the picture still publishes - and the build says,
        # once, that nobody checked it.
        self._seed_one_picture(kind)
        res = self._run(linked=False)
        self.assertTrue(self._picture_published(), res['messages'])
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('the photo catalog has not been built yet', warnings[0])
        self.assertIn('fha photoindex', warnings[0])
        # Where to look: the picture is not only on the source pages.
        for place in ('home page', 'person pages', 'family trees', 'source pages'):
            self.assertIn(place, warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_hero_published_with_no_catalog_says_so(self):
        self._check_no_catalog_publishes_and_warns('hero')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_an_embed_published_with_no_catalog_says_so(self):
        self._check_no_catalog_publishes_and_warns('embed')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_profile_photo_published_with_no_catalog_says_so(self):
        self._check_no_catalog_publishes_and_warns('profile')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_hero_the_out_of_date_catalog_never_saw_is_not_called_checked(self):
        # The #204 rule reaches the hero too: no row for the photo means the
        # old tags checked nothing, and the warning must not say otherwise.
        self._seed_one_picture('hero')
        self._stale_catalog_knowing([('photos/1950/other.png', None)])
        res = self._run(linked=False)
        self.assertTrue(self._picture_published(), res['messages'])
        warnings = self._warnings(res)
        self.assertEqual(len(warnings), 1, res['messages'])
        self.assertIn('never seen', warnings[0])
        self.assertNotIn('only against the tags it held', warnings[0])

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_a_hero_written_as_a_source_id_ships_but_the_source_page_still_withholds(self):
        # `hero: S-…` finds its picture through the source's files, not the
        # catalog. The source page leaves that file out because the
        # out-of-date catalog says Larry is in it; the hero was placed by
        # hand, so it ships with a warning (owner decision on #622).
        self._seed_one_picture('hero', ref='S-1111111111')
        self._seed_source('s-1111111111', 'Reunion photo', source_type='photo')
        self._keep_for_the_dead('s-1111111111')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1950/reunion.png', 'front'))
        self._stale_catalog_knowing([('photos/1950/reunion.png', 'p-aaaaaaaaaa')])
        res = self._run(linked=False)
        self.assertIn('image kept in the archive',
                      self._read('sources/s-1111111111.html'))
        media = self.out_dir / 'media'
        built = [p.relative_to(media).as_posix() for p in media.rglob('*') if p.is_file()]
        self.assertTrue([b for b in built if b.startswith('hero/')], built)
        self.assertFalse([b for b in built if not b.startswith('hero/')], built)
        self.assertIn('media/hero/', self._read('index.html'))
        self.assertTrue(hand_picked_warnings(res, 'reunion.png', 'shows someone living'),
                        res['messages'])
        # A picture went out checked only against the old catalog, and the
        # build says that too.
        self.assertEqual(len(self._warnings(res)), 1, res['messages'])


class SourcePortraitTests(_Base):
    """The scan at the head of a source record (`.source-scan`), large,
    linking to the full-size image, with the record's own main image first.
    The Files section gets a matching 'Download' text link on every image
    it already lists."""

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_standalone_portrait_uses_media_derivative(self):
        from PIL import Image
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (2000, 1500), (120, 90, 60)).save(img)
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('class="source-record"', html)
        self.assertIn('data-viewer-download', html)
        self.assertIn('media/', html)                    # a derivative, not the archive original
        # The viewer's Download button saves it; Files does not list it again.
        self.assertNotIn('full-size-link', html)

    def test_linked_portrait_uses_real_path(self):
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('class="source-record"', html)
        self.assertIn('pic.jpg', html)                    # the real archive path, no derivative

    def test_portrait_prefers_front_role_over_first(self):
        self._seed_source('s-1111111111', 'Multi Image', source_type='photo')
        for name in ('first.jpg', 'second.jpg'):
            img = self.archive_root / 'photos' / '1880' / name
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/first.jpg', 'page-1'))
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/second.jpg', 'front'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        start = html.index('class="source-record"')
        block = html[start:start + 3500]
        self.assertIn('second.jpg', block)
        self.assertNotIn('first.jpg', block)

    def test_portrait_is_the_records_own_main_image(self):
        # #210 review: after `fha source set-primary` repairs a bug-era record
        # its back is still listed first, so "first image" kept showing the
        # back. The entry the record marks `is_primary: true` (SPEC §14) wins,
        # whatever role it carries.
        self._seed_source('s-1111111111', 'Farm', source_type='photo')
        for name in ('farm-back.jpg', 'farm.jpg'):
            img = self.archive_root / 'photos' / '1950' / name
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1950/farm-back.jpg', 'back'))
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role, is_primary) VALUES (?,?,?,1)',
            ('s-1111111111', 'photos/1950/farm.jpg', 'farm-01400'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        start = html.index('class="source-record"')
        block = html[start:start + 3500]
        self.assertIn('farm.jpg', block)
        self.assertNotIn('farm-back.jpg', block)

    def test_portrait_falls_back_to_first_image_without_front_role(self):
        self._seed_source('s-1111111111', 'Multi Image', source_type='photo')
        for name in ('first.jpg', 'second.jpg'):
            img = self.archive_root / 'photos' / '1880' / name
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/first.jpg', 'page-1'))
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/second.jpg', 'page-2'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        start = html.index('class="source-record"')
        block = html[start:start + 3500]
        self.assertIn('first.jpg', block)
        self.assertNotIn('second.jpg', block)

    def test_portrait_absent_without_image_asset(self):
        self._seed_source('s-1111111111', 'Doc Source', source_type='letter')
        doc = self.archive_root / 'documents' / 'letters' / 'note_s-1111111111.txt'
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text('a letter', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'documents/letters/note_s-1111111111.txt', 'transcript'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('data-viewer', html)

    def test_portrait_absent_when_no_files_at_all(self):
        self._seed_source('s-1111111111', 'No Files Source')
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('data-viewer', html)

    def test_no_pillow_degrades_gracefully_no_portrait(self):
        # Standalone with Pillow unavailable: the page still builds, the
        # image is omitted (never the original, which would leak EXIF), and
        # the head thumbnail simply does not appear rather than breaking.
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        original = site._PIL_AVAILABLE
        site._PIL_AVAILABLE = False
        try:
            res = self._run(linked=False)
        finally:
            site._PIL_AVAILABLE = original
        self.assertEqual(res['status'], 'ok')
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('data-viewer', html)
        self.assertIn('Pillow not installed', html)


class FileOpeningLinkTargetTests(_Base):
    """#122: links that open an actual scan/photo/document file must carry
    target="_blank" rel="noopener" (open in a new tab, no window.opener leak
    back to this page) - same-site navigation links must NOT, so a visitor
    reading a person or source page never loses their place to a file open.
    Two-sided by design (AGENTS_TOOLING.md - "two-sided rules get two-sided
    tests"): every assertion below is paired with a negative one proving the
    attribute was not sprayed everywhere."""

    def test_source_portrait_links_open_in_new_tab(self):
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('class="source-record"', html)
        # The viewer's Download link saves the file itself (a TIFF cannot be
        # shown, so opening it in a tab only downloaded it, by accident).
        full = re.search(r'<a [^>]*data-viewer-download[^>]*>', html).group(0)
        self.assertRegex(full, r' download[ >]')
        self.assertNotIn('target="_blank"', full)

    def test_source_files_image_links_open_in_new_tab(self):
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        # The viewer's Download button saves it; the owner's Files list (which
        # keeps every file in the linked preview) opens it in a new tab.
        full = re.search(r'<a [^>]*data-viewer-download[^>]*>', html).group(0)
        files = html[html.index('>Files</h2>'):]
        listed = re.search(r'<a href="[^"]*pic\.jpg"[^>]*>', files).group(0)
        self.assertIn('pic.jpg', full)
        self.assertRegex(full, r' download[ >]')
        self.assertIn('pic.jpg', listed)
        self.assertIn('target="_blank"', listed)
        self.assertIn('rel="noopener"', listed)

    def _files_list_download_links(self, html):
        """(thumbnail link tag, Download link tag) for each picture in Files."""
        files = html[html.index('>Files</h2>'):]
        return re.findall(
            r'(<a href="[^"]*"[^>]*><img class="thumb"[^>]*></a>).*?(<a [^>]*data-download-file[^>]*>[^<]*</a>)',
            files, re.S)

    def test_files_list_download_link_saves_the_same_file_in_the_linked_preview(self):
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo')
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'photos/1880/pic.jpg', 'front'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        pairs = self._files_list_download_links(html)
        self.assertEqual(len(pairs), 1, html)
        thumb_link, download = pairs[0]
        self.assertRegex(download, r' download="Photo Source\.jpg"')
        self.assertNotIn('target=', download)
        self.assertTrue(download.endswith('>Download</a>'), download)
        self.assertNotIn('full size', html.lower().split('>files</h2>')[1])
        # It points at the original, exactly as the thumbnail's own link does.
        self.assertEqual(re.search(r'href="([^"]*)"', download).group(1),
                         re.search(r'href="([^"]*)"', thumb_link).group(1))
        self.assertIn('pic.jpg', download)

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_family_site_has_no_files_list_download_link_for_a_scan_the_viewer_saves(self):
        from PIL import Image
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Photo Source / Two?', source_type='photo',
                          people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived in Kansas',
                         status='accepted', date_edtf='1880', persons=('p-aaaaaaaaaa',))
        for name, role in (('pic.jpg', 'front'), ('back.jpg', 'back')):
            img = self.archive_root / 'photos' / '1880' / name
            img.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
            self.conn.execute(
                'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                ('s-1111111111', f'photos/1880/{name}', role))
        self._run(linked=False)
        html = self._read('sources/s-1111111111.html')
        # The family site's Files list leaves out every scan the viewer shows,
        # so the Files Download link is the preview's; here the viewer's own
        # Download link saves the picture, with no new tab.
        self.assertNotIn('data-download-file', html)
        self.assertNotIn('>full size<', html)
        viewer = re.search(r'<a [^>]*data-viewer-download[^>]*>', html).group(0)
        self.assertRegex(viewer, r' download[ >=]')
        self.assertIn('media/', viewer)
        self.assertNotIn('target=', viewer)

    def test_the_download_name_is_safe_and_empty_words_leave_the_bare_attribute(self):
        self.assertEqual(site._download_name('Letter: home / 1880?', '../media/x/a.TIF'), 'Letter home 1880.tif')
        self.assertEqual(site._download_name('  ...  ', 'a.jpg'), '')
        self.assertEqual(site._download_name('Census', '../media/x/noext'), 'Census')

    def test_source_files_nonimage_link_opens_in_new_tab(self):
        self._seed_source('s-1111111111', 'Doc Source', source_type='letter')
        doc = self.archive_root / 'documents' / 'letters' / 'note_s-1111111111.txt'
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text('a letter', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', 'documents/letters/note_s-1111111111.txt', 'notes'))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        files_block = html[html.index('>Files</h2>'):html.index('</ul>', html.index('>Files</h2>'))]
        self.assertIn('note_s-1111111111.txt', files_block)
        self.assertIn('target="_blank"', files_block)
        self.assertIn('rel="noopener"', files_block)

    def test_internal_navigation_links_stay_in_same_tab(self):
        # Negative half of the pair above: same-site links (the header nav,
        # a citation's person cross-link, the source's own record-open link)
        # must never pick up target="_blank" - only file-opening anchors do.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', '1880 Census', people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived in Kansas',
                         status='accepted', persons=('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        # The header nav (from base.html) never opens a new tab.
        self.assertIn('<a href="../index.html">Home</a>', html)
        nav_block = html[html.index('site-nav'):html.index('</nav>')]
        self.assertNotIn('target="_blank"', nav_block)
        # The claim's person cross-link is same-site navigation, not a file.
        self.assertIn('../persons/p-aaaaaaaaaa.html', html)
        person_link_idx = html.index('../persons/p-aaaaaaaaaa.html')
        # Look at just that one anchor tag (up to its closing '>').
        tag_end = html.index('>', person_link_idx)
        self.assertNotIn('target="_blank"', html[person_link_idx:tag_end])

    # - the whole-site invariant -

    def _seed_a_page_of_every_kind(self):
        """Seed enough archive that a build emits all four link shapes at once:
        site navigation, person/source/place cross-links, an image file and a
        non-image file. One seeding used by both halves of the sweep below."""
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Photo Source', source_type='photo',
                          people=('p-aaaaaaaaaa',))
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', 'Lived in Kansas',
                         status='accepted', date_edtf='1880', persons=('p-aaaaaaaaaa',))
        img = self.archive_root / 'photos' / '1880' / 'pic.jpg'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'not-a-real-image-but-exists')
        doc = self.archive_root / 'documents' / 'letters' / 'note_s-1111111111.txt'
        doc.parent.mkdir(parents=True, exist_ok=True)
        doc.write_text('a letter', encoding='utf-8')
        for rel, role in (('photos/1880/pic.jpg', 'front'),
                          ('documents/letters/note_s-1111111111.txt', 'transcript')):
            self.conn.execute(
                'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                ('s-1111111111', rel, role))

    @staticmethod
    def _is_a_download_link(tag):
        """One of the two deliberate Download links, by its own marker: the
        picture viewer's (`data-viewer-download`) or the Files list's
        (`data-download-file`). A bare `download` attribute does not count,
        so a file link that forgot its new tab is still caught."""
        return bool(re.search(r'\sdata-(?:viewer-download|download-file)[\s=>]', tag))

    def _site_anchors(self):
        """Every anchor in every built page as (page, href, tag).

        A per-template assertion only ever guards the templates someone
        remembered to write one for - and #122 was one template's attribute
        missing from four places at once. This sweeps the built output instead,
        so a new template, or a new link in an old one, is covered the day it
        lands rather than the day someone notices."""
        anchors = []
        for page in sorted(self.out_dir.rglob('*.html')):
            page_html = page.read_text(encoding='utf-8')
            for tag in re.findall(r'<a\b[^>]*>', page_html, re.I):
                href = re.search(r'href="([^"]*)"', tag)
                anchors.append((page.relative_to(self.out_dir).as_posix(),
                                href.group(1) if href else '', tag))
        return anchors

    @staticmethod
    def _link_kind(href):
        """'page', 'external' or 'file' for one href.

        'page' covers same-site navigation and in-page fragments (including the
        workbench's `href="#"` stubs, which JavaScript intercepts). 'external'
        is an absolute http/https/mailto URL - the place page's "View on
        OpenStreetMap" link is the only one the site emits today, and #122
        explicitly scoped itself to file links, so this sweep records its shape
        without ruling on it. Everything else is a path to a real file on disk.
        """
        target = href.split('#')[0].split('?')[0]   # search.html?q=Hartley is a page
        if target.lower().startswith(('http://', 'https://', 'mailto:')):
            return 'external'
        if target == '' or target.endswith('.html'):
            return 'page'
        return 'file'

    def test_no_site_page_link_opens_in_a_new_tab(self):
        # Spraying target="_blank" across the templates would "fix" #122 and
        # break the reading experience it protects: navigating the tree must
        # never litter a visitor's browser with tabs.
        self._seed_a_page_of_every_kind()
        self._run(linked=True)
        anchors = self._site_anchors()
        self.assertTrue(anchors, 'the build emitted no anchors to check')
        for page, href, tag in anchors:
            if self._link_kind(href) == 'page':
                self.assertNotIn('target="_blank"', tag,
                                 f'{page}: same-site link {href!r} opens a new tab')

    def test_every_file_link_in_the_built_site_opens_in_a_new_tab(self):
        # Positive half, swept over the whole build rather than named template
        # by named template - the shape of the miss #122 reported.
        self._seed_a_page_of_every_kind()
        self._run(linked=True)
        # (The viewer's Download link and the Files list's Download link save
        # the file where the visitor is: they never replace the page, so they
        # need no new tab. No other link is let off.)
        file_links = [(p, h, t) for p, h, t in self._site_anchors()
                      if self._link_kind(h) == 'file' and not self._is_a_download_link(t)]
        self.assertTrue(file_links, 'the build emitted no file links to check')
        for page, href, tag in file_links:
            self.assertIn('target="_blank"', tag,
                          f'{page}: file link {href!r} replaces the page instead of opening a tab')
            self.assertIn('rel="noopener"', tag,
                          f'{page}: file link {href!r} opens a new tab without rel="noopener"')

    @unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
    def test_standalone_build_keeps_the_same_two_sided_rule(self):
        # --standalone links at EXIF-stripped derivatives under media/ instead
        # of the originals: different hrefs, same two-sided rule. The published
        # snapshot is the build a visitor actually receives, so it gets its own
        # pass rather than inheriting --linked's.
        from PIL import Image
        self._seed_a_page_of_every_kind()
        # A real image this time: standalone omits anything Pillow cannot open,
        # and an omitted image emits no link at all - nothing to assert on.
        Image.new('RGB', (60, 40), (10, 20, 30)).save(
            self.archive_root / 'photos' / '1880' / 'pic.jpg')
        self._run(linked=False)
        checked = 0
        for page, href, tag in self._site_anchors():
            kind = self._link_kind(href)
            if kind == 'page':
                self.assertNotIn('target="_blank"', tag,
                                 f'{page}: same-site link {href!r} opens a new tab')
            elif kind == 'file':
                checked += 1
                if self._is_a_download_link(tag):   # a deliberate Download link saves the file; the page stays put
                    continue
                self.assertIn('target="_blank"', tag, f'{page}: file link {href!r}')
                self.assertIn('rel="noopener"', tag, f'{page}: file link {href!r}')
        self.assertTrue(checked, 'the standalone build emitted no file links to check')


class TimelinePlaceHistoryTests(_Base):
    """A reader sees, in grey, when the place a person lived at changed
    government while they lived there: background, not a family record."""

    def _seed(self, years, *, history=None):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Letters home', source_type='letter')
        self.conn.execute(
            'INSERT INTO places(id, name, hierarchy) VALUES (?,?,?)',
            ('l-1111111111', 'Fairview', 'Fairview, Breton Co., Kansas, USA'))
        for dmin, dmax, hier in history or (
                ('1858-01-01', '1861-01-28', 'Fairview, Kansas Territory'),
                ('1861-01-29', '1889-12-31', 'Fairview, Breton Co., Kansas, USA'),
                ('1890-01-01', '1899-12-31', 'Fairview, Kansas')):
            self.conn.execute(
                'INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) '
                'VALUES (?,?,?,?,?)', ('l-1111111111', f'{dmin}/{dmax}', dmin, dmax, hier))
        for n, y in enumerate(years):
            cid = f'c-{n + 1:010d}'
            self.conn.execute(
                'INSERT INTO claims(id, source_id, type, value, status, place_id, date_edtf, '
                'date_min, date_max) VALUES (?,?,?,?,?,?,?,?,?)',
                (cid, 's-1111111111', 'residence', f'Lived in Fairview {y}', 'accepted',
                 'l-1111111111', str(y), f'{y}-01-01', f'{y}-12-31'))
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,0)',
                (cid, 'p-aaaaaaaaaa'))

    def test_changes_inside_the_stay_appear_labelled(self):
        self._seed((1856, 1875))
        self._run(linked=True)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('class="tl-context"', page)
        self.assertEqual(page.count('class="tl-context"'), 2)   # 1858 and 1861, not 1890
        self.assertIn('From 1858, Fairview was in Kansas Territory.', page.replace(
            '<a href="../places/l-1111111111.html">Fairview</a>', 'Fairview'))
        self.assertIn('From 1861, ', page)
        self.assertIn('Place history', page)
        self.assertIn('background about the places', page)

    def test_a_single_visit_after_the_changes_gets_none(self):
        self._seed((1871,), history=(('1858-01-01', '1861-01-28', 'Fairview, Kansas Territory'),))
        self._run(linked=True)
        self.assertNotIn('tl-context', self._read('persons/p-aaaaaaaaaa.html'))

    def test_context_rows_sit_between_own_rows(self):
        self._seed((1856, 1875))
        self._run(linked=True)
        page = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        # The two residences are one home row, "in 1856" (TOOLING §12,
        # "Life at a glance: one row per fact"); the changes follow it.
        self.assertLess(page.index('>in 1856<'), page.index('From 1858'))
        self.assertLess(page.index('From 1858'), page.index('From 1861'))

    def test_shared_site_shows_them_too_and_stays_the_same_build_to_build(self):
        # Place history names no people, so a shared page may carry it.
        self._seed((1856, 1875))
        self._run()
        first = self._read('persons/p-aaaaaaaaaa.html')
        self.assertEqual(first.count('class="tl-context"'), 2)
        self._run()
        self.assertEqual(first, self._read('persons/p-aaaaaaaaaa.html'))


class PlacePageTests(_Base):
    def _seed_place(self, lid, name, *, hierarchy=None, within=None, lat=None, lon=None,
                    alt_names=(), history=()):
        self.conn.execute(
            'INSERT INTO places(id, name, hierarchy, within, lat, lon) VALUES (?,?,?,?,?,?)',
            (lid, name, hierarchy, within, lat, lon))
        for a in alt_names:
            self.conn.execute('INSERT INTO place_names(place_id, alt_name) VALUES (?,?)', (lid, a))
        for period, hier in history:
            lo, hi = edtf_bounds(period) if period else ('', '')
            self.conn.execute(
                'INSERT INTO place_history(place_id, period_edtf, date_min, date_max, hierarchy) '
                'VALUES (?,?,?,?,?)', (lid, period, lo, hi, hier))

    def _seed_claim_at_place(self, cid, sid, lid, value, persons):
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, place_id, date_edtf, date_min) '
            "VALUES (?,?,?,?,?,?,?,?)",
            (cid, sid, 'residence', value, 'accepted', lid, '1880', '1880'))
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,?)', (cid, pid, pos))

    def _seed_dated_claim(self, cid, sid, lid, value, date, persons=(), *, status='accepted', negated=0):
        lo, hi = edtf_bounds(date) if date else (None, None)
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, place_id, date_edtf, date_min, '
            'date_max, negated) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (cid, sid, 'residence', value, status, lid, date, lo, hi, negated))
        for pos, pid in enumerate(persons):
            self.conn.execute(
                'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,?)', (cid, pid, pos))

    def _chronology_fixture(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_place('l-1111111111', 'Fairview', hierarchy='Fairview, Kansas',
                         lat=39.8, lon=-95.6,
                         history=(('1858/1861', 'Fairview, Kansas Territory'),))
        self._seed_place('l-2222222222', 'Fairview Cemetery', hierarchy='Fairview Cemetery, Kansas',
                         within='l-1111111111')

    def test_through_the_years_shows_cemetery_claims_on_the_town_page(self):
        self._chronology_fixture()
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-2222222222',
                               'Buried in the cemetery', '1880', ('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('places/l-1111111111.html')
        self.assertIn('>Timeline</h2>', html)
        self.assertIn('Buried in the cemetery', html)
        self.assertIn('at <a href="l-2222222222.html">', html)

    def test_cemetery_burial_is_not_given_the_towns_present_name_as_an_old_one(self):
        # A genealogist who lists today's name in `history:` too must not see
        # "(then called Fairview, Kansas)" on a 2001 burial at the town's
        # cemetery: that is the town's name now, not what it was called then.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_place('l-1111111111', 'Fairview', hierarchy='Fairview, Kansas',
                         history=(('1858/1861', 'Fairview, Kansas Territory'),
                                  ('1861/..', 'Fairview, Kansas')))
        self._seed_place('l-2222222222', 'Fairview Cemetery',
                         hierarchy='Fairview Cemetery, Fairview, Kansas', within='l-1111111111')
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-2222222222', 'Buried 2001', '2001')
        self._seed_dated_claim('c-2222222222', 's-1111111111', 'l-2222222222', 'Buried 1859', '1859')
        self._run(linked=False)
        for page in ('places/l-1111111111.html', 'places/l-2222222222.html'):
            # The date stands once, in its own column (plan W2).
            rows = {v: r for r in re.findall(r'<li[^>]*>(.*?)</li>', self._read(page), re.S)
                    for v in ('Buried 2001', 'Buried 1859') if _tl_row_says(r, v)}
            self.assertNotIn('then called', rows['Buried 2001'], page)
            self.assertIn('then called Fairview, Kansas Territory', rows['Buried 1859'], page)

    def test_a_name_still_in_use_today_is_never_shown_as_an_old_one(self):
        # The "to the present" history entry is today's name even when it is
        # spelt a little differently from `hierarchy:` ("Co." for "County"),
        # or the place has no `hierarchy:` yet.
        self._seed_source('s-1111111111', 'Census')
        places = (('l-1111111111', 'Fairview, Breton County, Kansas'), ('l-3333333333', None))
        for n, (lid, hierarchy) in enumerate(places):
            self._seed_place(lid, f'Fairview {n}', hierarchy=hierarchy,
                             history=(('1858/1861', 'Fairview, Breton Co., Kansas Territory'),
                                      ('1861/..', 'Fairview, Breton Co., Kansas')))
            self._seed_dated_claim(f'c-{n}{n}{n}{n}{n}{n}{n}{n}{n}{n}', 's-1111111111', lid,
                                   'Lived 2001', '2001')
        self._run(linked=False)
        for lid, hierarchy in places:
            row = next(r for r in re.findall(r'<li[^>]*>(.*?)</li>',
                                             self._read(f'places/{lid}.html'), re.S)
                       if _tl_row_says(r, 'Lived 2001'))
            self.assertNotIn('then called', row, hierarchy)

    def test_through_the_years_names_the_town_as_it_was_called_then(self):
        self._chronology_fixture()
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-1111111111', 'Lived in 1859', '1859')
        self._seed_dated_claim('c-2222222222', 's-1111111111', 'l-1111111111', 'Lived in 1880', '1880')
        self._seed_dated_claim('c-3333333333', 's-1111111111', 'l-1111111111', 'Lived across', '1855/1865')
        self._run(linked=True)
        html = self._read('places/l-1111111111.html')
        by_value = {}
        for row in re.findall(r'<li[^>]*>(.*?)</li>', html, re.S):
            for v in ('Lived in 1859', 'Lived in 1880', 'Lived across'):
                if _tl_row_says(row, v):
                    by_value[v] = row
        self.assertIn('then called Fairview, Kansas Territory', by_value['Lived in 1859'])
        self.assertNotIn('then called', by_value['Lived in 1880'])
        self.assertNotIn('then called', by_value['Lived across'])

    def test_through_the_years_orders_name_rows_among_events(self):
        self._chronology_fixture()
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-1111111111', 'EventA 1857', '1857')
        self._seed_dated_claim('c-2222222222', 's-1111111111', 'l-1111111111', 'EventB 1858', '1858')
        self._seed_dated_claim('c-3333333333', 's-1111111111', 'l-1111111111', 'EventC undated', '')
        self._run(linked=True)
        html = self._read('places/l-1111111111.html')
        body = html.split('>Timeline</h2>', 1)[1]
        # The year stands in the date column, not in the line (plan W2).
        a, name, b, c = (body.index(x) for x in
                         ('EventA', 'Called Fairview, Kansas Territory', 'EventB', 'EventC undated'))
        self.assertTrue(a < name < b < c)

    def test_through_the_years_audience_rules_and_negated(self):
        self._chronology_fixture()
        self._seed_person('p-bbbbbbbbbb', 'Living Lee', living='true')
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-2222222222', 'Lee at cemetery',
                               '1990', ('p-bbbbbbbbbb',))
        self._seed_dated_claim('c-2222222222', 's-1111111111', 'l-1111111111', 'Confirmed absence',
                               '1880', ('p-aaaaaaaaaa',), negated=1)
        self._seed_dated_claim('c-3333333333', 's-1111111111', 'l-1111111111', 'Parked guess',
                               '1881', ('p-aaaaaaaaaa',), status='suggested')
        self._run(linked=False)
        html = self._read('places/l-1111111111.html')
        for text in ('Lee at cemetery', 'Living Lee', 'Confirmed absence', 'Parked guess'):
            self.assertNotIn(text, html)

    def test_through_the_years_hides_restricted_source_claim_at_a_cemetery_when_shared(self):
        self._chronology_fixture()
        self._seed_source('s-2222222222', 'Private letter', restricted=1, people=('p-aaaaaaaaaa',))
        self._seed_dated_claim('c-1111111111', 's-2222222222', 'l-2222222222',
                               'Restricted burial note', '1880', ('p-aaaaaaaaaa',))
        self._run(linked=False)
        self.assertNotIn('Restricted burial note', self._read('places/l-1111111111.html'))
        self._run(linked=True)
        self.assertIn('Restricted burial note', self._read('places/l-1111111111.html'))

    def test_through_the_years_is_the_same_on_two_builds(self):
        self._chronology_fixture()
        self._seed_dated_claim('c-1111111111', 's-1111111111', 'l-2222222222', 'Buried', '1880')
        self._run(linked=True)
        first = self._read('places/l-1111111111.html')
        self._run(linked=True)
        self.assertEqual(first, self._read('places/l-1111111111.html'))

    def test_place_page_sections(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._seed_source('s-1111111111', 'Census')
        self._seed_place('l-1111111111', 'Fairview', hierarchy='Fairview, Kansas',
                         lat=39.8, lon=-95.6, alt_names=('Fairview City',),
                         history=(('1858/1861', 'Fairview, Kansas Territory'),))
        self._seed_place('l-2222222222', 'Fairview Cemetery', within='l-1111111111')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Lived in Fairview', ('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('places/l-1111111111.html')
        self.assertIn('Fairview', html)
        self.assertIn('openstreetmap.org', html)                 # coords → map URL, no embed
        self.assertIn('Fairview City', html)                     # alt name
        self.assertIn('Kansas Territory', html)                  # dated history
        # The claim's line in the person page's words, without the page's
        # own place (plan W2).
        self.assertIn('Jane Doe</a> living here <sup', html)
        self.assertIn('../persons/p-aaaaaaaaaa.html', html)      # associated person linked
        self.assertIn('"l-2222222222.html"', html)               # micro-place (within:) linked (same places/ dir)

    def test_l_token_links_to_place_page(self):
        self._seed_place('l-1111111111', 'Fairview')
        self._seed_person('p-aaaaaaaaaa', 'Jane',
                          body='# Jane\n## Biography\nBorn in [L-1111111111].\n')
        self._run(linked=True)
        self.assertIn('../places/l-1111111111.html', self._read('persons/p-aaaaaaaaaa.html'))

    def test_claim_place_column_links_to_place_page(self):
        # Symmetry fix: a claim's place cell links to the place page when the
        # claim carries a registered place_id (not just prose [L-id] tokens).
        # #127 note: the value deliberately does NOT already name "Fairview",
        # so this pins the plain case - a trailing place mention, linked. When
        # the sentence does name the place the timeline moves that link into
        # the sentence instead (see
        # test_timeline_keeps_place_link_on_the_words_the_sentence_uses); the
        # source page's claims table is a table cell, not prose, so it is
        # unaffected either way.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_place('l-1111111111', 'Fairview')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Lived with her family', ('p-aaaaaaaaaa',))
        self._run(linked=True)
        # Source page claims table and the person timeline both link the place.
        self.assertIn('../places/l-1111111111.html', self._read('sources/s-1111111111.html'))
        self.assertIn('../places/l-1111111111.html', self._read('persons/p-aaaaaaaaaa.html'))

    def test_timeline_keeps_place_link_on_the_words_the_sentence_uses(self):
        # #127 must not cost the reader the place-page link. When the claim's
        # own sentence already states the place, the timeline prints that
        # place once - and the words already in the sentence carry the link,
        # so the place page is still one click from the person page (the
        # symmetry _place_html was added for). Dropping the trailing tag AND
        # its link would have left this person page with no route to the
        # place at all.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Fairview')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Lived in Fairview', ('p-aaaaaaaaaa',))
        self._run(linked=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Living in <a href="../places/l-1111111111.html">Fairview</a>', person_html)
        self.assertEqual(person_html.count('Fairview'), 1)          # named once, not doubled
        self.assertNotIn(' at <a href="../places/l-1111111111.html">', person_html)

    def test_timeline_value_is_escaped_around_the_place_link(self):
        # Linking the place inside the sentence moved the timeline value's
        # escaping out of Jinja's autoescape and into site.py, which is worth
        # a guard of its own: the value is split into three pieces around the
        # place name and every piece has to be escaped, or a claim someone
        # typed with angle brackets in it becomes markup.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Fairview')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  '<b>Lived</b> in Fairview & <i>farmed</i>',
                                  ('p-aaaaaaaaaa',))
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        self.conn.execute("UPDATE claims SET date_edtf = NULL, date_min = NULL "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=True, workbench=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('&lt;b&gt;Lived&lt;/b&gt; in '
                      '<a href="../places/l-1111111111.html">Fairview</a> '
                      '&amp; &lt;i&gt;farmed&lt;/i&gt;', person_html)

    def test_timeline_place_name_inside_a_longer_word_still_renders(self):
        # #127's suppression is whole-word: "Hampton" sits inside
        # "Southampton", and a plain substring test read the sentence as
        # already naming the place - silently dropping a real, different
        # place (and its link) off the page. Losing a fact is worse than
        # repeating one, so this claim keeps its trailing place.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Hampton')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Married at Southampton', ('p-aaaaaaaaaa',))
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        self.conn.execute("UPDATE claims SET date_edtf = NULL, date_min = NULL "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=True, workbench=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Married at Southampton in '
                      '<a href="../places/l-1111111111.html">Hampton</a>', person_html)

    def test_timeline_place_partly_named_by_the_sentence_is_still_redundant(self):
        # #127 reopened: this used to be the OLD, too-strict policy's pinned
        # case - a sentence naming only the town ("Moved to Millbrook") did
        # NOT make the registry's fuller "Millbrook, Dutchess County, New
        # York" redundant, so the timeline printed "Moved to Millbrook at
        # Millbrook, Dutchess County, New York" - the reader sees "Millbrook"
        # twice, which is exactly the reopened bug report's shape (a city or
        # a home named once naturally, then repeated verbatim as the leading
        # word of the trailing tag). The county/state qualifier is real new
        # information, but forcing it onto the sentence is worse than the
        # near-duplicate it produces; the fuller name is still one click away
        # via the place-page link, which the caller moves onto "Millbrook" in
        # the sentence instead of losing it.
        #
        # Finding 1 follow-up (#127 reopened round-3 review): this is the
        # REGISTERED, linkable counterpart to
        # test_timeline_place_tag_shows_remainder_for_unlinked_hierarchy_place
        # above, which seeds the identical label/sentence with no place_id.
        # Full suppression stays correct here specifically because the
        # place page exists to send the reader to - see
        # `_place_trailing_remainder`'s docstring for why that link is what
        # makes suppression safe only in this (place_id-present) case.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Millbrook, Dutchess County, New York')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Moved to Millbrook', ('p-aaaaaaaaaa',))
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        self.conn.execute("UPDATE claims SET date_edtf = NULL, date_min = NULL "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=True, workbench=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Moved to <a href="../places/l-1111111111.html">Millbrook</a>',
                      person_html)
        self.assertNotIn('Dutchess County', person_html)   # qualifier not force-printed
        self.assertEqual(person_html.count('Millbrook'), 1)   # named once, not doubled

    def test_timeline_place_link_not_hung_on_an_unrelated_name_match(self):
        # #180 post-merge follow-up, finding 1 (P1, THE serious one), the
        # reader-VISIBLE half of the bug (the PersonPageTests sibling of
        # this test pins the unlinkable half - a silently vanished real
        # location). When the place IS registered and linkable, the old
        # leading-component match - with no check that the match was
        # actually functioning as a place - would hang the place-page link
        # on whatever matched words it found, even a person's own SURNAME
        # that happens to share the place's leading name: "Washington" in
        # "Met George Washington while visiting" against registered place
        # "Washington, D.C.". A reader would see the person's own name
        # linked to a place page with no place relationship justifying it,
        # while the sentence's real, unstated location silently vanished
        # from the page entirely. Requiring a place-indicating preposition
        # immediately before the match (finding 1's fix) rejects this
        # match for lack of context, so the sentence's own words stay
        # unlinked prose and the full trailing tag - itself linked to the
        # place page, exactly where the link belongs - prints instead.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Washington, D.C.')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Met George Washington while visiting', ('p-aaaaaaaaaa',))
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        self.conn.execute("UPDATE claims SET date_edtf = NULL, date_min = NULL "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=True, workbench=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Met George Washington while visiting in '
                      '<a href="../places/l-1111111111.html" title="Washington, D.C.">Washington</a>',
                      person_html)
        self.assertNotIn('Met George <a href="../places/l-1111111111.html">', person_html)
        self.assertNotIn('<a href="../places/l-1111111111.html">Washington</a> while', person_html)

    def test_timeline_place_link_covers_the_whole_coordinated_compound(self):
        # #180 post-merge follow-up, finding 4 (P2): when a registered
        # compound place name is recognized via the coordinated-parts
        # fallback matcher - a leading component like "Trinidad and Tobago"
        # that names two peer parts joined by "and" - the matched span used
        # to cover only the FIRST part's own words ("Trinidad"), even
        # though the suppression decision itself was for the whole
        # compound. Hanging the place-page link on only "Trinidad" left
        # "and Tobago" sitting outside the link, right next to it, for a
        # place registered under the full two-word compound name - a
        # confusingly narrow link a reader would not expect. The fix hangs
        # the link on the complete coordinated expression.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',), source_type='letter')
        self._seed_place('l-1111111111', 'Trinidad and Tobago, Caribbean')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Born in Trinidad and Tobago', ('p-aaaaaaaaaa',))
        # A record's own words reach a person page's timeline only as an
        # undated line in the workbench now (TOOLING §12, "Life at a
        # glance: one row per fact"), so the place wording is held there.
        self.conn.execute("UPDATE claims SET date_edtf = NULL, date_min = NULL "
                          "WHERE id = 'c-1111111111'")
        self._run(linked=True, workbench=True)
        person_html = self._timeline_part(self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Born in <a href="../places/l-1111111111.html">Trinidad and Tobago</a>',
                      person_html)
        self.assertNotIn('</a> and Tobago', person_html)   # link isn't cut short at "Trinidad"

    def test_freetext_place_without_id_is_not_linked(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        # place_text but no place_id → plain text, no link, no crash.
        self.conn.execute(
            "INSERT INTO claims(id, source_id, type, value, status, place_text) VALUES (?,?,?,?,?,?)",
            ('c-1111111111', 's-1111111111', 'residence', 'Somewhere', 'accepted', 'Old Country'))
        self.conn.execute('INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,?)',
                          ('c-1111111111', 'p-aaaaaaaaaa', 0))
        self._run(linked=True)
        html = self._read('sources/s-1111111111.html')
        self.assertIn('Old Country', html)
        self.assertNotIn('places/', html.split('Old Country')[0][-200:])  # no place link around it

    def test_events_table_value_scrubs_claim_id_paren(self):
        # #144 review finding 4: build_place_page passed the raw claim value
        # straight into the "Events here" table - the same unscrubbed-
        # internal-encoding gap as the source page's claims table, on the
        # place page's own claims render.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._seed_place('l-1111111111', 'Fairview')
        self._seed_claim_at_place('c-1111111111', 's-1111111111', 'l-1111111111',
                                  'Lived in Fairview (C-4kx9m2p7qr) per the deed',
                                  ('p-aaaaaaaaaa',))
        self._run(linked=True)
        html = self._read('places/l-1111111111.html')
        # The page's own place drops out of its line (plan W2).
        self.assertIn('Lived per the deed', html)
        self.assertNotIn('C-4kx9m2p7qr', html)


class DiscoveriesTests(_Base):
    def _write_discoveries(self, text):
        path = self.archive_root / 'notes' / 'discoveries.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_discoveries_links_and_redacts(self):
        self._seed_person('p-aaaaaaaaaa', 'Dead Dan', living='false')
        self._seed_person('p-bbbbbbbbbb', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'A Source')
        self._write_discoveries(
            '# Discoveries Log\n\n'
            '## 2026-06-01\nConfirmed [P-aaaaaaaaaa] via [S-1111111111].\n\n'
            '## 2026-06-02\nNew lead on [P-bbbbbbbbbb].\n')
        self._run(linked=False)
        html = self._read('discoveries.html')
        self.assertIn('persons/p-aaaaaaaaaa.html', html)                    # dead person linked
        self.assertIn('sources/s-1111111111.html', html)                    # source linked
        self.assertIn(site._LIVING_LABEL, html)                              # living person redacted
        self.assertNotIn('persons/p-bbbbbbbbbb.html', html)                  # ...and not linked

    def test_discoveries_are_not_on_the_home_page(self):
        # The owner took them off the home page (#851); the Discoveries
        # page keeps them, newest first.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        self._write_discoveries(
            '# Discoveries Log\n\n## 2026-06-01\nFirst win.\n\n## 2026-06-02\nSecond win.\n')
        self._run(linked=True)
        home = self._read('index.html')
        self.assertNotIn('>Discoveries</h2>', home)
        self.assertNotIn('Second win.', home)
        self.assertNotIn('All discoveries', home)
        self.assertIn('Second win.', self._read('discoveries.html'))

    def test_missing_discoveries_file_is_fine(self):
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        self.assertIn('No discoveries', self._read('discoveries.html'))
        self.assertNotIn('id="home-discoveries"', self._read('index.html'))

    def test_discoveries_nav_link_present_with_zero_entries(self):
        # Issue #121: build_discoveries_page() always builds discoveries.html,
        # but with zero entries the home teaser above (its only other inbound
        # link) renders nothing at all - so the footer on every page is the
        # page's sole route in on a fresh or quiet archive. Check it from both
        # a top-level page (home) and a nested one (a person page), since the
        # two use different root_prefix values.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'discoveries.html').is_file())
        for relpath, prefix in (('index.html', '.'), ('persons/p-aaaaaaaaaa.html', '..')):
            html = self._read(relpath)
            footer = html[html.index('class="footer-row"'):]
            footer = footer[:footer.index('</p>')]
            self.assertIn(f'href="{prefix}/discoveries.html">Discoveries</a>', footer, relpath)

    def test_cp1252_discoveries_file_reports_instead_of_crashing(self):
        # #68 in the one place in site.py that never went through
        # `read_record`: this file was read with a plain `read_text` guarded by
        # `except OSError`, and `UnicodeDecodeError` is a ValueError - so a
        # discoveries.md saved in another codepage raised straight out of
        # `run_site`, after every page had already been written. Not a wording
        # fix like the record reads: `run_site`'s contract is to RETURN a
        # Result, so the CLI turned it into `fha.py`'s catch-all ("something
        # went wrong: 'utf-8' codec can't decode byte 0xf3...", exit 3 - raw
        # codec text and a dead end) and serve's workbench snapshot rebuild,
        # which calls `run_site` directly and unguarded, got the exception.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        path = self.archive_root / 'notes' / 'discoveries.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            '# Discoveries Log\n\n## 2026-06-01\nFound in Krak\u00f3w.\n'.encode('cp1252'))
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        # Fails closed: nothing from the file reaches either surface.
        self.assertIn('No discoveries', self._read('discoveries.html'))
        self.assertNotIn('id="home-discoveries"', self._read('index.html'))
        messages = res['messages']
        hits = [m for m in messages if 'notes/discoveries.md' in m]
        self.assertTrue(
            any("isn't saved as UTF-8 text" in m for m in hits), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)
        # Both callers (the discoveries page and the home teaser) go through
        # the same memoized read, so one broken file earns exactly one line.
        self.assertEqual(len(hits), 1, messages)

    def test_missing_discoveries_file_stays_silent(self):
        # The other half of the split `read_text_or_report` makes: an absent
        # (or unopenable) discoveries.md is ordinary and must NOT warn - only
        # a file that opens and will not decode does.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        res = self._run(linked=True)
        self.assertFalse(
            [m for m in res['messages'] if 'discoveries' in m], res['messages'])

    def test_ambiguous_name_link_to_living_is_redacted(self):
        # Two people share a name; one is living. The clash drops the name from
        # the single-id alias_map, so `[[John Smith]]` fails to resolve - it must
        # fail closed (redact), not publish the living person's name verbatim.
        self._seed_person('p-aaaaaaaaaa', 'John Smith', living='false', surname='Smith')
        self._seed_person('p-bbbbbbbbbb', 'John Smith', living='true', surname='Smith')
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            self.conn.execute("INSERT INTO aliases(alias, canonical_id, kind) VALUES (?,?,?)",
                              ('john smith', pid, 'name'))
        self._write_discoveries('# Discoveries Log\n\n## 2026-06-01\nA lead on [[John Smith]].\n')
        self._run(linked=False)
        html = self._read('discoveries.html')
        self.assertIn(site._LIVING_LABEL, html)          # redacted, not leaked
        self.assertNotIn('John Smith', html)             # the name never appears

    def test_unaccepted_draft_excluded_from_discoveries(self):
        # The standalone site is external output, so an AI-DRAFT block in
        # discoveries.md must be stripped just like person prose is.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        self._write_discoveries(
            '# Discoveries Log\n\n'
            '## 2026-06-01\nA published finding.\n\n'
            '## 2026-06-02\nAn unreviewed draft lead.\n\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x - drafted -->\n')
        self._run(linked=False)
        html = self._read('discoveries.html')
        self.assertIn('A published finding.', html)
        self.assertNotIn('An unreviewed draft lead.', html)
        self.assertNotIn('AI-DRAFT', html)

    def test_private_fence_opened_above_a_draft_stays_off_discoveries(self):
        # The draft pass ran first here and cut back to the entry heading,
        # taking the fence opener with it - the fenced text after the draft
        # was then published.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        self._write_discoveries(
            '# Discoveries Log\n\n## 2026-06-01\nA published finding.\n\n'
            '## 2026-06-02\n<!-- private -->\nSECRET-A\n\nA draft lead.\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x -->\n\nSECRET-B\n<!-- /private -->\n')
        self._run(linked=False)
        html = self._read('discoveries.html')
        self.assertIn('A published finding.', html)
        for hidden in ('SECRET-A', 'SECRET-B', 'A draft lead.'):
            self.assertNotIn(hidden, html)

    def test_damaged_draft_marker_withholds_discoveries(self):
        # Fail closed: an unterminated marker withholds the whole page rather
        # than leaking half-parsed draft text or a raw marker.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        self._write_discoveries(
            '# Discoveries Log\n\n## 2026-06-01\nA finding.\n\n<!-- AI-DRAFT missing its close\n')
        self._run(linked=False)
        html = self._read('discoveries.html')
        self.assertNotIn('A finding.', html)
        self.assertNotIn('AI-DRAFT', html)


class HomePageTests(_Base):
    def test_private_fence_opened_above_a_draft_stays_off_the_homepage(self):
        # Same ordering hazard as discoveries: drafts were stripped first.
        self._seed_person('p-aaaaaaaaaa', 'Dan')
        home = self.archive_root / 'notes' / 'home.md'
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_text(
            'Welcome.\n\n## Our family\n<!-- private -->\nSECRET-A\n\nDraft intro.\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x -->\n\nSECRET-B\n<!-- /private -->\n',
            encoding='utf-8')
        self._run(linked=False)
        html = self._read('index.html')
        for hidden in ('SECRET-A', 'SECRET-B', 'Draft intro.'):
            self.assertNotIn(hidden, html)

    def test_surname_az_index(self):
        # The owner's workbench keeps its A to Z of everyone on the home
        # page; a shared site lists people on people.html (test_site_home).
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'James Bradford', surname='Bradford')
        self._run(linked=True, workbench=True)
        home = self._read('index.html')
        self.assertIn('<h3>B</h3>', home)
        self.assertIn('<h3>H</h3>', home)
        self.assertLess(home.index('<h3>B</h3>'), home.index('<h3>H</h3>'))   # A-Z order
        self.assertIn('James Bradford', home)
        self.assertIn('Thomas Hartley', home)

    def test_same_named_entries_list_in_one_fixed_order(self):
        # Two builds of an unchanged archive must write the same homepage
        # (deterministic by contract, TOOLING §12). People and sources with
        # the same name used to come out in set order, which changes with
        # every run's hash seed. Eight of each make a lucky pass on the old
        # code a 1-in-40,320 chance.
        ids = [f'{c * 10}' for c in 'hgfedcba']
        for x in ids:
            self._seed_person(f'p-{x}', 'Mary Smith', surname='Smith')
            self._seed_source(f's-{x}', 'Census of 1900')
        self._run(linked=True, workbench=True)
        home = self._read('index.html')
        for kind in ('persons',):
            with self.subTest(kind=kind):
                pos = [home.index(f'{kind}/{kind[0]}-{x}.html') for x in sorted(ids)]
                self.assertEqual(pos, sorted(pos))

    def test_home_omits_living_under_standalone(self):
        self._seed_person('p-aaaaaaaaaa', 'Dead Dan', living='false', surname='Dan')
        self._seed_person('p-bbbbbbbbbb', 'Living Larry', living='true', surname='Larry')
        self._run(linked=False)
        home = self._read('index.html')
        self.assertIn('surnames/dan.html', home)                  # Dan's family line
        self.assertNotIn('Larry', home)                           # no line, name or link for the living
        self.assertNotIn('persons/p-bbbbbbbbbb.html', home)

    def test_cp1252_home_md_falls_back_to_the_default_intro(self):
        # notes/home.md is read unconditionally (not gated by the privacy
        # pre-pass), so a real decode failure here always reaches its own
        # try/except - the guard `read_record(home_md)` had before this fix
        # (no `on_decode_error`, `except Exception:` not even binding `e`),
        # which fell back correctly but said nothing about why.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', surname='Hartley')
        home_md = self.archive_root / 'notes' / 'home.md'
        home_md.parent.mkdir(parents=True, exist_ok=True)
        home_md.write_bytes('Welcome to the Kraków family archive.\n'.encode('cp1252'))
        res = self._run(linked=False)
        home = self._read('index.html')
        self.assertIn('safe-to-share snapshot', home)      # default intro, not garbled text
        self.assertNotIn('Kraków', home)
        messages = res['messages']
        self.assertTrue(
            any('notes/home.md' in m and "isn't saved as UTF-8 text" in m
                for m in messages), messages)
        self.assertFalse(any('codec' in m for m in messages), messages)


class StandaloneRedactionAuditTests(_Base):
    """No standalone page may link to a person/source page that was not
    generated. Build a mixed archive, then crawl every emitted page for hrefs
    into persons/ and sources/ and assert each target exists on disk."""

    def test_no_dangling_links_to_redacted_pages(self):
        import re as _re
        self._seed_person('p-aaaaaaaaaa', 'Dead Dan', living='false',
                          body='# Dan\n## Biography\nKnew [P-bbbbbbbbbb]; see [S-2222222222] and [L-1111111111].\n')
        self._seed_person('p-bbbbbbbbbb', 'Living Larry', living='true')
        self._seed_source('s-1111111111', 'Public Source', people=('p-aaaaaaaaaa',))
        self._seed_source('s-2222222222', 'Restricted Source', restricted=1, people=('p-aaaaaaaaaa',))
        self.conn.execute(
            'INSERT INTO places(id, name) VALUES (?,?)', ('l-1111111111', 'Fairview'))
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, place_id) VALUES (?,?,?,?,?,?)',
            ('c-1111111111', 's-1111111111', 'residence', 'Lived here', 'accepted', 'l-1111111111'))
        self.conn.execute(
            'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,?)',
            ('c-1111111111', 'p-bbbbbbbbbb', 0))      # a living person on a claim
        self._run(linked=False)
        href_re = _re.compile(r'href="((?:\.\./)?(?:persons|sources)/[a-z0-9-]+\.html)"')
        checked = 0
        for page in self.out_dir.rglob('*.html'):
            text = page.read_text(encoding='utf-8')
            for m in href_re.finditer(text):
                target = (page.parent / m.group(1)).resolve()
                self.assertTrue(target.exists(),
                                f'{page.name} links to missing page {m.group(1)}')
                checked += 1
        self.assertGreater(checked, 0)                # the crawl actually found links
        # The redacted source/person pages must not exist at all.
        self.assertFalse((self.out_dir / 'sources' / 's-2222222222.html').exists())
        self.assertFalse((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists())
        # The tree JSON artifacts are another surface: no node url may point at a
        # person page that wasn't generated, and no living person may be named.
        for data in self.out_dir.glob('data/*.json'):
            tree = json.loads(data.read_text(encoding='utf-8'))
            for n in tree['nodes']:
                if n['url']:
                    self.assertTrue((self.out_dir / 'persons' / Path(n['url']).name).exists(),
                                    f'{data.name} node url -> missing page {n["url"]}')


# XML namespace URIs are required string constants in an SVG library, not
# network fetches; they are exempt only as a whole quoted literal.
_XML_NAMESPACE_LITERALS = re.compile(
    r'(["\'])http://www\.w3\.org/(?:2000/svg|1999/xhtml|1999/xlink|2000/xmlns/'
    r'|XML/1998/namespace)\1')
# A vendored library's licence banner on its first line names its home page.
_BANNER_HOME_PAGE = re.compile(
    r'\A// https://(?:d3js\.org|github\.com/topojson/topojson-client) v[0-9.]+ ')


def _remote_urls_in_vendor_js(text):
    """The http(s) addresses left in a vendored script once the namespace
    constants and the banner's home page are set aside: any of these would be
    a network load that breaks the site offline."""
    text = _BANNER_HOME_PAGE.sub('', text)
    text = _XML_NAMESPACE_LITERALS.sub('', text)
    return re.findall(r'https?://\S*', text)


class TreeTests(_Base):
    """Interactive trees (re-seeded by #115) - vendored renderer +
    adapter, build-time neutral tree JSON. The home page no longer carries
    this renderer at all (see HomePedigreeTests for its #115 replacement,
    the static ancestor pedigree); the descendant explorer moved to a
    per-person opt-in link, seeded on that person rather than once on the
    root's apex. Ancestor pedigree per curated person is unchanged."""

    def _seed_rels_chain(self):
        # Grandparent -> parent -> child (root_person). Edges both directions,
        # matching index.py's derivation (X parent Y = Y is X's parent;
        # X child Y = Y is X's child).
        self._seed_person('p-aaaaaaaaaa', 'Child Carl', surname='Carl')
        self._seed_person('p-bbbbbbbbbb', 'Parent Pat', surname='Pat')
        self._seed_person('p-cccccccccc', 'Grandparent Gus', surname='Gus')
        for child, parent in (('p-aaaaaaaaaa', 'p-bbbbbbbbbb'), ('p-bbbbbbbbbb', 'p-cccccccccc')):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
                (child, 'parent', parent, 'c-1111111111'))
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id) VALUES (?,?,?,?)',
                (parent, 'child', child, 'c-1111111111'))
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-aaaaaaaaaa\n', encoding='utf-8')

    def test_vendor_copied_and_offline(self):
        self._seed_person('p-aaaaaaaaaa', 'Solo')
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'vendor' / 'fha-tree.js').exists())
        self.assertTrue((self.out_dir / 'vendor' / 'tree-adapter.js').exists())
        # No CDN / remote-loading references in the vendored bundle, so the
        # charts keep working from a USB stick with no network.
        for js in (self.out_dir / 'vendor').glob('*.js'):
            with self.subTest(js.name):
                self.assertEqual(_remote_urls_in_vendor_js(js.read_text(encoding='utf-8')), [])

    def test_offline_check_still_catches_a_load_from_d3s_own_site(self):
        # The exemptions above (XML namespace constants, D3's banner) must not
        # wave through a real fetch that merely starts the same way.
        banner = '// https://d3js.org v7.9.0 Copyright 2010-2023 Mike Bostock\n'
        self.assertEqual(_remote_urls_in_vendor_js(banner + 'var n="http://www.w3.org/2000/svg";'), [])
        for loader in ('s.src="https://d3js.org/d3.v7.min.js";',
                       'fetch("https://d3js.org.example.net/x.js");',
                       'fetch("http://www.w3.org/2000/svg/../evil.js");'):
            with self.subTest(loader):
                self.assertNotEqual(_remote_urls_in_vendor_js(banner + loader), [])


    def test_person_page_no_descendant_link_for_a_leaf(self):
        # Child Carl has no children in this fixture - no descendant edges at
        # all, so `_make_tree_ctx` returns None and the section/link simply
        # does not render (matches the pre-#115 "no edges -> no tree" rule).
        self._seed_rels_chain()
        self._run(linked=True)
        carl_page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('fha-tree-data', carl_page)
        self.assertNotIn('fha-tree-explorer', carl_page)


    def test_no_tree_without_root_person(self):
        self._seed_person('p-aaaaaaaaaa', 'Solo')   # no fha.yaml root_person, no edges
        self._run(linked=True)
        home = self._read('index.html')
        self.assertNotIn('fha-tree-data', home)
        # #115: no home family chart either. It would be on charts.html, which
        # is still built (Solo can start the charts) but must not carry it.
        self.assertNotIn('id="fha-pedigree"', self._read('charts.html'))

    def test_mistyped_root_person_warns(self):
        self._seed_person('p-aaaaaaaaaa', 'Real Person')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-zzzzzzzzzz\n', encoding='utf-8')   # not in index
        res = self._run(linked=True)
        self.assertTrue(any('root_person' in m and 'not in the index' in m for m in res['messages']))
        home = self._read('index.html')
        self.assertNotIn('fha-tree-data', home)
        # #115: no home family chart either (it would be on charts.html).
        self.assertNotIn('id="fha-pedigree"', self._read('charts.html'))

    def test_tree_shows_a_living_adult_as_private_and_drops_a_living_child(self):
        # #115: the descendants-mode tree pipeline lives on the seed
        # person's OWN page, and `build_person_page` only ever runs for a
        # page-owning (so, in standalone, already non-redacted) person - a
        # living SEED's tree is therefore never built at all (no page, no
        # call). A living node reached mid-tree used to be dropped outright
        # with the whole line below it. Under owner decisions D16 and D20
        # (chart plan 13-2) the explorer follows the home tree's rule
        # instead: Pat is living with a recorded child, so an adult, and is
        # a "Private" card under a placeholder id, and her dead son Carl
        # shows below her. A living person not known to be an adult (Kim: no
        # birth and no child recorded) is still dropped outright.
        self._seed_person('p-cccccccccc', 'Grandparent Gus', surname='Gus')
        self._seed_person('p-bbbbbbbbbb', 'Parent Pat', surname='Pat', living='true')
        self._seed_person('p-aaaaaaaaaa', 'Child Carl', surname='Carl')
        self._seed_person('p-dddddddddd', 'Uncle Umberto', surname='Umberto')
        self._seed_person('p-ffffffffff', 'Cousin Kim', surname='Kim', living='true')
        for parent, child in (('p-cccccccccc', 'p-bbbbbbbbbb'), ('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                              ('p-cccccccccc', 'p-dddddddddd'), ('p-dddddddddd', 'p-ffffffffff')):
            self._seed_rel(parent, 'child', child)
            self._seed_rel(child, 'parent', parent)
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-cccccccccc\n', encoding='utf-8')
        self._run(linked=False)
        tree = json.loads(
            (self.out_dir / 'data' / 'tree_p-cccccccccc_descendants.json').read_text(encoding='utf-8'))
        ids = {n['p_id'] for n in tree['nodes']}
        # Gus, Umberto and Carl show; Pat is a private card; Kim is absent.
        self.assertEqual(ids, {'p-cccccccccc', 'p-dddddddddd', 'p-aaaaaaaaaa', 'private-1'})
        self.assertNotIn('Parent Pat', json.dumps(tree))
        self.assertNotIn('Cousin Kim', json.dumps(tree))
        # Every node url that is set must point to a generated person page.
        for n in tree['nodes']:
            if n['url']:
                self.assertTrue((self.out_dir / 'persons' / Path(n['url']).name).exists())

    _run = _run_with_tree_data



class TreeJsonConfidenceTests(_Base):
    """The explorer's data says how well each parent tie is proven, so the
    charts can show which part of his tree rests on a family story (chart
    plan 08-6; the drawing is 08-7). On the shared site only evidence a
    visitor could see counts, and a living adult in the line is a card
    reading "Private" with nothing else on it, while a living child is left
    out (chart plan 13-2, owner decisions D16 and D20)."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        self._seed_source('s-2222222222', 'Sealed record', source_type='vital', restricted=1)
        self._claims = 0

    def _parent(self, child, parent, confidence='high', *, source='s-1111111111'):
        self._claims += 1
        cid = f'c-p{self._claims:09d}'
        self._seed_claim(cid, source, 'relationship', 'parent of', confidence=confidence,
                         persons=(child, parent), roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=cid)
        self._seed_rel(parent, 'child', child, claim_id=cid)
        return cid

    def _born(self, pid, date):
        self._claims += 1
        self._seed_claim(f'c-b{self._claims:09d}', 's-1111111111', 'birth', 'born',
                         date_edtf=date, persons=(pid,), roles={pid: 'child'})

    def _tree(self, seed):
        return json.loads((self.out_dir / 'data' / f'tree_{seed}_descendants.json')
                          .read_text(encoding='utf-8'))

    def _gus_and_pat(self):
        self._seed_person('p-cccccccccc', 'Grandparent Gus', surname='Gus')
        self._seed_person('p-bbbbbbbbbb', 'Parent Pat', surname='Pat')


    def _sealed_child_behind(self, pat_living):
        # Pat (born 1961) is Gus's daughter on the shared record. That Pat is
        # Sam's parent is recorded ONLY in a sealed record; a public census
        # line names both Pat and Sam.
        self._gus_and_pat()
        if pat_living:
            self.conn.execute("UPDATE persons SET living = 'true' WHERE id = 'p-bbbbbbbbbb'")
        self._born('p-bbbbbbbbbb', '1961-07-14')
        self._seed_person('p-aaaaaaaaaa', 'Secret Sam', surname='Sam')
        self._seed_source('s-3333333333', '1990 census', source_type='census')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        sealed = self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb', source='s-2222222222')
        self._seed_claim('c-ce00000001', 's-3333333333', 'residence', 'lived at 4 Elm St',
                         persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'))
        return sealed

    def _assert_sealed_tie_stays_home(self, sealed):
        self._run(linked=False)
        tree = self._tree('p-cccccccccc')
        self.assertNotIn('p-aaaaaaaaaa', [n['p_id'] for n in tree['nodes']])
        self.assertEqual(len(tree['edges']), 1)
        for path in self.out_dir.rglob('*'):
            if path.suffix in ('.html', '.json', '.js'):
                self.assertNotIn(sealed, path.read_text(encoding='utf-8'), path)


    def test_ahnentafel_carries_line_confidence(self):
        # Chart case C18: the father tie is a family story, everything above
        # it is on a certificate. The father's whole side rests on the story.
        case = chart_cases.build_case(self.conn, self.archive_root, 'C18')
        self.conn.commit()
        builder = site._SiteBuilder(self.conn, self.archive_root, {}, self.out_dir, linked=False)
        builder.prepare()
        labels, _ = builder._build_ahnentafel(case['seed'], 3, self.out_dir / 'persons',
                                              private_cards=True)
        self.assertIsNone(labels[1].get('line_confidence'))
        self.assertEqual(labels[2]['tie_confidence'], 'low')
        self.assertEqual(labels[4]['tie_confidence'], 'high')
        for slot in (2, 4, 5):
            self.assertEqual(labels[slot]['line_confidence'], 'low', slot)
        for slot in (3, 6, 7):
            self.assertEqual(labels[slot]['line_confidence'], 'high', slot)

    def _seed_living_family(self):
        # Gus (dead) has three children: Pat, living and born 1961, whose own
        # child Carl is dead; Mina, living and born 2015, a child; and
        # Umberto, dead.
        self._gus_and_pat()
        self.conn.execute("UPDATE persons SET living = 'true' WHERE id = 'p-bbbbbbbbbb'")
        self._born('p-bbbbbbbbbb', '1961-07-14')
        self._seed_person('p-aaaaaaaaaa', 'Child Carl', surname='Carl')
        self._seed_person('p-eeeeeeeeee', 'Minor Mina', surname='Mina', living='true', sex='F')
        self._born('p-eeeeeeeeee', '2015-03-02')
        self._seed_person('p-dddddddddd', 'Uncle Umberto', surname='Umberto')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc')
        self._parent('p-aaaaaaaaaa', 'p-bbbbbbbbbb')
        self._parent('p-eeeeeeeeee', 'p-cccccccccc')
        self._parent('p-dddddddddd', 'p-cccccccccc')


    def test_the_shared_explorer_never_carries_a_private_persons_id_name_or_dates(self):
        self._seed_living_family()
        self._run(linked=False)
        for path in sorted(p for p in self.out_dir.rglob('*') if p.suffix in ('.html', '.json')):
            text = path.read_text(encoding='utf-8')
            for word in ('p-bbbbbbbbbb', 'Parent Pat', '1961', 'p-eeeeeeeeee', 'Minor Mina',
                         '2015'):
                self.assertNotIn(word, text, f'{word!r} leaked into {path.name}')


    def test_nobody_behind_a_private_card_fades_for_her_ties(self):
        # Only Pat's tie to her father Gus is a family story. On dead Carl's
        # page, Gus sits behind Private Pat on the family chart and the fan;
        # on Gus's page, Carl sits under her in the explorer. Fading either,
        # or printing the key, would say Pat's parentage is weak.
        self._seed_living_family()
        # Dated births give Carl and Gus more than family ties, so neither
        # page is the short "almost nothing is recorded" one: both draw
        # their charts.
        self._born('p-aaaaaaaaaa', '1990-05-01')
        self._born('p-cccccccccc', '1930-02-11')
        self.conn.execute(
            "UPDATE claims SET confidence = 'low' WHERE id IN (SELECT claim_id FROM relationships"
            " WHERE person_id = 'p-bbbbbbbbbb' AND other_id = 'p-cccccccccc')")
        self._run(linked=False)
        for pid in ('p-aaaaaaaaaa', 'p-cccccccccc'):
            page = (self.out_dir / 'persons' / f'{pid}.html').read_text(encoding='utf-8')
            self.assertIn('Private', page, pid)
            for word in ('ped-weak', 'fan-seg-weak', 'low-confidence record'):
                self.assertNotIn(word, page, f'{word!r} on {pid}')

    def test_tree_json_takes_the_strongest_public_claim_only(self):
        # A family story on the shared record, a certificate in a sealed one.
        # Showing "high" on the shared site would tell visitors that stronger,
        # unshown evidence exists.
        self._gus_and_pat()
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc', 'low')
        self._parent('p-bbbbbbbbbb', 'p-cccccccccc', 'high', source='s-2222222222')
        self._run(linked=False)
        edge, = self._tree('p-cccccccccc')['edges']
        self.assertEqual(edge['confidence'], 'low')
        self._run(linked=True)
        edge, = self._tree('p-cccccccccc')['edges']
        self.assertEqual(edge['confidence'], 'high')

    def test_a_sealed_tie_is_not_walked_through_a_private_card(self):
        # A shared census line must not publish the child the owner sealed,
        # hung under Pat's Private card with the sealed record's id.
        self._assert_sealed_tie_stays_home(self._sealed_child_behind(pat_living=True))

    def test_a_sealed_tie_is_not_walked_from_a_dead_parent_either(self):
        self._assert_sealed_tie_stays_home(self._sealed_child_behind(pat_living=False))

    def test_a_living_adult_is_a_private_card_and_a_living_child_is_left_out(self):
        self._seed_living_family()
        self._run(linked=False)
        tree = self._tree('p-cccccccccc')
        nodes = {n['p_id']: n for n in tree['nodes']}
        private = [n for n in tree['nodes'] if n.get('private')]
        self.assertEqual(len(private), 1)
        card = private[0]
        self.assertEqual(card['p_id'], 'private-1')
        self.assertEqual(card['name'], 'Private')
        self.assertIsNone(card['url'])
        self.assertIsNone(card['sex'])
        self.assertEqual(card['vitals'], {'birth': None, 'death': None})
        self.assertNotIn('photo', card)
        # The dead child behind the private card still shows, hung under it.
        self.assertIn('p-aaaaaaaaaa', nodes)
        self.assertIn({'from': card['p_id'], 'to': 'p-aaaaaaaaaa'},
                      [{'from': e['from'], 'to': e['to']} for e in tree['edges']])
        self.assertIn('p-dddddddddd', nodes)
        self.assertEqual(len(tree['nodes']), 4)   # Gus, the card, Carl, Umberto: no Mina

    def test_a_private_card_and_its_ties_say_nothing_about_their_evidence(self):
        # Every parent tie is a family story. Umberto, dead, is Gus's son on
        # his own story and fades. Carl, dead, sits under Private Pat: the
        # only ties linking him to Gus name Pat, a living woman, so they
        # count as unrated and he is not faded. A faded Carl would tell a
        # visitor that Pat's own parentage rests on a family story.
        self._seed_living_family()
        self.conn.execute("UPDATE claims SET confidence = 'low' WHERE id LIKE 'c-p%'")
        self._run(linked=False)
        tree = self._tree('p-cccccccccc')
        nodes = {n['p_id']: n for n in tree['nodes']}
        self.assertIsNone(nodes['private-1']['line_confidence'])
        for e in tree['edges']:
            if 'private-1' in (e['from'], e['to']):
                self.assertIsNone(e['confidence'], e)
        self.assertIsNone(nodes['p-aaaaaaaaaa']['line_confidence'])
        self.assertEqual(nodes['p-dddddddddd']['line_confidence'], 'low')

    _run = _run_with_tree_data



class TreeFamilyKeyTests(_Base):
    """The explorer's data says which couple each child belongs to, so the
    explorer can keep the children of a man's first and second marriages
    under the right wife (chart plan 08-8). The shared site names only
    couples a visitor may see: a withheld partner is never in a key, a
    sealed marriage never pairs anyone, and a living adult is a Private
    placeholder there as everywhere else in the tree."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _case(self, name):
        self.tearDown()
        self.setUp()
        return chart_cases.build_case(self.conn, self.archive_root, name)

    def _tree(self, seed):
        path = self.out_dir / 'data' / f'tree_{seed}_descendants.json'
        return json.loads(path.read_text(encoding='utf-8'))

    @staticmethod
    def _keys(tree):
        return {(e['type'], e['from'], e['to']): e.get('family') for e in tree['edges']}

    def test_the_site_and_fha_views_name_the_same_families_in_every_case(self):
        # One contract, two writers: the explorer and `fha views tree` must
        # agree on every family, or a chart drawn from one disagrees with
        # the other.
        import views
        for name in chart_cases.CASE_NAMES:
            with self.subTest(case=name):
                case = self._case(name)
                self._run(linked=True)
                path = self.out_dir / 'data' / f"tree_{case['seed']}_descendants.json"
                if not path.exists():
                    continue   # no children: no explorer
                tree = json.loads(path.read_text(encoding='utf-8'))
                nodes, edges = views._traverse_tree(self.conn, case['seed'], 'descendants', None)
                want = json.loads(views._tree_to_json(case['seed'], 'descendants', nodes, edges))
                self.assertEqual(self._keys(tree), self._keys(want))
                self.assertEqual({n['p_id'] for n in tree['nodes']},
                                 {n['p_id'] for n in want['nodes']})
                # Every field a chart draws by agrees too, not just the keys.
                fields = ('subtype', 'genetic', 'kind', 'confidence')
                self.assertEqual(
                    {(e['type'], e['from'], e['to']): tuple(e[f] for f in fields)
                     for e in tree['edges']},
                    {(e['type'], e['from'], e['to']): tuple(e[f] for f in fields)
                     for e in want['edges']})
                self.assertEqual({n['p_id']: n['line_confidence'] for n in tree['nodes']},
                                 {n['p_id']: n['line_confidence'] for n in want['nodes']})


    def _weak_grandson(self):
        # Thomas Hartley's son Samuel is on a birth record (high). Samuel's
        # son Gus rests on one family story (low). Gus's mother Ann, Samuel's
        # wife, is on Gus's birth record (high).
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        people = {'tom': 'p-aaaaaaaaaa', 'sam': 'p-bbbbbbbbbb',
                  'ann': 'p-cccccccccc', 'gus': 'p-dddddddddd'}
        for key, name, sex in (('tom', 'Thomas Hartley', 'M'), ('sam', 'Samuel Hartley', 'M'),
                               ('ann', 'Ann Hartley', 'F'), ('gus', 'Gus Hartley', 'M')):
            self._seed_person(people[key], name, surname='Hartley', sex=sex)
        for n, (child, parent, conf) in enumerate((('sam', 'tom', 'high'),
                                                   ('gus', 'sam', 'low'),
                                                   ('gus', 'ann', 'high')), 1):
            cid = f'c-p{n:09d}'
            self._seed_claim(cid, 's-1111111111', 'relationship', 'parent of',
                             confidence=conf, persons=(people[child], people[parent]),
                             roles={people[child]: 'child', people[parent]: 'parent'})
            self._seed_rel(people[child], 'parent', people[parent], claim_id=cid)
            self._seed_rel(people[parent], 'child', people[child], claim_id=cid)
        self._seed_claim('c-m000000001', 's-1111111111', 'marriage', 'married',
                         confidence='high', persons=(people['sam'], people['ann']))
        for a, b in (('sam', 'ann'), ('ann', 'sam')):
            self._seed_rel(people[a], 'spouse', people[b], claim_id='c-m000000001')
        return people


    def _tom_and_partners(self):
        # Tom (dead) has a son by Ann and a daughter by Bea; both women are
        # restricted. Cleo, dead, married Tom in a sealed record and is
        # stepmother to the daughter on the shared record.
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        self._seed_source('s-2222222222', 'Sealed record', source_type='vital', restricted=1)
        # The records naming the two withheld women are their own.
        self._seed_source('s-3333333333', 'Birth record', source_type='vital')
        self._seed_person('p-aaaaaaaaaa', 'Tom Webb', surname='Webb')
        self._seed_person('p-bbbbbbbbbb', 'Ann Secret', surname='Secret', sex='F',
                          frontmatter_extra='restricted: true')
        self._seed_person('p-cccccccccc', 'Bea Hidden', surname='Hidden', sex='F',
                          frontmatter_extra='restricted: true')
        self._seed_person('p-dddddddddd', 'Sam Webb', surname='Webb')
        self._seed_person('p-eeeeeeeeee', 'Sue Webb', surname='Webb', sex='F')
        self._seed_person('p-ffffffffff', 'Cleo Ford', surname='Ford', sex='F')
        n = 0
        for child, parent, subtype in (('p-dddddddddd', 'p-aaaaaaaaaa', None),
                                       ('p-dddddddddd', 'p-bbbbbbbbbb', None),
                                       ('p-eeeeeeeeee', 'p-aaaaaaaaaa', None),
                                       ('p-eeeeeeeeee', 'p-cccccccccc', None),
                                       ('p-eeeeeeeeee', 'p-ffffffffff', 'step')):
            n += 1
            cid = f'c-p{n:09d}'
            source = ('s-3333333333' if parent in ('p-bbbbbbbbbb', 'p-cccccccccc')
                      else 's-1111111111')
            self._seed_claim(cid, source, 'relationship', 'parent of',
                             confidence='high', subtype=subtype, persons=(child, parent),
                             roles={child: 'child', parent: 'parent'})
            self._seed_rel(child, 'parent', parent, claim_id=cid)
            self._seed_rel(parent, 'child', child, claim_id=cid)
        self._seed_claim('c-m000000001', 's-2222222222', 'marriage', 'married',
                         confidence='high', date_edtf='1950',
                         persons=('p-aaaaaaaaaa', 'p-ffffffffff'))
        for a, b in (('p-aaaaaaaaaa', 'p-ffffffffff'), ('p-ffffffffff', 'p-aaaaaaaaaa')):
            self.conn.execute(
                'INSERT INTO relationships(person_id, rel, other_id, claim_id, date_start) '
                "VALUES (?,'spouse',?,'c-m000000001','1950-01-01')", (a, b))


    def test_a_wife_but_no_children_still_gives_no_explorer(self):
        # The descendant explorer is for people with descendants; a recorded
        # marriage alone must not add an empty one to the page.
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        self._seed_person('p-aaaaaaaaaa', 'Tom Webb', surname='Webb')
        self._seed_person('p-bbbbbbbbbb', 'Nell Webb', surname='Webb', sex='F')
        self._seed_claim('c-m000000001', 's-1111111111', 'marriage', 'married',
                         confidence='high', persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        for a, b in (('p-aaaaaaaaaa', 'p-bbbbbbbbbb'), ('p-bbbbbbbbbb', 'p-aaaaaaaaaa')):
            self._seed_rel(a, 'spouse', b, claim_id='c-m000000001')
        self._run(linked=True)
        self.assertFalse((self.out_dir / 'data' / 'tree_p-aaaaaaaaaa_descendants.json').exists())
        self.assertNotIn('fha-tree-data', self._read('persons/p-aaaaaaaaaa.html'))

    def test_a_private_couple_is_two_placeholders_with_no_wedding_date_c13(self):
        case = self._case('C13')
        p = case['people']
        self._run(linked=False)
        tree = self._tree(case['seed'])
        keys = self._keys(tree)
        self.assertEqual(keys[('child', 'private-1', p['grandchild'])], 'fam:private-1+private-2')
        self.assertEqual(keys[('child', 'private-2', p['grandchild'])], 'fam:private-1+private-2')
        couple = [e for e in tree['edges'] if e['type'] == 'spouse']
        # Her husband is a one-hop leaf, so the tie is listed from her side.
        self.assertEqual([(e['from'], e['to']) for e in couple], [('private-1', 'private-2')])
        for edge in couple:
            # Nothing about a living couple's marriage: no date, no record id,
            # no word on how well the record proves it.
            self.assertEqual(edge['dates'], {'start': None, 'end': None})
            self.assertIsNone(edge['claim_id'])
            self.assertIsNone(edge['confidence'])
            self.assertEqual(edge['family'], 'fam:private-1+private-2')
        text = (self.out_dir / 'data' / f"tree_{case['seed']}_descendants.json").read_text(
            encoding='utf-8')
        self.assertNotIn('1985', text)
        for pid in case['living']:
            self.assertNotIn(pid, text)

    def test_no_tie_to_a_private_card_names_a_record_or_a_rating_c13(self):
        # Owner decision (08-8 review): a living person's ties stay home. A
        # parent or child tie to a Private card still draws, but carries no
        # record id, date or confidence, so a relative cannot look up the
        # record or learn how well it proves a living person's parentage.
        case = self._case('C13')
        self._run(linked=False)
        tree = self._tree(case['seed'])
        touching = [e for e in tree['edges']
                    if e['from'].startswith('private-') or e['to'].startswith('private-')]
        self.assertEqual({e['type'] for e in touching}, {'child', 'spouse'})
        for edge in touching:
            with self.subTest(edge=(edge['type'], edge['from'], edge['to'])):
                self.assertIsNone(edge['claim_id'])
                self.assertIsNone(edge['confidence'])
                self.assertEqual(edge['dates'], {'start': None, 'end': None})
                self.assertTrue(edge['family'])
        nodes = {n['p_id']: n for n in tree['nodes']}
        self.assertIsNone(nodes['private-1']['line_confidence'])
        self.assertIsNone(nodes['private-2']['line_confidence'])
        # Their ties count as unrated (#518): their dead daughter's descent
        # runs only through them, so it carries no rating either, and her
        # card can never hint at how well her living parents are proven.
        self.assertIsNone(nodes[case['people']['grandchild']]['line_confidence'])
        claims = {r[0] for r in self.conn.execute(
            "SELECT DISTINCT claim_id FROM relationships WHERE claim_id IS NOT NULL "
            "AND (person_id IN ({0}) OR other_id IN ({0}))".format(
                ','.join('?' * len(case['living']))), list(case['living']) * 2)}
        self.assertTrue(claims)
        for path in self.out_dir.rglob('*'):
            if path.suffix in ('.html', '.json', '.js'):
                text = path.read_text(encoding='utf-8')
                for cid in claims:
                    self.assertNotIn(cid, text, f'{cid} leaked into {path.name}')
        # The linked preview still names them.
        self._run(linked=True)
        self.assertTrue(any(e['claim_id'] for e in self._tree(case['seed'])['edges']
                            if e['type'] == 'child'))

    def test_a_withheld_partner_is_never_in_a_key(self):
        self._tom_and_partners()
        self._run(linked=False)
        tree = self._tree('p-aaaaaaaaaa')
        keys = self._keys(tree)
        # Both children sit in Tom's own family: nothing hints that each
        # had a different mother the site does not show.
        self.assertEqual(keys[('child', 'p-aaaaaaaaaa', 'p-dddddddddd')], 'fam:p-aaaaaaaaaa')
        self.assertEqual(keys[('child', 'p-aaaaaaaaaa', 'p-eeeeeeeeee')], 'fam:p-aaaaaaaaaa')
        # The sealed marriage neither shows nor pairs the stepmother with Tom.
        self.assertEqual(keys[('child', 'p-ffffffffff', 'p-eeeeeeeeee')], 'fam:p-ffffffffff')
        self.assertNotIn('spouse', {e['type'] for e in tree['edges']})
        for path in self.out_dir.rglob('*'):
            if path.suffix in ('.html', '.json'):
                text = path.read_text(encoding='utf-8')
                for word in ('p-bbbbbbbbbb', 'p-cccccccccc', 'c-m000000001'):
                    self.assertNotIn(word, text, f'{word} leaked into {path.name}')

    _run = _run_with_tree_data



_NODE = shutil.which('node')
_TREE_HARNESS = ROOT / 'tests' / 'js' / 'tree_harness.js'


class TreeExplorerCouplesTests(_Base):
    """The family explorer draws a husband and wife side by side, a later
    marriage beside the first with a dotted link, each child under their own
    mother and father, and a person met twice as a small "already in the
    tree" card (chart plan 08-9). The explorer runs in the reader's browser,
    so most of these run the real scripts under node with
    tests/js/tree_harness.js; CI has no node and skips them, so run them by
    hand before changing tree-adapter.js or fha-tree.js. The tests that read
    the built page run everywhere."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _case(self, name, *, linked=True):
        self.tearDown()
        self.setUp()
        case = chart_cases.build_case(self.conn, self.archive_root, name)
        self._run(linked=linked)
        return case

    def _tree(self, seed):
        path = self.out_dir / 'data' / f'tree_{seed}_descendants.json'
        return json.loads(path.read_text(encoding='utf-8'))

    def _explore(self, tree, options=None):
        import subprocess
        path = self.archive_root / 'tree-under-test.json'
        path.write_text(json.dumps(tree), encoding='utf-8')
        args = [_NODE, str(_TREE_HARNESS), str(path)]
        if options is not None:
            args.append(json.dumps(options))
        r = subprocess.run(args, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    @staticmethod
    def _units(model):
        out = []

        def walk(u, parent):
            out.append((u, parent))
            for c in u['children']:
                walk(c, u)
        walk(model, None)
        return out

    @staticmethod
    def _ids(unit):
        return [c['id'] for c in unit['people']]

    @staticmethod
    def _first_ids(units):
        return [u['people'][0]['id'] for u in units]

    def _unit_headed_by(self, model, pid):
        for u, _ in self._units(model):
            if (u['kind'] in ('family', 'single') and u['main'] >= 0
                    and u['people'][u['main']]['id'] == pid):
                return u
        self.fail(f'no unit headed by {pid}')

    # - couples (node) -


    # - drawing (node) -


    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_a_weak_line_keeps_its_faded_card_and_thin_tie(self):
        # The fields chart plan 08-7 draws by: a child linked only through a
        # family story is faded, and the tie to them is thin.
        tree = {'version': 2, 'seed': 'p-aaaaaaaaaa', 'mode': 'descendants',
                'nodes': [{'p_id': 'p-aaaaaaaaaa', 'name': 'Tom Webb', 'vitals': {},
                           'url': None, 'line_confidence': None},
                          {'p_id': 'p-bbbbbbbbbb', 'name': 'Sam Webb', 'vitals': {},
                           'url': None, 'line_confidence': 'low'}],
                'edges': [{'type': 'child', 'from': 'p-aaaaaaaaaa', 'to': 'p-bbbbbbbbbb',
                           'kind': 'genetic', 'confidence': 'low',
                           'family': 'fam:p-aaaaaaaaaa'}]}
        out = self._explore(tree)
        sam = out['model']['children'][0]
        self.assertTrue(sam['people'][0]['weak'])
        self.assertTrue(sam['edgeWeak'])
        classes = [d['cls'] for d in out['drawn']]
        self.assertIn('fha-tree-edge fha-tree-edge-weak', classes)
        self.assertIn('fha-node fha-node-nolink fha-node-weak', classes)

    # - privacy (node) -


    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_our_vendor_scripts_parse(self):
        import subprocess
        for name in ('fha-tree.js', 'tree-adapter.js', 'd3-flextree.js'):
            r = subprocess.run([_NODE, '--check', str(ROOT / 'tools' / 'templates' / 'vendor' / name)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name + ': ' + r.stderr)

    # - the built page (runs everywhere) -


    def test_a_page_with_no_explorer_loads_no_explorer_script(self):
        # D3 itself may load for the "Who shares records" chart; the
        # explorer's own layout and renderer do not.
        case = self._case('C6')
        page = self._read(f"persons/{case['seed']}.html")
        for name in ('d3-flextree.js', 'fha-tree.js', 'tree-adapter.js'):
            self.assertNotIn(name, page)

    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_a_private_couple_is_two_blank_cards_c13(self):
        case = self._case('C13', linked=False)
        out = self._explore(self._tree(case['seed']), {'initialDepth': 4})
        couple = [u for u, _ in self._units(out['model'])
                  if any(c['private'] for c in u['people'])]
        self.assertEqual(len(couple), 1)
        for c in couple[0]['people']:
            self.assertEqual((c['name'], c['dates'], c['url'], c['photo'], c['weak']),
                             ('Private', '', None, None, False))
        private = [d for d in out['drawn'] if 'fha-node-private' in d['cls']]
        self.assertEqual(len(private), 2)
        for d in private:
            # No line colour and no tooltip on a Private card.
            self.assertNotIn('data-branch', d['attrs'])
            self.assertNotIn('title', d['attrs'])
        text = ''.join(d['text'] + json.dumps(d['attrs']) for d in out['drawn'])
        for pid in case['living']:
            self.assertNotIn(pid, text)
        for word in ('Jessamy', 'Fenwick', '1985'):
            self.assertNotIn(word, text)

    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_a_withheld_partner_leaves_no_card_and_no_gap(self):
        TreeFamilyKeyTests._tom_and_partners(self)
        self._run(linked=False)
        out = self._explore(self._tree('p-aaaaaaaaaa'))
        model = out['model']
        # Tom's children by the two withheld women hang straight from his
        # own card: no partner card, no blank, no "unknown" placeholder.
        self.assertEqual((model['kind'], self._ids(model)), ('family', ['p-aaaaaaaaaa']))
        self.assertEqual(sorted(self._first_ids(model['children'])),
                         ['p-dddddddddd', 'p-eeeeeeeeee'])
        cards = {c['id'] for u, _ in self._units(model) for c in u['people']}
        self.assertEqual(cards, {'p-aaaaaaaaaa', 'p-dddddddddd', 'p-eeeeeeeeee'})
        self.assertEqual(len([d for d in out['drawn'] if d['tag'] == 'foreignObject']), 3)
        self.assertNotIn('fha-tree-couple', [d['cls'] for d in out['drawn']])

    _run = _run_with_tree_data



class WeakLineDrawingTests(unittest.TestCase):
    """Chart plan 08-7: a person linked to the subject only through a low
    tie is drawn faded, with a broken outline so it does not rest on colour
    alone, and a plain sentence says what that means."""

    @staticmethod
    def _labels(weak=(2, 4, 5), private_weak=()):
        # Chart case C18: the father tie is a family story, so his whole
        # side (slots 2, 4, 5) rests on it; the mother's side (3, 6, 7) does not.
        labels = {1: {'name': 'Subject', 'url': None}}
        for num in range(2, 8):
            labels[num] = {'name': f'Person {num}', 'url': None,
                           'line_confidence': 'low' if num in weak else 'high'}
        for num in private_weak:
            labels[num] = {'private': True, 'line_confidence': 'low'}
        return labels

    def test_fan_fades_the_weak_side_only(self):
        svg = site._render_fan_svg(self._labels(), 3)
        self.assertEqual(svg.count('fan-seg-weak'), 3)
        for num in (2, 4, 5):
            self.assertIn(f'Person {num}. {site._WEAK_LINE_TITLE}', svg)
        for num in (3, 6, 7):
            self.assertNotIn(f'Person {num}. ', svg)

    def test_fan_never_fades_a_private_card(self):
        svg = site._render_fan_svg(self._labels(weak=(), private_weak=(3,)), 3)
        self.assertNotIn('fan-seg-weak', svg)

    def test_pedigree_fades_the_weak_side_only(self):
        svg = site._render_pedigree_svg(self._labels())
        self.assertEqual(svg.count('ped-weak'), 3)
        self.assertIn(site._WEAK_LINE_TITLE, svg)

    def test_pedigree_never_fades_a_private_card(self):
        svg = site._render_pedigree_svg(self._labels(weak=(), private_weak=(3,)))
        self.assertNotIn('ped-weak', svg)

    def test_the_key_is_wanted_only_when_a_drawn_cell_is_faded(self):
        self.assertTrue(site._any_weak_slot(self._labels(), 3))
        self.assertFalse(site._any_weak_slot(self._labels(weak=()), 3))
        self.assertFalse(site._any_weak_slot(self._labels(weak=(4,)), 1), 'slot 4 is not drawn')
        self.assertFalse(site._any_weak_slot(self._labels(weak=(), private_weak=(3,)), 3))

    def test_the_key_sentence_explains_the_fade_in_plain_words(self):
        self.assertIn('Faded', site._WEAK_LINE_KEY)
        self.assertIn('low-confidence record', site._WEAK_LINE_KEY)
        self.assertIn('dashed', site._WEAK_LINE_KEY)

    def test_the_explorer_files_draw_faded_cards_and_thin_broken_edges(self):
        vendor = ROOT / 'tools' / 'templates' / 'vendor'
        js = (vendor / 'fha-tree.js').read_text(encoding='utf-8')
        adapter = (vendor / 'tree-adapter.js').read_text(encoding='utf-8')
        self.assertIn('fha-node-weak', js)
        self.assertIn('fha-tree-edge-weak', js)
        self.assertIn("line_confidence === 'low'", adapter)
        self.assertIn("confidence === 'low'", adapter)
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        for rule in ('.fha-tree-edge-weak', '.fha-node.fha-node-weak',
                     '.ped-node.ped-weak', '.fan-seg-weak'):
            self.assertIn(rule, css)
        self.assertRegex(css, r'\.fha-tree-edge-weak[^}]*stroke-dasharray')
        self.assertRegex(css, r'\.fan-seg-weak[^}]*stroke-dasharray')


class TreeHourglassTests(_Base):
    """On a person's page the family explorer shows where they came from
    above them and who came after them below, in one picture (chart plan
    08-10): his grandparents' couple sits over his parents' couple, which
    sits over him and his wife, with their children below. The node tests
    run the real scripts (tests/js/tree_harness.js); CI has no node and
    skips them."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)

    _case = TreeExplorerCouplesTests._case
    _explore = TreeExplorerCouplesTests._explore
    _units = staticmethod(TreeExplorerCouplesTests._units)
    _ids = staticmethod(TreeExplorerCouplesTests._ids)

    def _tree(self, seed, mode='hourglass'):
        path = self.out_dir / 'data' / f'tree_{seed}_{mode}.json'
        return json.loads(path.read_text(encoding='utf-8'))

    def _up(self, model):
        """Every ancestor unit, with the unit drawn below it (None for the
        ones directly over the seed)."""
        out = []

        def walk(u, below):
            out.append((u, below))
            for c in u['children']:
                walk(c, u)
        for u in model.get('up') or []:
            walk(u, None)
        return out

    def _private_line(self):
        """Wren, dead, with a dead son Kit; her parents are living (Private
        on the shared site); her mother's father Calvin is dead and shown;
        Calvin's father Silas is tied to him only by a sealed record, so
        Silas and his father Abel stay off the shared site."""
        self.tearDown()
        self.setUp()
        c = chart_cases._Case(self.conn, self.archive_root, 'C90')
        c.person('abel', 'Abel Hartley')
        c.person('silas', 'Silas Hartley')
        c.person('calvin', 'Calvin Hartley')
        c.person('jess', 'Jessamy Hartley', 'F', living=True)
        c.person('fen', 'Fenwick Ford', living=True)
        c.person('wren', 'Wren Ford', 'F')
        c.person('kit', 'Kit Ford')
        c.parent('silas', 'abel')
        c.parent('calvin', 'silas')
        c.parent('jess', 'calvin')
        c.marry('jess', 'fen', '1985')
        c.parents('wren', 'jess', 'fen')
        c.parent('kit', 'wren')
        sealed_rel = 'sources/vital/src_s-0000000002.md'
        (self.archive_root / sealed_rel).write_text(
            '---\nid: s-0000000002\ntitle: Sealed record\nsource_type: vital\n'
            'restricted: true\ncitation: "A sealed record."\n---\n\n## Claims\n',
            encoding='utf-8')
        self.conn.execute(
            'INSERT INTO sources(id, title, source_type, restricted, publication_ok, status, path) '
            "VALUES ('s-0000000002','Sealed record','vital',1,NULL,'active',?)", (sealed_rel,))
        sealed = self.conn.execute(
            "SELECT claim_id FROM relationships WHERE person_id = ? AND rel = 'parent' "
            "AND other_id = ?", (c.people['calvin'], c.people['silas'])).fetchone()[0]
        self.conn.execute("UPDATE claims SET source_id = 's-0000000002' WHERE id = ?", (sealed,))
        (self.archive_root / 'fha.yaml').write_text(
            f"roots: {{}}\nroot_person: {c.people['wren'].replace('p-', 'P-', 1)}\n",
            encoding='utf-8')
        return c.result('wren')

    # - the built page (runs everywhere) -


    def test_a_person_with_no_children_gets_no_explorer(self):
        case = self._case('C16')
        k = case['people']['k']
        self.assertFalse((self.out_dir / 'data' / f'tree_{k}_hourglass.json').exists())
        page = self._read(f'persons/{k}.html')
        for name in ('d3-flextree.js', 'fha-tree.js', 'tree-adapter.js'):
            self.assertNotIn(name, page)


    # - the drawing (node) -


    def _tree_of_seed_with_children(self, case):
        # Kit has no children, so no explorer of his own: give him a son.
        p = case['people']
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, sex, living, tier, status, path) '
            "VALUES ('p-0000004999','Sam Hartley','Hartley','M','false','curated','active',"
            "'people/hartley__test_p-0000004999.md')")
        (self.archive_root / 'people' / 'hartley__test_p-0000004999.md').write_text(
            '---\nid: p-0000004999\nname: Sam Hartley\n---\n# Sam Hartley\n', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, confidence, negated) '
            "VALUES ('c-0000004999','s-0000000001','relationship','parent','accepted','high',0)")
        for pid, role in (('p-0000004999', 'child'), (p['k'], 'parent')):
            self.conn.execute('INSERT INTO claim_persons(claim_id, person_id, position, role) '
                              "VALUES ('c-0000004999', ?, 0, ?)", (pid, role))
        self.conn.execute("INSERT INTO relationships(person_id, rel, other_id, claim_id) "
                          "VALUES ('p-0000004999','parent',?,'c-0000004999')", (p['k'],))
        self.conn.execute("INSERT INTO relationships(person_id, rel, other_id, claim_id) "
                          "VALUES (?,'child','p-0000004999','c-0000004999')", (p['k'],))
        self._run(linked=True)
        return self._tree(p['k'])

    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_a_stepfather_stands_beside_the_birth_parents_with_a_long_dash_c17(self):
        case = self._case('C17')
        p = case['people']
        # Kit has no children of his own, so no page explorer: draw his
        # hourglass from `fha views tree`, the same contract.
        import views
        nodes, edges = views._traverse_tree(self.conn, p['child'], 'hourglass', None)
        tree = json.loads(views._tree_to_json(p['child'], 'hourglass', nodes, edges))
        model = self._explore(tree)['model']
        tops = [u for u, below in self._up(model) if below is None]
        self.assertEqual([self._ids(u) for u in tops], [[p['father'], p['mother']],
                                                        [p['stepfather']]])
        self.assertEqual([u['edgeKind'] for u in tops], ['genetic', 'legal'])

    def test_the_shared_site_never_names_the_living_or_the_sealed_line(self):
        case = self._private_line()
        self._run(linked=False)
        p = case['people']
        tree = self._tree(p['wren'])
        page = self._read(f"persons/{p['wren']}.html")
        shown = json.dumps(tree) + page
        for word in ('Jessamy', 'Fenwick', 'Silas', 'Abel', '1985'):
            self.assertNotIn(word, shown)
        for who in ('jess', 'fen', 'silas', 'abel'):
            self.assertNotIn(p[who], shown)
        ids = [n['p_id'] for n in tree['nodes']]
        # The walk passes through her living parents to her grandfather.
        self.assertIn(p['calvin'], ids)
        self.assertIn(p['kit'], ids)
        self.assertEqual(sorted(i for i in ids if i.startswith('private-')),
                         ['private-1', 'private-2'])
        self.assertEqual(len(ids), 5)

    @unittest.skipUnless(_NODE, 'node is not installed')
    def test_living_parents_are_blank_cards_above_her_c90(self):
        case = self._private_line()
        self._run(linked=False)
        out = self._explore(self._tree(case['people']['wren']))
        (parents, _), = [x for x in self._up(out['model']) if x[1] is None]
        self.assertEqual([c['name'] for c in parents['people']], ['Private', 'Private'])
        self.assertEqual(len([d for d in out['drawn'] if 'fha-node-private' in d['cls']]), 2)
        text = ''.join(d['text'] + json.dumps(d['attrs']) for d in out['drawn'])
        self.assertIn('Calvin Hartley', text)
        for word in ('Jessamy', 'Fenwick', 'Silas', 'Abel'):
            self.assertNotIn(word, text)

    _run = _run_with_tree_data



class PedigreeGeometryGuardTests(unittest.TestCase):
    """#115: `row_index()`'s generalization from a hardcoded 2-generation
    formula to an arbitrary-depth closed form is the single highest-risk
    piece of this whole feature - this project's chart-geometry code has
    shipped real off-by-one/collision defects before (#119/#120, in these
    same functions). This class is the regression guard the issue asked
    for: it pins the EXACT row positions the pre-#115 hardcoded row_index()
    produced at the default 2-generation depth (subject 1.5, parents
    0.5/2.5, grandparents 0/1/2/3, in ROW=72 units off base=PAD+CH/2=39 -
    verified against the shipped pre-#115 source before this change
    landed), then checks the SAME formula's binary-tree centering property
    (a slot's row is the average of its two children's rows) holds at
    3/4/5 generations too - proving depth 5 is trustworthy because it is
    literally the same formula as depth 2, not new math that happens to
    agree at one point."""

    def _full_labels(self, max_slot: int) -> dict:
        return {n: {'name': f'A{n}', 'url': None, 'redacted': False, 'dates': {}}
                for n in range(1, max_slot + 1)}

    def _positions(self, svg: str) -> dict[str, tuple[int, float]]:
        """{name: (x, y_center)} read back from the rendered foreignObjects -
        y_center undoes the `yc - CH/2` the renderer stores as `y`, so this
        recovers the same `y_center(row_index(slot))` value site.py computed."""
        out = {}
        for x, y, w, h, inner in re.findall(
                r'<foreignObject x="(-?\d+)" y="(-?\d+)" width="(\d+)" height="(\d+)">(.*?)</foreignObject>',
                svg, re.S):
            m = re.search(r'ped-name[^>]*>([^<]*)<', inner)
            if m and m.group(1):
                out[m.group(1)] = (int(x), int(y) + int(h) / 2)
        return out

    def test_two_generation_positions_match_the_pre_115_hardcoded_shape(self):
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
            4: {'name': 'PatGF', 'url': None, 'redacted': False, 'dates': {}},
            5: {'name': 'PatGM', 'url': None, 'redacted': False, 'dates': {}},
            6: {'name': 'MatGF', 'url': None, 'redacted': False, 'dates': {}},
            7: {'name': 'MatGM', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)   # ancestor_generations defaults to 2, unchanged
        pos = self._positions(svg)
        # Pre-#115: base = PAD + CH/2 - min_row*ROW = 8 + 31 - 0 = 39 (ancestors-only
        # sizing: CH=62, ROW=72, PAD=8); y_center(row) = 39 + row*72.
        expected_y = {'Subject': 39 + 1.5 * 72, 'Father': 39 + 0.5 * 72, 'Mother': 39 + 2.5 * 72,
                     'PatGF': 39 + 0.0 * 72, 'PatGM': 39 + 1.0 * 72,
                     'MatGF': 39 + 2.0 * 72, 'MatGM': 39 + 3.0 * 72}
        for name, y in expected_y.items():
            self.assertEqual(pos[name][1], y, name)
        # Same x per generation (col_x is generation-only), stepping right.
        self.assertEqual(pos['Father'][0], pos['Mother'][0])
        self.assertEqual(pos['PatGF'][0], pos['MatGM'][0])
        self.assertLess(pos['Subject'][0], pos['Father'][0])
        self.assertLess(pos['Father'][0], pos['PatGF'][0])
        # The exact legacy viewBox for this shape (proves W/H, not just rows,
        # are unchanged): 624x294 - see the ancestors-only sizing constants.
        self.assertIn('viewBox="0 0 624 294.0"', svg)

    def test_centering_holds_at_three_four_and_five_generations(self):
        # The defining property row_index() must have at ANY depth: every
        # slot's row is the average of its two children's rows (this is what
        # "centred over its ancestors" means). Checking it generically at
        # several depths - rather than hardcoding more magic numbers per
        # depth - is what actually proves the generalization is safe, not
        # just that it happens to reduce to the old constants at D=2.
        for depth in (2, 3, 4, 5):
            with self.subTest(depth=depth):
                max_slot = (1 << (depth + 1)) - 1
                labels = self._full_labels(max_slot)
                svg = site._render_pedigree_svg(labels, ancestor_generations=depth)
                pos = self._positions(svg)
                for slot in range(1, (1 << depth)):   # every non-leaf slot
                    parent_y = pos[f'A{slot}'][1]
                    left_y = pos[f'A{2 * slot}'][1]
                    right_y = pos[f'A{2 * slot + 1}'][1]
                    self.assertAlmostEqual(parent_y, (left_y + right_y) / 2, places=6,
                                           msg=f'depth={depth} slot={slot}')
                # Leaf generation rows are evenly spaced by exactly ROW (72,
                # the ancestors-only row height) and strictly increasing in
                # slot order - a real ladder, not a collapsed or overlapping one.
                leaf_lo = 1 << depth
                leaf_ys = [pos[f'A{n}'][1] for n in range(leaf_lo, max_slot + 1)]
                diffs = [b - a for a, b in zip(leaf_ys, leaf_ys[1:])]
                for d in diffs:
                    self.assertAlmostEqual(d, 72.0, places=6, msg=f'depth={depth}')

    def test_hub_only_fallback_depth_zero_draws_only_the_subject(self):
        # #115: the redaction-safe hub fallback with no eligible ancestor at
        # all calls with ancestor_generations=0 - no ancestor columns, no
        # 'Unknown' placeholders, just the subject (blank, since this is the
        # redacted-hub case) and whatever family wings are passed.
        svg = site._render_pedigree_svg(
            {1: {'name': '', 'url': None, 'redacted': True, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            ancestor_generations=0, axis_label='ancestors →')
        self.assertNotIn('ped-empty', svg)         # no Unknown placeholders at all
        self.assertNotIn('ped-axis-label', svg)    # nothing to caption - label withheld
        self.assertIn('Spouse', svg)               # family wing still draws

    def test_shallow_known_tree_at_deep_configured_depth_stays_compact(self):
        """Regression guard for the home-pedigree geometry bug: `ancestor_band`
        (and, before this fix, `row_index`'s own row spacing) keyed height off
        `max_ancestor_gen` - the full CONFIGURED depth a caller asked for
        (`site.home_pedigree_generations`, default 5) - rather than `max_gen`,
        the depth the walk actually PLACED cards at. A person with only two
        known parents (grandparents unresearched, so slots 4-7 render as
        'Unknown' but slots 8+ are never even placed - see the render loop)
        reaches real data only 2 generations deep no matter how deep the
        caller is willing to look, so asking for the default D=5 must produce
        the exact SAME geometry as asking for D=2 with the same shape (proven
        below against `test_two_generation_positions_match_the_pre_115_hardcoded_shape`'s
        pinned 624x294 viewBox) - not a chart reserved for 2**5=32 leaf rows,
        which is what the un-fixed code produced (viewBox 624x2310 - the
        review's own synthetic repro number) and which, via the JS pan/zoom
        viewport's fit-to-height calculation, shrank the whole chart below
        legible text size on first paint."""
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels, ancestor_generations=5)
        # Same exact viewBox as the fully-known D=2 shape - reserving no more
        # (and no less) than the 2 generations this tree actually reached,
        # regardless of the D=5 configured depth asked for.
        self.assertIn('viewBox="0 0 624 294.0"', svg)
        # Exactly the 4 grandparent 'Unknown' placeholders slots 4-7 need -
        # not the dozens a D=5-deep walk would place if it kept going past
        # the point where research actually stopped.
        self.assertEqual(svg.count('ped-empty'), 4)
        pos = self._positions(svg)
        # Same row positions the D=2 pinned test expects (base=39, ROW=72).
        self.assertEqual(pos['Subject'][1], 39 + 1.5 * 72)
        self.assertEqual(pos['Father'][1], 39 + 0.5 * 72)
        self.assertEqual(pos['Mother'][1], 39 + 2.5 * 72)


class AncestorCoupleBracketTests(unittest.TestCase):
    """#115, REOPENED after #152 merged: the issue's own "Marriages" design
    called for two mechanisms - the hub's own spouse(s) via the existing
    couples-first bracket (shipped in #152), AND every ancestor-generation
    couple (Ahnentafel slots 2N/2N+1, always a couple by the numbering
    itself) getting a shared-vertex bracket "the same way the per-person
    chart already does". Only the first mechanism actually shipped: the
    ancestor-grid loop drew two independent elbows from a child to each of
    its two parent slots with nothing connecting the parents to EACH OTHER,
    so a hub with no spouse of their own showed zero visual marriage
    indicators anywhere - confirmed by reading the pre-fix renderer, not
    just by the reopening comment's say-so (the two elbows DO happen to
    share their starting vertex at the CHILD's own edge, which is not the
    same claim as "the parents are bracketed to each other" the issue asked
    for). This class pins the exact bracket geometry the fix adds, using
    the same real-coordinate-parsing rigor as `PedigreeGeometryGuardTests`
    rather than eyeballing markup.

    REOPENED AGAIN (post-merge Codex review of #187, P1): the fix above drew
    the bracket for ANY pair of known co-parents, with no check that the
    archive actually holds a marriage between them - two known co-parents
    are evidence of PARENTAGE, never of marriage, by themselves. Every test
    below that wants the bracket now has to say so explicitly via the
    `parents_married` label key `_build_ahnentafel` sets from real evidence
    (`_ancestor_couple_evidence` - see `AncestorCoupleMarriageEvidenceTests`
    for the DB-level tests proving THAT wiring); tests that construct a
    couple with no such key are proving the opposite - that co-parentage
    alone is not enough."""

    def _full_labels(self, max_slot: int) -> dict:
        # `parents_married: True` on every slot is harmless for a leaf slot
        # (nothing ever reads the key off a slot with no children in range)
        # and gives every INTERNAL slot's pair confirmed marriage evidence,
        # so these fully-known fixtures keep exercising the bracket geometry/
        # collision-guard tests below exactly as before the evidence gate.
        return {n: {'name': f'A{n}', 'url': None, 'redacted': False, 'dates': {},
                    'parents_married': True}
                for n in range(1, max_slot + 1)}

    def test_subject_own_parents_get_a_shared_vertex_bracket(self):
        # Pinned against the actual pre-fix two-elbow output for this exact
        # shape (M184,147 H204 V75 H224 / M184,147 H204 V219 H224 - verified
        # by direct inspection before this fix landed): the new bracket
        # covers the identical pixels (touches the parents' own shared
        # column x2=224 at both y=75 and y=219, vertical spine at the same
        # midx=204 the old elbows used), plus a single stub from that spine
        # to the child's own row (yc=147) - which is where BOTH old elbows'
        # first "H204" leg used to land, redundantly drawn twice.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {},
                'parents_married': True},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)
        self.assertIn('<path class="ped-link ped-link-couple" d="M224,75 H204 V219 H224"/>', svg)
        self.assertIn('<path class="ped-link" d="M204,147 H184"/>', svg)
        # The old two-independent-elbow shape must be GONE for this pair -
        # replaced, not merely supplemented (a leftover old-style elbow
        # alongside the new bracket would double-draw the line).
        self.assertNotIn('<path class="ped-link" d="M184,147 H204 V75 H224"/>', svg)
        self.assertNotIn('<path class="ped-link" d="M184,147 H204 V219 H224"/>', svg)
        # Card/row geometry is provably untouched by this link-only change -
        # the exact legacy viewBox this shape has always produced.
        self.assertIn('viewBox="0 0 624 294.0"', svg)

    def test_two_known_co_parents_with_no_marriage_evidence_get_plain_elbows(self):
        # THE core correctness fix (P1, post-merge Codex review of #187) and
        # the most common real-world shape it affects: two people the
        # archive knows are BOTH parents of the subject, with no marriage
        # relationship recorded between them at all - never researched, an
        # unmarried couple, or a co-parent who was simply never a spouse.
        # Identical to the fixture above MINUS `parents_married` - this is
        # exactly what a fixture like that used to render as a bracket
        # before this fix, which is precisely the bug: co-parentage alone
        # must never draw a marriage bracket. Must fall back to the old,
        # pre-#187 two-independent-elbow shape, byte for byte.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)
        self.assertNotIn('ped-link-couple', svg)
        self.assertIn('<path class="ped-link" d="M184,147 H204 V75 H224"/>', svg)
        self.assertIn('<path class="ped-link" d="M184,147 H204 V219 H224"/>', svg)

    def test_negated_marriage_evidence_also_falls_back_to_plain_elbows(self):
        # An accepted marriage claim the archive holds as NEGATED ("these two
        # did NOT marry", SPEC §8.6) is not a different code path at this
        # layer - `_build_ahnentafel` never sets `parents_married` for it in
        # the first place, because `index.py` never creates a `relationships`
        # row for a negated claim (see `_ancestor_couple_evidence`'s own
        # docstring) - so the render function sees the exact same "no
        # evidence" input as the never-researched case above and must
        # produce the exact same output. Pinned separately anyway: this is
        # the shape a `no_known_marriages: true` flag or a negated marriage
        # claim actually produces end to end, and `AncestorCoupleMarriage
        # EvidenceTests` proves the DB wiring that gets it here.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)
        self.assertNotIn('ped-link-couple', svg)

    def test_bracket_drawn_at_every_internal_generation_not_just_the_subjects_own_parents(self):
        # A fully-known 3-generation tree (15 slots, 7 internal/non-leaf
        # slots: 1 subject-parents pair + 2 grandparent pairs + 4
        # great-grandparent pairs) must get exactly 7 brackets - one per
        # internal slot - proving the mechanism generalizes to every
        # generation the #115 depth default (5) will actually draw, not
        # just the shallow 2-generation case above.
        labels = self._full_labels(15)
        svg = site._render_pedigree_svg(labels, ancestor_generations=3)
        self.assertEqual(svg.count('ped-link-couple'), 7)
        # Every bracket must have exactly one matching stub (a bracket with
        # no stub, or a stub with no bracket, would mean the couple's own
        # child never actually connects to the pairing it belongs to).
        # The stub is the only OTHER 'ped-link'-classed path with a plain
        # 'M... H...' two-point shape (no V segment) - count those and
        # confirm it matches the bracket count.
        stubs = re.findall(r'<path class="ped-link" d="M\d+,\d+ H\d+"/>', svg)
        self.assertEqual(len(stubs), 7)

    def test_lone_known_parent_keeps_the_plain_elbow_no_bracket_asserted(self):
        # Only Father is known; Mother's slot (3) is still a faint 'Unknown'
        # placeholder with a real child (the subject) - the pedigree draws
        # it, but there is no marriage to bracket since only one half of the
        # pair is actually on the chart. Same for Father's own parents
        # (slots 4/5), both fully unresearched.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)
        self.assertNotIn('ped-link-couple', svg)
        # The old-style plain elbow to Father (real) and to Mother's slot
        # (Unknown) both still draw, unchanged.
        self.assertIn('<path class="ped-link" d="M184,147 H204 V75 H224"/>', svg)
        self.assertIn('<path class="ped-link" d="M184,147 H204 V219 H224"/>', svg)

    def test_redacted_parent_beside_a_known_parent_never_gets_a_bracket(self):
        # Adversarial self-review: a redacted (living/restricted) ancestor
        # already renders as an ordinary 'Unknown' placeholder, never its
        # real name (`_chart_entry` blanks the name, which makes its slot's
        # `kind` 'empty' - the exact same code path an unresearched slot
        # takes). A bracket drawn beside that blank card would still visibly
        # assert "this real ancestor is married to whoever is behind this
        # card" even with the name withheld - so this must fall through to
        # the plain single-parent elbow, the same as any other slot with
        # only one known occupant, never a couple bracket. `parents_married`
        # is set here on purpose (the archive DOES hold real marriage
        # evidence for this pair) to prove redaction wins even over real
        # evidence - the l_kind/r_kind gate must short-circuit before the
        # evidence check ever gets a say.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {},
                'parents_married': True},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': '', 'url': None, 'redacted': True, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels)
        self.assertNotIn('ped-link-couple', svg)
        self.assertIn('Father', svg)
        # 3 Unknowns: slot 3 itself (redacted -> blanked to 'empty', its own
        # children never placed since it is not a real drawn person) plus
        # Father's own two unresearched parent slots (4/5).
        self.assertEqual(svg.count('ped-empty'), 3)

    def test_two_unresearched_parent_slots_never_get_a_bracket(self):
        # A subject with NO known parents at all: both ancestor slots are
        # 'Unknown' placeholders - no couple to assert either.
        labels = {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}}
        svg = site._render_pedigree_svg(labels)
        self.assertNotIn('ped-link-couple', svg)
        self.assertEqual(svg.count('ped-empty'), 2)

    def test_workbench_hypothesis_parent_placement_alone_is_not_marriage_evidence(self):
        # Adversarial self-review question this guards against: does gating
        # on marriage evidence still hold once a parent SLOT itself is only
        # a workbench hypothesis placement (the add-family flow's whole
        # output, `_hypothesis_parent_ids` - a claim about who the parents
        # ARE, not about whether they married)? Before this fix, PR #187's
        # own test for this shape had NO `parents_married` evidence in its
        # fixture at all and still expected a (dashed) bracket - i.e. it was
        # inadvertently proving "placement hypothesis alone draws a bracket",
        # exactly the under-evidenced shape this whole follow-up closes. A
        # hypothesis-placed parent pair with zero marriage evidence must get
        # the plain elbows, same as any other unevidenced pair.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}, 'hypothesis': True},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels, workbench=True)
        self.assertNotIn('ped-link-couple', svg)
        self.assertIn('<path class="ped-link" d="M184,147 H204 V75 H224"/>', svg)
        self.assertIn('<path class="ped-link" d="M184,147 H204 V219 H224"/>', svg)

    def test_workbench_hypothesis_marriage_tie_dashes_the_whole_pairing(self):
        # The other half of the same adversarial question: a workbench-only
        # unsourced *marriage* tie (`_ancestor_couple_evidence` finding a
        # frontmatter `relationships: type: spouse, status: hypothesis` on
        # either parent's own record, with no accepted claim behind it) is
        # real - if weak - evidence, and must still draw the bracket, dashed
        # with ped-link-later's own "lower confidence reads as dashed"
        # vocabulary across both the bracket AND its stub - mirroring how a
        # later marriage's dashing already covers its bracket and its
        # children stubs together, not the bracket alone. Neither parent
        # slot here is itself a hypothesis placement - this isolates the
        # marriage-evidence dashing from the placement-hypothesis dashing
        # the test above already covers separately.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {},
                'parents_married': 'hypothesis'},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels, workbench=True)
        self.assertIn(
            '<path class="ped-link ped-link-hypothesis ped-link-couple" d="M224,75 H204 V219 H224"/>', svg)
        self.assertIn('<path class="ped-link ped-link-hypothesis" d="M204,147 H184"/>', svg)

    def test_hypothesis_parent_placement_dashes_even_a_confirmed_marriage(self):
        # A hypothesis-placed parent pair (the CHILD-parent tie is unsourced)
        # whose marriage to each other is otherwise fully confirmed
        # elsewhere in the archive - real, if unusual: the couple is
        # well-documented, but placing THEM as this particular child's
        # parents is still just a guess. The whole pairing's placement in
        # THIS spot on the chart is unconfirmed, so it must still dash, same
        # as the pure marriage-hypothesis case above - confirmed marriage
        # evidence does not override an unconfirmed placement.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {},
                'parents_married': True},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}, 'hypothesis': True},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels, workbench=True)
        self.assertIn(
            '<path class="ped-link ped-link-hypothesis ped-link-couple" d="M224,75 H204 V219 H224"/>', svg)
        self.assertIn('<path class="ped-link ped-link-hypothesis" d="M204,147 H184"/>', svg)

    def test_deep_fully_known_tree_has_no_new_link_collisions(self):
        # Adversarial self-review: the bracket+stub restructuring must not
        # reintroduce a #120-shaped collinear overlap at the DEFAULT home
        # pedigree depth (5) once every generation is actually drawing
        # brackets, not just the shallow 2-generation case the pinned tests
        # above check by hand. Reuses `_ped_link_row_collisions` (built for
        # #120's family-wing collisions) against a fully-populated depth-5
        # ancestor grid - the densest case this renderer can produce.
        max_slot = (1 << 6) - 1   # depth 5: slots 1..63
        labels = self._full_labels(max_slot)
        svg = site._render_pedigree_svg(labels, ancestor_generations=5)
        self.assertEqual(svg.count('ped-link-couple'), (1 << 5) - 1)   # 31 internal slots
        self.assertEqual(_ped_link_row_collisions(svg), [])

    def test_four_and_six_generation_depths_also_bracket_every_internal_slot(self):
        # The adversarial question this guards against: does the bracket
        # mechanism only happen to work at the default depth (5), or does
        # it generalize the same way `row_index` itself was proven to at
        # 3/4/5 generations? A fully-known tree at each depth must produce
        # exactly one bracket per internal slot (2**D - 1) and zero
        # collisions, for a depth both above and below the default.
        for depth in (4, 6):
            with self.subTest(depth=depth):
                max_slot = (1 << (depth + 1)) - 1
                labels = self._full_labels(max_slot)
                svg = site._render_pedigree_svg(labels, ancestor_generations=depth)
                self.assertEqual(svg.count('ped-link-couple'), (1 << depth) - 1)
                self.assertEqual(_ped_link_row_collisions(svg), [])


class AncestorCoupleMarriageEvidenceTests(_Base):
    """DB-level proof that `_build_ahnentafel`'s `_ancestor_couple_evidence`
    correctly wires real marriage evidence - the SAME `relationships`
    (`rel='spouse'`) table `_build_family_wings` already reads for the hub's
    own bracket - into the ancestor-generation bracket's `parents_married`
    gate, end to end through a real (synthetic) index and an actual
    render of the home person's family chart on charts.html (the person page
    draws no chart since #612). `AncestorCoupleBracketTests` above pins the pure
    `_render_pedigree_svg` geometry from hand-built label dicts; these prove
    the DB → `_build_ahnentafel` → labels wiring that fills that key in for
    a real archive, including the negated-claim case those pure tests
    cannot express (negated and never-researched are indistinguishable
    INPUTS to the renderer by design - see that class's own comment)."""

    def _seed_co_parents(self):
        self._seed_person('p-aaaaaaaaaa', 'Subject Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Father Hartley', surname='Hartley', sex='M')
        self._seed_person('p-cccccccccc', 'Mother Hartley', surname='Hartley', sex='F')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'child', 'p-aaaaaaaaaa')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-aaaaaaaaaa\n', encoding='utf-8')

    def _pedigree(self) -> str:
        """The home person's family chart, cut out of charts.html. With a
        marriage on file this chart does draw the bracket
        (HomePedigreeTests.test_home_page_shows_a_couple_bracket_for_the_hub_own_parents),
        so its absence below means something."""
        m = re.search(r'<section id="pedigree".*?</section>',
                      self._read('charts.html'), re.S)
        self.assertIsNotNone(m, 'no family chart on charts.html')
        return m.group(0)

    def test_two_known_co_parents_with_no_marriage_relationship_get_no_bracket(self):
        # The most common real-world case this bug affects (P1, post-merge
        # Codex review of #187): the archive knows both of the subject's
        # parents, but holds NO marriage relationship between them at all -
        # never researched, or a real unmarried couple. Before this fix,
        # both being known was already enough to draw the bracket.
        self._seed_co_parents()
        self._run(linked=True)
        ped = self._pedigree()
        self.assertIn('Father Hartley', ped)
        self.assertIn('Mother Hartley', ped)
        self.assertNotIn('ped-link-couple', ped)

    def test_accepted_negated_marriage_claim_gets_no_bracket(self):
        # An accepted claim recording that Father and Mother did NOT marry
        # (SPEC §8.6, `negated: true`) must read back exactly like "never
        # researched" above, never like a marriage. `index.py`'s
        # relationship derivation never creates a `relationships` row for a
        # negated claim in the first place (`WHERE ... AND
        # COALESCE(c.negated, 0) = 0`), so this claim is seeded here for
        # documentation and regression coverage - if a future change made
        # `_ancestor_couple_evidence` read the `claims` table directly
        # instead of `relationships`, forgetting to filter `negated` would
        # only be caught by a test that actually seeds one, not by the
        # "no relationship row at all" test above.
        self._seed_co_parents()
        self._seed_source('s-1111111111', 'Family Bible - marriage inquiry',
                          people=('p-bbbbbbbbbb', 'p-cccccccccc'))
        self._seed_claim('c-1111111111', 's-1111111111', 'marriage', 'Not married',
                         status='accepted', negated=1,
                         persons=('p-bbbbbbbbbb', 'p-cccccccccc'),
                         roles={'p-bbbbbbbbbb': 'spouse', 'p-cccccccccc': 'spouse'})
        self._run(linked=True)
        ped = self._pedigree()
        self.assertIn('Father Hartley', ped)
        self.assertIn('Mother Hartley', ped)
        self.assertNotIn('ped-link-couple', ped)


class PedLinkCoupleStyleTests(unittest.TestCase):
    """#115 reopened again (P2, post-merge Codex review of #187): the first
    cut of `.ped-link-couple` (PR #187) carried no rule of its own - a
    correctly evidence-backed bracket rendered pixel-identical to no bracket
    at all, because the class it carried was purely cosmetic marker with no
    stylesheet rule behind it. A class-name-only assertion ("ped-link-couple
    appears in the markup") would have passed against that no-op stylesheet
    just as easily - Codex's own critique - so these read the stylesheet
    itself and require an actual property that differs from the plain
    `.ped-link` baseline, following `FanChartStyleTests`' established
    stylesheet-assertion pattern."""

    def test_ped_link_couple_has_its_own_distinguishing_rule(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        base = re.search(r'^\.ped-link\s*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(base, '.ped-link rule not found in design/styles.css')
        couple = re.search(r'^\.ped-link-couple\s*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(couple, '.ped-link-couple rule not found in design/styles.css')
        self.assertTrue(couple.group(1).strip(), '.ped-link-couple rule is empty - a no-op')
        base_props = dict(re.findall(r'([\w-]+)\s*:\s*([^;]+);', base.group(1)))
        couple_props = dict(re.findall(r'([\w-]+)\s*:\s*([^;]+);', couple.group(1)))
        self.assertTrue(
            any(couple_props.get(k, '').strip() != v.strip() for k, v in base_props.items())
            or any(k not in base_props for k in couple_props),
            '.ped-link-couple has no computed property that actually differs from .ped-link - '
            'a reader could not tell a marriage bracket apart from a plain elbow.')


class PedigreeAxisLabelCenteringTests(unittest.TestCase):
    """#152 review fix (minor, cosmetic): the axis-label caption used to sit
    at `col_x(1)` - the left edge of just the FIRST ancestor generation's
    column - regardless of how many were actually drawn. Fine by coincidence
    at the person-page chart's fixed 2 generations; visibly off at the home
    page's deeper default, where it labeled only the nearest column instead
    of the whole ancestor block beneath it. `_full_labels`/`_positions` are
    copied from `PedigreeGeometryGuardTests` rather than shared by
    inheritance, so this class's own tests don't also re-run that class's."""

    def _full_labels(self, max_slot: int) -> dict:
        return {n: {'name': f'A{n}', 'url': None, 'redacted': False, 'dates': {}}
                for n in range(1, max_slot + 1)}

    def _positions(self, svg: str) -> dict[str, tuple[int, float]]:
        out = {}
        for x, y, w, h, inner in re.findall(
                r'<foreignObject x="(-?\d+)" y="(-?\d+)" width="(\d+)" height="(\d+)">(.*?)</foreignObject>',
                svg, re.S):
            m = re.search(r'ped-name[^>]*>([^<]*)<', inner)
            if m and m.group(1):
                out[m.group(1)] = (int(x), int(y) + int(h) / 2)
        return out

    def test_axis_label_centered_across_all_drawn_ancestor_columns(self):
        labels = self._full_labels(15)   # 3 fully-known ancestor generations
        svg = site._render_pedigree_svg(labels, ancestor_generations=3, axis_label='ancestors →')
        label_m = re.search(r'<text class="ped-axis-label" x="(-?\d+)"', svg)
        self.assertIsNotNone(label_m)
        label_x = int(label_m.group(1))
        positions = self._positions(svg)
        col1_left = positions['A2'][0]        # any slot-2 card sits at col_x(1)
        last_col_left = positions['A8'][0]    # a slot-8 card sits at col_x(3), the deepest column
        last_col_right = last_col_left + 176  # CW
        self.assertEqual(label_x, round((col1_left + last_col_right) / 2))
        # The specific defect this guards against: no longer pinned to
        # column 1's own left edge once more than one column is drawn.
        self.assertNotEqual(label_x, col1_left)

    def test_axis_label_still_centers_on_the_single_column_at_two_generations(self):
        # The formula must collapse correctly to "center of the one column"
        # when only one ancestor generation is drawn (the person-page
        # chart's own shape) - not just look right at deeper depths.
        labels = {
            1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}},
            2: {'name': 'Father', 'url': None, 'redacted': False, 'dates': {}},
            3: {'name': 'Mother', 'url': None, 'redacted': False, 'dates': {}},
        }
        svg = site._render_pedigree_svg(labels, ancestor_generations=1, axis_label='ancestors →')
        label_m = re.search(r'<text class="ped-axis-label" x="(-?\d+)"', svg)
        self.assertIsNotNone(label_m)
        positions = self._positions(svg)
        col1_left = positions['Father'][0]
        self.assertEqual(int(label_m.group(1)), round(col1_left + 176 / 2))


class HomePedigreeTests(_Base):
    """#115: the home page's marriage-aware ancestor pedigree - seeding
    (site.home_person, falling back to root_person), configurable depth
    (site.home_pedigree_generations), siblings on the hub row, branch
    coloring, the orientation caption/axis label, the pan/zoom enhancement
    script, and the redaction-safe hub fallback for a living seed."""

    def _seed_linear_ancestors(self, seed_pid: str, generations: int) -> list[str]:
        """Seed a single father-slot ancestor chain above `seed_pid`:
        gen1 is seed_pid's own parent, gen2 is gen1's parent, and so on.
        Every seeded person is 'M' (site._seed_person's fixed default), so
        each always fills the father slot (2N) - a clean single line with no
        branching, easy to reason about depth against. Returns the pids in
        depth order (index 0 = gen1)."""
        pids = []
        prev = seed_pid
        for g in range(1, generations + 1):
            pid = f'p-anc{g}' + '0' * (10 - len(f'anc{g}'))
            self._seed_person(pid, f'Ancestor Gen{g}', surname=f'Gen{g}')
            self._seed_rel(prev, 'parent', pid)
            self._seed_rel(pid, 'child', prev)
            pids.append(pid)
            prev = pid
        return pids

    def _seed_home(self, *, home_person: str | None = None, extra_yaml: str = '') -> None:
        home_line = f'  home_person: {home_person}\n' if home_person else ''
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: P-aaaaaaaaaa\nsite:\n{home_line}{extra_yaml}',
            encoding='utf-8')

    def _pedigree_section(self, page: str) -> str:
        """The home pedigree's own markup, cut out of the full page - the
        surname index below it legitimately lists every curated person
        regardless of how deep the chart itself drew, so a check like 'this
        generation is absent' means 'absent from the CHART', not 'absent
        anywhere on the page' (which the site-wide People index would give a
        false positive/negative on)."""
        m = re.search(r'<section id="pedigree".*?</section>', page, re.S)
        self.assertIsNotNone(m, 'no home pedigree section found on the page')
        return m.group(0)

    def test_default_depth_is_five_generations(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_linear_ancestors('p-aaaaaaaaaa', 6)
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('Ancestor Gen5', ped)       # 5 generations back: drawn
        self.assertNotIn('Ancestor Gen6', ped)     # a 6th generation: never queried, absent

    def test_configured_generations_respected(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_linear_ancestors('p-aaaaaaaaaa', 5)
        self._seed_home(extra_yaml='  home_pedigree_generations: 3\n')
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('Ancestor Gen3', ped)
        self.assertNotIn('Ancestor Gen4', ped)

    def test_generations_above_maximum_are_clamped_with_a_warning(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home(extra_yaml='  home_pedigree_generations: 50\n')
        res = self._run(linked=True)
        self.assertTrue(any('home_pedigree_generations' in m and 'maximum' in m
                            for m in res['messages']))

    def test_non_numeric_generations_warns_and_uses_default(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home(extra_yaml='  home_pedigree_generations: not-a-number\n')
        res = self._run(linked=True)
        self.assertTrue(any('home_pedigree_generations' in m and 'whole number' in m
                            for m in res['messages']))

    def test_fractional_generations_warns_and_uses_default(self):
        # #152 review fix (P2): `int(3.9)` truncates to 3 with no error -
        # `int()` succeeding is not the same as "this was genuinely a whole
        # number." A fractional YAML value must be rejected the same way a
        # non-numeric string already is, not silently narrowed to a
        # shallower chart than configured with no warning at all.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_linear_ancestors('p-aaaaaaaaaa', 6)
        self._seed_home(extra_yaml='  home_pedigree_generations: 3.9\n')
        res = self._run(linked=True)
        self.assertTrue(any('home_pedigree_generations' in m and 'whole number' in m
                            for m in res['messages']))
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('Ancestor Gen5', ped)      # the documented default (5) - not int(3.9)=3
        self.assertNotIn('Ancestor Gen6', ped)

    def test_integral_float_generations_is_accepted(self):
        # #152 follow-up review fix (P2, finding 6): PyYAML parses a hand-
        # edited `home_pedigree_generations: 3.0` as a Python `float`, not an
        # `int` - a harmless slip, and mathematically a genuine whole number.
        # The fractional-rejection fix above must not catch this case too:
        # `3.0` should be honored as depth 3 (not silently overridden to the
        # default of 5), and with no "not a whole number" warning, since
        # nothing was actually wrong with what the human wrote.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_linear_ancestors('p-aaaaaaaaaa', 5)
        self._seed_home(extra_yaml='  home_pedigree_generations: 3.0\n')
        res = self._run(linked=True)
        self.assertFalse(any('home_pedigree_generations' in m for m in res['messages']))
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('Ancestor Gen3', ped)       # the REQUESTED depth (3) - not the default (5)
        self.assertNotIn('Ancestor Gen4', ped)

    def test_boolean_generations_warns_and_uses_default(self):
        # Same bug, different door: `bool` is an `int` subclass in Python, so
        # `int(True) == 1` used to be silently accepted as a valid depth.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home(extra_yaml='  home_pedigree_generations: true\n')
        res = self._run(linked=True)
        self.assertTrue(any('home_pedigree_generations' in m and 'whole number' in m
                            for m in res['messages']))

    def test_seeds_on_home_person_not_root_person(self):
        self._seed_person('p-aaaaaaaaaa', 'Root Person')
        self._seed_person('p-bbbbbbbbbb', 'Home Person')
        self._seed_home(home_person='P-bbbbbbbbbb')
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('Home Person', ped)
        self.assertNotIn('Root Person', ped)

    def test_falls_back_to_root_person_when_home_person_unset(self):
        self._seed_person('p-aaaaaaaaaa', 'Root Person')
        self._seed_home()
        self._run(linked=True)
        self.assertIn('Root Person', self._read('charts.html'))

    def test_misconfigured_home_person_falls_back_to_root_person_with_warning(self):
        self._seed_person('p-aaaaaaaaaa', 'Root Person')
        self._seed_home(home_person='P-zzzzzzzzzz')   # not in the index
        res = self._run(linked=True)
        self.assertTrue(any('site.home_person' in m and 'not in' in m for m in res['messages']))
        self.assertIn('Root Person', self._read('charts.html'))

    def test_misconfigured_root_person_does_not_warn_when_home_person_saves_the_page(self):
        # A broken root_person behind a WORKING home_person never actually
        # costs the reader anything - the pedigree still builds from
        # home_person - so warning "the home pedigree was skipped" here
        # would name the wrong cause for a page that built just fine.
        self._seed_person('p-bbbbbbbbbb', 'Home Person')
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-zzzzzzzzzz\nsite:\n  home_person: P-bbbbbbbbbb\n',
            encoding='utf-8')
        res = self._run(linked=True)
        self.assertFalse(any('root_person' in m and 'not in the index' in m for m in res['messages']))
        self.assertIn('Home Person', self._read('charts.html'))

    def test_siblings_shown_and_a_living_sibling_dropped(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Shared Parent')
        self._seed_person('p-cccccccccc', 'Deceased Sibling')
        self._seed_person('p-dddddddddd', 'Living Sibling', living='true')
        for kid in ('p-aaaaaaaaaa', 'p-cccccccccc', 'p-dddddddddd'):
            self._seed_rel('p-bbbbbbbbbb', 'child', kid)
            self._seed_rel(kid, 'parent', 'p-bbbbbbbbbb')
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        ped = self._pedigree_section(home)
        self.assertIn('Deceased Sibling', ped)
        self.assertNotIn('Living Sibling', home)   # nowhere on the page at all - never gets a page
        self.assertIn('ped-link-sibling', ped)

    def test_full_sibling_included_via_a_later_shared_parents_public_tie(self):
        # #152 review fix (minor, completeness): `_hub_siblings` used to mark
        # a candidate 'seen' the moment it was first reached, even when that
        # first-visited parent's tie failed the public-claim gate - so a full
        # sibling (sharing BOTH of the hub's parents) whose tie to the FIRST
        # shared parent (sorted by id) was non-public got silently excluded,
        # even though their tie to the SECOND shared parent was perfectly
        # public. A candidate must now be gated on its BEST tie, not its
        # first-visited one.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-1111111111', 'Parent A')   # sorts before Parent B
        self._seed_person('p-2222222222', 'Parent B')
        self._seed_person('p-cccccccccc', 'Full Sibling')
        for parent in ('p-1111111111', 'p-2222222222'):
            for kid in ('p-aaaaaaaaaa', 'p-cccccccccc'):
                self._seed_rel(parent, 'child', kid)
                self._seed_rel(kid, 'parent', parent)
        # Full Sibling's tie to Parent A (visited FIRST) is backed only by a
        # claim from a hard-restricted source - not public.
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1,
                          people=('p-1111111111', 'p-cccccccccc'))
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship',
                         'Full Sibling is the child of Parent A', status='accepted',
                         persons=('p-1111111111', 'p-cccccccccc'),
                         roles={'p-1111111111': 'parent', 'p-cccccccccc': 'child'})
        # Full Sibling's tie to Parent B carries no claim at all - a bare
        # relationships-table row, which _has_public_claim treats as public
        # (no claims to withhold behind).
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        self.assertIn('Full Sibling', self._pedigree_section(home))

    def test_restricted_hub_parent_tie_contributes_no_sibling_candidates(self):
        # #152 review fix (P1, privacy-adjacent): `_hub_siblings` used to
        # check ONLY the CANDIDATE's own tie to a shared parent
        # (`_has_public_claim(parent, candidate)`), never the HUB's OWN tie
        # to that same parent. So a parent the hub is tied to ONLY through a
        # restricted/sealed claim still contributed sibling candidates - via
        # those candidates' own PUBLIC ties to that same parent - which
        # tells a reader "the hub is tied to this parent" just as surely as
        # printing the parent's name on the hub's own card would, defeating
        # the whole point of restricting the hub's own tie. A parent the hub
        # is not itself publicly tied to must now contribute NO candidates
        # at all, regardless of how public a candidate's own tie to that
        # parent is.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Shared Parent')
        self._seed_person('p-cccccccccc', 'Other Child')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa', claim_id='c-1111111111')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'parent', 'p-bbbbbbbbbb')
        # The HUB's own tie to Shared Parent is backed only by a claim from
        # a hard-restricted source - not public. The relationships row above
        # carries this SAME claim_id (rather than the generic placeholder
        # `_seed_rel` otherwise defaults to) so the edge-specific check
        # (`_has_public_tie`, the #152-round P1 fix) can actually see
        # which claim backs it - the same way `fha index` always ties a
        # derived relationships row to the real claim that produced it.
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1,
                          people=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'))
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship',
                         'Hub is the child of Shared Parent', status='accepted',
                         persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'parent', 'p-aaaaaaaaaa': 'child'})
        # Other Child's own tie to Shared Parent carries no claim at all - a
        # bare relationships-table row, publicly tied per `_has_public_claim`.
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        # Other Child is an ordinary curated person and legitimately appears
        # in the home page's surname A-Z index regardless - the assertion
        # must be scoped to the pedigree chart itself, not the whole page.
        self.assertNotIn('Other Child', self._pedigree_section(home))

    def test_unrelated_public_claim_does_not_fake_a_public_parent_tie(self):
        # Codex review (P1, PR #152 round): `_has_public_claim(p, pid)` asks
        # "is there ANY publishable claim connecting these two people, about
        # anything" - a completely UNRELATED public claim (a shared census
        # entry, here) satisfies that even though the parent-child tie
        # itself is backed only by a restricted claim, letting the hub's
        # sibling-candidate gate wrongly treat the hub as publicly tied to
        # this parent. `_has_public_tie` asks the narrower, correct
        # question - is the parent-child RELATIONSHIP itself public - so it
        # must not be fooled by the census claim's mere presence.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Shared Parent')
        self._seed_person('p-cccccccccc', 'Other Child')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa', claim_id='c-1111111111')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'parent', 'p-bbbbbbbbbb')
        # The parent-child claim itself is restricted...
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1,
                          people=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'))
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship',
                         'Hub is the child of Shared Parent', status='accepted',
                         persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'parent', 'p-aaaaaaaaaa': 'child'})
        # ...but a completely unrelated, perfectly public census claim ALSO
        # names both people (as household members, not as parent/child) -
        # the exact shape a pair-wide "any claim at all" check cannot tell
        # apart from genuine evidence of the parent-child tie itself.
        self._seed_source('s-2222222222', 'Public Census')
        self._seed_claim('c-2222222222', 's-2222222222', 'census',
                         'Shared Parent and Hub Person both listed in the 1900 census',
                         status='accepted', persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'))
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        self.assertNotIn('Other Child', self._pedigree_section(home))

    def test_branch_coloring_on_the_home_family_chart(self):
        # #115: the home person's family chart on charts.html colours each
        # branch (the `home=True`/`branch_color=True` pair
        # `_build_home_pedigree` passes).
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Father Person')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=True)
        self.assertIn('ped-branch-1', self._pedigree_section(self._read('charts.html')))

    def test_home_page_shows_a_couple_bracket_for_the_hub_own_parents(self):
        # #115 REOPENED: the whole point of replacing the old descendant fan
        # was showing marriages the fan could never show at all - a married-
        # in ancestor who is not themself a blood descendant of the apex
        # never appeared. Confirm the fix reaches the actual generated home
        # page (AncestorCoupleBracketTests already pins the exact geometry
        # in isolation) - the hub's own two parents are both known, public,
        # AND (post-merge Codex review of #187, P1) actually recorded as
        # married to each other - a real `spouse` relationship, the same
        # evidence `_build_family_wings`'s own spouse bracket already
        # requires one column over - so the built page must carry a
        # shared-vertex bracket (`ped-link-couple`).
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Father Person', sex='M')
        self._seed_person('p-cccccccccc', 'Mother Person', sex='F')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-bbbbbbbbbb', 'spouse', 'p-cccccccccc')
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('ped-link-couple', ped)
        self.assertIn('Father Person', ped)
        self.assertIn('Mother Person', ped)

    def test_home_page_withholds_the_bracket_with_no_marriage_evidence(self):
        # The other half of the same fix: the hub's own two parents being
        # known co-parents is NOT, by itself, evidence they married each
        # other - the shape #115's reopening review actually found (a real
        # unmarried couple, or simply never researched). Identical fixture to
        # the test above MINUS the `spouse` relationship - the home page,
        # this archive's highest-traffic page, must not visually assert a
        # marriage the archive does not actually record.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Father Person', sex='M')
        self._seed_person('p-cccccccccc', 'Mother Person', sex='F')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertNotIn('ped-link-couple', ped)
        self.assertIn('Father Person', ped)
        self.assertIn('Mother Person', ped)

    def test_ahnentafel_excludes_non_genetic_parent(self):
        # #152 review fix (P2, SPEC §12.2): a parent-child edge whose backing
        # claim carries an explicit non-genetic `subtype` (adoptive/step/
        # foster/guardian/...) must never occupy an Ahnentafel slot - doing
        # so falsely presents a social/legal parent, and their whole
        # ancestor line behind them, as ordinary biological ancestry. The
        # excluded slot reads as an ordinary unresearched 'Unknown', not a
        # labelled non-genetic card (matches the review's own "filtering out
        # is simpler and safer" steer).
        self._seed_person('p-aaaaaaaaaa', 'Hub Person', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Adoptive Parent', sex='F')
        self._seed_person('p-cccccccccc', 'Bio Parent', sex='M')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-cccccccccc')
        self._seed_rel('p-cccccccccc', 'child', 'p-aaaaaaaaaa')
        self._seed_source('s-1111111111', 'Adoption Record',
                          people=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship',
                         'Hub was adopted by Adoptive Parent', status='accepted',
                         subtype='adoptive', persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'parent', 'p-aaaaaaaaaa': 'child'})
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertNotIn('Adoptive Parent', ped)
        self.assertIn('Bio Parent', ped)

    def test_restricted_genetic_claim_does_not_confirm_ancestry_via_an_unrelated_public_claim(self):
        # Codex review (P1, PR #152 round): a pair can carry BOTH a public
        # NON-genetic claim (adoptive) and a restricted GENETIC (biological)
        # claim. `_has_public_claim(pid, other)` - a pair-wide "does ANY
        # public claim connect these two people, about anything" check - was
        # satisfied by the public adoptive claim alone, and that let the
        # RESTRICTED biological claim's genetic subtype set `entry['genetic']
        # = True` regardless, presenting a genetic ancestry relationship
        # whose only actual evidence is restricted (DNA/by-request) material.
        # Standalone mode with no public genetic evidence must show this
        # slot as an ordinary unresearched gap, the same as the
        # explicitly-non-genetic-subtype case just above - not the parent's
        # name.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Bio Or Adoptive Parent', sex='F')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-1111111111')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-2222222222')
        self._seed_source('s-1111111111', 'Adoption Record',
                          people=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_claim('c-1111111111', 's-1111111111', 'relationship',
                         'Hub was adopted by Bio Or Adoptive Parent', status='accepted',
                         subtype='adoptive', persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'parent', 'p-aaaaaaaaaa': 'child'})
        self._seed_source('s-2222222222', 'DNA Report', restricted='dna',
                          people=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_claim('c-2222222222', 's-2222222222', 'relationship',
                         'DNA confirms Bio Or Adoptive Parent as biological parent',
                         status='accepted', subtype='biological',
                         persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'parent', 'p-aaaaaaaaaa': 'child'})
        self._seed_home()
        self._run(linked=False)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertNotIn('Bio Or Adoptive Parent', ped)

    def test_unknown_sex_parents_get_no_branch_color(self):
        # #152 review fix (P2): when NEITHER parent has a known sex, which
        # one lands in Ahnentafel slot 2 (paternal) vs 3 (maternal) is pure
        # query/iteration order, not evidence - so tinting either slot's
        # line paternal/maternal would assert a fact nobody actually
        # recorded, and the two colors could even swap between builds.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Parent One', sex='unknown')
        self._seed_person('p-cccccccccc', 'Parent Two', sex='unknown')
        for parent in ('p-bbbbbbbbbb', 'p-cccccccccc'):
            self._seed_rel('p-aaaaaaaaaa', 'parent', parent)
            self._seed_rel(parent, 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertNotIn('ped-branch-1', ped)
        self.assertNotIn('ped-branch-2', ped)

    def test_one_known_sex_parent_keeps_branch_color_when_co_parent_is_unknown(self):
        # The companion case: only the DEFAULTED slot loses its color. A
        # parent whose sex genuinely IS on record keeps the branch color its
        # own recorded sex derives - the fix is not "disable all coloring
        # whenever any parent's sex is unknown," only "never color a slot
        # whose OWN placement in slot 2 vs 3 was not actually evidenced."
        self._seed_person('p-aaaaaaaaaa', 'Hub Person', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Known Mother', sex='F')
        self._seed_person('p-cccccccccc', 'Unknown Parent', sex='unknown')
        for parent in ('p-bbbbbbbbbb', 'p-cccccccccc'):
            self._seed_rel('p-aaaaaaaaaa', 'parent', parent)
            self._seed_rel(parent, 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=True)
        ped = self._pedigree_section(self._read('charts.html'))
        self.assertIn('ped-branch-2', ped)     # Known Mother's line - genuinely derived
        self.assertNotIn('ped-branch-1', ped)  # Unknown Parent's line - defaulted, no evidence

    def test_stub_ancestor_links_their_page(self):
        # docs/CUSTOMIZING_SITE.md's click-through promise covers ancestors
        # with a page in this build, and a stub ancestor has one like anyone
        # the build may show, so `_chart_entry` links them.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_person('p-bbbbbbbbbb', 'Stub Ancestor', tier='stub')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        for linked in (True, False):
            self._run(linked=linked)
            ped = self._pedigree_section(self._read('charts.html'))
            self.assertIn('Stub Ancestor', ped)
            self.assertIn('p-bbbbbbbbbb.html', ped)

    def test_axis_label_and_caption_present(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home()
        self._run(linked=True)
        home = self._read('charts.html')
        self.assertIn('ped-axis-label', home)
        self.assertIn("Hub Person&#39;s family, tracing back through the generations", home)

    def test_wrap_static_enhancement_script_included(self):
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home()
        self._run(linked=True)
        home = self._read('charts.html')
        self.assertIn('vendor/fha-tree.js', home)
        self.assertIn('FhaTree.wrapStatic', home)
        self.assertIn('id="fha-pedigree"', home)

    def test_redaction_safe_hub_falls_back_to_closest_eligible_ancestor(self):
        # The configured hub is living; standalone must not open on a card
        # naming them - it substitutes the closest non-living ancestor on
        # their recorded line instead (their own parent here).
        #
        # D16/D20 (2026-11-22, build doc 13-1): this fallback now applies
        # only to a hub NOT known to be an adult - this one has no birth
        # date and no child. A living adult hub stays the hub as a
        # "Private" card (HomeTreePrivateCardTests).
        self._seed_person('p-aaaaaaaaaa', 'Living Owner', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Deceased Parent')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        self.assertIn('Deceased Parent', self._pedigree_section(home))
        self.assertNotIn('Living Owner', home)   # nowhere on the page - never gets a page
        self.assertIn("Deceased Parent&#39;s family", home)

    def test_redaction_safe_hub_skips_a_parent_tie_backed_only_by_a_restricted_source(self):
        # D16 (2026-11-22) keeps this: a tie through a living person may
        # place someone on the tree, but a restricted or by-request tie
        # never does. Alice has no birth date or child, so she is not known
        # to be an adult and the fallback walk still runs.
        # Blocker fix (PR #152): `_apex_ancestor` walked `parent` edges to
        # find a publishable substitute hub but never checked whether the
        # TIE crossed was itself public - unlike every other ancestor walk
        # in this file. A living owner's only recorded parent, tied to them
        # SOLELY by a claim sourced from a hard-restricted source, must not
        # be promoted to be the site's public-facing hub just because the
        # PARENT themselves happens to be deceased and otherwise
        # unrestricted - the restricted source exists precisely to keep that
        # tie off the public site. With no other path to an eligible
        # ancestor, this must fall all the way through to the no-eligible-
        # ancestor blank-hub fallback, exactly as if the parent were not
        # recorded at all.
        self._seed_person('p-aaaaaaaaaa', 'Alice Living', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Bob Restricted Parent')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_source('s-2222222222', 'Restricted Source', restricted=1,
                          people=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_claim('c-2222222222', 's-2222222222', 'relationship',
                         'Bob Restricted Parent is the parent of Alice Living',
                         status='accepted', persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                         roles={'p-aaaaaaaaaa': 'child', 'p-bbbbbbbbbb': 'parent'})
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        # Bob is otherwise an ordinary curated/deceased person, so he still
        # gets his own page and a site-wide People-index entry - that part
        # is correct and unrelated to this bug. What must NOT happen is Bob
        # becoming the PEDIGREE HUB: no card, link, or "Bob's family..."
        # caption inside the pedigree section itself.
        ped = self._pedigree_section(home)
        self.assertNotIn('Bob Restricted Parent', ped)
        self.assertNotIn('persons/p-bbbbbbbbbb.html', ped)
        self.assertNotIn('Alice Living', home)   # nowhere on the page - never gets a page
        self.assertIn('No ancestor eligible to publish was found', home)

    def test_linked_mode_never_substitutes_the_hub(self):
        self._seed_person('p-aaaaaaaaaa', 'Living Owner', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Deceased Parent')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-aaaaaaaaaa')
        self._seed_home()
        self._run(linked=True)
        self.assertIn('Living Owner', self._read('charts.html'))

    def test_no_eligible_ancestor_renders_a_blank_hub_with_a_note(self):
        # The hub is living and has NO recorded parents at all, so the
        # redaction-safe walk finds nobody eligible anywhere on the line -
        # the decided fallback: JUST the hub's own blank card (the hub is
        # still living/redacted), zero ancestor columns, and a plain-language
        # note instead of a chart mostly built of blank cards.
        #
        # Review fix (PR #152): a deceased spouse used to still draw on this
        # blank card - real name, dates, and a working link, bracketed
        # directly onto the living hub's own row - which outs a living
        # person's specific close relative on the site's highest-traffic
        # page. `_build_family_wings` now withholds ALL of the hub's own
        # spouse/child/sibling entries once the hub itself is redacted (same
        # "dropped outright, no placeholder" rule already applied to every
        # OTHER redacted person), so the fallback shows nothing beside the
        # blank card at all.
        #
        # D16/D20 (2026-11-22, build doc 13-1) narrows #152's rule to a hub
        # that is left out: this owner has no birth date and no child, so is
        # not known to be an adult. A living ADULT hub is now a "Private"
        # card with the spouse beside it - see the next test.
        self._seed_person('p-aaaaaaaaaa', 'Living Owner', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Deceased Spouse')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        self.assertNotIn('Living Owner', home)
        # Deceased Spouse is otherwise ordinary/curated, so - like Bob above -
        # they still get their own page and a site-wide People-index entry;
        # what must NOT happen is drawing on the blank hub's own pedigree row.
        self.assertNotIn('Deceased Spouse', self._pedigree_section(home))
        self.assertNotIn('ped-axis-label', home)    # no ancestor columns to caption
        self.assertIn('No ancestor eligible to publish was found', home)
        self.assertIn('cannot be shown here without naming a living person', home)
        self.assertIn('cannot be shown here without naming a living person', home)

    def test_an_adult_living_hub_is_a_private_card_with_the_family_row(self):
        # D16/D20 (2026-11-22, build doc 13-1) replaces #152's "withhold the
        # whole family row" for an adult hub: a private card names nobody,
        # so a dead spouse beside it is shown in full. Same shape as the
        # test above, plus a birth date that makes the owner an adult.
        self._seed_person('p-aaaaaaaaaa', 'Living Owner', living='true')
        self._seed_source('s-3333333333', 'Birth record', source_type='vital')
        self._seed_claim('c-3333333333', 's-3333333333', 'birth', 'Owner was born',
                         date_edtf='1950', persons=('p-aaaaaaaaaa',))
        self._seed_person('p-bbbbbbbbbb', 'Deceased Spouse')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._seed_home()
        self._run(linked=False)
        home = self._read('charts.html')
        ped = self._pedigree_section(home)
        self.assertNotIn('Living Owner', home)
        self.assertIn('ped-self tree-card-private', ped)
        self.assertIn('Deceased Spouse', ped)
        self.assertNotIn('No ancestor eligible to publish was found', home)

    def test_linked_mode_still_shows_the_hub_family_row_with_no_eligible_ancestor(self):
        # The silence rule above is standalone-only: `--linked`/workbench
        # never substitutes or redacts the configured hub in the first
        # place (`_build_home_pedigree`'s own contract), so the same shape -
        # a living hub with no recorded parents - still draws its real
        # spouse/child/sibling row in the local preview.
        self._seed_person('p-aaaaaaaaaa', 'Living Owner', living='true')
        self._seed_person('p-bbbbbbbbbb', 'Deceased Spouse')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._seed_home()
        self._run(linked=True)
        home = self._read('charts.html')
        self.assertIn('Living Owner', home)
        self.assertIn('Deceased Spouse', home)

    def test_workbench_unknown_add_affordance_reaches_the_home_pedigree(self):
        # The existing 'Unknown - add' workbench affordance (missing_parent_of)
        # is threaded through unchanged - a known person with an unresearched
        # parent gets the clickable placeholder on the home pedigree too.
        self._seed_person('p-aaaaaaaaaa', 'Hub Person')
        self._seed_home()
        res = self._run(linked=True, workbench=True)
        self.assertEqual(res['status'], 'ok')
        home = self._read('charts.html')
        self.assertIn('Unknown', home)
        self.assertIn('data-wb-open="tpl-add-family"', home)


def _ped_link_row_collisions(svg):
    """Every genuine collinear overlap between two DIFFERENT `ped-link`
    horizontal segments in a pedigree/family SVG: same y, a real
    (non-zero-length) shared x-range, and the two segments do NOT share a
    common endpoint. A shared endpoint is the correct "one line forks here"
    convention used throughout this chart - an ancestor elbow leaving the
    same card toward two different grandparent slots, a couple bracket's own
    branch-to-trunk stub meeting its own children's spokes at the trunk, and
    so on - not a bug. #120's three reported collisions (subject-alone lane
    vs. the first spouse's bracket departure; the first marriage's branch
    point vs. a subject-alone child; a spouse's own row vs. a subject-alone
    child) were all this OTHER shape: two segments with DIFFERENT origins
    that still ran on top of each other along a real stretch. Used to check
    quantitatively (real coordinates, not eyeballing markup) that no such
    overlap remains."""
    segs = []
    for cls, d in re.findall(r'<path class="([^"]*)" d="([^"]+)"/>', svg):
        if 'ped-link' not in cls:
            continue
        pts = []
        cur = None
        for op, val in re.findall(r'([MHV])(-?\d+(?:,-?\d+)?)', d):
            if op == 'M':
                x, y = map(int, val.split(','))
                cur = (x, y)
            elif op == 'H':
                cur = (int(val), cur[1])
            else:  # 'V'
                cur = (cur[0], int(val))
            pts.append(cur)
        segs.extend(zip(pts, pts[1:]))
    collisions = []
    for i, (a1, b1) in enumerate(segs):
        for a2, b2 in segs[i + 1:]:
            if a1[1] != b1[1] or a2[1] != b2[1] or a1[1] != a2[1]:
                continue                                   # not both horizontal on the same row
            lo1, hi1 = sorted((a1[0], b1[0]))
            lo2, hi2 = sorted((a2[0], b2[0]))
            lo, hi = max(lo1, lo2), min(hi1, hi2)
            if hi - lo <= 0:
                continue                                   # touching at a point (or not at all)
            if a1 in (a2, b2) or b1 in (a2, b2):
                continue                                   # shared endpoint - an intentional fork
            collisions.append(((a1, b1), (a2, b2)))
    return collisions


class SealedParentTieTests(_Base):
    """A parent tie the owner sealed (a restricted record) stays off the
    shared site even when a public census names the parent and child
    together. The census may name them both; only a record about the tie
    itself may draw it, on every family list and chart a person page has."""

    GUS, MAE, PAT, SAM = 'p-cccccccccc', 'p-mmmmmmmmmm', 'p-bbbbbbbbbb', 'p-aaaaaaaaaa'

    def setUp(self):
        super().setUp()
        self._seed_source('s-1111111111', 'Birth register', source_type='vital')
        self._n = 0

    def _person(self, pid, name, *, born, living='false', sex='M'):
        self._seed_person(pid, name, surname=name.split()[-1], living=living, sex=sex)
        self._n += 1
        self._seed_claim(f'c-b{self._n:09d}', 's-1111111111', 'birth', 'born',
                         date_edtf=born, persons=(pid,), roles={pid: 'child'})

    def _sealed_adoption(self, child, parent):
        self._n += 1
        sealed, census = f's-se{self._n:08d}', f's-ce{self._n:08d}'
        self._seed_source(sealed, 'Adoption decree', source_type='vital', restricted=1)
        self._seed_claim(f'c-se{self._n:08d}', sealed, 'relationship', 'adopted',
                         subtype='adoptive', persons=(child, parent),
                         roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=f'c-se{self._n:08d}')
        self._seed_rel(parent, 'child', child, claim_id=f'c-se{self._n:08d}')
        self._seed_source(census, '1900 census', source_type='census')
        self._seed_claim(f'c-ce{self._n:08d}', census, 'residence', 'listed in the household',
                         persons=(parent, child))

    def _family(self, *, sam_living='false'):
        # Gus and Mae are married; Pat is Gus's son on the shared record.
        # Pat's tie to Mae and Sam's tie to Gus are sealed adoptions, and a
        # public census names each pair.
        self._person(self.GUS, 'Gus Hartley', born='1850')
        self._person(self.MAE, 'Mae Hartley', born='1852', sex='F')
        self._person(self.PAT, 'Pat Hartley', born='1875')
        self._person(self.SAM, 'Sam Hartley', born='1880', living=sam_living)
        for a, b in ((self.GUS, self.MAE), (self.MAE, self.GUS)):
            self._seed_rel(a, 'spouse', b)
        self._seed_rel(self.PAT, 'parent', self.GUS)
        self._seed_rel(self.GUS, 'child', self.PAT)
        self._sealed_adoption(self.PAT, self.MAE)
        self._sealed_adoption(self.SAM, self.GUS)

    def _builder(self, linked=False):
        self.conn.commit()
        builder = site._SiteBuilder(self.conn, self.archive_root, {}, self.out_dir, linked=linked)
        builder.prepare()
        return builder

    def test_friends_and_family_and_the_family_strip(self):
        self._family()
        page_dir = self.out_dir / 'persons'
        for linked in (False, True):
            b = self._builder(linked)

            def strip(pid, group):
                # The strip is None when it has nobody to show.
                return str((b._person_family_strip(pid, page_dir) or {}).get(group))

            sealed_shown = [
                self.SAM in ' '.join(map(str, b._person_family_sentences(self.GUS, page_dir))),
                self.SAM in strip(self.GUS, 'children'),
                self.SAM in strip(self.PAT, 'siblings'),
                self.GUS in strip(self.SAM, 'parents'),
            ]
            self.assertEqual(sealed_shown, [linked] * 4, linked)

    def test_the_family_tree_wings(self):
        self._family()
        page_dir = self.out_dir / 'persons'
        for linked in (False, True):
            b = self._builder(linked)
            wings = b._build_family_wings(self.GUS, page_dir)
            self.assertEqual(self.SAM in [c['id'] for c in wings['children']], linked)
            # Pat hangs under Gus alone, never under Gus and Mae as a couple.
            pat, = [c for c in wings['children'] if c['id'] == self.PAT]
            self.assertEqual(pat['co_parents'], [self.MAE] if linked else [])
            tree = str(b._person_family_tree(self.GUS, page_dir))
            self.assertEqual(self.SAM in tree or 'Sam' in tree, linked)

    def test_a_sealed_marriage_draws_no_couple_bracket_on_the_ancestor_chart(self):
        # Pat's birth record names Gus and Mae as his parents; their only
        # marriage record is sealed. The chart seats both parents but does
        # not join them as a married couple.
        self._person(self.GUS, 'Gus Hartley', born='1850')
        self._person(self.MAE, 'Mae Hartley', born='1852', sex='F')
        self._person(self.PAT, 'Pat Hartley', born='1875')
        for par in (self.GUS, self.MAE):
            self._seed_rel(self.PAT, 'parent', par)
            self._seed_rel(par, 'child', self.PAT)
        self._seed_source('s-se00000099', 'Marriage record', source_type='vital', restricted=1)
        self._seed_claim('c-se00000099', 's-se00000099', 'marriage', 'married',
                         persons=(self.GUS, self.MAE),
                         roles={self.GUS: 'spouse', self.MAE: 'spouse'})
        self._seed_rel(self.GUS, 'spouse', self.MAE, claim_id='c-se00000099')
        self._seed_rel(self.MAE, 'spouse', self.GUS, claim_id='c-se00000099')
        for linked in (False, True):
            labels, _ = self._builder(linked)._build_ahnentafel(
                self.PAT, 3, self.out_dir / 'persons')
            self.assertEqual({labels[2].get('name'), labels[3].get('name')},
                             {'Gus Hartley', 'Mae Hartley'})
            self.assertEqual(labels[1].get('parents_married'),
                             'confirmed' if linked else None, linked)

    def test_the_home_tree_does_not_climb_a_sealed_tie(self):
        # Sam is living, so the home tree looks above him for someone it
        # may show. Gus is reached only by the sealed tie.
        self._family(sam_living='true')
        self.assertIsNone(self._builder()._apex_ancestor(self.SAM))
        self.assertEqual(self._builder(linked=True)._apex_ancestor(self.SAM), self.GUS)


class HomeTreePrivateCardTests(_Base):
    """A relative opening the shared site sees the family tree start where
    the archive is centred - usually the owner - with both sides of the
    family behind him, instead of one ancestor's line picked by id. He and
    his living adult relatives show as plain "Private" cards with nothing
    on them; living children are left out entirely (owner decisions D16 and
    D20, 2026-11-22; build doc 13-1).

    The build date is pinned (`site._today`) so the 18-year line is fixed."""

    TODAY = '2026-11-22'

    def setUp(self) -> None:
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._n = 0

    # - fixture helpers -

    def _person(self, pid, name, *, living='false', born=None, sex='M',
                frontmatter_extra='', born_status='accepted'):
        self._seed_person(pid, name, living=living, sex=sex, surname=name.split()[-1],
                          frontmatter_extra=frontmatter_extra)
        if born:
            self._n += 1
            sid = f's-b{self._n:09d}'
            self._seed_source(sid, f'Birth record {self._n}', source_type='vital')
            self._seed_claim(f'c-b{self._n:09d}', sid, 'birth', f'{name} was born',
                             date_edtf=born, persons=(pid,), status=born_status)

    def _parent(self, child, parent):
        self._seed_rel(child, 'parent', parent)
        self._seed_rel(parent, 'child', child)

    def _spouse(self, a, b):
        self._seed_rel(a, 'spouse', b)
        self._seed_rel(b, 'spouse', a)

    def _home(self, root='P-aaaaaaaaaa'):
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: {root}\nsite: {{}}\n', encoding='utf-8')

    def _ped(self, page=None):
        page = page if page is not None else self._read('charts.html')
        m = re.search(r'<section id="pedigree".*?</section>', page, re.S)
        self.assertIsNotNone(m, 'no home pedigree section found on the page')
        return m.group(0)

    def _all_output(self) -> str:
        """Every text file the shared build wrote (HTML, JSON, the search
        index, any script), joined - a scan target for a leaked id, name or
        year. The copied library and stylesheet folders are skipped: they are
        fixed files, never built from the archive, and a minified library is
        full of four-digit numbers."""
        out = []
        for p in sorted(self.out_dir.rglob('*')):
            if {'vendor', 'assets'} & set(p.relative_to(self.out_dir).parts[:1]):
                continue
            if p.is_file() and p.suffix.lower() in {'.html', '.json', '.js', '.txt', '.css', '.xml'}:
                out.append(p.read_text(encoding='utf-8', errors='replace'))
        return '\n'.join(out)

    def _assert_nowhere(self, *needles):
        text = self._all_output()
        for n in needles:
            self.assertNotIn(n, text, f'{n!r} appears in the shared site output')
            self.assertNotIn(n.upper(), text, f'{n.upper()!r} appears in the shared site output')

    def _grandparents(self, father, mother):
        """Four dead grandparents above `father` (slots 4/5) and `mother`
        (slots 6/7)."""
        self._person('p-g4aaaaaaaa', 'Walter Hartley', born='1900')
        self._person('p-g5aaaaaaaa', 'Ruth Hartley', born='1902', sex='F')
        self._person('p-g6aaaaaaaa', 'Frank Cole', born='1901')
        self._person('p-g7aaaaaaaa', 'Ida Cole', born='1903', sex='F')
        self._parent(father, 'p-g4aaaaaaaa')
        self._parent(father, 'p-g5aaaaaaaa')
        self._parent(mother, 'p-g6aaaaaaaa')
        self._parent(mother, 'p-g7aaaaaaaa')

    # - the hub stays the home person -

    def test_living_adult_root_with_two_dead_parents_is_a_private_hub(self):
        # Before: the hub became whichever dead parent had the lower id, so
        # only that parent's line showed. Now both sides show.
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1960-05-01')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1930')
        self._person('p-maaaaaaaaa', 'Ethel Cole', born='1932', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._grandparents('p-faaaaaaaaa', 'p-maaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertEqual(ped.count('tree-card-private'), 1)
        self.assertIn('ped-self tree-card-private', ped)
        for name in ('Calvin Hartley', 'Ethel Cole', 'Walter Hartley', 'Ruth Hartley',
                     'Frank Cole', 'Ida Cole'):
            self.assertIn(name, ped)
        self.assertIn('The family, tracing back through the generations', ped)
        self.assertNotIn('Calvin Hartley&#39;s family', ped)
        self._assert_nowhere('Alex Hartley', 'p-aaaaaaaaaa', '1960')

    def test_living_adult_parents_are_private_cards_with_named_grandparents(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', living='true', born='1950')
        self._person('p-maaaaaaaaa', 'Ethel Cole', living='unknown', born='1952', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._grandparents('p-faaaaaaaaa', 'p-maaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertEqual(ped.count('tree-card-private'), 3)
        self.assertEqual(ped.count('>Private<'), 3)
        for name in ('Walter Hartley', 'Ruth Hartley', 'Frank Cole', 'Ida Cole'):
            self.assertIn(name, ped)
        # A private parent's slot (2 or 3) is not evidence of sex on the
        # page, so neither line is tinted paternal/maternal.
        self.assertNotIn('ped-branch-', ped)
        self._assert_nowhere('Alex Hartley', 'Calvin Hartley', 'Ethel Cole',
                             'p-aaaaaaaaaa', 'p-faaaaaaaaa', 'p-maaaaaaaaa', '1950', '1952', '1980')

    def test_living_parent_with_no_birth_date_but_a_child_is_a_private_card(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', living='true')     # no birth recorded
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-g4aaaaaaaa', 'Walter Hartley', born='1900')
        self._parent('p-faaaaaaaaa', 'p-g4aaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertEqual(ped.count('tree-card-private'), 2)
        self.assertIn('Walter Hartley', ped)
        self._assert_nowhere('Calvin Hartley', 'p-faaaaaaaaa')

    def test_a_private_card_has_no_link_title_dates_or_id(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-saaaaaaaaa', 'Dana Hartley', living='true', born='1981', sex='F')
        self._spouse('p-aaaaaaaaaa', 'p-saaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        cards = re.findall(r'<div [^>]*tree-card-private[^>]*>.*?</div>', ped, re.S)
        self.assertEqual(len(cards), 2)
        for card in cards:
            self.assertEqual(re.sub(r'<div [^>]*>', '', card, count=1),
                             '<span class="ped-name">Private</span></div>')
            self.assertNotIn('title=', card)
            self.assertNotIn('data-', card)
            self.assertNotIn('href', card)
        self._assert_nowhere('Alex Hartley', 'Dana Hartley', 'p-aaaaaaaaaa', 'p-saaaaaaaaa')

    # - who is left out -

    def _adult_root_with_spouse(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-saaaaaaaaa', 'Dana Hartley', born='1979', sex='F')   # dead spouse
        self._spouse('p-aaaaaaaaaa', 'p-saaaaaaaaa')

    def test_a_living_child_under_18_leaves_no_card_and_no_gap(self):
        self._adult_root_with_spouse()
        self._home()
        self._run(linked=False)
        without_child = self._ped()
        shutil.rmtree(self.out_dir)

        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2016-03-01')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._parent('p-kaaaaaaaaa', 'p-saaaaaaaaa')
        self._run(linked=False)
        with_child = self._ped()
        # Byte-identical chart: no card, no slot, no wider children column.
        self.assertEqual(with_child, without_child)
        self.assertIn('Dana Hartley', with_child)
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa', '2016')

    def test_a_living_16_year_old_with_a_child_is_a_private_card(self):
        # Owner decision (D20, read literally, 2026-11-22): a recorded child
        # makes an adult, whatever a recorded birth says. The card names
        # nobody and dates nothing; the dead parents behind it show.
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2010-01-01')
        self._person('p-zaaaaaaaaa', 'Sky Hartley', living='true')
        self._parent('p-zaaaaaaaaa', 'p-kaaaaaaaaa')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950')
        self._person('p-maaaaaaaaa', 'Ethel Cole', born='1952', sex='F')
        self._parent('p-kaaaaaaaaa', 'p-faaaaaaaaa')
        self._parent('p-kaaaaaaaaa', 'p-maaaaaaaaa')
        self._home('p-kaaaaaaaaa')
        self._run(linked=False)
        ped = self._ped()
        self.assertEqual(ped.count('tree-card-private'), 1)     # Robin, the hub
        self.assertIn('Calvin Hartley', ped)
        self.assertIn('Ethel Cole', ped)
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa', '2010',
                             'Sky Hartley', 'p-zaaaaaaaaa')

    def test_a_child_the_owner_kept_private_does_not_make_a_teen_a_private_card(self):
        # Delta review of PR #436: a 16-year-old whose only child is linked
        # by a restricted record, or is a by-request person, drew a "Private"
        # card. A relative who knows their age could read from the card the
        # very tie the owner withheld. Only a child link the site may show
        # counts toward "adult".
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2010-01-01')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._person('p-zaaaaaaaaa', 'Sky Hartley', living='true')
        self._seed_source('s-rr00000001', 'Private letter', source_type='letter', restricted=1)
        self._seed_claim('c-rr00000001', 's-rr00000001', 'relationship', 'Robin is Sky\'s parent',
                         persons=('p-kaaaaaaaaa', 'p-zaaaaaaaaa'))
        self._seed_rel('p-zaaaaaaaaa', 'parent', 'p-kaaaaaaaaa', claim_id='c-rr00000001')
        self._seed_rel('p-kaaaaaaaaa', 'child', 'p-zaaaaaaaaa', claim_id='c-rr00000001')
        # An unrelated public record naming both (a shared address) must
        # not vouch for the private parent-child tie: only the claim behind
        # the child link itself counts.
        self._seed_source('s-pu00000001', 'Town directory', source_type='directory')
        self._seed_claim('c-pu00000001', 's-pu00000001', 'residence', 'Robin and Sky lived in Fairview',
                         persons=('p-kaaaaaaaaa', 'p-zaaaaaaaaa'))
        self._home()
        self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 1)     # the hub only
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa', 'Sky Hartley', 'p-zaaaaaaaaa')

    def test_a_by_request_child_does_not_make_a_teen_a_private_card(self):
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2010-01-01')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._person('p-zaaaaaaaaa', 'Sky Hartley', living='true',
                     frontmatter_extra='restricted: by-request')
        self._parent('p-zaaaaaaaaa', 'p-kaaaaaaaaa')
        self._home()
        self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 1)     # the hub only
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa', 'Sky Hartley', 'p-zaaaaaaaaa')

    def test_an_unreviewed_birth_claim_still_keeps_a_minor_out(self):
        # The age test reads birth claims of any status: a suggested claim
        # saying "born 2015" is enough to leave a child out, though it is
        # never printed.
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2015',
                     born_status='suggested')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._home()
        self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 1)
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa')

    def test_a_mistyped_birth_on_a_living_relative_does_not_stop_the_site(self):
        # Review of PR #436: one impossible date typed into a living child's
        # record ("2010-02-30") stopped the whole shared site from building.
        # The year still says "a child", so the child stays out.
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true')
        self.conn.execute("UPDATE persons SET birth = '2010-02-30' WHERE id = 'p-kaaaaaaaaa'")
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._home()
        result = self._run(linked=False)
        self.assertEqual(result['status'], 'ok', result)
        self.assertEqual(self._ped().count('tree-card-private'), 1)
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa')

    def test_a_birth_too_garbled_to_read_keeps_a_living_relative_out(self):
        # A birth date with no readable year still says "a birth is on
        # file": never read as an adult's.
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true')
        today = datetime.date(2026, 11, 22)
        self.conn.execute("UPDATE persons SET birth = '1950-02-30' WHERE id = 'p-kaaaaaaaaa'")
        self.assertTrue(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        self.conn.execute("UPDATE persons SET birth = '2008-21' WHERE id = 'p-kaaaaaaaaa'")
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        self.conn.execute("UPDATE persons SET birth = 'xx-30' WHERE id = 'p-kaaaaaaaaa'")
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        # A mistyped range is read by its LATEST year: born by 2010 could be 16.
        self.conn.execute("UPDATE persons SET birth = '2005-02-30/2010' WHERE id = 'p-kaaaaaaaaa'")
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        self.conn.execute("UPDATE persons SET birth = '1950-02-30/..' WHERE id = 'p-kaaaaaaaaa'")
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))

    def test_a_recent_baptism_does_not_hide_a_parent_and_her_ancestors(self):
        # Delta review of PR #436: reading a baptism as a birth date made a
        # living mother baptised as an adult convert in 2015 "not an adult",
        # so her card and both her dead parents vanished. Under D20 a
        # recorded child makes an adult; a baptism only bounds the birth from
        # above, so an old one proves an adult and a recent one proves nothing.
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-maaaaaaaaa', 'Ethel Cole', living='true', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._seed_source('s-bp00000001', 'Baptism register', source_type='church')
        self._seed_claim('c-bp00000001', 's-bp00000001', 'baptism', 'Ethel was baptised',
                         date_edtf='2015', persons=('p-maaaaaaaaa',))
        self._person('p-g6aaaaaaaa', 'Frank Cole', born='1901')
        self._person('p-g7aaaaaaaa', 'Ida Cole', born='1903', sex='F')
        self._parent('p-maaaaaaaaa', 'p-g6aaaaaaaa')
        self._parent('p-maaaaaaaaa', 'p-g7aaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertEqual(ped.count('tree-card-private'), 2)     # the hub and Ethel
        self.assertIn('Frank Cole', ped)
        self.assertIn('Ida Cole', ped)
        self._assert_nowhere('Ethel Cole', 'p-maaaaaaaaa')

    def test_a_young_birth_left_on_a_merged_duplicate_still_keeps_a_minor_out(self):
        # Codex on PR #436: `fha confirm merge` leaves the merged record's own
        # `birth:` on that record. A duplicate saying "born 2015", merged into
        # a survivor saying "born 1980", is still a recorded birth of the same
        # person; the youngest decides, so no "Private" card.
        today = datetime.date(2026, 11, 22)
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true')
        self.conn.execute("UPDATE persons SET birth = '1980' WHERE id = 'p-kaaaaaaaaa'")
        self.assertTrue(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        self._person('p-kbaaaaaaaa', 'Robin Hartley', living='true')
        self.conn.execute("UPDATE persons SET birth = '2015', status = 'merged', "
                          "merged_into = 'p-kaaaaaaaaa' WHERE id = 'p-kbaaaaaaaa'")
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))

    def test_a_half_finished_merge_still_keeps_a_minor_off_the_tree(self):
        # Review of PR #436: a record with `merged_into:` but no `status:
        # merged` (a merge left half done by hand, lint W140) keeps its own
        # claims, so its "born 2015" never reached the record it points at,
        # and the tree asked only that record ("born 1980"). Every record on
        # the chain that still holds its own evidence must be an adult.
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2015')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._person('p-kbaaaaaaaa', 'Robin Hartley', living='true', born='1980')
        self.conn.execute("UPDATE persons SET merged_into = 'p-kbaaaaaaaa' "
                          "WHERE id = 'p-kaaaaaaaaa'")
        self._home()
        self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 1)     # the hub only
        self._assert_nowhere('Robin Hartley', 'p-kaaaaaaaaa', 'p-kbaaaaaaaa')

    def test_a_baptism_only_ever_proves_an_adult(self):
        today = datetime.date(2026, 11, 22)
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true')
        self._seed_source('s-bp00000001', 'Baptism register', source_type='church')
        self._seed_claim('c-bp00000001', 's-bp00000001', 'baptism', 'Robin was baptised',
                         date_edtf='2015', persons=('p-kaaaaaaaaa',))
        # A recent baptism and no child: not known to be an adult.
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        # A baptism 18+ years ago: born by then, so an adult, child or not.
        self._seed_claim('c-bp00000002', 's-bp00000001', 'baptism', 'Robin was baptised',
                         date_edtf='1990', persons=('p-kaaaaaaaaa',))
        self.assertTrue(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))
        # A recorded birth still decides over any baptism.
        self._seed_claim('c-bb00000001', 's-bp00000001', 'birth', 'Robin was born',
                         date_edtf='2012', persons=('p-kaaaaaaaaa',))
        self.assertFalse(_lib.is_known_adult(self.conn, 'p-kaaaaaaaaa', today))

    def test_a_living_sibling_with_no_birth_and_no_children_is_left_out(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-baaaaaaaaa', 'Jamie Hartley', living='true')
        self._parent('p-baaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-caaaaaaaaa', 'Lee Hartley', living='true', born='1975')
        self._parent('p-caaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-daaaaaaaaa', 'Pat Hartley', born='1970')     # dead sibling
        self._parent('p-daaaaaaaaa', 'p-faaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Pat Hartley', ped)                       # shown in full
        self.assertEqual(ped.count('ped-sibling'), 2)           # Pat, and Lee as a private card
        self.assertEqual(ped.count('tree-card-private'), 2)     # hub + Lee
        self._assert_nowhere('Jamie Hartley', 'p-baaaaaaaaa', 'Lee Hartley', 'p-caaaaaaaaa')

    def test_a_by_request_parent_is_left_out_and_not_walked_through(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950',
                     frontmatter_extra='restricted: by-request')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-g4aaaaaaaa', 'Walter Hartley', born='1900')
        self._parent('p-faaaaaaaaa', 'p-g4aaaaaaaa')
        self._person('p-maaaaaaaaa', 'Ethel Cole', born='1952', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Ethel Cole', ped)
        self.assertEqual(ped.count('tree-card-private'), 1)     # the hub only
        self.assertNotIn('Calvin Hartley', ped)
        self.assertNotIn('Walter Hartley', ped)                 # not reached through him

    def test_the_fallback_for_a_minor_root_still_climbs_past_a_young_living_parent(self):
        # Delta review of PR #436: the by-request skip must not also stop the
        # search at a living parent who is merely too young to show. A child
        # with a 17-year-old mother and a dead father still opens on the father.
        self._person('p-aaaaaaaaaa', 'Robin Hartley', living='true', born='2025')
        self._person('p-maaaaaaaaa', 'Ethel Cole', living='true', born='2009', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._person('p-g6aaaaaaaa', 'Frank Cole', born='1960')
        self._parent('p-maaaaaaaaa', 'p-g6aaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Frank Cole', ped)
        self._assert_nowhere('Ethel Cole', 'p-maaaaaaaaa', 'Robin Hartley', 'p-aaaaaaaaaa')

    def test_the_fallback_for_a_minor_root_does_not_climb_through_a_by_request_parent(self):
        # Review of PR #436: when the home person is a child (left out), the
        # chart starts at the nearest dead ancestor, and that search climbed
        # through a by-request father to open the page on HIS father. The
        # rule "the walk does not pass through them" holds here too.
        self._person('p-aaaaaaaaaa', 'Robin Hartley', living='true', born='2015')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950',
                     frontmatter_extra='restricted: by-request')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-g4aaaaaaaa', 'Walter Hartley', born='1900')
        self._parent('p-faaaaaaaaa', 'p-g4aaaaaaaa')
        # A living adult mother: the search passes her (her card is
        # private), but not the by-request father.
        self._person('p-maaaaaaaaa', 'Ethel Cole', living='true', born='1980', sex='F')
        self._parent('p-aaaaaaaaaa', 'p-maaaaaaaaa')
        self._person('p-g6aaaaaaaa', 'Frank Cole', born='1901')
        self._parent('p-maaaaaaaaa', 'p-g6aaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertNotIn('Walter Hartley', ped)
        self.assertNotIn('Calvin Hartley', ped)
        self.assertIn('Frank Cole', ped)        # reached through the mother instead

    def test_a_living_minor_root_still_falls_back_to_an_ancestor(self):
        # Not known to be an adult: no hub card of their own, so the chart
        # starts at the closest dead ancestor, as before.
        self._person('p-aaaaaaaaaa', 'Robin Hartley', living='true', born='2015')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Calvin Hartley&#39;s family', ped)
        self.assertNotIn('tree-card-private', ped)
        self._assert_nowhere('Robin Hartley', 'p-aaaaaaaaaa')

    def test_no_private_photo_reaches_the_site(self):
        self._image('photos/zqxface.png')
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980',
                     frontmatter_extra='profile_photo: photos/zqxface.png')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', born='1950')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._home()
        self._run(linked=False)
        self.assertIn('tree-card-private', self._ped())
        self.assertNotIn('<img', self._ped())
        self.assertFalse((self.out_dir / 'media').exists()
                         and any((self.out_dir / 'media').rglob('*.*')))
        self._assert_nowhere('zqxface', 'Alex Hartley', 'p-aaaaaaaaaa')

    def _image(self, rel):
        from PIL import Image
        img = self.archive_root / rel
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (40, 30), (120, 90, 60)).save(img)
        return img

    # - the age line moves with the build date -

    def test_a_child_turning_18_appears_on_the_next_rebuild(self):
        self._adult_root_with_spouse()
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2008-11-23')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._home()
        self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 1)   # 17 today
        shutil.rmtree(self.out_dir)
        with unittest.mock.patch.object(site, '_today', return_value='2026-11-23'):
            self._run(linked=False)
        self.assertEqual(self._ped().count('tree-card-private'), 2)   # 18 today

    # - the workbench and --linked are unchanged -

    def test_linked_build_shows_everyone_and_ignores_the_age_rule(self):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', living='true', born='1950')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-kaaaaaaaaa', 'Robin Hartley', living='true', born='2016')
        self._parent('p-kaaaaaaaaa', 'p-aaaaaaaaaa')
        self._home()
        self._run(linked=True)
        first = self._read('charts.html')
        ped = self._ped(first)
        for name in ('Alex Hartley', 'Calvin Hartley', 'Robin Hartley'):
            self.assertIn(name, ped)
        self.assertNotIn('tree-card-private', first)
        shutil.rmtree(self.out_dir)
        with unittest.mock.patch.object(site, '_today', return_value='2040-01-01'):
            self._run(linked=True)
        # The build date only matters to the shared tree's age rule.
        self.assertEqual(self._ped(self._read('charts.html')), ped)


    # - a sealed tie stays home even when a public record names both -

    def _sealed_adoption(self, child, parent):
        """`child`'s only tie to `parent` is a sealed adoption record, and a
        public census line names them both. The census may name them; it
        must not be what draws the tie."""
        self._n += 1
        sealed = f's-se{self._n:08d}'
        census = f's-ce{self._n:08d}'
        self._seed_source(sealed, 'Adoption decree', source_type='vital', restricted=1)
        self._seed_claim(f'c-se{self._n:08d}', sealed, 'relationship', 'adopted',
                         subtype='adoptive', persons=(child, parent),
                         roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=f'c-se{self._n:08d}')
        self._seed_rel(parent, 'child', child, claim_id=f'c-se{self._n:08d}')
        self._seed_source(census, '1990 census', source_type='census')
        self._seed_claim(f'c-ce{self._n:08d}', census, 'residence', 'listed in the household',
                         persons=(parent, child))

    def _sealed_child_of_the_hub(self, hub_living):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living=hub_living, born='1950')
        self._person('p-daaaaaaaaa', 'Pat Hartley', born='1975')       # a shown child
        self._parent('p-daaaaaaaaa', 'p-aaaaaaaaaa')
        self._person('p-saaaaaaaaa', 'Sam Hartley', born='1980')       # the sealed one
        self._sealed_adoption('p-saaaaaaaaa', 'p-aaaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Pat Hartley', ped)
        self.assertNotIn('Sam Hartley', ped)
        self.assertNotIn('p-saaaaaaaaa', ped)

    def test_a_sealed_child_is_not_in_a_living_parents_family_row(self):
        self._sealed_child_of_the_hub('true')

    def test_a_sealed_child_is_not_in_a_dead_parents_family_row(self):
        self._sealed_child_of_the_hub('false')

    def _sealed_sibling_through(self, parent_living):
        self._person('p-aaaaaaaaaa', 'Alex Hartley', living='true', born='1980')
        self._person('p-faaaaaaaaa', 'Calvin Hartley', living=parent_living, born='1950')
        self._parent('p-aaaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-daaaaaaaaa', 'Pat Hartley', born='1975')       # a shown sibling
        self._parent('p-daaaaaaaaa', 'p-faaaaaaaaa')
        self._person('p-saaaaaaaaa', 'Sam Hartley', born='1978')       # the sealed one
        self._sealed_adoption('p-saaaaaaaaa', 'p-faaaaaaaaa')
        self._home()
        self._run(linked=False)
        ped = self._ped()
        self.assertIn('Pat Hartley', ped)
        self.assertEqual(ped.count('ped-sibling'), 1)
        self.assertNotIn('Sam Hartley', ped)
        self.assertNotIn('p-saaaaaaaaa', ped)

    def test_a_sealed_child_is_not_a_sibling_through_a_living_parent(self):
        self._sealed_sibling_through('true')

    def test_a_sealed_child_is_not_a_sibling_through_a_dead_parent(self):
        self._sealed_sibling_through('false')


class HomeTreeExampleArchiveTests(unittest.TestCase):
    """The example archive seeded on its `root_person`, Alex Bradford
    (`living: unknown`, no birth recorded, no children): not known to be an
    adult, so the chart starts at his dead father, his living mother is a
    private card beside him, and Alex himself is nowhere on the site."""

    def test_example_archive_root_person_path(self):
        import index as index_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'example'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            cfg = root / 'fha.yaml'
            text = cfg.read_text(encoding='utf-8')
            self.assertIn('home_person: p-de957bcda1', text)
            cfg.write_text(text.replace('home_person: p-de957bcda1', '# home_person:'),
                           encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
                with unittest.mock.patch.object(site, '_today', return_value='2026-11-22'):
                    out = Path(tmp) / 'site'
                    res = site.run_site(root, out, linked=False)
            self.assertEqual(res['status'], 'ok', res['messages'])
            page = (out / 'charts.html').read_text(encoding='utf-8')
            ped = re.search(r'<section id="pedigree".*?</section>', page, re.S).group(0)
            self.assertIn('James Robert Bradford&#39;s family', ped)
            self.assertEqual(ped.count('tree-card-private'), 1)     # Carol, his wife
            text = '\n'.join(p.read_text(encoding='utf-8', errors='replace')
                             for p in out.rglob('*')
                             if p.is_file() and p.suffix in {'.html', '.json', '.js'})
            # Neither id anywhere in the shared output, and neither name on
            # the home page. (James's own biography names his wife in prose
            # the owner wrote; that is his text, not the tree's.)
            for needle in ('p-0a1b2c3d4e', 'P-0A1B2C3D4E', 'p-3c4d5e6f7g', 'P-3C4D5E6F7G'):
                self.assertNotIn(needle, text)
            for needle in ('Alex James Bradford', 'Carol Anne Simmons', 'Carol Bradford'):
                self.assertNotIn(needle, page)


class FamilyChartTests(_Base):
    """Win 1 (plan 17): the person-page pedigree grows spouse + children
    columns (children left, subject + spouse(s), parents, grandparents right -
    see private/wireframes/person.html for the illustrative layout). `_seed_rel`
    mirrors index.py's derived edge directions: `child` is written on the
    PARENT's row pointing at the child (`person_id`=parent, `other_id`=child);
    `spouse` is reciprocal but a single direction is enough for a page built
    from that person's own point of view."""


    def test_subject_alone_lane_does_not_collide_with_first_spouse_bracket(self):
        # #120: a blended family - a subject-alone children lane (kids with
        # no drawn co-parent) plus at least one drawn spouse with their own
        # children - used to draw the first spouse's couple bracket leaving
        # the subject's card on the EXACT row the subject-alone lane's own
        # horizontal segment already occupies (the bracket's stagger offset
        # is indexed on the spouse loop alone, and evaluates to zero for
        # spouse index 0). That is a true collinear overlap between two
        # lanes, contradicting the routing code's own comment that "no two
        # lanes share a collinear segment". Both segments leave the subject
        # at the same x (the subject's own column) - they must not also
        # share the same y, or they lie on the same line.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            children=[{'name': 'Alone Kid', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'Spouse Kid', 'co_parents': ['p-bbbbbbbbbb'],
                       'url': None, 'dates': {}}])
        # The subject-alone lane's own leg: a plain "leave the subject, go to
        # the trunk" horizontal with no V/H after it - unlike a couple
        # bracket, which always closes back to the x it left from.
        alone = re.search(r'<path class="ped-link" d="M(\d+),(\d+) H(\d+)"/>', svg)
        self.assertIsNotNone(alone)
        alone_x, alone_y = int(alone.group(1)), int(alone.group(2))
        # The first spouse's couple bracket: leaves the subject, drops to the
        # spouse's row, and returns to the SAME x it left from (backreference
        # \1) - the closed shape that marks a couple bracket in this file's
        # other tests too.
        bracket = re.search(
            r'<path class="ped-link" d="M(\d+),(\d+) H(\d+) V(\d+) H\1"/>', svg)
        self.assertIsNotNone(bracket)
        bracket_x, bracket_y = int(bracket.group(1)), int(bracket.group(2))
        self.assertEqual(alone_x, bracket_x)      # both leave the subject's own column
        self.assertNotEqual(alone_y, bracket_y)   # but not on the same row - no collinear overlap
        self.assertEqual(_ped_link_row_collisions(svg), [])

    def test_first_marriage_branch_point_does_not_collide_with_a_subject_alone_child(self):
        # #120, reopened a second time after the stagger fix above: the first
        # marriage's branch-to-children point is the arithmetic MIDPOINT of
        # the subject's and spouse's rows - which, with exactly one spouse,
        # is always the exact same row the combined children band centres
        # on too (both are the midpoint of the same two rows). An ODD total
        # child count then puts one child dead-centre on that row: two
        # subject-alone kids (drawn first, nearest the subject) plus the
        # spouse's own one kid is three children total, so the SECOND
        # subject-alone child landed exactly on the branch point's row -
        # the branch stub (a short horizontal leaving the couple junction
        # toward the trunk) ran collinear with that child's own spoke line
        # into the same children column.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            children=[{'name': 'Alone Kid 1', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'Alone Kid 2', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'Spouse Kid', 'co_parents': ['p-bbbbbbbbbb'],
                       'url': None, 'dates': {}}])
        self.assertEqual(_ped_link_row_collisions(svg), [])
        # Pin down the actual mechanism, not just the absence of a collision:
        # the branch point is the couple bracket's own midpoint row (subj_y +
        # spouse_y) / 2 - extract it from the bracket path itself and check
        # it against the specific child that used to sit on it.
        y_of = {}
        for x, y, h, inner in re.findall(
                r'<foreignObject x="(-?\d+)" y="(-?\d+)" width="\d+" height="(\d+)">(.*?)</foreignObject>',
                svg, re.S):
            m = re.search(r'ped-name[^>]*>([^<]+)<', inner)
            if m:
                y_of[m.group(1)] = int(y) + int(h) // 2
        # The branch stub's y is the couple bracket's own midpoint row -
        # extract it directly from the bracket path (subj_y + spouse_y) / 2.
        bracket = re.search(r'<path class="ped-link" d="M(\d+),(\d+) H(\d+) V(\d+) H\1"/>', svg)
        self.assertIsNotNone(bracket)
        branch_y = (int(bracket.group(2)) + int(bracket.group(4))) // 2
        self.assertNotEqual(branch_y, y_of['Alone Kid 2'])

    def test_spouse_row_does_not_collide_with_a_subject_alone_child(self):
        # #120, third instance: a spouse's OWN card (and the couple
        # bracket's final leg routing into it) landed on the same row as a
        # subject-alone child once enough subject-alone kids pushed the
        # combined children band that far - five subject-alone children plus
        # the spouse's own one child (six total) reproduces the reported
        # shape (a real page with six children, five subject-alone).
        children = [{'name': f'Alone Kid {i}', 'co_parents': [], 'url': None, 'dates': {}}
                    for i in range(5)]
        children.append({'name': 'Spouse Kid', 'co_parents': ['p-bbbbbbbbbb'],
                          'url': None, 'dates': {}})
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            children=children)
        self.assertEqual(_ped_link_row_collisions(svg), [])
        y_of = {}
        for x, y, h, inner in re.findall(
                r'<foreignObject x="(-?\d+)" y="(-?\d+)" width="\d+" height="(\d+)">(.*?)</foreignObject>',
                svg, re.S):
            m = re.search(r'ped-name[^>]*>([^<]+)<', inner)
            if m:
                y_of[m.group(1)] = int(y) + int(h) // 2
        self.assertNotEqual(y_of['Spouse'], y_of['Alone Kid 3'])

    def test_two_spouses_and_subject_alone_lane_have_no_row_collisions(self):
        # #120's own repro only requires ONE spouse; a blended family with
        # TWO drawn marriages plus a subject-alone lane stacks three lanes
        # into the same shared children band, giving the row grid even more
        # chances to re-align with a reserved row one lane over. This exact
        # shape (3 subject-alone kids, 1 kid by the first wife, 1 by the
        # second) produces three separate collisions pre-fix - confirmed by
        # running this same construction with the fix reverted.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Wife One', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}},
                     {'name': 'Wife Two', 'id': 'p-cccccccccc', 'url': None, 'dates': {}}],
            children=[{'name': 'Alone 1', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'Alone 2', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'Alone 3', 'co_parents': [], 'url': None, 'dates': {}},
                      {'name': 'W1 Kid', 'co_parents': ['p-bbbbbbbbbb'],
                       'url': None, 'dates': {}},
                      {'name': 'W2 Kid', 'co_parents': ['p-cccccccccc'],
                       'url': None, 'dates': {}}])
        self.assertEqual(_ped_link_row_collisions(svg), [])

    def test_single_lane_children_band_is_never_nudged(self):
        # The multi-lane fix above must be a true no-op for any chart with
        # only ONE co-parent lane in the children gap - there is no OTHER
        # lane to land on top of, so nudging would just be an unrequested
        # position change. A single spouse with their own 3 kids (no
        # subject-alone lane) is exactly the shape where, pre-#120's first
        # fix, the middle child already coincided with the couple's own
        # branch point - which is fine (same lane, the "line forks here"
        # convention), and must still coincide exactly after this fix, or
        # the fix moved a chart it was never supposed to touch.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            children=[{'name': 'Kid1', 'co_parents': ['p-bbbbbbbbbb'], 'url': None, 'dates': {}},
                      {'name': 'Kid2', 'co_parents': ['p-bbbbbbbbbb'], 'url': None, 'dates': {}},
                      {'name': 'Kid3', 'co_parents': ['p-bbbbbbbbbb'], 'url': None, 'dates': {}}])
        y_of = {}
        for x, y, h, inner in re.findall(
                r'<foreignObject x="(-?\d+)" y="(-?\d+)" width="\d+" height="(\d+)">(.*?)</foreignObject>',
                svg, re.S):
            m = re.search(r'ped-name[^>]*>([^<]+)<', inner)
            if m:
                y_of[m.group(1)] = int(y) + int(h) // 2
        bracket = re.search(r'<path class="ped-link" d="M(\d+),(\d+) H(\d+) V(\d+) H\1"/>', svg)
        self.assertIsNotNone(bracket)
        branch_y = (int(bracket.group(2)) + int(bracket.group(4))) // 2
        self.assertEqual(branch_y, y_of['Kid2'])  # exact same-lane alignment, unchanged

    def test_family_chart_multiple_spouses_stack(self):
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley')
        self._seed_person('p-bbbbbbbbbb', 'First Wife')
        self._seed_person('p-cccccccccc', 'Second Wife')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-cccccccccc')
        self._run(linked=True)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('First Wife', page)
        self.assertIn('Second Wife', page)

    def test_couple_junction_joins_before_children_split(self):
        # Owner request (review 2026-07-17): the subject's and spouse's lines
        # come together at the couple's junction FIRST, and only then does one
        # line split to their children - the ancestor elbow, mirrored.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Spouse', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}}],
            children=[{'name': 'Kid', 'co_parents': ['p-bbbbbbbbbb'], 'url': None, 'dates': {}}])
        # The couple bracket: a path that leaves the subject, drops to the
        # spouse, and returns to the same column edge (start x == end x) -
        # ancestor elbows never close back on their own x.
        brackets = [m for m in re.findall(
            r'<path class="ped-link" d="M(\d+),(\d+) H(\d+) V(\d+) H(\d+)"/>', svg)
            if m[0] == m[4]]
        self.assertEqual(len(brackets), 1)
        jx = int(brackets[0][2])
        mid_y = (int(brackets[0][1]) + int(brackets[0][3])) // 2
        # One line leaves the couple's MIDPOINT (not the subject's own row)
        # toward the children trunk.
        self.assertIn(f'M{jx},{mid_y} H', svg)


    def test_later_marriage_renders_dotted_and_branches_at_the_spouse_row(self):
        # Owner decision (review 2026-07-17): the first marriage keeps the
        # solid join-then-split bracket; a later marriage's whole lane is
        # dotted (ped-link-later) and its children branch at that spouse's
        # OWN row - the subject/spouse-2 midpoint always lands exactly on
        # spouse 1's row, which read as spouse 1's line. The two brackets
        # must also leave the subject card at different y so the second
        # never retraces the first.
        svg = site._render_pedigree_svg(
            {1: {'name': 'Subject', 'url': None, 'redacted': False, 'dates': {}}},
            spouses=[{'name': 'Wife One', 'id': 'p-bbbbbbbbbb', 'url': None, 'dates': {}},
                     {'name': 'Wife Two', 'id': 'p-cccccccccc', 'url': None, 'dates': {}}],
            children=[{'name': 'Kid B', 'co_parents': ['p-bbbbbbbbbb'], 'url': None, 'dates': {}},
                      {'name': 'Kid C', 'co_parents': ['p-cccccccccc'], 'url': None, 'dates': {}}])
        solid = re.findall(r'<path class="ped-link" d="M(\d+),(\d+) H(\d+) V(\d+) H(\d+)"/>', svg)
        later = re.findall(r'<path class="ped-link ped-link-later" d="M(\d+),(\d+) H(\d+) V(\d+) H(\d+)"/>', svg)
        solid_brackets = [m for m in solid if m[0] == m[4]]
        later_brackets = [m for m in later if m[0] == m[4]]
        self.assertEqual(len(solid_brackets), 1)
        self.assertEqual(len(later_brackets), 1)
        # Different attachment y on the subject card - no retraced segment.
        self.assertNotEqual(solid_brackets[0][1], later_brackets[0][1])
        # The later couple's children branch leaves the junction at the
        # SPOUSE's row (the bracket's own bottom y), rendered dotted too.
        jx, spouse2_y = later_brackets[0][2], later_brackets[0][3]
        self.assertIn(f'<path class="ped-link ped-link-later" d="M{jx},{spouse2_y} H', svg)
        # The first couple's branch still leaves at the couple midpoint.
        jx1 = solid_brackets[0][2]
        mid_y = (int(solid_brackets[0][1]) + int(solid_brackets[0][3])) // 2
        self.assertIn(f'<path class="ped-link" d="M{jx1},{mid_y} H', svg)

    def test_family_chart_redacted_child_omitted_deceased_sibling_kept(self):
        # A mixed household: one living child is dropped, one deceased child
        # still shows - proves the redaction is per-child, not all-or-nothing.
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', living='false')
        self._seed_person('p-bbbbbbbbbb', 'Living Child', living='true')
        self._seed_person('p-cccccccccc', 'Deceased Child', living='false')
        self._seed_rel('p-aaaaaaaaaa', 'child', 'p-bbbbbbbbbb')
        self._seed_rel('p-aaaaaaaaaa', 'child', 'p-cccccccccc')
        self._run(linked=False)
        page = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Living Child', page)
        self.assertIn('Deceased Child', page)


class DraftExclusionTests(_Base):
    """Unaccepted `<!-- AI-DRAFT ... -->` prose (AGENTS.md: draft prose stays
    inside its markers until the human accepts it via `fha confirm draft`)
    must never publish, and no AI marker may surface as visible page text."""

    def test_draft_block_excluded_human_prose_after_marker_kept(self):
        body = ('# Thomas\n## Biography\n'
                'Drafted census claim [S-1111111111].\n\n'
                'Second drafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - drafted from census -->\n\n'
                'A human-written paragraph that stays.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('A human-written paragraph that stays.', html)
        self.assertNotIn('Drafted census claim', html)
        self.assertNotIn('Second drafted paragraph', html)
        self.assertNotIn('AI-DRAFT', html)

    def test_accepted_prose_published_marker_invisible(self):
        body = ('# T\n## Biography\n'
                'An accepted paragraph of biography.\n\n'
                '<!-- AI-ACCEPTED 2026-06-01 claude-x - drafted (accepted 2026-06-20) -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('An accepted paragraph of biography.', html)
        self.assertNotIn('AI-ACCEPTED', html)

    def test_extend_flow_accepted_kept_new_draft_excluded(self):
        # The write-biography extend flow: an accepted block, then a fresh
        # draft appended below it. The accepted marker bounds the new block.
        body = ('# T\n## Biography\n'
                'The accepted early-life paragraph.\n\n'
                '<!-- AI-ACCEPTED 2026-06-01 claude-x - v1 (accepted 2026-06-20) -->\n\n'
                'A new unreviewed paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - v2 -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('The accepted early-life paragraph.', html)
        self.assertNotIn('A new unreviewed paragraph.', html)
        self.assertNotIn('AI-DRAFT', html)
        self.assertNotIn('AI-ACCEPTED', html)

    def test_all_draft_biography_renders_like_no_biography(self):
        body = ('# T\n## Biography\n'
                'Entirely drafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - note -->\n\n'
                '## Stories\nA human tale.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Biography</h2>', html)     # no stray heading
        self.assertNotIn('Entirely drafted', html)
        self.assertIn('Stories</h2>', html)
        self.assertIn('A human tale.', html)

    def test_unmarked_prose_directly_above_draft_withheld_failsafe(self):
        # The block START is not syntactically encoded, so prose sitting
        # directly above a draft run (no marker/heading between) cannot be
        # told apart from the draft. It is withheld too - fail-closed is the
        # only safe direction for a publication path; it returns on accept.
        body = ('# T\n## Biography\n'
                'Older unmarked paragraph.\n\n'
                'Drafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - note -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Older unmarked paragraph.', html)
        self.assertNotIn('Drafted paragraph.', html)

    def test_stories_draft_excluded(self):
        body = ('# T\n## Biography\nHuman bio.\n\n'
                '## Stories\nA drafted tale.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - story -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        self._run(linked=False)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Human bio.', html)
        self.assertNotIn('A drafted tale.', html)
        self.assertNotIn('Stories</h2>', html)       # emptied section skipped

    def test_linked_mode_also_excludes_drafts(self):
        # The dev preview skips privacy redaction, but a draft is not privacy
        # material - it is not-yet-content, and the marker would render as
        # escaped junk. Both modes exclude it.
        body = ('# T\n## Biography\nDrafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - note -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        self._run(linked=True)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Drafted paragraph.', html)
        self.assertNotIn('AI-DRAFT', html)

    # The marker-grammar unit tests moved to tests/test_lib_text.py with the
    # function itself (site consumes _lib.strip_unaccepted_drafts now); the
    # tests below cover site's own half of the contract - what a damaged
    # marker does to the built page.

    def test_damaged_marker_withholds_prose_and_warns(self):
        # X1 fail-closed: an unterminated marker means draft and accepted
        # prose can no longer be told apart. The page still builds, but its
        # whole prose surface is withheld, and one warning names the file
        # and the fix. The old behavior published the draft + the dangling
        # marker into the standalone site.
        body = ('# T\n## Biography\n'
                'Human paragraph.\n\n'
                'Drafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - note missing its arrow\n\n'
                '## Stories\nA human tale.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')            # build completes
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Drafted paragraph.', html)     # the leak, closed
        self.assertNotIn('AI-DRAFT', html)
        self.assertNotIn('Human paragraph.', html)       # withheld entirely
        self.assertNotIn('A human tale.', html)          # both sections
        warnings = [m for m in res['messages'] if 'damaged' in m]
        self.assertEqual(len(warnings), 1)               # one warning, not two
        self.assertIn('draft marker', warnings[0])
        self.assertIn('people/', warnings[0])            # names the file
        self.assertIn('rebuild', warnings[0])            # names the fix

    def test_wrap_style_marker_withholds_not_leaks(self):
        # Wrap-style authoring (marker above + /AI-DRAFT below) used to cut
        # the HUMAN text above and publish the draft below it. Fail closed.
        body = ('# T\n## Biography\n'
                'Human paragraph above.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - wrap -->\n'
                'Wrapped draft paragraph.\n'
                '<!-- /AI-DRAFT -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Wrapped draft paragraph.', html)
        self.assertNotIn('AI-DRAFT', html)
        self.assertTrue(any('damaged' in m for m in res['messages']))


class ScaffoldingBlockExclusionTests(_Base):
    """#75/#76: the visible purpose blockquote (every scaffolded document)
    and the `## Sources` GENERATED-BEGIN/END region (person profiles only)
    are instructions for whoever edits the record in the working archive,
    never content for a site visitor.

    Both are structurally excluded here, not filtered by a dedicated strip
    step the way `_strip_scaffolding_blocks` does for `fha packet`:
    `_extract_section` (person prose) and the source page's own `## Notes`
    reader key off a specific `## Heading` line and start capturing strictly
    after it, so anything sitting between the H1 and the first `##` heading -
    exactly where the purpose block always lives (SPEC §16a) - is never
    reachable in the first place. `_person_sources` (the per-person source
    footnote list) is built straight from the SQLite index, never by reading
    the profile's own `## Sources` region text. This class pins that
    structural guarantee down as a regression test, so it cannot go silently
    unnoticed if either reader's start boundary ever changes."""

    def test_purpose_block_and_sources_region_absent_from_person_page(self):
        body = (
            '# Thomas Hartley\n\n'
            "> **This person's record - yours to write.** The main page for "
            "this person: summary,\n"
            '> biography, relationships.\n\n'
            '## Sources\n'
            '<!-- GENERATED-BEGIN sources-index by sources-index on 2026-08-01 -->\n\n'
            '*(Generated by `sources-index` - do not edit; regenerate instead.)*\n\n'
            '**Census:** [[S-1111111111]]\n\n'
            '<!-- GENERATED-END sources-index -->\n\n'
            '## Biography\nHuman-written biography paragraph.\n\n'
            '## Research Notes\nA lead worth chasing.\n'
        )
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        self._seed_source('s-1111111111', 'Census', people=('p-aaaaaaaaaa',))
        for linked in (False, True):
            with self.subTest(linked=linked):
                res = self._run(linked=linked)
                self.assertEqual(res['status'], 'ok')
                html = self._read('persons/p-aaaaaaaaaa.html')
                self.assertNotIn('yours to write', html)
                self.assertNotIn('GENERATED-BEGIN', html)
                self.assertNotIn('GENERATED-END', html)
                self.assertNotIn('do not edit; regenerate instead', html)
                # The rest of the page still builds normally - this is
                # exclusion of the scaffolding specifically, not a build
                # failure that happens to blank the whole page.
                self.assertIn('Human-written biography paragraph.', html)
                self.assertIn('A lead worth chasing.', html)

    def test_purpose_block_absent_from_source_page(self):
        frontmatter = (
            '---\nid: s-1111111111\ntitle: A Letter\nsource_type: letter\n'
            'citation: "A citation you can check."\n---\n\n'
            "> **This source's record - yours to write.** The citation and "
            "claims for one piece\n"
            "> of evidence. `fha process` scaffolded this file; everything "
            "below is yours to\n"
            '> correct and add to.\n\n'
            '## Claims\n```yaml\n```\n'
        )
        self._seed_source('s-1111111111', 'A Letter', frontmatter=frontmatter)
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        html = self._read('sources/s-1111111111.html')
        self.assertNotIn('yours to write', html)
        self.assertIn('A citation you can check.', html)   # page still built normally


class UnfilledPlaceholderSectionTests(_Base):
    """#125: a freshly-scaffolded person's Biography/Research Notes sections
    hold nothing but the record template's own authoring instructions until
    a human replaces them (`render_person_body_scaffold` /
    `ensure_person_body_sections`, SPEC §16). Before this fix, `_person_prose`
    only recognised `*(none yet)*` as "still empty" - so that placeholder
    text rendered on the generated page verbatim, as if it were the
    person's real, finished biography and research notes. It must be
    treated exactly like an actually-empty section: heading and all omitted."""

    def test_freshly_scaffolded_placeholders_omitted_standalone(self):
        # The exact shape `fha person new`/`fha stubs` write for a person
        # nobody has edited yet - built from the SAME renderer the scaffold
        # itself calls, not a hand-typed copy of its wording, so this test
        # cannot drift from what is actually scaffolded.
        body = render_person_body_scaffold('Thomas Hartley')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Write their story in plain sentences', html)
        self.assertNotIn('gentle to-do list', html)
        self.assertNotIn('Open questions, hunches, and brick walls', html)
        self.assertNotIn('Delete this line', html)
        self.assertNotIn('Biography</h2>', html)
        self.assertNotIn('Research notes</h2>', html)
        # No stray literal markdown punctuation either (the issue's second
        # symptom - raw backticks reads as broken output even standalone
        # from the "is this real content" question).
        self.assertNotIn('`(TODO: import source)`', html)

    def test_freshly_scaffolded_placeholders_omitted_linked(self):
        # The Research Notes placeholder embeds a `<!-- private -->` example
        # block, which `apply_private_fence` treats differently per build
        # mode (unwrapped here, dropped in standalone) - so this must be
        # checked in ITS OWN test, not assumed to follow from the standalone
        # case above.
        body = render_person_body_scaffold('Thomas Hartley')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=True)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Write their story in plain sentences', html)
        self.assertNotIn('Open questions, hunches, and brick walls', html)
        self.assertNotIn('This block stays in your local', html)  # the private-fence example
        self.assertNotIn('Biography</h2>', html)
        self.assertNotIn('Research notes</h2>', html)

    def test_real_biography_content_still_publishes(self):
        # The positive case: genuine prose that happens to share a few words
        # with the placeholder must NOT be mistaken for it - only an exact,
        # whole-section match is treated as unfilled.
        body = ('# Thomas Hartley\n\n'
                '## Biography\n'
                'Write their story? He already lived one worth telling: born '
                'in 1840 in New York, Thomas crossed the plains twice before '
                'he turned thirty.\n\n'
                '## Research Notes\n'
                'Open questions remain about his first wife - keep looking '
                'in the Carrow County probate index.\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Life story</h2>', html)
        self.assertIn('crossed the plains twice', html)
        self.assertIn('Research notes</h2>', html)
        self.assertIn('Carrow County probate index', html)

    def test_one_section_filled_other_still_placeholder(self):
        # The two sections are independent: filling in one must not affect
        # whether the other (still untouched) publishes.
        body = render_person_body_scaffold('Thomas Hartley').replace(
            "## Biography\nWrite their story in plain sentences. Uncited prose is welcome - "
            "it's story and context, never treated as proven fact. Mark anything you mean to "
            "back up later with `(TODO: import source)` and a tool will keep it on a gentle "
            "to-do list.\n",
            '## Biography\nBorn in 1840 in New York, Thomas grew up on his '
            "father's farm.\n",
        )
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Life story</h2>', html)
        self.assertIn("father's farm", html)
        self.assertNotIn('Research notes</h2>', html)
        self.assertNotIn('Open questions, hunches, and brick walls', html)

    def test_placeholder_saved_by_a_windows_editor_is_still_omitted(self):
        # The whole-path version of test_templates' CRLF/trailing-space unit
        # tests. The archive owner is a non-technical genealogist editing
        # plain files in whatever editor he has; Notepad writes CRLF and
        # plenty of editors leave a trailing space behind. Neither changes a
        # word of what the section says, so neither may put the authoring
        # instructions back on the published page - which a byte-for-byte
        # comparison against the scaffold constant would do.
        body = render_person_body_scaffold('Thomas Hartley')
        body = '\n'.join(line + ' ' if line.strip() else line
                         for line in body.split('\n')).replace('\n', '\r\n')
        self._seed_person('p-aaaaaaaaaa', 'Thomas Hartley', body=body)
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok')
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Write their story in plain sentences', html)
        self.assertNotIn('Open questions, hunches, and brick walls', html)
        self.assertNotIn('Biography</h2>', html)
        self.assertNotIn('Research notes</h2>', html)


class LinkSchemeTests(unittest.TestCase):
    """Markdown-link URLs allowlist http/https/mailto; a javascript:/data:
    (or any other scheme-bearing) URL renders its label as plain text - the
    stored-XSS guard for prose published by the site."""

    def _html(self, prose):
        return site._prose_to_html(prose, lambda t, d=None: t)

    def test_javascript_uri_not_linked(self):
        out = self._html('[click](javascript:alert%281%29)')
        self.assertNotIn('<a ', out)
        self.assertNotIn('javascript', out)
        self.assertIn('click', out)

    def test_uppercase_scheme_not_linked(self):
        out = self._html('[x](JAVASCRIPT:alert%281%29)')
        self.assertNotIn('<a ', out)

    def test_data_uri_not_linked(self):
        out = self._html('[x](data:text/html,hello)')
        self.assertNotIn('<a ', out)
        self.assertNotIn('data:', out)

    def test_https_still_links(self):
        out = self._html('[site](https://example.org/page)')
        self.assertIn('<a href="https://example.org/page">site</a>', out)

    def test_mailto_still_links(self):
        out = self._html('[mail](mailto:a@b.example)')
        self.assertIn('<a href="mailto:a@b.example">mail</a>', out)

    def test_relative_url_still_links(self):
        out = self._html('[p](sub/page.html)')
        self.assertIn('<a href="sub/page.html">p</a>', out)

    def test_colon_after_first_slash_is_relative(self):
        out = self._html('[p](files/a:b.html)')
        self.assertIn('<a href="files/a:b.html">p</a>', out)

    def test_helper_scheme_matrix(self):
        self.assertIsNone(site._safe_link_href('javascript:x'))
        self.assertIsNone(site._safe_link_href('data:text/html,x'))
        self.assertIsNone(site._safe_link_href('vbscript:x'))
        self.assertIsNone(site._safe_link_href('file:///etc/passwd'))
        self.assertEqual(site._safe_link_href('HTTPS://X'), 'HTTPS://X')
        self.assertEqual(site._safe_link_href('#top'), '#top')


class OutputGuardTests(_Base):
    """`_reset_output` clears generically named subtrees, so a rebuild must
    first prove the --out folder is fha site's own: the `.fha-site` marker
    (stamped by every successful build), an empty/new folder, or the
    pre-marker legacy shape (index.html + vendor/fha-tree.js)."""

    def _run_to(self, out, *, dry_run=False):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        return site.run_site(self.archive_root, out, linked=True, dry_run=dry_run)

    def test_refuses_nonempty_unowned_out_dir(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        out = self.archive_root / 'exports'
        (out / 'sources').mkdir(parents=True)            # shares a site subtree name
        (out / 'sources' / 'precious.txt').write_text('mine', encoding='utf-8')
        (out / 'notes.txt').write_text('also mine', encoding='utf-8')
        res = self._run_to(out)
        self.assertEqual(res['status'], 'bad-output')
        self.assertTrue(any("wasn't created by fha site" in m for m in res['messages']))
        # Nothing was deleted and nothing was built.
        self.assertEqual((out / 'sources' / 'precious.txt').read_text(encoding='utf-8'), 'mine')
        self.assertTrue((out / 'notes.txt').exists())
        self.assertFalse((out / 'index.html').exists())

    def test_empty_dir_builds_and_gains_marker(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        out = self.archive_root / 'exports'
        out.mkdir()
        res = self._run_to(out)
        self.assertEqual(res['status'], 'ok')
        self.assertTrue((out / '.fha-site').exists())

    def test_marked_dir_rebuilds(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self.assertEqual(self._run_to(self.out_dir)['status'], 'ok')
        self.assertTrue((self.out_dir / '.fha-site').exists())
        self.assertEqual(self._run_to(self.out_dir)['status'], 'ok')

    def test_legacy_prior_build_without_marker_rebuilds(self):
        # A site built before the marker shipped has index.html +
        # vendor/fha-tree.js but no .fha-site; it is accepted and gains the
        # marker on the rebuild (documented back-compat).
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self.assertEqual(self._run_to(self.out_dir)['status'], 'ok')
        (self.out_dir / '.fha-site').unlink()            # simulate the pre-marker build
        res = self._run_to(self.out_dir)
        self.assertEqual(res['status'], 'ok')
        self.assertTrue((self.out_dir / '.fha-site').exists())

    def test_interrupted_first_build_does_not_lock_output_dir(self):
        # X3 (round-2 finding 13): a crash/Ctrl-C after the reset but before
        # index.html used to leave a non-empty folder with no marker and no
        # index.html - the next run refused it as "wasn't created by fha
        # site" with no way out. The marker is now stamped the moment
        # _reset_output succeeds (the tool owns the dir it just cleared), so
        # the rerun simply rebuilds. A full build now writes into a staging
        # folder beside the output, so the interrupted build leaves the
        # output folder untouched and its staging folder marked.
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        out = self.archive_root / 'exports'
        staging = self.archive_root / 'exports.building'
        original = site._SiteBuilder.build_index_page

        def _boom(builder_self):
            raise KeyboardInterrupt('simulated mid-build stop')

        site._SiteBuilder.build_index_page = _boom
        try:
            with self.assertRaises(KeyboardInterrupt):
                self._run_to(out)
        finally:
            site._SiteBuilder.build_index_page = original
        self.assertFalse(out.exists())
        self.assertTrue((staging / 'vendor' / 'fha-tree.js').exists())
        # The real home page is not written; a linked build's early look
        # holds the "still being built" page in its place (closest first).
        home = staging / 'index.html'
        self.assertTrue(not home.exists()
                        or 'Still being built' in home.read_text(encoding='utf-8'))
        self.assertTrue((staging / '.fha-site').exists())
        res = self._run_to(out)
        self.assertEqual(res['status'], 'ok')            # rebuilt, not refused
        self.assertTrue((out / 'index.html').exists())

    def test_dry_run_lists_would_remove_and_deletes_nothing(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        self.assertEqual(self._run_to(self.out_dir)['status'], 'ok')
        before = sorted(str(p) for p in self.out_dir.rglob('*'))
        res = self._run_to(self.out_dir, dry_run=True)
        self.assertEqual(res['status'], 'dry-run')
        preview = res['reset_preview']
        self.assertIn('index.html', preview)
        self.assertIn('persons/', preview)
        self.assertEqual(before, sorted(str(p) for p in self.out_dir.rglob('*')))

    def test_dry_run_fresh_dir_has_empty_preview(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane')
        res = self._run_to(self.out_dir, dry_run=True)
        self.assertEqual(res['status'], 'dry-run')
        self.assertEqual(res['reset_preview'], [])
        self.assertFalse(self.out_dir.exists())


class ProseConverterTests(unittest.TestCase):
    def test_headings_bold_lists_links(self):
        ident = lambda t: f'TOK({t})'  # noqa: E731
        out = site._prose_to_html(
            '## A Heading\n\nParagraph with **bold** and a [label](http://x).\n\n- one\n- two\n',
            ident)
        self.assertIn('<h3>A Heading</h3>', out)
        self.assertIn('<strong>bold</strong>', out)
        self.assertIn('<a href="http://x">label</a>', out)
        self.assertIn('<ul><li>one</li><li>two</li></ul>', out)

    def test_html_in_prose_is_escaped(self):
        out = site._prose_to_html('A <script>alert(1)</script> line.', lambda t: t)
        self.assertNotIn('<script>', out)
        self.assertIn('&lt;script&gt;', out)

    def test_token_delegated_to_renderer(self):
        out = site._prose_to_html('Born in [S-1111111111] year.', lambda t: f'<a>{t}</a>')
        self.assertIn('<a>S-1111111111</a>', out)

    # -- #144 review findings on _scrub_internal_encoding / _translate_date_before --

    def test_claim_id_paren_removal_reinserts_missing_space(self):
        # Finding 1: `_CLAIM_ID_PAREN_RE` eats an optional LEADING space along
        # with the parenthetical. When nothing separates the closing paren
        # from the next word, removing the match used to weld the two
        # surrounding words together ("recordconfirms" instead of "record
        # confirms") because there was never a trailing space to fall back on.
        out = site._scrub_internal_encoding('The record (C-4kx9m2p7qr)confirms the date.')
        self.assertEqual(out, 'The record confirms the date.')

    def test_claim_id_paren_removal_does_not_double_space(self):
        # The finding-1 fix must not overcorrect: when a space (or
        # punctuation) already follows the parenthetical, no second space
        # should be inserted.
        out = site._scrub_internal_encoding('The record (C-4kx9m2p7qr) confirms the date.')
        self.assertEqual(out, 'The record confirms the date.')
        out2 = site._scrub_internal_encoding('The record (C-4kx9m2p7qr).')
        self.assertEqual(out2, 'The record.')

    def test_before_bracket_with_invalid_day_left_unchanged(self):
        # Finding 2: a syntactically-matching but calendrically impossible
        # bound (February has no 31st) must not be translated to the
        # nonsensical "before February 31, 1900", and must not be silently
        # reduced to "before 1900" by dropping the bad groups either - the
        # original text is left exactly as written.
        out = site._scrub_internal_encoding('The land sold [..1900-02-31], records show.')
        self.assertIn('[..1900-02-31]', out)
        self.assertNotIn('before', out)

    def test_before_bracket_with_invalid_month_left_unchanged(self):
        # Finding 2, the other half: an invalid MONTH (13) must not be
        # silently truncated to "before 1900" either.
        out = site._scrub_internal_encoding('The land sold [..1900-13-01], records show.')
        self.assertIn('[..1900-13-01]', out)
        self.assertNotIn('before', out)

    def test_before_bracket_with_valid_date_still_translates(self):
        # Guards that finding 2's validation doesn't overreach: a real,
        # valid calendar date still translates exactly as before.
        out = site._scrub_internal_encoding('The land sold [..1900-02-28], records show.')
        self.assertIn('before February 28, 1900', out)
        self.assertNotIn('[..1900-02-28]', out)

    def test_before_bracket_as_interval_start_is_translated_in_full(self):
        # #144 finding 5 originally had `_translate_date_before` leave the
        # WHOLE interval untouched here, since translating only the
        # bracketed half would have produced the broken hybrid
        # "before 1900/1910", half English and half raw. #167 finding 3
        # completes the job instead of just avoiding the broken hybrid:
        # `_translate_date_before_slash` now renders BOTH bounds in plain
        # English, so raw `[..1900]/1910`-style notation no longer reaches
        # the reader-facing page for this shape. This replaces the old
        # "left untouched" expectation, which is intentionally no longer
        # true for this exact input.
        out = site._scrub_internal_encoding('They lived there [..1900]/1910, per the deed.')
        self.assertIn('before 1900 to 1910', out)
        self.assertNotIn('[..1900]/1910', out)

    def test_before_bracket_as_interval_end_is_translated_in_full(self):
        # #167 finding 3, the mirrored shape: certain start, uncertain end.
        out = site._scrub_internal_encoding('They lived there 1900/[..1910], per the deed.')
        self.assertIn('1900 to before 1910', out)
        self.assertNotIn('1900/[..1910]', out)

    def test_before_bracket_interval_with_month_day_both_sides(self):
        # #167 finding 3: the month/day formatting used for a lone bracket
        # (`_format_edtf_ymd`, shared with `_translate_date_before`) applies
        # to EACH side of the interval independently.
        out = site._scrub_internal_encoding(
            'Span: [..1900-05-03]/1910-06, per the deed.')
        self.assertIn('before May 3, 1900 to June 1910', out)
        out2 = site._scrub_internal_encoding(
            'Span: 1900-06/[..1910-05-03], per the deed.')
        self.assertIn('June 1900 to before May 3, 1910', out2)

    def test_before_bracket_interval_invalid_bracket_side_left_whole_untouched(self):
        # #167 finding 3: the same calendar validation `_translate_date_before`
        # applies to a lone bracket applies to the bracketed side of an
        # interval - an impossible date (no month 13) leaves the WHOLE
        # interval untouched rather than translate a bogus bound.
        out = site._scrub_internal_encoding(
            'Span: [..1900-13-01]/1910, per the deed.')
        self.assertIn('[..1900-13-01]/1910', out)
        self.assertNotIn('before', out)

    def test_before_bracket_interval_invalid_plain_side_left_whole_untouched(self):
        # #167 finding 3, mirrored: an impossible date on the PLAIN side
        # (no day 31 in February) also leaves the whole interval untouched.
        out = site._scrub_internal_encoding(
            'Span: [..1900]/1910-02-31, per the deed.')
        self.assertIn('[..1900]/1910-02-31', out)
        self.assertNotIn('before', out)

    def test_before_bracket_interval_both_sides_bracketed_left_untouched(self):
        # #167 finding 3: `[..YYYY]/[..YYYY]` (both sides bracketed) is
        # deliberately OUT of scope - `_lib.humanize_edtf`, the model for
        # this project's interval wording, has no established phrasing for
        # a bracket on both sides of a slash - so this shape still falls
        # through to `_translate_date_before`'s own adjacency guard and is
        # left exactly as written, same as before this fix.
        out = site._scrub_internal_encoding(
            'They lived there [..1900]/[..1910], per the deed.')
        self.assertIn('[..1900]/[..1910]', out)
        self.assertNotIn('before', out)

    def test_before_bracket_interval_digit_run_not_mistaken_for_bound(self):
        # #167 finding 3: the plain side's year must not swallow (or be
        # swallowed by) an adjacent digit that isn't really part of the
        # date - guards against a regex that's too loose about where the
        # plain bound starts/ends.
        out = site._scrub_internal_encoding('X [..1900]/19105 Y')
        self.assertIn('[..1900]/19105', out)
        self.assertNotIn('before', out)
        out2 = site._scrub_internal_encoding('X 21900/[..1910] Y')
        self.assertIn('21900/[..1910]', out2)
        self.assertNotIn('before', out2)

    # -- adversarial review follow-up on #167 finding 3 (plain-side qualifier) --

    def test_before_bracket_interval_trailing_plain_qualifier_uncertain(self):
        # Codex's exact repro: the plain RIGHT-hand bound carries a trailing
        # `?` (uncertain). Before this fix the regex's plain-side
        # alternative matched only the unqualified `1910` prefix, leaving
        # the `?` dangling, unconsumed, surviving literally in the output
        # right after "1910". The qualifier must now be consumed as part of
        # the match and humanized with this archive's existing "(unconfirmed)"
        # wording (`_lib._humanize_edtf_bound`), not left dangling.
        out = site._scrub_internal_encoding('They lived there [..1900]/1910?, per the deed.')
        self.assertIn('before 1900 to 1910 (unconfirmed)', out)
        self.assertNotIn('[..1900]/1910?', out)
        self.assertNotIn('1910?', out)

    def test_before_bracket_interval_leading_plain_qualifier_uncertain(self):
        # Codex's mirrored repro: the plain LEFT-hand bound carries the `?`.
        # Codex reports this shape was "left untouched" entirely - the
        # un-widened plain-side pattern could not reach past the `?` to find
        # the `/` right after it, so `_DATE_BEFORE_SLASH_RE` never matched
        # here at all.
        out = site._scrub_internal_encoding('They lived there 1900?/[..1910], per the deed.')
        self.assertIn('1900 (unconfirmed) to before 1910', out)
        self.assertNotIn('1900?/[..1910]', out)
        self.assertNotIn('1900?', out)

    def test_before_bracket_interval_plain_qualifier_approximate(self):
        # The archive's OTHER qualifier character, `~` (approximate), reads
        # as "about ..." (`_lib._humanize_edtf_bound`) rather than
        # "(unconfirmed)" - both qualifier characters, not just `?`, must be
        # consumed and humanized.
        out = site._scrub_internal_encoding('They lived there [..1900]/1910~, per the deed.')
        self.assertIn('before 1900 to about 1910', out)
        self.assertNotIn('1910~', out)

    def test_before_bracket_interval_qualified_plain_side_invalid_date_left_whole_untouched(self):
        # The existing "invalid date leaves the whole match untouched" guard
        # must still hold with a qualifier present alongside a genuinely
        # invalid date component (no month 13) - the qualifier is a
        # confidence marker, not part of calendar validity, so it does not
        # change which side is invalid or rescue the invalid one. The WHOLE
        # match, qualifier included, is left exactly as written.
        out = site._scrub_internal_encoding(
            'Span: [..1900]/1910-13-01?, per the deed.')
        self.assertIn('[..1900]/1910-13-01?', out)
        self.assertNotIn('before', out)

    # -- further adversarial review of #167 finding 3 (component-level qualifier) --

    def test_before_bracket_interval_component_level_approximate_month(self):
        # Codex's fresh repro: the plain bound's `~` sits COMPONENT-LEVEL,
        # attached to just the month ("1910-~06" = "1910, approximately
        # June" - the year is certain, only the month is a guess), not
        # trailing the whole date the way `pq1`/`pq2` already handled. Before
        # this fix the plain-side pattern stopped at the unqualified `1910`
        # prefix, leaving `-~06` dangling and untranslated right after it.
        out = site._scrub_internal_encoding(
            'They lived there [..1900]/1910-~06, per the deed.')
        self.assertIn('before 1900 to about June 1910', out)
        self.assertNotIn('[..1900]/1910-~06', out)
        self.assertNotIn('~06', out)

    def test_before_bracket_interval_component_level_approximate_month_mirrored(self):
        # Codex's mirrored repro: the plain LEFT-hand bound carries the
        # component-level `~`. Before this fix `_DATE_BEFORE_SLASH_RE` could
        # not reach past `-~06` to find the `/`, so this shape did not match
        # at all and stayed raw.
        out = site._scrub_internal_encoding(
            'They lived there 1910-~06/[..1900], per the deed.')
        self.assertIn('about June 1910 to before 1900', out)
        self.assertNotIn('1910-~06/[..1900]', out)
        self.assertNotIn('~06', out)

    def test_before_bracket_interval_component_level_approximate_day(self):
        # The same component-level `~` also legally attaches to just the DAY
        # (`_lib._EDTF_PATTERNS`'s `~?` before either the month OR the day
        # digit pair) with the month plain and certain.
        out = site._scrub_internal_encoding(
            'Span: [..1900]/1910-06-~15, per the deed.')
        self.assertIn('before 1900 to about June 15, 1910', out)
        self.assertNotIn('~15', out)

    def test_before_bracket_interval_component_qualifier_and_trailing_uncertain(self):
        # A trailing `?` and a leading component-level `~` are not mutually
        # exclusive in this dialect ("1910-~06?" is syntactically valid) -
        # when both are present, "unconfirmed" wins over "about", the same
        # precedence `_lib._humanize_edtf_bound` already applies when one
        # component carries both markers at once.
        out = site._scrub_internal_encoding(
            'Span: [..1900]/1910-~06?, per the deed.')
        self.assertIn('before 1900 to June 1910 (unconfirmed)', out)
        self.assertNotIn('about', out)
        self.assertNotIn('~06?', out)

    def test_before_bracket_interval_invalid_component_qualifier_left_whole_untouched(self):
        # The existing "invalid date leaves the whole match untouched" guard
        # extends to a component-level qualifier too: a `~` attached to a
        # genuinely impossible month (no month 13) is still calendrically
        # invalid regardless of the marker, and `is_valid_edtf` rejects it -
        # so the WHOLE match, marker included, is left exactly as written
        # rather than rendering the nonsensical "about 1910-~13" reading.
        out = site._scrub_internal_encoding(
            'Span: [..1900]/1910-~13, per the deed.')
        self.assertIn('[..1900]/1910-~13', out)
        self.assertNotIn('before', out)
        self.assertNotIn('about', out)

    # -- post-merge Codex review of PR #174 (#167 finding 3 continued: decade bound) --

    def test_before_bracket_interval_plain_decade_bound_translates(self):
        # `_lib.is_valid_edtf('[..1900]/191X')` was already True before this
        # fix - the validator's `\d{3}X` decade alternative is a standalone
        # valid EDTF shape, and it accepts a decade on either side of an
        # otherwise valid interval - but `_DATE_BEFORE_SLASH_RE`'s plain-side
        # alternatives only ever matched a four-digit year, so this genuinely
        # valid interval fell through untranslated and the raw bracket
        # notation leaked into reader-facing prose. Formatted with this
        # archive's established "1910s" decade wording (`_decade_header`,
        # `_lib._humanize_edtf_bound`), not a bare "191X" or "1910".
        out = site._scrub_internal_encoding('They lived there [..1900]/191X, per the deed.')
        self.assertIn('before 1900 to 1910s', out)
        self.assertNotIn('[..1900]/191X', out)

    def test_before_bracket_interval_plain_decade_bound_mirrored(self):
        # The mirrored shape: a decade bound leading, the bracket trailing.
        out = site._scrub_internal_encoding('They lived there 191X/[..1900], per the deed.')
        self.assertIn('1910s to before 1900', out)
        self.assertNotIn('191X/[..1900]', out)

    def test_before_bracket_interval_decade_bound_invalid_bracket_side_left_whole_untouched(self):
        # The existing "invalid date leaves the whole match untouched" guard
        # extends to a decade-shaped plain bound too: an impossible bracket
        # side (no month 13) leaves the WHOLE interval untouched rather than
        # translate the decade next to a bogus bracket.
        out = site._scrub_internal_encoding(
            'Span: [..1900-13-01]/191X, per the deed.')
        self.assertIn('[..1900-13-01]/191X', out)
        self.assertNotIn('before', out)
        self.assertNotIn('1910s', out)

    def test_before_bracket_interval_decade_bound_digit_run_not_mistaken_for_bound(self):
        # Mirrors the existing four-digit-year guard: a decade bound must
        # not swallow (or be swallowed by) an adjacent digit that isn't
        # really part of the date.
        out = site._scrub_internal_encoding('X [..1900]/191X5 Y')
        self.assertIn('[..1900]/191X5', out)
        self.assertNotIn('before', out)
        out2 = site._scrub_internal_encoding('X 5191X/[..1900] Y')
        self.assertIn('5191X/[..1900]', out2)
        self.assertNotIn('before', out2)

    def test_before_bracket_interval_decade_bound_not_swallowed_by_a_following_letter(self):
        # Second post-merge Codex review of PR #174/#190: the original
        # digit-adjacency guard above (`test_..._digit_run_not_mistaken`)
        # only checked a following DIGIT - but a malformed decade marker
        # followed by a LETTER slipped past it. `[..1900]/191XX` (a doubled
        # marker) or `[..1900]/191Xfoo` used to match only the well-formed
        # "191X" prefix and leave the rest dangling, translating a genuinely
        # malformed interval into garbled prose ("before 1900 to 1910sX")
        # instead of leaving the whole thing untouched.
        out = site._scrub_internal_encoding('Span: [..1900]/191XX, per the deed.')
        self.assertIn('[..1900]/191XX', out)
        self.assertNotIn('before', out)
        self.assertNotIn('1910sX', out)
        out2 = site._scrub_internal_encoding('Span: [..1900]/191Xfoo, per the deed.')
        self.assertIn('[..1900]/191Xfoo', out2)
        self.assertNotIn('before', out2)
        # The mirrored (leading-decade) shape is already protected by its
        # own required trailing `/[..` anchor, but pin it too - defense in
        # depth against that anchor ever loosening.
        out3 = site._scrub_internal_encoding('Span: 191XX/[..1900], per the deed.')
        self.assertIn('191XX/[..1900]', out3)
        self.assertNotIn('before', out3)

    def test_before_bracket_interval_decade_bound_rejects_qualifier_and_underscore(self):
        # Third post-merge Codex review of PR #174/#190/#197: the previous
        # round's `[0-9A-Za-z]`-based boundary still let a decade bound be
        # followed by a `?`/`~` qualifier or an underscore (neither is a
        # digit or an ASCII letter) and garble the result -
        # "[..1900]/191X?" became "before 1900 to 1910s?", even though a
        # decade never legitimately carries a qualifier in this dialect (an
        # ordinary year/month/day DOES, via its own pq1/pq2 group, which is
        # why py1/py2's boundary must still allow one THROUGH after it's
        # already been consumed - only pdec1/pdec2 reject `?`/`~` outright).
        # A non-ASCII letter is the same gap by a different route (`\w` is
        # Unicode-aware, `[0-9A-Za-z]` never was).
        for suffix in ('?', '~', '_', 'é'):
            out = site._scrub_internal_encoding(f'Span: [..1900]/191X{suffix}, per the deed.')
            self.assertIn(f'[..1900]/191X{suffix}', out, suffix)
            self.assertNotIn('before', out, suffix)
        # The legitimate case must still translate: an ordinary year DOES
        # carry a real `?`/`~` qualifier in this dialect, consumed by pq1
        # before this boundary ever runs.
        out = site._scrub_internal_encoding('Span: [..1900]/1910?, per the deed.')
        self.assertIn('before 1900 to 1910', out)
        self.assertIn('unconfirmed', out)

    # -- round 4 (this round's Codex finding): a hyphen isn't `\w`/`?`/`~`,
    # -- and a leading LETTER was never checked at all - rounds 1-3 each
    # -- taught the boundary one more forbidden character and each round
    # -- left another gap. `_DATE_BEFORE_SLASH_RE` no longer tries to
    # -- enumerate forbidden boundary characters at all: it captures the
    # -- plain side permissively and lets `is_valid_edtf` - the same
    # -- authoritative validator this whole feature exists to respect -
    # -- decide validity on the fully-captured span.

    def test_before_bracket_interval_decade_bound_rejects_trailing_hyphen_suffix(self):
        # This round's fresh finding: `[..1900]/191X-05` - a decade marker
        # with a dangling, month-shaped `-05` suffix that is not a real EDTF
        # continuation of a decade at all - used to slip past the old
        # `(?![\w?~])` boundary (a hyphen is neither a word character nor
        # `?`/`~`) and render as the nonsensical "before 1900 to 1910s-05".
        # The permissive capture now sweeps `-05` into the same candidate
        # span as `191X`, `is_valid_edtf('191X-05')` rejects it (a decade
        # never takes a `-MM` suffix), and the WHOLE match is left untouched.
        out = site._scrub_internal_encoding('Span: [..1900]/191X-05, per the deed.')
        self.assertIn('[..1900]/191X-05', out)
        self.assertNotIn('before', out)
        self.assertNotIn('1910s', out)

    def test_before_bracket_interval_decade_bound_not_swallowed_by_a_leading_letter(self):
        # This round's other fresh finding: `A191X/[..1900]` - a decade
        # token glued to a PRECEDING letter, e.g. mid-identifier. The old
        # `(?<!\d)` boundary only ever rejected a preceding DIGIT, never a
        # preceding letter or underscore, so this shape's own decade token
        # was recognized and translated on its own even though it plainly
        # isn't standing alone as a real date value - "A1910s to before
        # 1900". The permissive capture now sweeps the leading `A` into the
        # same candidate span as `191X`, `is_valid_edtf('A191X')` rejects it,
        # and the WHOLE match is left untouched.
        out = site._scrub_internal_encoding('Span: A191X/[..1900], per the deed.')
        self.assertIn('A191X/[..1900]', out)
        self.assertNotIn('before', out)
        self.assertNotIn('1910s', out)
        # Same shape with an ordinary year instead of a decade, and with an
        # underscore instead of a letter, to confirm this isn't decade- or
        # letter-specific.
        out2 = site._scrub_internal_encoding('Span: foo1910/[..1900], per the deed.')
        self.assertIn('foo1910/[..1900]', out2)
        self.assertNotIn('before', out2)
        out3 = site._scrub_internal_encoding('Span: _1910/[..1900], per the deed.')
        self.assertIn('_1910/[..1900]', out3)
        self.assertNotIn('before', out3)

    def test_before_bracket_interval_trailing_letters_glued_onto_valid_year_left_untouched(self):
        # Mirrors the decade-specific hyphen-suffix finding above for the
        # ordinary year/month/day shape: `[..1900]/1910-foo` is not a real
        # EDTF continuation (`-foo` is not a valid month), so the whole
        # interval - not just a "before 1900 to 1910" reading with "-foo"
        # dangling after it - is left exactly as written.
        out = site._scrub_internal_encoding('Span: [..1900]/1910-foo, per the deed.')
        self.assertIn('[..1900]/1910-foo', out)
        self.assertNotIn('before', out)

    def test_before_bracket_interval_extra_trailing_component_left_untouched(self):
        # A fourth `-06` after a complete year-month-day is not valid EDTF
        # (only year, year-month, and year-month-day are recognised) - the
        # permissive capture sweeps it in and `is_valid_edtf` rejects the
        # whole thing, rather than translating just the first three
        # components and leaving "-06" dangling.
        out = site._scrub_internal_encoding('Span: [..1900]/1910-05-15-06, per the deed.')
        self.assertIn('[..1900]/1910-05-15-06', out)
        self.assertNotIn('before', out)

    def test_before_bracket_interval_valid_bound_not_over_consumed_by_following_prose(self):
        # The other direction this redesign must get right: the permissive
        # capture must stop at the first character that can never be part of
        # a real EDTF token, so a valid interval immediately followed by
        # ordinary prose - including the word "to", which also appears in
        # this function's OWN "X to Y" wording - never has that prose swept
        # into the date token itself.
        out = site._scrub_internal_encoding('They lived there [..1900]/1910 to Fairview.')
        self.assertIn('before 1900 to 1910 to Fairview', out)
        out2 = site._scrub_internal_encoding('Span: [..1900]/1910, Fairview nearby.')
        self.assertIn('before 1900 to 1910, Fairview nearby', out2)

    def test_before_bracket_interval_extra_slash_segment_left_untouched(self):
        # Round 5 (post-merge Codex review): `[..1900]/191X/192X` is a
        # genuinely malformed THREE-part value - EDTF intervals are always
        # two-sided - but the round-4 capture stopped dead at the SECOND
        # slash (`/` was not yet part of the permissive character class),
        # so it captured only "191X" - a real, validly-shaped decade all on
        # its own - and translated it clean, leaving "/192X" dangling next
        # to the result ("before 1900 to 1910s/192X"). Including `/` in the
        # capture closes the gap the same way every other round did, but
        # with one extra wrinkle this test also pins: `is_valid_edtf`
        # alone is not enough to validate the plain side once `/` can be
        # part of what it captures, because "191X/192X" (decade to decade,
        # no brackets) is a perfectly valid EDTF interval IN ITS OWN RIGHT
        # - a true fact about that substring, just not the question being
        # asked here (the plain side must be a single BOUND, never a
        # nested interval). A bare `/` anywhere in the captured plain text
        # is rejected outright before `is_valid_edtf` is even consulted.
        out = site._scrub_internal_encoding('Span: [..1900]/191X/192X, per the deed.')
        self.assertIn('[..1900]/191X/192X', out)
        self.assertNotIn('before', out)
        self.assertNotIn('1910s', out)
        # Same shape with ordinary years instead of decades.
        out2 = site._scrub_internal_encoding('Span: [..1900]/1910/1920, per the deed.')
        self.assertIn('[..1900]/1910/1920', out2)
        self.assertNotIn('before', out2)
        # Two SEPARATE, genuinely valid intervals near each other in one
        # sentence must still each translate independently - the fix must
        # not make one bleed into or block the other.
        out3 = site._scrub_internal_encoding(
            'The family lived there [..1900]/1910 and traveled 1920/[..1930] too.')
        self.assertIn('before 1900 to 1910', out3)
        self.assertIn('1920 to before 1930', out3)

    def test_before_plain_first_interval_extra_slash_segment_left_untouched(self):
        # Round 6 (post-merge Codex review, finding 1): the mirror image of
        # the test above. Round 5 rejected `[..1900]/191X/192X`
        # (bracket-first, extra trailing part) outright because `plain1` is
        # unanchored on the right and swallows the whole remaining run into
        # one span that fails validation. But `1910/[..1900]/1920`
        # (PLAIN-first, with a trailing `/1920` after the bracket) has no
        # such right-side anchor on the old `plain2` alternative, which
        # stopped looking the moment it found ANY prefix immediately
        # followed by `/[..1900]` - so it used to translate the leading
        # "1910" and the bracket together and leave "/1920" dangling right
        # next to the result ("1910 to before 1900/1920"), a hybrid exactly
        # as broken as the shape round 5 fixed. The fix must leave the WHOLE
        # malformed value untouched, not just stop the partial translation
        # from happening via one specific code path - a bracket-first
        # attempt starting mid-string (ignoring the leading "1910/") could
        # otherwise produce the same class of partial translation through
        # the OTHER alternative instead.
        out = site._scrub_internal_encoding('Span: 1910/[..1900]/1920, per the deed.')
        self.assertIn('1910/[..1900]/1920', out)
        self.assertNotIn('before', out)
        # Same shape with ordinary years instead of decades, and with the
        # extra segment on the LEADING side (two plain parts before one
        # bracket) - both already covered by the existing embedded-`/`
        # rejection, pinned here for the plain-first orientation too.
        out2 = site._scrub_internal_encoding('Span: 1920/[..1900]/1910, per the deed.')
        self.assertIn('1920/[..1900]/1910', out2)
        self.assertNotIn('before', out2)
        out3 = site._scrub_internal_encoding('Span: 1920/1910/[..1900], per the deed.')
        self.assertIn('1920/1910/[..1900]', out3)
        self.assertNotIn('before', out3)
        # Two SEPARATE, genuinely valid intervals of this orientation near
        # each other in one sentence must still each translate
        # independently.
        out4 = site._scrub_internal_encoding(
            'The family lived there 1900/[..1910] and traveled 1920/[..1930] too.')
        self.assertIn('1900 to before 1910', out4)
        self.assertIn('1920 to before 1930', out4)

    def test_before_plain_first_long_unmatched_run_is_not_quadratic(self):
        # Round 6 (post-merge Codex review, finding 2): the old `plain2`
        # alternative was `(?P<plain2>[\w?~/-]+)/\[\.\.` - an unanchored
        # greedy capture with a required literal suffix. On a long run of
        # eligible characters with no real bracket anywhere in reach (a
        # garbled OCR line, a pasted URL-like string - plausible content for
        # a hand-typed source note), the regex engine greedily consumed the
        # rest of the run and backtracked it one character at a time at
        # EVERY one of the run's start positions looking for a `/[..` that
        # was never going to appear - O(n) work repeated at O(n) positions,
        # O(n^2) overall. Measured at ~3s for a 20,000-character run on the
        # pre-fix code (versus ~2ms after the fix below) - long enough that
        # a source note containing a few such runs could make `fha site`
        # appear to hang.
        #
        # First, a structural pin directly on the fix rather than on
        # timing: the plain-first alternative no longer captures its
        # leading text inside the regex at all (see
        # `_DATE_BEFORE_SLASH_RE`'s comment and
        # `_translate_date_before_slash`'s docstring for why - the prefix is
        # recovered afterward by a plain backward walk instead), so the
        # `plain2` group name this backtracking used to hang off of no
        # longer exists.
        self.assertNotIn('plain2', site._DATE_BEFORE_SLASH_RE.groupindex)

        # Second, the real-world symptom: a long non-matching run must
        # scrub in well under a second, not several seconds. The bound here
        # is deliberately generous (the fixed code actually finishes in a
        # couple of milliseconds) so this isn't sensitive to a slow CI
        # machine - it only needs to be tight enough to fail decisively on
        # the old O(n^2) behavior.
        long_run = 'a1' * 10000  # 20,000 chars: letters, digits, no bracket
        start = time.perf_counter()
        out = site._scrub_internal_encoding(long_run)
        elapsed = time.perf_counter() - start
        self.assertEqual(out, long_run)  # nothing to translate - left as-is
        self.assertLess(elapsed, 2.0,
                         f'scrubbing a {len(long_run)}-char non-matching run took {elapsed:.2f}s')

        # A real interval must still translate correctly even when
        # surrounded by a large volume of this same kind of noise on both
        # sides - the fix must not have traded speed for a correctness
        # regression on the shape it still needs to recognize.
        noisy = 'a1' * 5000 + ' 1900/[..1910] ' + 'a1' * 5000
        start = time.perf_counter()
        out2 = site._scrub_internal_encoding(noisy)
        elapsed2 = time.perf_counter() - start
        self.assertIn('1900 to before 1910', out2)
        self.assertLess(elapsed2, 2.0,
                         f'scrubbing noise around one real interval took {elapsed2:.2f}s')

    def test_standalone_before_bracket_still_translates(self):
        # Guards that the finding-5 interval fix doesn't overreach: a
        # bracket that is NOT adjacent to a slash still translates normally.
        out = site._scrub_internal_encoding('They emigrated [..1905], settling nearby.')
        self.assertIn('before 1905', out)
        self.assertNotIn('[..1905]', out)

    def test_link_target_with_before_bracket_stays_a_working_link(self):
        # Finding 3: scrubbing the whole raw block BEFORE `_inline_html`
        # identified markdown links rewrote a `[..YYYY]`-shaped substring
        # INSIDE the URL, inserting a space that broke `_INLINE_RE`'s link
        # match entirely - the link rendered as dead literal text, not a
        # link at all.
        ident = lambda t: f'TOK({t})'  # noqa: E731
        out = site._prose_to_html(
            '[record](https://example.test/search/[..1905])', ident)
        self.assertIn('<a href="https://example.test/search/[..1905]">record</a>', out)
        self.assertNotIn('before 1905', out)

    def test_link_target_with_claim_id_paren_not_silently_truncated(self):
        # Finding 3, the claim-id case: the old order let
        # `_CLAIM_ID_PAREN_RE` silently DELETE a "(C-xxxxxxxxxx)" chunk out
        # of the URL before the link was ever matched, producing a link
        # that looked well-formed but silently pointed at the wrong
        # (truncated) target. The id must survive inside the href.
        #
        # P2 (PR #158 follow-up), the test-quality half: this test used to
        # only assert the id substring survived SOMEWHERE in the output -
        # which passed even though `_INLINE_RE`'s `lurl` group stopped at
        # the claim id's OWN closing paren (it did not count balanced
        # parens), producing a link that was still corrupted:
        # `<a href="...ref=(C-4kx9m2p7qr">record</a>)` - a TRUNCATED href
        # (missing its closing paren) plus a stray trailing ')' leaking as
        # literal text after `</a>`. Assert the complete, single anchor tag
        # (full href, no trailing ')') rather than substring presence.
        ident = lambda t: f'TOK({t})'  # noqa: E731
        out = site._prose_to_html(
            '[record](https://example.test/search?ref=(C-4kx9m2p7qr))', ident)
        self.assertEqual(
            out,
            '<p><a href="https://example.test/search?ref=(C-4kx9m2p7qr)">record</a></p>')

    def test_link_display_text_is_still_scrubbed(self):
        # The finding-3 fix protects the URL TARGET only - a link's visible
        # label is reader-facing prose like any other and must still be
        # scrubbed.
        ident = lambda t: f'TOK({t})'  # noqa: E731
        out = site._prose_to_html(
            '[The record (C-4kx9m2p7qr)](https://example.test/page)', ident)
        self.assertNotIn('C-4kx9m2p7qr', out)
        self.assertIn('<a href="https://example.test/page">The record</a>', out)

    def test_wikilink_display_label_claim_id_is_scrubbed(self):
        # P2 (PR #158 follow-up): a LABELED wikilink's display text
        # (`[[S-id|label]]`) is reader-facing prose exactly like a markdown
        # link's label (see test_link_display_text_is_still_scrubbed above) -
        # it must be scrubbed of an internal claim-id parenthetical before it
        # reaches render_token. The wikilink TARGET must stay untouched so
        # the link still resolves.
        seen = {}

        def render_token(tok, disp=None):
            seen['tok'], seen['disp'] = tok, disp
            return f'TOK({tok}|{disp})'

        out = site._prose_to_html(
            '[[S-1111111111|the record (C-4kx9m2p7qr)]]', render_token)
        self.assertNotIn('C-4kx9m2p7qr', out)
        self.assertEqual(seen['tok'], 'S-1111111111')       # target untouched
        self.assertNotIn('C-4kx9m2p7qr', seen['disp'] or '')

    # -- #167 (Codex P2 findings left over from PR #158) --

    def test_wikilink_label_with_date_bracket_notation_still_links(self):
        # #167 finding 2 (privacy-adjacent): a wikilink display label that
        # legitimately contains SPEC §11 before-date notation, e.g.
        # `record filed [..1905]`, used to trip `_INLINE_RE`'s `wdisp` group
        # (`[^\[\]]*` cannot match ANY bracket character) - the whole
        # `[[...]]` construct then failed to match as a wikilink at all and
        # fell through as ordinary literal text, which only gets HTML-
        # escaped, never scanned for bare ids. The raw internal source id
        # leaked onto the page, unlinked and unscrubbed. Assert the FULL
        # pipeline: a real citation link is produced (render_token is
        # actually called, proving `_INLINE_RE` matched the wikilink
        # alternative), its label comes back scrubbed AND humanized, and the
        # raw id string appears nowhere unlinked in the output.
        seen = {}

        def render_token(tok, disp=None):
            seen['tok'], seen['disp'] = tok, disp
            return f'<a href="../sources/{tok}.html">{disp}</a>'

        out = site._prose_to_html(
            '[[S-1111111111|record filed [..1905]]]', render_token)
        self.assertEqual(seen['tok'], 'S-1111111111')
        self.assertEqual(seen['disp'], 'record filed before 1905')
        self.assertIn('<a href="../sources/S-1111111111.html">record filed before 1905</a>', out)
        # The raw id must not appear anywhere OUTSIDE the link render_token
        # itself produced - i.e. not leaked as unlinked literal text.
        self.assertEqual(out.count('S-1111111111'), 1)
        self.assertNotIn('[..1905]', out)

    def test_wikilink_plain_label_unaffected_by_bracket_tolerant_wdisp(self):
        # #167 finding 2 regression guard: an ordinary label with no
        # brackets at all must behave exactly as before the `wdisp` widening.
        seen = {}

        def render_token(tok, disp=None):
            seen['tok'], seen['disp'] = tok, disp
            return f'TOK({tok}|{disp})'

        out = site._prose_to_html('[[S-1111111111|plain label]]', render_token)
        self.assertEqual(seen['tok'], 'S-1111111111')
        self.assertEqual(seen['disp'], 'plain label')
        self.assertIn('TOK(S-1111111111|plain label)', out)

    def test_wikilink_bracket_label_does_not_swallow_following_text(self):
        # #167 finding 2, greediness guard: the bracket-tolerant `wdisp`
        # must stop at the wikilink's OWN closing `]]` rather than reach
        # past it into unrelated bracketed text later in the same block.
        def render_token(tok, disp=None):
            return f'TOK({tok}|{disp})'

        out = site._prose_to_html(
            '[[S-1111111111|see [bar] here]] and then [S-2222222222] too.', render_token)
        self.assertIn('TOK(S-1111111111|see [bar] here)', out)
        self.assertIn('TOK(S-2222222222|None)', out)     # legacy [ID] token still parses after

    # -- adversarial review follow-up on #167 (both findings incomplete) --

    def test_wikilink_missing_close_bracket_does_not_leak_id(self):
        # Problem 1 repro 1: `wdisp`'s one-level bracket tolerance (#167
        # finding 2) does not save a construct with genuinely UNBALANCED
        # brackets - here the label's own `[oops]` closes, but the
        # wikilink's own trailing `]]` is missing one `]`. No fixed-depth
        # regex can match this as a wikilink, so it falls through as
        # literal text; the DEFENSE-IN-DEPTH backstop (`_BARE_ID_RE`) must
        # still keep the raw source id off the page.
        out = site._inline_html('[[S-1111111111|text [oops]]', lambda t, d=None: t)
        self.assertNotIn('S-1111111111', out)
        self.assertIn('[record]', out)

    def test_wikilink_swapped_bracket_order_does_not_leak_id(self):
        # Problem 1 repro 2: `][` in that order (not a balanced `[...]`
        # unit at all) - same failure mode, same backstop.
        out = site._inline_html('[[S-1111111111|text ][ stuff]]', lambda t, d=None: t)
        self.assertNotIn('S-1111111111', out)
        self.assertIn('[record]', out)

    def test_wikilink_nested_two_levels_does_not_leak_id(self):
        # Problem 1 repro 3: nesting two levels deep is past what ANY
        # fixed-depth regex (including the one-level-tolerant `wdisp`) can
        # balance - same failure mode, same backstop.
        out = site._inline_html('[[S-1111111111|text [a[b]c]]]', lambda t, d=None: t)
        self.assertNotIn('S-1111111111', out)
        self.assertIn('[record]', out)

    def test_markdown_link_label_bracket_notation_does_not_leak_id(self):
        # Problem 1 repro 4: the IDENTICAL vulnerability in `ltext` (a
        # markdown link's label), which - unlike `wdisp` - had never been
        # widened at all before this fix. Widening `ltext` the same way
        # `wdisp` was widened (#167 finding 2 continued) means this
        # particular one-level-nested shape now matches as a REAL, WORKING
        # link - a strictly better outcome than falling through to the
        # backstop - with the label's bare id still caught and redacted by
        # the same backstop that protects a failed-match run.
        out = site._inline_html(
            '[see S-1111111111 [..1905]](https://example.test/x)', lambda t, d=None: t)
        self.assertNotIn('S-1111111111', out)
        self.assertEqual(
            out, '<a href="https://example.test/x">see [record] before 1905</a>')

    # -- Codex review of #167 finding 3 (wikilink-vs-markdown-link precedence) --

    def test_wikilink_followed_by_parens_not_swallowed_as_markdown_link(self):
        # Codex's exact repro: the `ltext` bracket-nesting widening (above)
        # made a `[[S-id|source]]` wikilink immediately followed by `(note)`
        # look, from the markdown-link alternative's perspective, like a
        # label consisting of one balanced-bracket unit followed by a URL -
        # `<a href="note">[S-1111111111|source]</a>`, losing the internal
        # citation entirely. Precedence must go to the wikilink: the citation
        # renders through `render_token` and `(note)` survives as literal
        # trailing text, matching the pre-widening behaviour.
        def render_token(tok, disp=None):
            return f'<a href="../sources/{tok}.html">{disp}</a>'

        out = site._inline_html('[[S-1111111111|source]](note)', render_token)
        self.assertEqual(
            out, '<a href="../sources/S-1111111111.html">source</a>(note)')

    def test_genuine_markdown_link_still_works_after_wikilink_precedence_fix(self):
        # An ordinary markdown link (no embedded `[[...]]` at all) must be
        # completely unaffected by giving the wikilink alternative
        # precedence.
        out = site._inline_html('[label](https://example.test/x)', lambda t, d=None: t)
        self.assertEqual(out, '<a href="https://example.test/x">label</a>')

    def test_markdown_link_label_with_single_bracket_date_notation_still_works(self):
        # The tension the precedence fix has to resolve: a markdown-link
        # label that legitimately STARTS with one bracketed unit (the #167
        # finding-2-continued widening's whole point) - here SPEC §11
        # before-date notation right at the front of the label - must still
        # match as a markdown link, not be mistaken for a wikilink start
        # just because it also begins with `[`. The wikilink alternative
        # requires an immediate `]]` to close, which this shape never has
        # (only one `]` follows the date bracket, then more label text), so
        # it correctly falls through to the markdown-link alternative.
        out = site._inline_html('[see [..1900] record](url)', lambda t, d=None: t)
        self.assertEqual(out, '<a href="url">see before 1900 record</a>')

    def test_bare_id_backstop_does_not_fire_inside_a_matched_targets_own_id(self):
        # The backstop must never re-touch or corrupt an id `_INLINE_RE`
        # already correctly turned into a real citation link - it only ever
        # sees a construct's LABEL (or literal text between constructs),
        # never a link/wikilink/token's own TARGET. A wikilink whose LABEL
        # happens to mention a *different* id as plain descriptive text
        # exercises both halves of that invariant at once: the real target
        # (`S-2222222222`) must resolve to a normal working link, while the
        # incidental bare id sitting in the label text still gets redacted.
        seen = {}

        def render_token(tok, disp=None):
            seen['tok'], seen['disp'] = tok, disp
            return f'TOK({tok}|{disp})'

        out = site._inline_html(
            '[[S-2222222222|S-1111111111 mentioned]]', render_token)
        self.assertEqual(seen['tok'], 'S-2222222222')          # target untouched
        self.assertNotIn('S-1111111111', out)
        self.assertIn('[record] mentioned', out)

    def test_claim_id_paren_before_bold_keeps_separating_space(self):
        # #167 finding 1: `_scrub_internal_encoding` runs per literal-text
        # RUN inside `_inline_html`'s loop. When a claim-id parenthetical
        # sits at the very END of a run that is immediately followed - with
        # no space of its own - by a DIFFERENT matched inline construct
        # (here, `**bold**`), the substring handed to
        # `_scrub_internal_encoding` ends exactly at the match, so
        # `_strip_claim_id_paren`'s own "what follows?" check saw nothing
        # and dropped the separating space entirely - "record" and
        # "confirms" welded together with no space between them.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('The record (C-4kx9m2p7qr)**confirms**', ident)
        self.assertEqual(out, 'The record <strong>confirms</strong>')

    def test_claim_id_paren_before_markdown_link_keeps_separating_space(self):
        # #167 finding 1, the symmetric case named in the issue: the same
        # glue happens right before a markdown link.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html(
            'The record (C-4kx9m2p7qr)[confirms](https://example.test)', ident)
        self.assertEqual(out, 'The record <a href="https://example.test">confirms</a>')

    def test_claim_id_paren_before_wikilink_keeps_separating_space(self):
        # #167 finding 1: the adjacency bug applies to ANY matched inline
        # construct following with no gap, not just bold/markdown-link -
        # including a wikilink, whose rendered HTML is opaque to
        # `_inline_html` (it cannot peek inside `render_token`'s output).
        def render_token(tok, disp=None):
            return f'<a>{tok}</a>'

        out = site._inline_html('The record (C-4kx9m2p7qr)[[S-1111111111]]', render_token)
        self.assertEqual(out, 'The record <a>S-1111111111</a>')

    def test_claim_id_paren_spacing_fix_does_not_double_space_at_boundary(self):
        # #167 finding 1 must not overcorrect: when a real space already
        # separates the parenthetical from the following construct, no
        # second space is inserted.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('The record (C-4kx9m2p7qr) **confirms**', ident)
        self.assertEqual(out, 'The record <strong>confirms</strong>')

    def test_claim_id_paren_at_true_end_of_block_still_drops_cleanly(self):
        # #167 finding 1 regression guard: when nothing follows the
        # parenthetical at all (the TRUE end of the block, not merely the
        # end of one internal literal-text run), the old "drop with no
        # trailing space" behavior is unaffected - there is no boundary
        # character to consult and none is invented.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('The record (C-4kx9m2p7qr)', ident)
        self.assertEqual(out, 'The record')

    # -- adversarial review follow-up on #167 finding 1 (boundary sentinel) --

    def test_claim_id_paren_before_bold_starting_with_punctuation_no_space(self):
        # Problem 2 repro 1: the prior fix's `_INLINE_BOUNDARY_CHAR`
        # sentinel always claimed "a word character follows," so a space
        # got inserted even when the bold text's REAL first character is
        # punctuation. The real first character (`m.group('bold')[0]`) must
        # be used instead, so no space is added before "!important".
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('(C-4kx9m2p7qr)**!important**', ident)
        self.assertEqual(out, '<strong>!important</strong>')

    def test_claim_id_paren_before_markdown_link_starting_with_punctuation_no_space(self):
        # Problem 2 repro 2: same regression, a markdown link whose label
        # starts with punctuation.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('(C-4kx9m2p7qr)[!see](https://example.test)', ident)
        self.assertEqual(out, '<a href="https://example.test">!see</a>')

    def test_claim_id_paren_before_wikilink_label_starting_with_punctuation_no_space(self):
        # Problem 2 repro 3: same regression, a wikilink whose display
        # label starts with punctuation.
        def render_token(tok, disp=None):
            return f'<a>{disp}</a>'

        out = site._inline_html('(C-4kx9m2p7qr)[[S-1111111111|!see]]', render_token)
        self.assertEqual(out, '<a>!see</a>')

    # -- Codex review of #167 finding 2 (boundary sentinel used the RAW label) --

    def test_claim_id_paren_before_markdown_link_label_starting_with_date_bracket(self):
        # Codex's exact repro: the boundary check used to peek `ltext`'s RAW
        # first character (here `[`, from embedded `[..1905]` date
        # notation - not alphanumeric) instead of the SCRUBBED label's first
        # character (`b`, from "before 1905" - alphanumeric, once
        # `_DATE_BEFORE_RE` has translated the bracket). The raw peek wrongly
        # concluded no space was needed, so "The record" and "before 1905
        # confirms" ran together with no separating space. The boundary must
        # be computed from the scrubbed label, exactly as the wikilink
        # branch already does for `wdisp`.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html(
            'The record (C-4kx9m2p7qr)[[..1905] confirms](https://x)', ident)
        self.assertEqual(
            out, 'The record <a href="https://x">before 1905 confirms</a>')

    def test_claim_id_paren_before_bold_starting_with_date_bracket(self):
        # Codex: "the bold branch has the same defect" - identical repro,
        # `**bold**` instead of a markdown link.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('(C-4kx9m2p7qr)**[..1905] confirms**', ident)
        self.assertEqual(out, ' <strong>before 1905 confirms</strong>')

    def test_bare_id_redaction_reinserts_missing_space(self):
        # `_BARE_ID_LABEL` is never dropped to nothing (unlike a claim-id
        # paren), but it still ends in a non-word `]` - the same welding
        # risk applies when a bare id sits at the very end of a literal-text
        # run immediately followed by a different matched construct with no
        # gap of its own.
        ident = lambda t, d=None: t  # noqa: E731
        out = site._inline_html('See S-1111111111**note**', ident)
        self.assertEqual(out, 'See [record] <strong>note</strong>')

    def test_bare_id_redaction_does_not_double_space(self):
        # Mirrors `_strip_claim_id_paren`'s own no-double-space guard: when
        # a real space (or punctuation) already follows the bare id, no
        # second space is inserted.
        out = site._scrub_internal_encoding('See S-1111111111 mentioned.')
        self.assertEqual(out, 'See [record] mentioned.')
        out2 = site._scrub_internal_encoding('See S-1111111111.')
        self.assertEqual(out2, 'See [record].')

    def test_two_bare_ids_glued_together_both_redact(self):
        # Adversarial review: a plain non-alphanumeric boundary treats a
        # SECOND id butted directly against the first, with no separator at
        # all, as "embedded inside a longer word" - the same shape the
        # boundary is deliberately guarding an ordinary word against - so
        # neither id's lookaround could ever close and BOTH leaked verbatim.
        out = site._scrub_internal_encoding('S-1111111111S-2222222222')
        self.assertEqual(out, '[record] [record]')

    def test_three_bare_ids_glued_together_all_redact(self):
        out = site._scrub_internal_encoding('S-1111111111P-3333333333C-4444444444')
        self.assertEqual(out, '[record] [record] [record]')

    def test_bare_id_still_ignored_inside_an_ordinary_word(self):
        # The zero-separator adjacency fix must not reopen the hole it's
        # named after: an id-shaped substring genuinely embedded inside a
        # longer alphanumeric run (not another complete id butted against
        # it) stays untouched.
        out = site._scrub_internal_encoding('wordS-1111111111word')
        self.assertEqual(out, 'wordS-1111111111word')

    def test_boundary_char_reads_the_actual_render_not_the_label(self):
        # Adversarial review, round 3: `render_token` does not always honor
        # the display text it's handed - a wikilink naming a redacted living
        # person ignores `in_display` entirely and substitutes fixed
        # replacement markup instead. The label here (a bare citation id)
        # scrubs to `[record]`, starting with `[` - not a word character -
        # but the ACTUAL render is "Living Person", which very much is one.
        # Computing the boundary from the label said no space was needed;
        # computing it from the render (what a reader truly sees) says one
        # is. Without the fix, "The record" and "Living Person" run
        # together with no space between them.
        render_token = lambda t, d=None: '<span class="redacted">Living Person</span>'  # noqa: E731
        out = site._inline_html(
            'The record (C-4kx9m2p7qr)[[P-1111111111|S-2222222222]]', render_token)
        self.assertEqual(
            out, 'The record <span class="redacted">Living Person</span>')

    def test_boundary_char_from_render_does_not_double_space(self):
        # Mirror of the no-double-space guard: when the actual render starts
        # with punctuation (not a word character), no space is inserted -
        # even though the discarded label (starting with the word character
        # "M", from "Margaret") would have said one was needed.
        render_token = lambda t, d=None: '<span class="redacted">!withheld</span>'  # noqa: E731
        out = site._inline_html('The record (C-4kx9m2p7qr)[[S-1111111111|Margaret]]', render_token)
        self.assertEqual(out, 'The record<span class="redacted">!withheld</span>')


class WorkbenchModeTests(_Base):
    """Workbench mode (serve-only) adds editing chrome and provisional vitals,
    and NONE of it may leak into a standalone or plain-linked build (the plan-17
    symmetry rule). Also: workbench requires linked."""

    _CTX = {'port': 8765, 'csrf_token': 'abc123', 'review_count': 2, 'inbox_count': 1}

    def _run_wb(self, *, workbench=True, linked=True):
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        return site.run_site(self.archive_root, self.out_dir, linked=linked,
                             workbench=workbench, workbench_context=self._CTX)

    def test_workbench_requires_linked(self):
        self.conn.commit()
        r = site.run_site(self.archive_root, self.out_dir, linked=False, workbench=True)
        self.assertFalse(r.ok)

    def test_cp1252_person_record_does_not_crash_workbench_extras(self):
        # The workbench-only enrichment reads (`_provisional_vital`,
        # `_person_hypothesis_ties`, `_hypothesis_parent_ids`,
        # `_build_family_wings`'s hypothesis branch) already caught a bad
        # decode through a bare `except Exception` before this fix - this
        # proves the explicit `on_decode_error` wiring did not change that:
        # the page still builds and the human still gets at least one
        # readable, plain-language warning naming the file - never a raw
        # UnicodeDecodeError traceback out of any of them.
        self._seed_person('p-aaaaaaaaaa', 'Prov Person', tier='curated',
                          frontmatter_extra='birth: 1923')
        broken = self.archive_root / 'people' / 'person__test_p-aaaaaaaaaa.md'
        broken.write_bytes(
            ('---\nid: p-aaaaaaaaaa\nname: Prov Person\nbirth: 1923\n'
             '---\n\n## Biography\n\nBorn in Kraków.\n').encode('cp1252'))
        res = self._run_wb()
        self.assertTrue(res.ok, res.messages)
        self.assertTrue((self.out_dir / 'persons' / 'p-aaaaaaaaaa.html').exists())
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('estimate - unsourced', wb)   # provisional vital could not be read
        messages = res['messages']
        file_warnings = [m for m in messages if 'person__test_p-aaaaaaaaaa.md' in m]
        self.assertTrue(file_warnings, messages)
        self.assertTrue(all("isn't saved as UTF-8 text" in m for m in file_warnings),
                        file_warnings)
        self.assertFalse(any('codec' in m for m in messages), messages)

    def test_cp1252_stub_record_is_still_named_in_workbench(self):
        # Guards the reason `_hypothesis_parent_ids` and `_provisional_vital`
        # are allowed to stay silent about an undecodable file: workbench mode
        # builds a page for EVERY person in the index, stubs included, so
        # `_person_prose` names the file on that person's own page no matter
        # which ancestor walk reached them. If `prepare()`'s person_pages loop
        # ever stopped giving stubs a page, those silent sites would become a
        # real coverage gap and this test is what says so.
        self._seed_person('p-aaaaaaaaaa', 'Curated Kid', tier='curated')
        self._seed_person('p-bbbbbbbbbb', 'Stub Parent', tier='stub',
                          surname='Stub')
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb')
        broken = self.archive_root / 'people' / 'stub__test_p-bbbbbbbbbb.md'
        broken.write_bytes(
            ('---\nid: p-bbbbbbbbbb\nname: Stub Parent\n'
             '---\n\n## Biography\n\nBorn in Krak\u00f3w.\n').encode('cp1252'))
        res = self._run_wb()
        self.assertTrue(res.ok, res.messages)
        self.assertTrue((self.out_dir / 'persons' / 'p-bbbbbbbbbb.html').exists())
        messages = res['messages']
        self.assertTrue(
            any('stub__test_p-bbbbbbbbbb.md' in m and "isn't saved as UTF-8 text" in m
                for m in messages), messages)

    def test_provisional_vital_shows_in_workbench_only(self):
        # A curated person with an unsourced birth: estimate and no birth claim.
        self._seed_person('p-bbbbbbbbbb', name='Prov Person', living='false',
                          tier='curated', frontmatter_extra='birth: 1923')
        # Workbench: the estimate appears, marked.
        self._run_wb()
        wb = self._read('persons/p-bbbbbbbbbb.html')
        self.assertIn('estimate - unsourced', wb)
        self.assertIn('fha serve', wb)          # serve bar
        self.assertIn('name="fha-csrf"', wb)     # CSRF meta
        # One source of truth (_lib.PROVISIONAL_VITAL_FIELDS): the same set that
        # decides which vitals get a provisional slot is handed to workbench.js
        # as a meta tag, sorted so the content is deterministic across runs.
        self.assertIn('<meta name="fha-provisional" content="birth death">', wb)
        # Standalone build of the SAME archive: none of it.
        import shutil as _sh
        _sh.rmtree(self.out_dir, ignore_errors=True)
        self._run(linked=False)
        std = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('estimate - unsourced', std)
        self.assertNotIn('fha serve', std)
        self.assertNotIn('name="fha-csrf"', std)
        self.assertNotIn('name="fha-provisional"', std)

    def test_vital_edit_links_on_every_summary_row(self):
        # Owner decision, live review 2026-07-16 (reversing the round-2 PR #30
        # removal): EVERY summary row carries an edit affordance, per the
        # approved wireframe. A SOURCED vital's edit opens the CLAIM editor
        # (tpl-claim-edit) with the claim id + current data prefilled - the
        # claim context whose absence justified the earlier removal - so
        # editing changes the actual fact instead of minting a duplicate.
        self._seed_person('p-aaaaaaaaaa', name='Accepted Person', living='false',
                          tier='curated', frontmatter_extra='birth: 1899')
        self._seed_source('s-1111111111', 'Birth Record')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', '1900',
                         status='accepted', date_edtf='1900', persons=('p-aaaaaaaaaa',))
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        # The accepted claim wins over the frontmatter estimate (existing
        # contract) - and its edit link carries the claim's own context.
        self.assertNotIn('estimate - unsourced', wb)
        self.assertIn('wb-vital-edit', wb)
        self.assertIn('tpl-claim-edit', wb)
        self.assertIn('c-1111111111', wb)
        self.assertIn('data-wb-prefill', wb)

        self._seed_person('p-bbbbbbbbbb', name='Provisional Person', living='false',
                          tier='curated', frontmatter_extra='birth: 1923')
        self._run_wb()
        prov = self._read('persons/p-bbbbbbbbbb.html')
        self.assertIn('estimate - unsourced', prov)
        self.assertIn('wb-vital-edit', prov)
        # A vital with neither claim nor estimate gets a visible "not
        # recorded" row with a one-click add (wireframe).
        self.assertIn('not recorded', prov)

    def test_provisional_place_only_estimate_still_gets_a_row(self):
        # P2 codex finding (round 1, PR #31): a birth_place: with no birth:
        # (the normal "born in Kansas, no idea when" family knowledge the
        # set-estimate flags write) used to emit no row at all.
        self._seed_person('p-dddddddddd', name='Place Only', living='false',
                          tier='curated', frontmatter_extra='birth_place: Kansas')
        self._run_wb()
        wb = self._read('persons/p-dddddddddd.html')
        self.assertIn('estimate - unsourced', wb)
        self.assertIn('Kansas', wb)

    def test_provisional_prefill_keeps_date_and_place_separate(self):
        # The folded display string ("1923 - Kansas") must never reach the
        # edit modal's mdate field - person.estimate refuses it as a date.
        # The prefill carries mdate and mplace independently.
        self._seed_person('p-eeeeeeeeee', name='Date And Place', living='false',
                          tier='curated',
                          frontmatter_extra='birth: 1923\nbirth_place: Kansas')
        self._run_wb()
        wb = self._read('persons/p-eeeeeeeeee.html')
        self.assertIn('estimate - unsourced', wb)
        # Display still joins them for reading...
        self.assertIn('1923', wb)
        self.assertIn('Kansas', wb)
        # ...but the prefill JSON has them as separate fields.
        self.assertIn('"mdate": "1923"', wb)
        self.assertIn('"mplace": "Kansas"', wb)
        self.assertNotIn('"mdate": "1923 - Kansas"', wb)

    def test_provisional_vital_reads_the_record_once_per_person(self):
        # _provisional_vital's own docstring says it "runs up to four times
        # per page (birth/death x date/place)" - and, before this fix, each
        # call independently did a fresh read_record() (full file read +
        # YAML/markdown parse) of the SAME person record, discarding the
        # parse the previous call had just done. One parse per person per
        # build is enough; _person_summary asks for all four fields off the
        # SAME frontmatter snapshot.
        self._seed_person('p-aaaaaaaaaa', 'Prov Person', living='false', tier='curated',
                          frontmatter_extra=('birth: 1923\nbirth_place: Kansas\n'
                                             'death: 1990\ndeath_place: Texas'))
        builder = site._SiteBuilder(self.conn, self.archive_root, {}, self.out_dir,
                                    linked=True, workbench=True)
        builder.prepare()
        with unittest.mock.patch.object(
            site, 'read_record', wraps=site.read_record
        ) as spy:
            for field in ('birth', 'birth_place', 'death', 'death_place'):
                builder._provisional_vital('p-aaaaaaaaaa', field)
        self.assertEqual(spy.call_count, 1)

    def test_note_entry_edit_payload_is_the_as_written_text(self):
        # P2 codex finding (round 2, PR #31): the per-entry Stories/Research
        # edit buttons built old_text from the DISPLAY-filtered section, but
        # person.edit_note matches the exact on-disk paragraph - an entry
        # carrying an AI-ACCEPTED provenance marker or sitting in a private
        # fence could never be matched ("entry not found"), and the
        # replacement seed had the markers laundered away. The payload must
        # be the entry as written; only the rendered HTML is filtered.
        body = ('# Priya\n## Stories\n\n'
                'A kept memory. <!-- AI-ACCEPTED 2026-06-01 claude-x - v1 (accepted 2026-06-20) -->\n\n'
                '<!-- private -->\n\n'
                'A private story.\n\n'
                '<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Priya Rao', tier='curated', body=body)
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        # Both entries are shown, markers stripped from the rendered prose.
        rendered = wb.split('<template id="tpl-confirm">')[0]
        self.assertIn('A kept memory.', rendered)
        self.assertIn('A private story.', rendered)
        self.assertNotIn('&lt;!-- AI-ACCEPTED', rendered.split('data-wb-args')[0])
        # The edit payload (data-wb-args old_text / prefill text) carries the
        # marker exactly as written (tojson escapes '<' as <).
        self.assertIn('A kept memory. \\u003c!-- AI-ACCEPTED', wb)

    def test_hypothesis_parent_fills_the_pedigree_slot(self):
        # P2 codex finding (round 3, PR #31): a parent added through the
        # add-family flow lives only as a frontmatter hypothesis (never
        # indexed), so the pedigree's slot map - built from indexed
        # accepted edges - still drew 'Unknown - add' and a second click
        # minted a duplicate parent stub. In workbench mode the hypothesis
        # parent occupies the slot, visibly tagged; standalone stays
        # claims-only.
        rel = ('relationships:\n'
               '  - to: "[[p-bbbbbbbbbb|Hyp Parent]]"\n'
               '    type: parent\n'
               '    status: hypothesis')
        self._seed_person('p-aaaaaaaaaa', name='Child Person', living='false',
                          tier='curated', frontmatter_extra=rel)
        self._seed_person('p-bbbbbbbbbb', name='Hyp Parent', living='false',
                          tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        from test_site_family_tree import flat_hourglass, tree_data
        self.assertRegex(flat_hourglass(tree_data(wb)['hourglass']),
                         r'<parents><b shown[^>]* hypothesis>Hyp Parent</b>')
        # The add-family lookup's generic '+ create' suppression travels on
        # the modal markup (data-wb-nocreate) - creation belongs to the
        # modal's own typed-name path (round-3 codex sibling finding).
        self.assertIn('data-wb-nocreate', wb)
        # Standalone build of the same archive: the unsourced tie stays home.
        import shutil as _sh
        _sh.rmtree(self.out_dir, ignore_errors=True)
        self._run(linked=False)
        std = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('"hypothesis"', std)
        self.assertNotIn('Hyp Parent', std)

    def test_hypothesis_spouse_and_child_join_the_chart_wings(self):
        # P2 codex finding (round 5, PR #31): the add-family flow's spouse/
        # child hypotheses showed on the family strip but the chart's wings
        # read only the indexed (claim-backed) relationships table, so the
        # just-added family member was invisible in the Family chart. In
        # workbench mode they join the wings as dashed ped-hypothesis cards;
        # standalone stays claims-only.
        rel = ('relationships:\n'
               '  - to: "[[p-bbbbbbbbbb|Hyp Spouse]]"\n'
               '    type: spouse\n'
               '    status: hypothesis\n'
               '  - to: "[[p-cccccccccc|Hyp Child]]"\n'
               '    type: child\n'
               '    status: hypothesis')
        self._seed_person('p-aaaaaaaaaa', name='Subject Person', living='false',
                          tier='curated', frontmatter_extra=rel)
        self._seed_person('p-bbbbbbbbbb', name='Hyp Spouse', living='false',
                          tier='curated')
        self._seed_person('p-cccccccccc', name='Hyp Child', living='false',
                          tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        from test_site_family_tree import flat_hourglass, tree_data
        hour = flat_hourglass(tree_data(wb)['hourglass'])
        self.assertRegex(hour, r'<b shown[^>]* hypothesis>Hyp Spouse</b>')
        self.assertRegex(hour, r'<b shown[^>]* hypothesis>Hyp Child</b>')
        import shutil as _sh
        _sh.rmtree(self.out_dir, ignore_errors=True)
        self._run(linked=False)
        std = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('"hypothesis"', std)
        self.assertNotIn('Hyp Spouse', std)
        self.assertNotIn('Hyp Child', std)

    def test_no_workbench_chrome_leaks_into_standalone(self):
        self._seed_person('p-cccccccccc', name='Plain Person', living='false',
                          tier='curated', frontmatter_extra='birth: 1900')
        self._seed_source('s-1111111111', title='S1')
        self._run(linked=False)
        for rel in ('index.html', 'persons/p-cccccccccc.html', 'sources/s-1111111111.html'):
            out = self._read(rel)
            for leak in ('fha serve', 'name="fha-csrf"', 'estimate - unsourced',
                         'workbench.js', 'data-wb-open', '/root/', 'name="fha-provisional"'):
                self.assertNotIn(leak, out, f'{leak!r} leaked into standalone {rel}')

    def test_milestone_modal_lists_cited_sources_and_paste_option(self):
        # Fix 4: the milestone modal's Source picker must offer this person's
        # own cited sources (never a raw S-id the human has to type from
        # memory) plus the paste-an-S-id escape hatch; and the milestone
        # openers must carry the person's display name so a sourced claim
        # composes as "birth of Jane Doe", never a bare P-id.
        self._seed_person('p-aaaaaaaaaa', name='Milestone Person', living='false')
        self._seed_source('s-1111111111', title='1900 Census', people=('p-aaaaaaaaaa',))
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('<option value="s-1111111111">s-1111111111 - 1900 Census</option>', wb)
        self.assertIn('<option value="__paste__">paste an S-id&hellip;</option>', wb)
        self.assertIn('"subject_name": "Milestone Person"', wb)

    def test_root_asset_url_percent_encodes_special_characters(self):
        # P2 codex finding (PR #30): an asset filename containing a URL
        # delimiter (`#`, `?`) was written verbatim into the workbench
        # `/root/<alias>/<relpath>` href. The BROWSER strips a `#`
        # fragment or `?` query before the request ever reaches serve, so
        # `_resolve_root_request` got a truncated path and 404'd even
        # though the file exists on disk.
        self._seed_source('s-1111111111', 'Has Odd Filename')
        asset_rel = 'documents/census/family #2 record.txt'
        asset_path = self.archive_root / asset_rel
        asset_path.parent.mkdir(parents=True, exist_ok=True)
        asset_path.write_text('page text', encoding='utf-8')
        self.conn.execute(
            'INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
            ('s-1111111111', asset_rel, 'page-1'))
        self._run_wb()
        wb = self._read('sources/s-1111111111.html')
        self.assertIn('/root/documents/census/family%20%232%20record.txt', wb)
        # The raw, unencoded '#' never appears mid-href (it would truncate
        # the URL at the browser before the request is even sent).
        self.assertNotIn('href="/root/documents/census/family #2', wb)

    def test_milestone_modal_omits_uncited_source(self):
        # A source that does not cite this person must not appear in their
        # picker - the list is scoped per person, not archive-wide.
        self._seed_person('p-aaaaaaaaaa', name='Milestone Person', living='false')
        self._seed_person('p-bbbbbbbbbb', name='Other Person', living='false')
        self._seed_source('s-1111111111', title='Someone Else Census', people=('p-bbbbbbbbbb',))
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Someone Else Census', wb)

    def test_certificate_source_type_option_removed(self):
        # P2 codex finding (round 3, PR #30): the "File as a source" modal
        # offered `certificate`, which is not in the SOURCE_TYPES controlled
        # vocabulary (`vital-record` covers it) - choosing it always got
        # refused by process.file. The option list must only ever offer
        # values `process.file` actually accepts.
        self._seed_person('p-aaaaaaaaaa', name='Test Person', living='false', tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('<option>certificate</option>', wb)
        self.assertIn('<option>vital-record</option>', wb)

    def test_ephemera_source_type_option_offered(self):
        # #114 follow-up (Codex review, PR #178): `ephemera` joined the
        # SOURCE_TYPES controlled vocabulary but the two "file it as a
        # source" modals (single file and bundle) still offered only the
        # older, fixed option list - a genealogist filing from the browser
        # workbench had no way to pick it. Both selects must offer it now.
        self._seed_person('p-aaaaaaaaaa', name='Test Person', living='false', tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertEqual(wb.count('<option>ephemera</option>'), 2,
                          'both the single-file and bundle "file as a source" '
                          'modals must offer ephemera')

    def test_living_modal_prefills_current_value_not_a_hardcoded_default(self):
        # P2 codex finding (round 3, PR #30): the Change-living modal always
        # defaulted its radio group to "deceased" regardless of the actual
        # person, so previewing/applying without manually re-picking could
        # flip a living/unknown person to deceased. The template no longer
        # hardcodes a checked default; the opener passes the person's real
        # current value for workbench.js's data-wb-fill to preselect.
        self._seed_person('p-aaaaaaaaaa', name='Living Person', living='true', tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('value="false" checked', wb)
        self.assertIn('data-wb-fill="value=true"', wb)

    def test_add_event_button_prefills_the_page_person_into_persons_field(self):
        # P2 codex finding (round 4, PR #30): "Add a timeline event" fixes
        # `persons` to the page person via `data-wb-args`, but the modal also
        # has a blank `name="persons"` input - collect() lets any non-blank
        # form field override a fixed arg of the same name, so typing a
        # second participant instead of retyping the page person's own P-id
        # silently dropped them from their own new event. The opener must
        # prefill the field (via data-wb-fill) so it never starts blank.
        self._seed_person('p-aaaaaaaaaa', name='Test Person', living='false', tier='curated')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('data-wb-fill="persons=p-aaaaaaaaaa"', wb)

    def test_edit_biography_modal_prefills_existing_prose_not_blank(self):
        # P2 codex finding (round 4, PR #30): the biography editor is a
        # whole-section REPLACE (`person.edit --section biography`), but its
        # textarea started empty even for a person who already has prose -
        # previewing/applying a small addition without retyping the whole
        # section first would silently delete the existing biography.
        bio = ('# Priya\n## Biography\n'
               'Priya emigrated in 1962 and worked as a teacher.\n')
        self._seed_person('p-aaaaaaaaaa', 'Priya Rao', tier='curated', body=bio)
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn(
            '<textarea name="text" class="wb-target" style="min-height:12rem">'
            'Priya emigrated in 1962 and worked as a teacher.',
            wb)

    def test_edit_biography_modal_prefills_a_pending_ai_draft_verbatim(self):
        # P2 codex finding (round 5, PR #30): `biography_raw` was built from
        # `bio` AFTER `strip_unaccepted_drafts` stripped the pending
        # `<!-- AI-DRAFT ... -->` block out (the same variable the RENDERED
        # HTML is built from) - so the editor's prefill silently omitted an
        # unaccepted draft. Applying any small human edit from that prefill
        # would have deleted the draft outright, bypassing `fha confirm
        # draft` entirely. The editor must show the section exactly as
        # written, draft marker included, even though the published HTML
        # correctly excludes it.
        body = ('# Priya\n## Biography\n'
                'A human-written paragraph that stays.\n\n'
                '<!-- AI-ACCEPTED 2026-06-01 claude-x - v1 (accepted 2026-06-20) -->\n\n'
                'An unreviewed AI-drafted paragraph.\n\n'
                '<!-- AI-DRAFT 2026-07-01 claude-x - v2 -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Priya Rao', tier='curated', body=body)
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        # Published HTML (the article body, BEFORE the modal <template>s that
        # hold the editor prefill - the draft text legitimately appears
        # there too, checked separately below): the accepted paragraph
        # survives (marker stripped), the still-pending draft is excluded.
        rendered = wb.split('<template id="tpl-confirm">')[0]
        self.assertIn('A human-written paragraph that stays.', rendered)
        self.assertNotIn('An unreviewed AI-drafted paragraph.', rendered)
        # Editor prefill: the whole section exactly as written - both markers
        # and the pending draft paragraph intact.
        self.assertIn(
            '<textarea name="text" class="wb-target" style="min-height:12rem">'
            'A human-written paragraph that stays.\n\n'
            '&lt;!-- AI-ACCEPTED 2026-06-01 claude-x - v1 (accepted 2026-06-20) --&gt;\n\n'
            'An unreviewed AI-drafted paragraph.\n\n'
            '&lt;!-- AI-DRAFT 2026-07-01 claude-x - v2 --&gt;',
            wb)

    def test_edit_biography_modal_prefills_a_private_fence_verbatim(self):
        # P2 codex finding (round 7, PR #30): `bio_as_written` was captured
        # AFTER `apply_private_fence(..., drop=False)` had already stripped
        # the `<!-- private -->`/`<!-- /private -->` marker comments (kept
        # in workbench/linked mode, but with the markers themselves
        # removed) - so the editor prefill showed private prose with no
        # fence at all. Applying any small edit from that prefill would
        # have replaced the whole section with unfenced text, publishing
        # the previously-private paragraph on a later standalone build.
        # The editor must show the fence markers exactly as written.
        body = ('# Priya\n## Biography\n'
                'A public paragraph.\n\n'
                '<!-- private -->\nA private paragraph.\n<!-- /private -->\n')
        self._seed_person('p-aaaaaaaaaa', 'Priya Rao', tier='curated', body=body)
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        # Published (linked/workbench) HTML: private prose kept, marker stripped.
        rendered = wb.split('<template id="tpl-confirm">')[0]
        self.assertIn('A private paragraph.', rendered)
        self.assertNotIn('&lt;!-- private --&gt;', rendered)
        # Editor prefill: the fence markers are still there, verbatim.
        self.assertIn(
            '<textarea name="text" class="wb-target" style="min-height:12rem">'
            'A public paragraph.\n\n'
            '&lt;!-- private --&gt;\nA private paragraph.\n&lt;!-- /private --&gt;',
            wb)

    def test_family_strip_shows_an_unsourced_relate_hypothesis_in_workbench(self):
        # P2 codex finding (round 7, PR #30): the family strip's "+ add"
        # button runs `person.relate`, which (by design, SPEC §9) writes
        # ONLY an unsourced `relationships:` hypothesis entry on the record
        # file - it never reaches the `relationships` index table the strip
        # is normally built from. Previewing/applying the button's own
        # write left the strip showing nothing, as if the write had failed.
        # Workbench mode must surface the hypothesis (tagged so it is never
        # mistaken for a sourced tie); a standalone/plain-linked build must
        # never show it (it isn't a fact yet).
        self._seed_person('p-bbbbbbbbbb', 'Margaret Cole', tier='stub')
        self._seed_person(
            'p-aaaaaaaaaa', 'Thomas Hartley', tier='curated',
            frontmatter_extra=(
                'relationships:\n'
                '  - to: "[[P-bbbbbbbbbb|Margaret Cole]]"\n'
                '    type: parent\n'
                '    status: hypothesis'))
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Margaret Cole', wb)
        self.assertIn('wb-hypothesis-tag', wb)
        self.assertIn('(hypothesis)', wb)

        # Standalone build of the SAME archive: the hypothesis never appears
        # (not a sourced fact, and `_person_hypothesis_ties` is workbench-only).
        import shutil as _sh
        _sh.rmtree(self.out_dir, ignore_errors=True)
        self._run(linked=False)
        std = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Margaret Cole', std)
        self.assertNotIn('wb-hypothesis-tag', std)
        self.assertNotIn('hypothesis', std)

    def test_record_strip_on_home_and_discoveries_workbench_only(self):
        # Owner request (review 2026-07-17): every page opens with the same
        # jump-to-the-plain-file strip the person/source pages have. The home
        # page is backed by notes/home.md, discoveries by notes/discoveries.md
        # (place pages carry the identically-gated strip for places.yaml).
        # None of it may leak into a standalone build (plan-17 symmetry rule).
        self._seed_person('p-aaaaaaaaaa', 'Anyone', tier='curated')
        self._run_wb()
        home = self._read('index.html')
        self.assertIn('wb-record', home)
        self.assertIn('notes/home.md', home)
        self.assertIn('data-wb-open-file="notes/home.md"', home)
        disc = self._read('discoveries.html')
        self.assertIn('data-wb-open-file="notes/discoveries.md"', disc)

        import shutil as _sh
        _sh.rmtree(self.out_dir, ignore_errors=True)
        self._run(linked=False)
        self.assertNotIn('wb-record', self._read('index.html'))

    def test_family_strip_hypothesis_suppressed_when_claim_backs_the_same_tie(self):
        # The normal lifecycle: "+ add" writes a hypothesis first, the tie is
        # sourced later in review, and the hypothesis entry stays on the record
        # until lint walks the human through linking its claim. In that window
        # the strip has BOTH a claim-backed edge and a hypothesis for the same
        # pair - it must show the person once (the sourced form), never a
        # duplicate "(hypothesis)" row beside the real one.
        self._seed_person('p-bbbbbbbbbb', 'Louisa Denton', tier='stub')
        self._seed_person(
            'p-aaaaaaaaaa', 'Calvin Hartley', tier='curated',
            frontmatter_extra=(
                'relationships:\n'
                '  - to: "[[P-bbbbbbbbbb|Louisa Denton]]"\n'
                '    type: spouse\n'
                '    status: hypothesis'))
        self._seed_rel('p-aaaaaaaaaa', 'spouse', 'p-bbbbbbbbbb')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        strip = wb.split('<template id="tpl-confirm">')[0]
        self.assertIn('Louisa Denton', strip)
        self.assertNotIn('wb-hypothesis-tag', strip)

    def test_edit_biography_modal_empty_when_no_biography_yet(self):
        self._seed_person('p-aaaaaaaaaa', 'No Bio Yet', tier='curated', body='# No Bio Yet\n')
        self._run_wb()
        wb = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn(
            '<textarea name="text" class="wb-target" style="min-height:12rem"></textarea>', wb)

    def test_edit_home_intro_modal_prefills_existing_text_not_blank(self):
        # Same whole-section REPLACE risk as the biography editor above, for
        # notes/home.md (`home.edit`).
        home_md = self.archive_root / 'notes' / 'home.md'
        home_md.parent.mkdir(parents=True, exist_ok=True)
        home_md.write_text('Welcome to the Rao family archive.\n', encoding='utf-8')
        self._run_wb()
        idx = self._read('index.html')
        self.assertIn(
            '<textarea name="text" style="min-height:12rem">Welcome to the Rao family archive.',
            idx)

    def test_edit_home_intro_modal_prefills_a_pending_ai_draft_verbatim(self):
        # P2 codex finding (round 7, PR #30): `intro_raw` was assigned from
        # `body` AFTER `strip_unaccepted_drafts` had reassigned it to the
        # stripped copy - the same bug the round-5 biography fix addressed,
        # just not caught here at the time. The homepage editor must show
        # notes/home.md exactly as written, pending draft marker included.
        home_md = self.archive_root / 'notes' / 'home.md'
        home_md.parent.mkdir(parents=True, exist_ok=True)
        home_md.write_text(
            'An unreviewed AI-drafted paragraph.\n\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x - v1 -->\n\n'
            'A human-written welcome that stays.\n',
            encoding='utf-8')
        self._run_wb()
        idx = self._read('index.html')
        rendered = idx.split('<template id="tpl-confirm">')[0]
        self.assertIn('A human-written welcome that stays.', rendered)
        self.assertNotIn('An unreviewed AI-drafted paragraph.', rendered)
        self.assertIn(
            '<textarea name="text" style="min-height:12rem">'
            'An unreviewed AI-drafted paragraph.\n\n'
            '&lt;!-- AI-DRAFT 2026-07-01 claude-x - v1 --&gt;\n\n'
            'A human-written welcome that stays.',
            idx)

    def test_modals_render_without_error_on_a_page_with_no_person_in_context(self):
        # The biography-prefill fix above references `person.biography_raw`
        # from inside _modals.html, which is included on EVERY workbench
        # page (source pages, index, etc.) - not just person pages, where
        # `person` is never in the template context at all. A naive
        # `person.biography_raw` reference raises UndefinedError on those
        # pages instead of rendering blank.
        self._seed_source('s-1111111111', 'A Source')
        r = self._run_wb()
        self.assertTrue(r.ok, r.messages)
        self._read('sources/s-1111111111.html')


class WorkbenchSearchLinksTests(unittest.TestCase):
    """The workbench person page offers searches on other websites, filled in
    from the archive (build plan 10, PR 10.1). The owner sees links that open
    FamilySearch, Find a Grave and so on already filled in; the privacy rules
    are what these tests guard: a living or unknown person goes out as a name
    only, a restricted person is not offered, a living or restricted relative
    is never named, and the shared site never carries any of it."""

    THOMAS = 'p-de957bcda1'
    CTX = {'port': 8765, 'csrf_token': 'abc123', 'review_count': 0, 'inbox_count': 0}
    HOSTS = ('familysearch.org/search', 'sse.dll', 'findagrave.com/memorial/search',
             'geneteka', 'myheritage.com/research', 'findmypast', 'billiongraves',
             'loc.gov/collections/chronicling-america', 'newspapers.com/search',
             'discovery.nationalarchives.gov.uk')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._root = None

    def tearDown(self):
        self._tmp.cleanup()

    @property
    def root(self) -> Path:
        """This test's own copy of example-archive, made when a test first
        edits or builds it. A test that only reads the example as it is
        reads the shared build (`_shared`) and never makes one."""
        if self._root is None:
            self._root = self.tmp / 'archive'
            shutil.copytree(ROOT / 'example-archive', self._root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
        return self._root

    def _shared(self, linked: bool = False, workbench: bool = False) -> Path:
        """The shared build of the unchanged example (tests/example_site.py),
        in the mode asked for: read only."""
        from example_site import example_site
        out, res = example_site(site, linked=linked, workbench=self.CTX if workbench else None)
        self.assertEqual(res['status'], 'ok', res['messages'])
        return out

    def _edit(self, pid: str, old: str, new: str) -> None:
        [path] = [p for p in self.root.rglob(f'*{pid}.md')
                  if '_research_' not in p.name and '_view_' not in p.name]
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='')

    def _build(self, **mode) -> Path:
        import index as index_mod
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            index_mod.build_index(self.root, {})
        out = self.tmp / ('out-' + '-'.join(sorted(mode)) + str(len(list(self.tmp.iterdir()))))
        extra = {'workbench_context': self.CTX} if mode.get('workbench') else {}
        res = site.run_site(self.root, out, **mode, **extra)
        self.assertEqual(res['status'], 'ok', res['messages'])
        return out

    def _research_hrefs(self, html_text: str) -> list[str]:
        import html as html_mod
        return [html_mod.unescape(h) for h in re.findall(
            r'<a href="([^"]+)"[^>]*data-wb-search=', html_text)]

    def _thomas_page(self, out: Path) -> str:
        return (out / 'persons' / f'{self.THOMAS}.html').read_text(encoding='utf-8')

    def test_thomas_gets_a_familysearch_link_filled_in_with_his_parents(self):
        page = self._thomas_page(self._shared(linked=True, workbench=True))
        self.assertIn('class="wb-research-links"', page)
        hrefs = self._research_hrefs(page)
        [fs] = [h for h in hrefs if 'familysearch.org/search' in h]
        self.assertIn('q.surname=Hartley', fs)
        self.assertIn('q.fatherGivenName=Caleb', fs)
        self.assertIn('q.motherSurname=Reed', fs)
        self.assertIn('q.spouseSurname=Cole', fs)
        self.assertIn('q.birthLikeDate.from=1838', fs)
        self.assertEqual(len(hrefs), 9)          # Geneteka needs a Polish province
        self.assertIn('target="_blank"', page)
        self.assertIn('referrerpolicy="no-referrer"', page)
        self.assertNotIn('<details class="wb-research"', page)   # he is not living

    def test_each_link_carries_what_nothing_found_files_and_shows_the_last_search(self):
        import confirm
        r = confirm.run_confirm_search(
            self.root, self.THOMAS, repository='Ancestry', result='nil', date='2026-11-22')
        self.assertEqual(r.exit_code, 0)
        page = self._thomas_page(self._build(linked=True, workbench=True))
        import html as html_mod
        [args] = [html_mod.unescape(a) for a in re.findall(
            r"data-wb-search=\"ancestry\" data-wb-search-args='([^']*)'", page)]
        self.assertEqual(json.loads(args), {
            'person_id': self.THOMAS, 'repository': 'Ancestry', 'result': 'nil',
            'terms': 'Thomas Hartley, born about 1840, New York; father Caleb Hartley; '
                     'mother Chastina Reed; spouse Margaret Cole, married about 1871, Fairview'})
        self.assertRegex(page, r'Ancestry</a>.*?searched 2026-11-22: nothing found')
        self.assertEqual(page.count('searched 2026-11-22'), 1)   # only the site he logged

    def test_a_search_that_could_not_be_run_shows_as_still_to_do(self):
        # SPEC §17c: an unavailable or requested entry is still to do, never
        # "already searched".
        log = self.root / 'notes' / 'research-log.md'
        with open(log, 'a', encoding='utf-8', newline='') as f:
            f.write(f'\n- date: 2026-11-20\n  question: "[[{self.THOMAS}|Thomas Edward Hartley]]"\n'
                    '  repository: Find a Grave\n  result: unavailable (the site was down)\n'
                    f'\n- date: 2026-11-21\n  question: "[[{self.THOMAS}|Thomas Edward Hartley]]"\n'
                    '  repository: Ancestry\n  result: requested (letter to the county)\n')
        page = self._thomas_page(self._build(linked=True, workbench=True))
        self.assertNotIn('searched 2026-11-20', page)
        self.assertNotIn('searched 2026-11-21', page)
        self.assertRegex(page, r'Find a Grave</a>.*?tried 2026-11-20: could not be searched, still to do')
        self.assertRegex(page, r'Ancestry</a>.*?asked for the records 2026-11-21, still to do')

    def test_a_grave_site_logs_the_married_surname_it_searched(self):
        subject = {'given': 'Mary', 'surname': 'Cole', 'married_surname': 'Hartley',
                   'birth_year': 1840}
        self.assertEqual(_lib.research_search_terms(subject, 'findagrave'),
                         'Mary Hartley, born about 1840')
        self.assertEqual(_lib.research_search_terms(subject, 'billiongraves'),
                         'Mary Hartley, born about 1840')
        self.assertEqual(_lib.research_search_terms(subject, 'familysearch'),
                         'Mary Cole, born about 1840')

    def test_each_site_logs_what_its_own_link_searched(self):
        # A nil is only worth what was really searched: a newspaper link sends
        # only the name and a span of years, so its log must not claim a birth
        # year and place, and FamilySearch's must name the parents it sent.
        s = {'given': 'Thomas', 'surname': 'Hartley', 'birth_year': 1840,
             'birth_place': 'New York', 'death_year': 1910, 'father_given': 'Caleb',
             'father_surname': 'Hartley', 'places': ['New York']}
        t = _lib.research_search_terms
        self.assertEqual(t(s, 'familysearch'), 'Thomas Hartley, born about 1840, New York; '
                                               'died about 1910; father Caleb Hartley')
        self.assertEqual(t(s, 'newspapers'), 'Thomas Hartley, newspapers 1835 to 1915')
        self.assertEqual(t(s, 'chroniclingamerica'), 'Thomas Hartley, newspapers 1840 to 1910')
        self.assertEqual(t(s, 'findmypast'), 'Thomas Hartley, born about 1840, died about 1910')
        self.assertEqual(t(s, 'ukdiscovery'), 'Thomas Hartley')
        # A place with no year still says which event it was.
        self.assertEqual(t({'given': 'Thomas', 'surname': 'Hartley', 'birth_place': 'Ohio',
                            'death_place': 'Boston'}, 'familysearch'),
                         'Thomas Hartley, born in Ohio; died in Boston')
        self.assertEqual(t({**s, 'places': ['Suwalki, podlaskie']}, 'geneteka'),
                         'Thomas Hartley, baptisms 1840 to 1841, province podlaskie')

    def test_a_living_subject_logs_the_name_alone(self):
        self._edit(self.THOMAS, 'living: false', 'living: true')
        page = self._thomas_page(self._build(linked=True, workbench=True))
        import html as html_mod
        [args] = [html_mod.unescape(a) for a in re.findall(
            r"data-wb-search=\"ancestry\" data-wb-search-args='([^']*)'", page)]
        self.assertEqual(json.loads(args)['terms'], 'Thomas Hartley')

    def test_a_living_relative_is_left_out_of_every_url(self):
        self._edit('p-cd795c61e0', 'living: false', 'living: true')
        hrefs = self._research_hrefs(self._thomas_page(self._build(linked=True, workbench=True)))
        self.assertTrue(hrefs)
        for h in hrefs:
            self.assertNotIn('Margaret', h)
            self.assertNotIn('Cole', h)
        [fs] = [h for h in hrefs if 'familysearch.org/search' in h]
        self.assertIn('q.fatherGivenName=Caleb', fs)

    def test_an_unknown_and_a_restricted_relative_are_left_out_too(self):
        self._edit('p-075114a0f8', 'living: false', 'living: unknown')
        self._edit('p-d00c678c1a', 'living: false', 'living: false\nrestricted: true')
        hrefs = self._research_hrefs(self._thomas_page(self._build(linked=True, workbench=True)))
        self.assertTrue(hrefs)
        for h in hrefs:
            self.assertNotIn('Caleb', h)
            self.assertNotIn('Chastina', h)
            self.assertNotIn('Reed', h)

    def test_a_living_subject_gets_a_name_and_nothing_else_inside_a_fold(self):
        self._edit(self.THOMAS, 'living: false', 'living: true')
        page = self._thomas_page(self._build(linked=True, workbench=True))
        self.assertIn('<details class="wb-research">', page)
        hrefs = self._research_hrefs(page)
        self.assertTrue(hrefs)
        for h in hrefs:
            self.assertIn('Hartley', h)
            self.assertNotRegex(h, r'(?<![A-Za-z0-9_.])(18|19|20)\d\d', h)
            for leak in ('New York', 'New+York', 'Caleb', 'Chastina', 'Margaret', 'Cole',
                         'Reed', 'Fairview', 'Kansas', 'Edward'):
                self.assertNotIn(leak, h)

    def test_an_unknown_subject_is_treated_like_a_living_one(self):
        self._edit(self.THOMAS, 'living: false', 'living: unknown')
        page = self._thomas_page(self._build(linked=True, workbench=True))
        self.assertIn('<details class="wb-research">', page)
        for h in self._research_hrefs(page):
            self.assertNotIn('Caleb', h)
            self.assertNotIn('New+York', h)

    def test_a_by_request_or_restricted_subject_gets_no_links_at_all(self):
        for value in ('by-request', 'true'):
            with self.subTest(value):
                self._edit(self.THOMAS, 'living: false', f'living: false\nrestricted: {value}')
                page = self._thomas_page(self._build(linked=True, workbench=True))
                self.assertNotIn('wb-research-links', page)
                self.assertNotIn('data-wb-search', page)
                self._edit(self.THOMAS, f'restricted: {value}\n', '')

    def _thomas_fs(self) -> str:
        hrefs = self._research_hrefs(self._thomas_page(self._build(linked=True, workbench=True)))
        [fs] = [h for h in hrefs if 'familysearch.org/search' in h]
        return fs

    BIRTH_SOURCES = ('1850-census-easton-hartley-household_s-7k2m9q4w1e',
                     '1880-census-fairview-hartley-household_s-4f5f215e60')
    BIRTH_CLAIMS = ('c-2d5g8j1k4m', 'c-1b9d4e7a30')

    def _edit_source(self, stem: str, old: str, new: str) -> None:
        [path] = list(self.root.rglob(f'{stem}.md'))
        text = path.read_text(encoding='utf-8')
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding='utf-8', newline='')

    def test_a_restricted_birth_claim_stays_out_of_the_links(self):
        # The shared site withholds a claim marked restricted; a click must
        # not send its birth place to FamilySearch either.
        for stem, cid in zip(self.BIRTH_SOURCES, self.BIRTH_CLAIMS):
            self._edit_source(stem, f'id: {cid}\n', f'id: {cid}\n  restricted: true\n')
        fs = self._thomas_fs()
        self.assertNotIn('q.birthLikePlace', fs)
        self.assertNotIn('q.birthLikeDate', fs)
        self.assertIn('q.fatherGivenName=Caleb', fs)

    def test_a_by_request_source_keeps_its_facts_out_of_the_links(self):
        for stem in self.BIRTH_SOURCES:
            self._edit_source(stem, 'source_type: census\n',
                              'source_type: census\nrestricted: by-request\n')
        fs = self._thomas_fs()
        self.assertNotIn('q.birthLikePlace', fs)
        self.assertNotIn('q.birthLikeDate', fs)

    def test_a_married_name_written_as_a_list_gives_its_surname(self):
        self._edit(self.THOMAS, 'living: false', 'living: false\nmarried_name: [Thomas Smith]')
        hrefs = self._research_hrefs(self._thomas_page(self._build(linked=True, workbench=True)))
        [fg] = [h for h in hrefs if 'findagrave' in h]
        self.assertIn('lastname=Smith&', fg)

    def test_a_restricted_married_name_in_a_list_never_goes_out(self):
        self._edit(self.THOMAS, 'living: false',
                   'living: false\nmarried_name:\n  - {restricted: true, value: Thomas Hiddenname}')
        page = self._thomas_page(self._build(linked=True, workbench=True))
        hrefs = self._research_hrefs(page)
        self.assertTrue(hrefs)
        for h in hrefs:
            self.assertNotIn('Hiddenname', h)
        [fg] = [h for h in hrefs if 'findagrave' in h]
        self.assertIn('lastname=Hartley&', fg)

    def test_a_typo_in_a_provisional_date_does_not_stop_the_workbench(self):
        self._edit(self.THOMAS, 'living: false', 'living: false\ndeath: 1902-13')
        fs = self._thomas_fs()
        self.assertNotIn('q.deathLikeDate', fs)

    def test_open_ended_and_unknown_dates_add_no_year(self):
        # "before 1840" must not search the year 920; "unknown" not the year 5000.
        for stem in self.BIRTH_SOURCES:
            self._edit_source(stem, 'date: 1840~\n', "date: '[..1840]'\n")
        self._edit(self.THOMAS, 'living: false', 'living: false\ndeath: unknown')
        fs = self._thomas_fs()
        self.assertNotIn('q.birthLikeDate', fs)
        self.assertNotIn('q.deathLikeDate', fs)
        self.assertIn('q.birthLikePlace=New+York', fs)

    def test_an_unknown_given_name_is_left_out_not_searched(self):
        self._edit('p-d00c678c1a', 'name: Chastina Augusta Reed', 'name: Unknown Reed')
        fs = self._thomas_fs()
        self.assertNotIn('Unknown', fs)
        self.assertIn('q.motherSurname=Reed', fs)

    def test_the_shared_site_never_carries_a_search_link(self):
        for mode in ({'linked': False}, {'linked': True}):
            with self.subTest(mode):
                out = self._shared(**mode)
                for path in out.rglob('*.html'):
                    text = path.read_text(encoding='utf-8')
                    self.assertNotIn('data-wb-search', text, path.name)
                    self.assertNotIn('wb-research', text, path.name)
                    for host in self.HOSTS:
                        self.assertNotIn(host, text, f'{host} in {path.name}')


class OpenQuestionsSectionTests(_Base):
    """Issue #117: a person referenced by a `## Q:` block's `refs:` sees that
    question on their own page in the workbench, where the owner works on
    it. Plan I4 (the family-site redesign) moved it there from his --linked
    preview: a page for the family, the preview of it included, shows only
    the short Open Questions written in the person's own file. The tests
    below run the workbench build; the privacy gates they check hold there
    as they did in the preview."""

    def _write_questions_md(self, text: str) -> None:
        path = self.archive_root / 'notes' / 'questions.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_open_question_shows_in_the_workbench_only(self):
        # Plan I4: the question log is the owner's working list, so it shows
        # in the workbench, where he works on it. A page for the family, his
        # own --linked preview of it included, shows only the short Open
        # Questions written in the person's own file.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', tier='curated')
        self._write_questions_md(
            '# Open Questions\n\n'
            '## Q: When did Jane arrive in Kansas?\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Census says 1880, no earlier record found.\n'
        )
        wb = self._run(linked=True, workbench=True)
        self.assertTrue(wb.ok, wb.messages)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Question log', html)
        self.assertIn('When did Jane arrive in Kansas?', html)
        self.assertIn('Census says 1880', html)
        self.assertIn('notes/questions.md', html)   # provenance caption

        import shutil as _sh
        for linked in (True, False):
            _sh.rmtree(self.out_dir, ignore_errors=True)
            res = self._run(linked=linked)
            self.assertTrue(res.ok, res.messages)
            page = self._read('persons/p-aaaaaaaaaa.html')
            self.assertNotIn('Question log', page)
            self.assertNotIn('When did Jane arrive in Kansas?', page)
            self.assertNotIn('Census says 1880', page)

    def test_a_ref_naming_the_same_person_twice_does_not_double_render(self):
        # A `refs:` list is free-text-typed by a human; `refs: [P-x, P-x]` is
        # a plausible copy-paste slip. That must not render the SAME question
        # twice on P-x's own page - unlike a question legitimately naming
        # several different people, which correctly appears on each of them.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', tier='curated')
        self._write_questions_md(
            '## Q: Repeated ref question\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa, P-aaaaaaaaaa]\n'
            '- context:\n'
            '  - (human, 2026-06-01) One question, one person, named twice.\n'
        )
        wb = self._run(linked=True, workbench=True)
        self.assertTrue(wb.ok, wb.messages)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertEqual(html.count('Repeated ref question'), 1)

    def test_answered_question_is_not_surfaced(self):
        # Only OPEN questions are a live pointer; an answered/closed one is
        # settled research, not something a page should keep raising.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', tier='curated')
        self._write_questions_md(
            '# Open Questions\n\n'
            '## Q: When did Jane arrive in Kansas?\n'
            '- origin: human\n'
            '- status: answered [[S-1111111111]]\n'
            '- refs: [P-aaaaaaaaaa]\n'
            '- context:\n'
            '  - (human, 2026-06-01) 1880 census confirms arrival.\n'
        )
        wb = self._run(linked=True, workbench=True)
        self.assertTrue(wb.ok, wb.messages)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('When did Jane arrive in Kansas?', html)

    def test_question_in_a_different_persons_research_file_surfaces_here_too(self):
        # The issue's own open design question: does a question logged in
        # Person B's research file, but `refs:`-ing Person A, show on Person
        # A's page too? Implemented answer: yes - inherited for free from
        # `_lib.parse_questions` reading every person's research file, not a
        # new decision made in site.py. This was a live open question in the
        # issue, not a settled contract - flagged again in the PR body.
        #
        # Run under plain `--linked` (no workbench), not just workbench: the
        # #117 reopening's whole finding was that a plain `--linked` preview
        # showed nothing, so the cross-reference case needs to be proven in
        # exactly the mode that was reported broken, not only in workbench.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', tier='curated')
        self._seed_person('p-bbbbbbbbbb', 'Bob Roe', tier='curated', surname='Roe')
        research_path = self.archive_root / 'people' / 'roe__test_research_p-bbbbbbbbbb.md'
        research_path.write_text(
            '---\nid: p-bbbbbbbbbb\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Are Jane and Bob related?\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa, P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Both lived in the same county in 1880.\n'
            '\n## Research Log\n\n*(none yet)*\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            html = self._read(f'persons/{pid}.html')
            self.assertIn('Are Jane and Bob related?', html, pid)
            self.assertIn('Both lived in the same county', html, pid)
            # #117 block-scoping guard: `_lib.parse_question_blocks` splits
            # purely on `## Q:` boundaries, so the raw block for the LAST
            # question in a file runs through to end-of-file - the sibling
            # `## Research Log` section that follows it here would leak
            # onto the page as if part of the question without site.py's
            # own trim (`_question_block_body`). That heading never appears
            # anywhere else on a person page (no template ever emits it), so
            # its presence at all means the trim regressed.
            self.assertNotIn('Research Log', html, pid)

    def test_by_request_persons_own_question_is_withheld_from_every_page(self):
        # PR #179 review, finding 1 (P1, privacy leak): `restricted:
        # by-request` is SPEC §19's one no-override tier ("honored by every
        # export path with no opt-in") - stronger than the plain
        # restricted/living gates every OTHER check in this class relaxes
        # under `--linked` (a deliberate, tested design:
        # UnreadableRecordPrivacyTests.test_linked_mode_is_unchanged pins it
        # for a by-request person's own name/vitals/bio, and this fix does
        # not reopen that). Before this fix, `_load_open_questions` read a
        # `## Q:` block's home research file with no restriction check at
        # all, so Rae's own private research note - `refs:`-naming both
        # herself AND a different, unrestricted relative - rendered in full
        # on BOTH pages under a plain `--linked` preview: exactly the leak
        # this pins closed, on both sides (her own page, and the
        # cross-referenced relative's).
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        research_path = self.archive_root / 'people' / 'rae__test_research_p-aaaaaaaaaa.md'
        research_path.write_text(
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            "## Q: Was Rae really Otto's half-sibling?\n"
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa, P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) A sealed adoption record hints at this; '
            'Rae asked never to have it discussed.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            html = self._read(f'persons/{pid}.html')
            self.assertNotIn('half-sibling', html, pid)
            self.assertNotIn('sealed adoption record', html, pid)
            self.assertNotIn('Open Questions', html, pid)

    def test_by_request_person_named_only_in_a_refs_list_is_still_withheld(self):
        # Adversarial review of PR #179, round 2: the finding above pins the
        # case where the by-request person's OWN file is the question's
        # home. This is the reverse - the home file belongs to an ORDINARY,
        # unrestricted person (Otto), and the question merely `refs:` Rae, a
        # by-request relative, on top of him. Before this fix, only the
        # home file's owner was checked, so a question homed anywhere else
        # could still fan a by-request person's private research onto HER
        # page via `refs:` alone.
        #
        # PR #179 POST-MERGE review, finding 1 (P1, privacy leak): this test
        # used to assert that Otto's own page kept showing the block in
        # full - the per-ref loop only skipped Rae's OWN listing, so the
        # identical unredacted text (Rae's sealed adoption record, exactly
        # the sensitive detail she asked never to have discussed) still
        # rendered on Otto's page. That was the bug, not a documented
        # boundary: a `## Q:` block naming a by-request person anywhere in
        # its `refs:` is one indivisible piece of private research about
        # her, and it must be withheld from EVERY page it would otherwise
        # have appeared on, Otto's included - not just kept off her own.
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        research_path = self.archive_root / 'people' / 'otto__test_research_p-bbbbbbbbbb.md'
        research_path.write_text(
            '---\nid: p-bbbbbbbbbb\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            "## Q: Was Rae really Otto's half-sibling?\n"
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb, P-aaaaaaaaaa]\n'
            '- context:\n'
            '  - (human, 2026-06-01) A sealed adoption record hints at this; '
            'Rae asked never to have it discussed.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        rae_html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('half-sibling', rae_html)
        self.assertNotIn('sealed adoption record', rae_html)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('half-sibling', otto_html)
        self.assertNotIn('sealed adoption record', otto_html)
        self.assertNotIn('Open Questions', otto_html)

    def test_mixed_refs_question_is_withheld_from_every_page_it_names(self):
        # PR #179 post-merge review, finding 1 (P1, privacy leak),
        # dedicated regression: a single question naming THREE people -
        # Rae (by-request) plus two ordinary, unrestricted relatives - must
        # vanish from all three pages, not just Rae's own. The bug this
        # pins was in the per-ref loop filtering DESTINATIONS one at a time
        # (skip only the by-request ref's own listing) rather than the
        # question itself (any by-request ref voids the whole block,
        # everywhere) - a question naming more than two people makes that
        # distinction unambiguous: it is not enough for the fix to work
        # for one unrestricted bystander, it has to hold for all of them.
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        self._seed_person('p-cccccccccc', 'Candid Cora', surname='Cora')
        self._write_questions_md(
            "## Q: Were Rae, Otto, and Cora all siblings?\n"
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb, P-aaaaaaaaaa, P-cccccccccc]\n'
            '- context:\n'
            '  - (human, 2026-06-01) A sealed adoption record ties the three '
            'together; Rae asked never to have it discussed.\n'
        )
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc'):
            html = self._read(f'persons/{pid}.html')
            self.assertNotIn('siblings', html, pid)
            self.assertNotIn('sealed adoption record', html, pid)
            self.assertNotIn('Open Questions', html, pid)

    def test_research_file_whose_frontmatter_id_disagrees_with_its_filename_fails_closed(self):
        # Adversarial review of PR #179, round 2: a research companion's
        # filename and its own `id:` field are supposed to always agree
        # (`fha lint`'s E003 flags a mismatch as an archive error), but
        # while that inconsistency sits unresolved, the origin by-request
        # check must not trust the filename alone - it cannot tell which of
        # the two persons this file really belongs to, so it withholds
        # rather than guess. This file's NAME claims Otto (unrestricted);
        # its own `id:` says Rae (by-request) - the mismatch itself, either
        # direction, must fail closed.
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        mismatched = self.archive_root / 'people' / 'otto__test_research_p-bbbbbbbbbb.md'
        mismatched.write_text(
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Mismatched filename vs frontmatter id\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should never render while this mismatch stands.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('Mismatched filename vs frontmatter id', html)
        self.assertNotIn('Should never render', html)
        messages = lo['messages']
        self.assertTrue(any('E003' in m or 'mismatch' in m.lower() for m in messages), messages)

    def test_by_request_persons_id_less_research_companion_still_fails_closed(self):
        # PR #179 post-merge review, finding 2 (P1, privacy leak): a
        # research companion named BEFORE its id was minted
        # (`{surname}__{given}_research.md`, no trailing `_P-...` - Codex's
        # own example is `rae__reticent_research.md`) is a real,
        # `is_person_file_kind`-documented state, and `_lib.parse_questions`
        # already reads such a file's own frontmatter `id:` to know whose
        # research it is. The origin by-request check used to read only the
        # FILENAME for that id, get `parse_filename() is None`, and treat
        # that as "not a person research file - nothing to check" - so
        # Rae's by-request research published in full on Otto's page,
        # solely because her companion happened to be named before she
        # (or her id) existed on disk in filename form. Her own id lives
        # only in frontmatter here, and the question's `refs:` names only
        # Otto - not Rae herself - so this isolates the ORIGIN-file check
        # specifically (finding 1's per-ref fix would not catch this on its
        # own, since Rae's id never appears in `refs:` at all).
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'rae__reticent_research.md'
        id_less.write_text(
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            "## Q: Was Otto really involved in Rae's sealed adoption?\n"
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) A sealed adoption record hints at this; '
            'Rae asked never to have it discussed.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn("sealed adoption", otto_html)
        self.assertNotIn('Open Questions', otto_html)
        rae_html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('sealed adoption', rae_html)

    def test_id_less_research_companion_with_unreadable_frontmatter_fails_closed(self):
        # The other half of finding 2: when the filename carries no P-id AND
        # its own frontmatter cannot supply one either (undecodable file, or
        # simply no `id:` field at all), there is no owner to check against
        # at all - this must withhold rather than publish on a guess,
        # matching every other "can't verify" case in this class.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'ghost__unminted_research.md'
        id_less.write_text(
            '---\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: No id anywhere at all\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should never render without a resolvable owner.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('No id anywhere at all', otto_html)
        self.assertNotIn('Should never render', otto_html)

    def test_dangling_ref_names_the_actual_origin_with_a_repair_step_once(self):
        # PR #179 post-merge review, finding 3 (P2): a `refs:` P-id absent
        # from `person_meta` (a typo, or a stale index) used to produce a
        # warning claiming the question was "filed under {pid}'s research
        # companion" - accurate only when pid IS a research file's own
        # owner (the origin check), and simply wrong for a `refs:` TARGET
        # that was never any file's own owner. The fix must name the
        # question's real origin file and an accurate repair step (check
        # that file's `refs:` list for a typo, or run `fha index` in case
        # the index is stale) instead.
        #
        # Also covers finding 4 (P2, perf): the SAME dangling id is
        # referenced from TWO different files here (notes/questions.md and
        # Jane's own research companion) - unmemoized, that used to mean
        # two full profile-lookup attempts and two appended warnings; this
        # asserts exactly one.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', surname='Doe')
        self._write_questions_md(
            '## Q: Is the mystery cousin related?\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa, P-zzzzzzzzzz]\n'
            '- context:\n'
            "  - (human, 2026-06-01) Probably a typo'd id.\n"
        )
        research_path = self.archive_root / 'people' / 'doe__test_research_p-aaaaaaaaaa.md'
        research_path.write_text(
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: A second, unrelated mention of the same dangling id\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa, P-zzzzzzzzzz]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Same dangling id, a different file entirely.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        dangling = [m for m in messages if 'p-zzzzzzzzzz' in m.lower()]
        self.assertEqual(
            len(dangling), 1,
            'the dangling-ref warning must be memoized per pid, not repeated '
            f'once per reference to it: {messages}')
        msg = dangling[0].lower()
        # Names an actual file - either question's real origin is a correct
        # answer here (whichever one this build happened to check first) -
        # never a claim that the dangling id owns some research companion
        # of its own.
        self.assertTrue(
            'notes/questions.md' in msg or 'doe__test_research_p-aaaaaaaaaa.md' in msg,
            dangling[0])
        self.assertTrue('refs' in msg or 'fha index' in msg, dangling[0])
        # Neither question survives - both are voided by the same dangling,
        # fail-closed ref, exactly as a real by-request ref would void them.
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('mystery cousin', html)
        self.assertNotIn('unrelated mention', html)

    def test_person_is_by_request_reads_the_profile_once_per_pid(self):
        # PR #179 post-merge review, finding 4 (P2, perf): before this fix,
        # only the ORIGIN check was memoized (`_by_request_origin_cache`) -
        # `_person_is_by_request` itself re-read and re-parsed the same
        # profile record from scratch on every call. A `refs:` check runs
        # once per person named on every open question, so an archive where
        # hundreds of questions all name one central, heavily-connected
        # ancestor used to re-read that one file hundreds of times over a
        # single build. Same pattern as
        # PersonPageTests.test_provisional_vital_reads_the_record_once_per_person.
        self._seed_person('p-aaaaaaaaaa', 'Central Ancestor', surname='Ancestor')
        builder = site._SiteBuilder(self.conn, self.archive_root, {}, self.out_dir,
                                    linked=True, workbench=True)
        builder.prepare()
        # The marker is read through `_lib.read_restriction_marker` (#267
        # review), so that is the read counted.
        with unittest.mock.patch.object(
            site, 'read_restriction_marker', wraps=site.read_restriction_marker
        ) as spy:
            for _ in range(5):
                self.assertFalse(builder._person_is_by_request('p-aaaaaaaaaa'))
        self.assertEqual(spy.call_count, 1)

    def test_id_less_companion_with_malformed_frontmatter_names_the_trouble(self):
        # PR #193 post-merge review, finding 1 (P2): the ID-less origin
        # fallback (`_origin_id_from_frontmatter_is_by_request`) used to say
        # only "could not read ... - withheld", discarding the actual
        # YAML parse-error text and leaving no concrete next step - correct
        # to fail closed, useless for telling the owner what to actually go
        # fix. The warning must now name the real cause (the parser's own
        # error text) and a repair step that fits it (`fha lint`, or check
        # the YAML and re-run).
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        # No trailing `_P-...` - the mid-graduation, id-less filename shape
        # (`is_person_file_kind`'s documented state) that sends this through
        # the frontmatter fallback rather than the filename-ID path. The tab
        # character below is invalid YAML indentation, so the frontmatter
        # fails to parse - a genuinely malformed record, not an encoding
        # problem.
        id_less = self.archive_root / 'people' / 'rae__reticent_research.md'
        id_less.write_text(
            '---\nid: p-aaaaaaaaaa\n\tname: Bad Tab\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Some question about Otto\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld - the frontmatter above will not parse.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('Some question about Otto', otto_html)
        messages = res['messages']
        trouble = [m for m in messages if 'rae__reticent_research.md' in m]
        self.assertEqual(len(trouble), 1, messages)
        msg = trouble[0].lower()
        # The real parse-error detail is no longer discarded...
        self.assertTrue(
            'yaml' in msg or 'tab' in msg or 'token' in msg,
            f'warning dropped the actual parse-error detail: {trouble[0]}')
        # ...and a concrete repair step is offered instead of a dead end.
        self.assertTrue(
            'fha lint' in msg or 'yaml' in msg,
            f'warning gave no concrete repair step: {trouble[0]}')

    def test_id_less_companion_read_failure_translates_the_raw_parser_text(self):
        # PR #193 post-merge review, round 4, finding 3 (P2): round 3's fix
        # (the test just above) stopped the warning from discarding the
        # parse-error detail entirely, but it did so by forwarding PyYAML's
        # OWN multi-line diagnostic verbatim - `format_record_yaml_error`'s
        # full "Original parser note:" tail, location trace and all -
        # straight into a WARNING line meant for a family historian who has
        # never heard of YAML. This locks the actual requirement: the raw
        # parser boilerplate must never appear in the message; only a short,
        # translated cause (still naming a concrete repair step) may.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'rae__reticent_research.md'
        id_less.write_text(
            '---\nid: p-aaaaaaaaaa\n\tname: Bad Tab\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Some question about Otto\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld - the frontmatter above will not parse.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        trouble = [m for m in messages if 'rae__reticent_research.md' in m]
        self.assertEqual(len(trouble), 1, messages)
        msg = trouble[0]
        # PyYAML's own diagnostic preamble and location trace must be
        # translated away, never forwarded verbatim.
        self.assertNotIn('Original parser note', msg)
        self.assertNotIn('<unicode string>', msg)
        self.assertNotIn('Frontmatter YAML error', msg)
        # A short, concrete repair step still survives the translation.
        self.assertIn('fha lint', msg)

    def test_id_less_companion_with_no_id_points_at_the_owners_existing_id(self):
        # PR #193 post-merge review, round 4, finding 1 (P2): when a research
        # companion carries NO id anywhere (filename or frontmatter), the
        # old advice was to run `fha lint --fix-ids` - but that command
        # MINTS A BRAND-NEW P-id and renames only this one file, which does
        # NOT reconnect it to its actual owner: no profile exists under the
        # freshly-minted id either, so the very next `fha site` build shows
        # this same missing-profile warning again, just under a fresh,
        # still-orphaned id. The message must instead point the owner at
        # her EXISTING P-id (find it, paste it in, rename to match) and must
        # never claim --fix-ids completes this particular repair.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'unclaimed__owner_research.md'
        id_less.write_text(
            '---\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: No id anywhere at all\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld - no id anywhere.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        trouble = [m for m in messages if 'unclaimed__owner_research.md' in m]
        self.assertEqual(len(trouble), 1, messages)
        msg = trouble[0].lower()
        # Names the real repair - the owner's EXISTING id, pasted in and
        # renamed to match - not a fresh mint.
        self.assertIn('existing', msg)
        self.assertIn('rename', msg)
        # --fix-ids may still be NAMED (so the owner understands why it is
        # wrong here), but must never be presented as completing the repair.
        self.assertNotIn(
            '`fha lint --fix-ids` to mint and record a real id for this file, '
            'then run `fha site` again.', trouble[0],
            f'still promises --fix-ids completes this repair: {trouble[0]}')
        self.assertTrue(
            'mint a new' in msg or 'would mint' in msg,
            f'message must warn --fix-ids mints a NEW id instead of reconnecting: {trouble[0]}')

    def test_id_less_companion_with_malformed_id_flags_the_id_not_a_phantom_profile(self):
        # PR #193 post-merge review, round 4, finding 2 (P2): a MALFORMED
        # `id:` value (`P-abc` - far short of the real 10-char Crockford
        # grammar) used to pass a bare `pid.startswith('p-')` prefix check
        # and get read as though it were a genuine, resolvable person id -
        # routing to `_person_is_by_request`, which (finding no profile for
        # a value that was never a real id) told the owner to "restore or
        # create the profile record for P-abc". There is no P-abc to
        # restore; the actual problem is the malformed id: value itself, and
        # the message must say so instead of inventing a phantom profile to
        # restore.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'stray__owner_research.md'
        id_less.write_text(
            '---\nid: P-abc\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Whose file is this anyway?\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld - the id: value is malformed.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        trouble = [m for m in messages if 'stray__owner_research.md' in m]
        self.assertEqual(len(trouble), 1, messages)
        msg = trouble[0].lower()
        self.assertIn('not a valid', msg)
        self.assertIn('e002', msg)
        # The old wording (a real, resolvable pid with no matching profile)
        # must never appear here - this id was never real in the first place.
        self.assertNotIn('restore or create the profile', msg)
        self.assertNotIn('no readable profile record exists', msg)

    def test_origin_check_with_no_profile_gets_a_profile_repair_step(self):
        # PR #193 post-merge review, finding 2 (P2): `_person_is_by_request`
        # is called both to check a research companion's OWN origin/owner
        # and, separately, to check a `refs:` TARGET - two conceptually
        # different questions that used to share one "no readable profile"
        # warning telling the reader to fix the file's `refs:` list. That
        # advice is right for the refs: case (covered by the existing
        # test_dangling_ref_names_the_actual_origin_with_a_repair_step_once)
        # but wrong here: this research companion's own claimed owner (from
        # its FILENAME, `p-zzzzzzzzzz`) simply has no profile record at all
        # - editing `refs:` fixes nothing, because refs: is not what is
        # broken. The origin case must say to restore/create the profile.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        ghost_research = self.archive_root / 'people' / 'ghost__missing_research_p-zzzzzzzzzz.md'
        ghost_research.write_text(
            '---\nid: p-zzzzzzzzzz\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Whose file is this anyway?\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld - no profile for the owner.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('Whose file is this anyway?', otto_html)
        messages = res['messages']
        origin_msgs = [
            m for m in messages
            if 'p-zzzzzzzzzz' in m.lower() and 'ghost__missing_research' in m
        ]
        self.assertEqual(len(origin_msgs), 1, messages)
        msg = origin_msgs[0].lower()
        self.assertIn('profile', msg)
        self.assertNotIn('refs', msg, f'origin case still points at refs:: {origin_msgs[0]}')

    def test_same_missing_pid_as_both_a_ref_target_and_an_origin_gets_both_repair_steps(self):
        # PR #193 post-merge review, round 3, finding 1 (P2): the SAME pid
        # can legitimately be both a `refs:` target (needing "fix refs:"
        # advice) AND a different research file's own claimed owner
        # (needing "restore the profile" advice) within one build. The
        # shared per-pid verdict cache used to let whichever caller reached
        # this pid FIRST decide the warning's wording for every later
        # caller too - so fixing the refs: entry named here would do
        # nothing to unblock the OTHER file's own withheld questions, with
        # no warning ever telling the owner that.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        # p-zzzzzzzzzz has no profile record anywhere in this archive.
        referencing = self.archive_root / 'notes' / 'questions.md'
        referencing.parent.mkdir(parents=True, exist_ok=True)
        referencing.write_text(
            '# Open Questions\n\n'
            '## Q: A stray reference to a ghost\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb, P-zzzzzzzzzz]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Should be withheld either way.\n',
            encoding='utf-8')
        ghost_research = self.archive_root / 'people' / 'ghost__missing_research_p-zzzzzzzzzz.md'
        ghost_research.write_text(
            '---\nid: p-zzzzzzzzzz\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Whose file is this anyway?\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Also should be withheld - no profile for the owner.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        origin_msgs = [
            m for m in messages
            if 'p-zzzzzzzzzz' in m.lower() and 'ghost__missing_research' in m
        ]
        ref_msgs = [
            m for m in messages
            if 'p-zzzzzzzzzz' in m.lower() and 'questions.md' in m
        ]
        self.assertEqual(len(origin_msgs), 1, messages)
        self.assertIn('profile', origin_msgs[0].lower())
        self.assertEqual(len(ref_msgs), 1, messages)
        self.assertIn('refs', ref_msgs[0].lower())

    def test_id_less_origin_companion_with_many_questions_warns_once_not_per_question(self):
        # PR #193 post-merge review, finding 3 (P2, perf): the ID-less
        # origin fallback (`_origin_id_from_frontmatter_is_by_request`) has
        # no pid to memoize by UNTIL AFTER it has already paid the cost the
        # per-pid cache exists to avoid - reading and parsing the companion
        # to learn its frontmatter `id:`. The existing per-pid cache
        # (`_by_request_person_cache`, PR #179 finding 4) only ever helps
        # once that pid is known, so this specific fallback path used to
        # re-read and re-parse the SAME companion, and re-append the SAME
        # malformed-frontmatter warning, once per open question in it. Same
        # shape as test_dangling_ref_names_the_actual_origin_with_a_repair_
        # step_once, applied to this fallback's own file-keyed cache
        # instead of the per-pid one.
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        id_less = self.archive_root / 'people' / 'rae__reticent_research.md'
        id_less.write_text(
            '---\nid: p-aaaaaaaaaa\n\tname: Bad Tab\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: First question naming Otto\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) First one.\n'
            '\n'
            '## Q: Second question naming Otto\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Second one.\n',
            encoding='utf-8')
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        otto_html = self._read('persons/p-bbbbbbbbbb.html')
        self.assertNotIn('First question naming Otto', otto_html)
        self.assertNotIn('Second question naming Otto', otto_html)
        messages = res['messages']
        file_msgs = [m for m in messages if 'rae__reticent_research.md' in m]
        self.assertEqual(
            len(file_msgs), 1,
            'the malformed-frontmatter warning must be memoized per file, not '
            f'repeated once per question in it: {messages}')

    def test_mixed_problem_refs_all_get_reported_not_just_the_first_one_found(self):
        # PR #193 post-merge review, finding 4 (P2): the per-ref check used
        # to be `any(_person_is_by_request(...) for ref in refs)` over what
        # was then an unordered `set` - `any()` short-circuits on the FIRST
        # true verdict, so a question with TWO distinct problem refs (one
        # genuinely by-request, a separate one simply absent from the
        # index) only ever got ONE of the two checked and warned about -
        # whichever the set happened to yield first, not guaranteed stable
        # across processes. The by-request ref alone is already enough to
        # withhold the whole block (covered by
        # test_mixed_refs_question_is_withheld_from_every_page_it_names);
        # this test's own job is narrower - prove the OTHER, unrelated
        # dangling-ref problem is always checked and reported too, not
        # silently skipped depending on iteration order.
        self._seed_person('p-aaaaaaaaaa', 'Reticent Rae', surname='Rae',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-bbbbbbbbbb', 'Open Otto', surname='Otto')
        self._write_questions_md(
            '## Q: Rae, Otto, and a dangling third reference\n'
            '- origin: human\n'
            '- status: open\n'
            '- refs: [P-bbbbbbbbbb, P-aaaaaaaaaa, P-zzzzzzzzzz]\n'
            '- context:\n'
            '  - (human, 2026-06-01) One of these three refs does not resolve.\n'
        )
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        for pid in ('p-aaaaaaaaaa', 'p-bbbbbbbbbb'):
            html = self._read(f'persons/{pid}.html')
            self.assertNotIn('dangling third reference', html, pid)
        messages = res['messages']
        dangling = [m for m in messages if 'p-zzzzzzzzzz' in m.lower()]
        self.assertEqual(
            len(dangling), 1,
            'the dangling-ref problem must always be checked (and warned '
            'about), even when a DIFFERENT ref on the same question is '
            f'also by-request - not silently skipped by any() short-'
            f'circuiting on whichever ref a set happened to yield first: {messages}')

    def test_plain_restricted_persons_question_still_renders_under_linked(self):
        # Not over-broadened: by-request is SPEC §19's ONE no-override tier.
        # A plain `restricted: true` origin - a lesser tier other export
        # paths can unlock via --include-restricted - must still surface
        # their open questions under `--linked`, exactly as `--linked`
        # already shows that same person's own restricted claims/sources/
        # name in full (SourcePageTests.
        # test_standalone_shows_accepted_only_linked_shows_everything, etc.).
        self._seed_person('p-aaaaaaaaaa', 'Plainly Restricted Pat', surname='Pat',
                          frontmatter_extra='restricted: true')
        research_path = self.archive_root / 'people' / 'pat__test_research_p-aaaaaaaaaa.md'
        research_path.write_text(
            '---\nid: p-aaaaaaaaaa\ncreated: 2026-06-01\n---\n\n'
            '## Open Questions\n\n'
            '## Q: Where was Pat actually born?\n'
            '- status: open\n'
            '- refs: [P-aaaaaaaaaa]\n'
            '- context:\n'
            '  - (human, 2026-06-01) Two conflicting county records.\n',
            encoding='utf-8')
        lo = self._run(linked=True, workbench=True)
        self.assertTrue(lo.ok, lo.messages)
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Where was Pat actually born?', html)
        self.assertIn('Two conflicting county records', html)

    def test_undecodable_questions_md_is_skipped_with_a_warning_not_a_crash(self):
        # PR #179 review, finding 2 (P2, crash/availability): `_lib.
        # parse_questions` used to read notes/questions.md with a plain
        # `path.read_text(encoding='utf-8')` behind an `except OSError` -
        # `UnicodeDecodeError` is a `ValueError`, so it escaped straight out
        # of `_load_open_questions`, through `prepare()`, and out of
        # `run_site` itself, which promises to always return a `Result`.
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe')
        bad = self.archive_root / 'notes' / 'questions.md'
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes('## Q: Kraków connection?\n- status: open\n'.encode('cp1252'))
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        self.assertTrue(
            any('notes/questions.md' in m and "isn't saved as UTF-8 text" in m
                for m in messages), messages)
        # One bad file costs only its own content - every other page builds fine.
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertNotIn('Kraków connection', html)

    def test_undecodable_research_file_is_skipped_others_still_index(self):
        self._seed_person('p-aaaaaaaaaa', 'Jane Doe', surname='Doe')
        self._seed_person('p-bbbbbbbbbb', 'Bob Roe', surname='Roe')
        bad_research = self.archive_root / 'people' / 'roe__test_research_p-bbbbbbbbbb.md'
        bad_research.write_bytes(
            ('---\nid: p-bbbbbbbbbb\n---\n\n## Open Questions\n\n'
             '## Q: Kraków connection?\n- status: open\n- refs: [P-bbbbbbbbbb]\n')
            .encode('cp1252'))
        self._write_questions_md(
            '## Q: Healthy question?\n- status: open\n- refs: [P-aaaaaaaaaa]\n'
            '- context:\n  - (human, 2026-06-01) Still readable.\n'
        )
        res = self._run(linked=True, workbench=True)
        self.assertTrue(res.ok, res.messages)
        messages = res['messages']
        self.assertTrue(
            any('roe__test_research_p-bbbbbbbbbb.md' in m
                and "isn't saved as UTF-8 text" in m for m in messages), messages)
        html_a = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('Healthy question?', html_a)


# ── A person's vitals are their OWN, not their relatives' (#126) ─────────────
#
# A vital record names more than the person it is a record OF: a birth
# certificate names the baby, both parents, and the informant. Selecting a
# person's Born/Died/Married by "any accepted vital claim that NAMES them" put
# a son's birth date in his mother's summary box and on her chart node - a
# plain factual error, and one a reader has no way to spot. Same defect as #58
# (marriage pairing) and #118 (social edges), one query further on: the fix is
# the same one, `roles:` says who a claim is about (SPEC §8.3).

class VitalSubjectScopingTests(_Base):
    MOM = 'p-mmmmmmmmmm'
    SON = 'p-ssssssssss'

    def _seed_birth_certificate(self, roles, also_named=()):
        """The son's birth certificate, naming his mother as the parent."""
        self._seed_person(self.SON, 'Peter Marr')
        self._seed_person(self.MOM, 'Iris Marr')
        self._seed_source('s-1111111111', 'Birth certificate',
                          source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth',
                         'Born at Riverton', status='accepted', date_edtf='1888',
                         place_text='Riverton',
                         persons=(self.SON, self.MOM, *also_named), roles=roles)

    def test_mother_named_as_parent_gets_no_born_row_of_her_own(self):
        self._seed_birth_certificate({self.SON: 'child', self.MOM: 'parent'})
        self._run(linked=True)
        self.assertNotIn(
            'Born</dt>', self._read(f'persons/{self.MOM}.html'),
            "a mother named as `parent` on her son's birth certificate must "
            'not have his birth date rendered as her own')

    def test_the_child_the_claim_names_still_gets_his_born_row(self):
        # The other half of the two-sided rule: scoping must not cost the
        # person whose record it actually is their own summary line.
        self._seed_birth_certificate({self.SON: 'child', self.MOM: 'parent'})
        self._run(linked=True)
        html = self._read(f'persons/{self.SON}.html')
        self.assertIn('Born</dt>', html)
        self.assertIn('1888', html)

    def test_a_namesake_named_on_the_birth_gets_no_born_row_and_no_child_edge(self):
        # "Peter was named for his grandfather": the grandfather is placed on
        # the birth certificate with `named_for:`. He gets no Born row from it
        # and no family tie to Peter.
        gf = 'p-gggggggggg'
        self._seed_person(gf, 'Elias Marr')
        self._seed_birth_certificate({self.SON: 'child', self.MOM: 'parent',
                                      gf: 'named_for'}, also_named=(gf,))
        self._run(linked=True)
        gf_html = self._read(f'persons/{gf}.html')
        self.assertNotIn('Born</dt>', gf_html)
        self.assertNotIn(f'persons/{self.SON}.html', gf_html)
        self.assertIn('Born</dt>', self._read(f'persons/{self.SON}.html'))

    def test_an_unroled_baby_is_still_read_as_the_subject(self):
        # `roles: {parent: [mother]}` with the baby left unmarked is an
        # ordinary way to write the claim. The claim said what the OTHER person
        # was, so the one it left unroled is the one it is about.
        self._seed_birth_certificate({self.MOM: 'parent'})
        self._run(linked=True)
        self.assertIn('Born</dt>', self._read(f'persons/{self.SON}.html'))
        self.assertNotIn('Born</dt>', self._read(f'persons/{self.MOM}.html'))

    def test_a_legacy_claim_naming_two_people_with_no_roles_gets_neither_a_born_row(
            self) -> None:
        # Two people, no roles: map at all - the claim has not said which of
        # them was born. Showing it as BOTH of their own births is exactly
        # this class's own bug (a mother's `Born: 1888` copied off her son's
        # birth certificate), reached through the unroled case instead of the
        # miscast one: the old back-compatibility bargain used to guess
        # "everyone" for a claim with zero role signal at all, which is #126
        # restated rather than fixed (#126, reopened - this exact shape is
        # what let the Died/Buried fields keep showing a relative's record
        # after the roled cases were already scoped correctly). A missing
        # Born row is recoverable by adding roles:; a false one is not.
        self._seed_birth_certificate(None)
        self._run(linked=True)
        self.assertNotIn('Born</dt>', self._read(f'persons/{self.MOM}.html'))
        self.assertNotIn('Born</dt>', self._read(f'persons/{self.SON}.html'))

    def test_a_legacy_claim_naming_only_the_child_keeps_its_old_behaviour(self) -> None:
        # One person named, no roles: map - nobody to be ambiguous about, so
        # the pre-#126 "the claim never said, so nothing is withheld"
        # back-compatibility bargain is still exactly right here.
        self._seed_person(self.SON, 'Peter Marr')
        self._seed_source('s-1111111111', 'Birth certificate',
                          source_type='vital-record')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth',
                         'Born at Riverton', status='accepted', date_edtf='1888',
                         place_text='Riverton', persons=(self.SON,), roles=None)
        self._run(linked=True)
        self.assertIn('Born</dt>', self._read(f'persons/{self.SON}.html'))

    def test_chart_node_shows_only_the_subjects_own_life_dates(self):
        # The chart half of #126: `_person_vitals` labels every node, so the
        # same blind join printed "b. 1888" under the mother's name too - a
        # node whose dates belong to the person one row below it.
        self._seed_birth_certificate({self.SON: 'child', self.MOM: 'parent'})
        self._seed_rel(self.SON, 'parent', self.MOM)
        self._seed_rel(self.MOM, 'child', self.SON)
        self._run(linked=True)
        html = self._read(f'persons/{self.SON}.html')
        from test_site_family_tree import tree_data
        data = tree_data(html)
        self.assertIn('1888', data['people'][self.SON]['y'])
        self.assertNotIn('1888', data['people'][self.MOM].get('y', ''),
                         'his mother\'s box must not repeat his birth year')
        self.assertTrue(data['hourglass']['parents'])
        for parent in data['hourglass']['parents']:
            self.assertNotIn('1888', parent.get('years') or '')

    def test_a_relative_on_a_death_record_gets_no_died_row(self):
        # SPEC §8.3 has no role word for the deceased, so a death claim can
        # only say who the OTHERS were. The daughter who reported the death is
        # named `child`; the unroled person is the one who died.
        self._seed_person(self.SON, 'Peter Marr')
        self._seed_person(self.MOM, 'Iris Marr')
        self._seed_source('s-2222222222', 'Death certificate',
                          source_type='vital-record')
        self._seed_claim('c-2222222222', 's-2222222222', 'death',
                         'Died at Riverton', status='accepted', date_edtf='1920',
                         persons=(self.MOM, self.SON), roles={self.SON: 'child'})
        self._run(linked=True)
        self.assertNotIn('Died</dt>', self._read(f'persons/{self.SON}.html'))
        self.assertIn('Died</dt>', self._read(f'persons/{self.MOM}.html'))

    def test_a_parent_on_a_marriage_certificate_gets_no_married_row(self):
        # A marriage certificate ordinarily names the couple AND both sets of
        # parents; only `roles: spouse:` says which of them married.
        self._seed_person(self.SON, 'Peter Marr')
        self._seed_person(self.MOM, 'Iris Marr')
        self._seed_person('p-wwwwwwwwww', 'Ada Finch')
        self._seed_source('s-3333333333', 'Marriage record',
                          source_type='vital-record')
        self._seed_claim('c-3333333333', 's-3333333333', 'marriage',
                         'Married at Riverton', status='accepted', date_edtf='1910',
                         persons=(self.SON, 'p-wwwwwwwwww', self.MOM),
                         roles={self.SON: 'spouse', 'p-wwwwwwwwww': 'spouse',
                                self.MOM: 'parent'})
        self._run(linked=True)
        self.assertNotIn('Married</dt>', self._read(f'persons/{self.MOM}.html'))
        self.assertIn('Married</dt>', self._read(f'persons/{self.SON}.html'))

    def test_both_halves_of_a_couple_keep_married_when_only_one_is_roled(self):
        # `roles: {spouse: [P-a]}` with the partner left unroled is the typo
        # case `_lib.spouse_parties` documents - a mistyped id, a name that
        # stopped resolving - and that rule still reads the two as a couple, so
        # `fha index` mints the spouse edge and `fha gedcom` writes the MARR.
        # The summary block has to agree: dropping the partner's Married row
        # here would leave her page denying a marriage the rest of the archive
        # asserts about her.
        self._seed_person(self.SON, 'Peter Marr')
        self._seed_person('p-wwwwwwwwww', 'Ada Finch')
        self._seed_source('s-4444444444', 'Marriage record',
                          source_type='vital-record')
        self._seed_claim('c-4444444444', 's-4444444444', 'marriage',
                         'Married at Riverton', status='accepted', date_edtf='1910',
                         persons=(self.SON, 'p-wwwwwwwwww'),
                         roles={self.SON: 'spouse'})
        self._run(linked=True)
        self.assertIn('Married</dt>', self._read(f'persons/{self.SON}.html'))
        self.assertIn(
            'Married</dt>', self._read('persons/p-wwwwwwwwww.html'),
            'the partner a couple claim leaves unroled is still half of the '
            'couple `spouse_parties` derives, so her own Married row stands')


# One fan label: a <text class="fan-label"> holding one <textPath> per name
# line, optionally followed by its <text class="fan-years"> line.
_FAN_LABEL_RE = re.compile(
    r'<text class="fan-label[^"]*" font-size="([0-9.]+)">(.*?)</text>'
    r'(?:<text class="fan-years" font-size="([0-9.]+)">(.*?)</text>)?', re.S)
_FAN_TEXTPATH_RE = re.compile(r'<textPath href="#([^"]+)"[^>]*>([^<]*)</textPath>')
_FAN_TITLED_RE = re.compile(r'<title>([^<]*)</title>(<text class="fan-label.*?)</(?:a|g)>', re.S)
_FAN_PATH_RE = re.compile(r'<path id="([^"]+)" d="([^"]+)"/>')

# Largest label size each ring is allowed (by generation) and the readable
# floor below which a name is shortened instead of shrunk further. Written down
# here so the tests below state the contract from the chart plan rather than
# echoing whatever the renderer happens to emit. Rings 1-3 keep the sizes they
# had before the fan went to five generations.
_RING_MAX_FS = {1: 13.0, 2: 12.0, 3: 11.0, 4: 10.0, 5: 9.5, 6: 9.0}
_FS_FLOOR = 8.0


def _fan_labels(svg):
    """[(font_size, shown_text)] for every ancestor label in a fan SVG, in
    document order (the subject's hub label is a different class and excluded).
    A name drawn on two lines is joined back with one space."""
    return [(float(fs), ' '.join(t for _, t in _FAN_TEXTPATH_RE.findall(inner)))
            for fs, inner, _fy, _years in _FAN_LABEL_RE.findall(svg)]


def _fan_items(svg):
    """{title: item} for every titled ancestor label in a fan SVG. An item is
    {'fs', 'lines': [(path_id, text)], 'fy', 'years': [(path_id, text)]}."""
    items = {}
    for title, body in _FAN_TITLED_RE.findall(svg):
        m = _FAN_LABEL_RE.search(body)
        if m is None:
            continue
        fs, inner, fy, years = m.groups()
        items[title] = {'fs': float(fs), 'lines': _FAN_TEXTPATH_RE.findall(inner),
                        'fy': float(fy) if fy else None,
                        'years': _FAN_TEXTPATH_RE.findall(years or '')}
    return items


class FanChartLabelTests(_Base):
    """Issue #116: `_render_fan_svg` sizes each label to fit its own arc and
    writes that size as an SVG font-size presentation attribute. Presentation
    attributes carry zero specificity, so `.fan-label { font-size: 11px }` beat
    every computed size - each label was laid out for one size and drawn at
    another, and the long outer names ran off the end of their textPath. The
    stylesheet now keeps its default on the container instead, where it is
    inherited and so yields to a label's own attribute."""

    def _fan(self, num_to_name):
        """Fan SVG for {Ahnentafel number: name}, drawn to the same depth person
        pages use (site._FAN_GENERATIONS) so the arcs are the real ones."""
        labels = {1: {'name': 'Subject', 'url': None}}
        for num, nm in num_to_name.items():
            labels[num] = {'name': nm, 'url': None}
        return site._render_fan_svg(labels, site._FAN_GENERATIONS)

    def test_every_label_carries_its_own_font_size(self):
        # The stylesheet no longer sizes .fan-label, so the attribute is now
        # load-bearing: a label emitted without one would inherit the fallback
        # and lose its fit entirely.
        svg = self._fan({2: 'Calvin George Hartley', 3: 'Ada', 6: 'Harriet Frances Webb'})
        self.assertEqual(svg.count('class="fan-label"'), len(_fan_labels(svg)))
        self.assertEqual(len(_fan_labels(svg)), 3)

    def test_labels_are_sized_per_arc_not_one_flat_size(self):
        # The point of the auto-shrink: a long name and a short one on the same
        # ring get different sizes. One flat size for both is the #116 symptom.
        # The long name is long enough that even split onto two lines (given
        # names, then surname) it cannot keep the ring's full size.
        svg = self._fan({2: 'Bo', 3: 'Chastina Augustabella Reedsworth'})
        sizes = {fs for fs, _ in _fan_labels(svg)}
        self.assertEqual(len(sizes), 2, f'expected two distinct label sizes, got {sizes}')

    def test_a_name_the_shrink_can_fit_is_never_shortened(self):
        # 'Chastina Augusta Reed' is 21 characters: the shrink picks a size at
        # which the whole name fits, so shortening it is a contradiction. The
        # character budget used to be derived back out of that size, and float
        # rounding turned "exactly 21 fit" into 20 - an ellipsis on a name the
        # renderer had just made room for.
        for name in ('Chastina Augusta Reed', 'Caleb Comstock Hartley',
                     'Wilhelmina Cartwright'):
            for num in (2, 4, 8):
                svg = self._fan({num: name})
                fs, shown = _fan_labels(svg)[0]
                if fs > _FS_FLOOR:
                    self.assertEqual(shown, name,
                                     f'{name!r} shortened at {fs}px, above the {_FS_FLOOR}px floor')

    def test_a_short_name_keeps_its_rings_full_size(self):
        # The fix must not shrink the common case: a name with room to spare
        # renders at its ring's ceiling, not at some universally reduced size.
        for num, gen in ((2, 1), (4, 2), (8, 3)):
            svg = self._fan({num: 'Ada'})
            fs, shown = _fan_labels(svg)[0]
            self.assertEqual(shown, 'Ada')
            self.assertEqual(fs, _RING_MAX_FS[gen])

    def test_a_name_past_the_floor_is_shortened_and_kept_in_the_tooltip(self):
        # Below the readable floor the renderer stops shrinking and shortens
        # instead - never lossily, because the whole name rides a <title>.
        long_name = 'Maximilian Bartholomew Fitzwilliam Cholmondeley'
        svg = self._fan({8: long_name})
        fs, shown = _fan_labels(svg)[0]
        self.assertEqual(fs, _FS_FLOOR)
        self.assertIn('…', shown)
        self.assertLess(len(shown), len(long_name))
        self.assertIn(f'<title>{long_name}</title>', svg)

    def test_a_label_is_shown_whole_or_sized_at_the_floor(self):
        # The renderer's contract in one line: shrink to fit, and shorten only
        # once shrinking has bottomed out. Swept across name lengths and rings
        # because the failure was a float edge that hit only some lengths.
        for num, gen in ((2, 1), (4, 2), (8, 3)):
            for length in range(1, 41):
                name = 'M' * length
                fs, shown = _fan_labels(self._fan({num: name}))[0]
                self.assertGreaterEqual(fs, _FS_FLOOR)
                self.assertLessEqual(fs, _RING_MAX_FS[gen])
                if shown != name:
                    self.assertEqual(fs, _FS_FLOOR,
                                     f'{length}-char name shortened at {fs}px on ring {gen}')


# The fan's geometry, from the chart plan (08-3). The tests derive every
# expected number from these, not from the renderer's output.
_FAN_R0 = 54
_FAN_T_ARC = 64
_FAN_T_RADIAL = 104
_FAN_ARC_MIN = 72
_FAN_PAD = 4
_FAN_CW = 0.66
_FAN_LH = 1.15


def _fan_rings_by_formula(n, span=math.pi):
    """[(mode, r_in, r_out)] for generations 1..n: a ring keeps curved labels
    while its mid-radius arc is at least ARC_MIN long."""
    rings, r = [], _FAN_R0
    for g in range(1, n + 1):
        seg = span / 2 ** g
        # A cell that is a whole half circle is read level, never along its arc.
        mode = ('arc' if (r + _FAN_T_ARC / 2) * seg >= _FAN_ARC_MIN and seg < math.pi - 1e-9
                else 'radial')
        t = _FAN_T_ARC if mode == 'arc' else _FAN_T_RADIAL
        rings.append((mode, r, r + t))
        r += t
    return rings


def _fan_full_labels(depth, *, dates=None, name=None):
    """An Ahnentafel map with every slot filled down to `depth` generations."""
    labels = {1: {'name': 'Subject Hartley', 'url': None}}
    for num in range(2, 2 ** (depth + 1)):
        labels[num] = {'name': name(num) if name else f'Anc{num} Hartley', 'url': None,
                       'surname': 'Hartley', 'redacted': False,
                       'dates': dates or {'birth': None, 'death': None}}
    return labels


def _fan_cell_count(svg):
    """Ancestor cells in a fan SVG: not the hub, not a Private card. A cell may
    carry a side or repeat class beside `fan-seg`."""
    return len(re.findall(r'<path class="fan-seg(?: fan-(?:line|seg-repeat)[a-z-]*)*"', svg))


def _fan_line_length(d):
    """Length of a straight label path `M x,y L x,y`."""
    m = re.fullmatch(r'M([-0-9.]+),([-0-9.]+) L([-0-9.]+),([-0-9.]+)', d)
    x1, y1, x2, y2 = map(float, m.groups())
    return math.hypot(x2 - x1, y2 - y1)


def _fan_slot_of(title):
    """The Ahnentafel number written into a `_fan_full_labels` name."""
    return int(re.match(r'Anc(\d+)', title).group(1))


class FanChartGeometryTests(unittest.TestCase):
    """A person page's ancestor fan reaches five generations (great-great-
    great-grandparents). The inner rings, where an arc is long, carry names
    curved along the ring on two lines with the years under them; the outer
    rings, where a curved line would be too short to read, run names outward
    along the radius. Every line must fit its cell at a size between the
    readable floor and its ring's cap."""

    def test_ring_modes_follow_arc_length(self):
        rings = _fan_rings_by_formula(5)
        self.assertEqual([m for m, _, _ in rings], ['arc'] * 3 + ['radial'] * 2)
        svg = site._render_fan_svg(_fan_full_labels(5), 5)
        paths = dict(_FAN_PATH_RE.findall(svg))
        items = _fan_items(svg)
        self.assertEqual(len(items), 62)
        for title, item in items.items():
            g = _fan_slot_of(title).bit_length() - 1
            mode = rings[g - 1][0]
            for pid, _text in item['lines'] + item['years']:
                if mode == 'arc':
                    self.assertIn(' A', paths[pid], f'{title}: expected a curved line')
                else:
                    self.assertNotIn('A', paths[pid], f'{title}: expected a straight line')

    def test_no_label_is_larger_than_its_ring_cap_or_smaller_than_the_floor(self):
        for num in (2, 4, 8, 16, 32):
            gen = num.bit_length() - 1
            for length in range(1, 41):
                name = 'M' * length
                labels = {1: {'name': 'Subject', 'url': None}, num: {'name': name, 'url': None}}
                fs, shown = _fan_labels(site._render_fan_svg(labels, 5))[0]
                with self.subTest(slot=num, length=length):
                    self.assertGreaterEqual(fs, _FS_FLOOR)
                    self.assertLessEqual(fs, _RING_MAX_FS[gen])
                    if shown != name:
                        self.assertEqual(fs, _FS_FLOOR)

    def test_a_long_name_splits_given_and_surname_on_an_arc_ring(self):
        labels = {1: {'name': 'Subject', 'url': None},
                  2: {'name': 'Calvin George Hartley', 'surname': 'Hartley', 'url': None}}
        item = _fan_items(site._render_fan_svg(labels, 5))['Calvin George Hartley']
        self.assertEqual([t for _, t in item['lines']], ['Calvin George', 'Hartley'])

    def test_a_long_name_wraps_to_two_lines_on_a_radial_ring_instead_of_being_cut(self):
        # Slot 16 sits on the fourth ring, where names run outward. On one
        # line this name would be shrunk to the floor and then cut short.
        name = 'Calvin George Hartley'
        labels = {1: {'name': 'Subject', 'url': None},
                  16: {'name': name, 'surname': 'Hartley', 'url': None,
                       'dates': {'birth': '1840', 'death': '1901'}}}
        item = _fan_items(site._render_fan_svg(labels, 5))[name + ', 1840-1901']
        self.assertEqual([t for _, t in item['lines']], ['Calvin George', 'Hartley'])
        self.assertEqual([t for _, t in item['years']], ['1840-1901'])
        self.assertGreater(item['fs'], _FS_FLOOR)

    def test_a_short_name_stays_on_one_line_on_a_radial_ring(self):
        labels = {1: {'name': 'Subject', 'url': None},
                  16: {'name': 'Bo Ford', 'surname': 'Ford', 'url': None}}
        item = _fan_items(site._render_fan_svg(labels, 5))['Bo Ford']
        self.assertEqual([t for _, t in item['lines']], ['Bo Ford'])

    def test_a_radial_cell_too_narrow_for_two_name_lines_keeps_one(self):
        # Width for two lines only: the name stays whole and the years go,
        # rather than the name wrapping and losing the room it needs.
        fit = site._fan_fit_radial('Calvin George Hartley', 'Hartley', '1840-1901', 6,
                                   300.0, _FAN_T_RADIAL,
                                   (2 * _FAN_LH * _FS_FLOOR + 2) / 300.0)
        self.assertLessEqual(len(fit['lines']) + (1 if fit['years'] else 0), 2)

    def test_a_short_name_stays_on_one_line(self):
        labels = {1: {'name': 'Subject', 'url': None},
                  2: {'name': 'Bo Ford', 'surname': 'Ford', 'url': None}}
        item = _fan_items(site._render_fan_svg(labels, 5))['Bo Ford']
        self.assertEqual([t for _, t in item['lines']], ['Bo Ford'])

    def test_a_surname_with_a_particle_stays_whole(self):
        labels = {1: {'name': 'Subject', 'url': None},
                  2: {'name': 'Anna van der Berg', 'surname': 'van der Berg', 'url': None}}
        item = _fan_items(site._render_fan_svg(labels, 5))['Anna van der Berg']
        self.assertEqual([t for _, t in item['lines']], ['Anna', 'van der Berg'])

    def test_years_ride_under_the_name_and_drop_when_there_is_no_room(self):
        dates = {'birth': '1840-03-02', 'death': '1941'}
        svg = site._render_fan_svg(_fan_full_labels(6, dates=dates), 6)
        items = _fan_items(svg)
        self.assertEqual([t for _, t in items['Anc2 Hartley, 1840-1941']['years']], ['1840-1941'])
        # The narrowest cell on a six-generation fan: its years line is drawn
        # only when two lines fit across the narrow end of the cell.
        _mode, r_in, _r_out = _fan_rings_by_formula(6)[5]
        w = r_in * (math.pi / 2 ** 6) - 2
        has_years = bool(items['Anc63 Hartley, 1840-1941']['years'])
        self.assertEqual(has_years, w >= 2 * _FAN_LH * _FS_FLOOR)
        # And a radial cell too narrow for two lines keeps the name only.
        fit = site._fan_fit_radial('Anc63 Hartley', 'Hartley', '1840-1941', 6, 300.0, _FAN_T_RADIAL,
                                   (2 * _FAN_LH * _FS_FLOOR - 1 + 2) / 300.0)
        self.assertEqual(fit['years'], '')
        self.assertTrue(fit['lines'])

    def test_a_radial_cell_too_narrow_for_one_line_draws_no_text(self):
        self.assertIsNone(site._fan_fit_radial('Anc63 Hartley', 'Hartley', '', 6, 300.0, _FAN_T_RADIAL,
                                               (_FAN_LH * _FS_FLOOR - 1 + 2) / 300.0))

    def test_years_use_a_hyphen(self):
        for dates in ({'birth': '1840', 'death': '1941'}, {'birth': '1840', 'death': None},
                      {'birth': None, 'death': '1941'}):
            svg = site._render_fan_svg(_fan_full_labels(5, dates=dates), 5)
            self.assertNotIn('–', svg)
            self.assertNotIn('—', svg)
        items = _fan_items(site._render_fan_svg(
            _fan_full_labels(1, dates={'birth': '1840', 'death': None}), 5))
        self.assertEqual([t for _, t in items['Anc2 Hartley, b. 1840']['years']], ['b. 1840'])
        items = _fan_items(site._render_fan_svg(
            _fan_full_labels(1, dates={'birth': None, 'death': '1941'}), 5))
        self.assertEqual([t for _, t in items['Anc2 Hartley, d. 1941']['years']], ['d. 1941'])

    def test_years_say_before_after_about_decade_and_range(self):
        # Owner decision: a qualified date keeps its meaning on the chart.
        cases = [('1840', '1840'), ('1840-03-02', '1840'), ('1840?', '1840'),
                 ('[..1920]', 'bef. 1920'), ('[..1920-05]', 'bef. 1920'),
                 ('[1880-09-30..]', 'aft. 1880'), ('1850~', 'abt. 1850'),
                 ('1850%', 'abt. 1850'), ('1850-05-20~', 'abt. 1850'),
                 ('185X', '1850s'), ('18XX', '1800s'),
                 ('1918/1920', '1918–1920'), ('1871-02/1871-03', '1871'),
                 ('', ''), (None, '')]
        for edtf, want in cases:
            with self.subTest(edtf=edtf):
                self.assertEqual(site._chart_year(edtf), want)
        svg = site._render_fan_svg(_fan_full_labels(
            1, dates={'birth': '185X', 'death': '[..1920]'}), 5)
        items = _fan_items(svg)
        self.assertEqual([t for _, t in items['Anc2 Hartley, 1850s-bef. 1920']['years']],
                         ['1850s-bef. 1920'])
        self.assertIn('<title>Anc3 Hartley, 1850s-bef. 1920</title>', svg)

    def test_a_long_years_line_shrinks_before_it_is_dropped(self):
        svg = site._render_fan_svg(_fan_full_labels(
            1, dates={'birth': '[..1840]', 'death': '[1941-01-02..]'}), 5)
        item = _fan_items(svg)['Anc2 Hartley, bef. 1840-aft. 1941']
        self.assertEqual([t for _, t in item['years']], ['bef. 1840-aft. 1941'])
        self.assertGreaterEqual(item["fy"], 8.0)

    def test_the_family_chart_uses_the_same_short_forms(self):
        self.assertEqual(site._pedigree_years({'birth': '1850~', 'death': '[1920..]'}),
                         'abt. 1850–aft. 1920')
        self.assertEqual(site._pedigree_years({'birth': '185X', 'death': None}), 'b. 1850s')

    def test_a_date_range_never_reads_as_birth_and_death(self):
        # "1918–1920–1990" could be read as born 1918, died 1920. With a
        # range on either side, both charts spell out b. and d.
        self.assertEqual(site._pedigree_years({'birth': '1918/1920', 'death': '1990'}),
                         'b. 1918–1920, d. 1990')
        self.assertEqual(site._fan_years({'birth': '1850', 'death': '1918/1920'}),
                         'b. 1850, d. 1918–1920')
        self.assertEqual(site._fan_years({'birth': '1850', 'death': '1920'}), '1850-1920')

    def test_every_line_fits_its_cell(self):
        for dates in ({'birth': '1840', 'death': '1941'},
                      {'birth': '[..1840]', 'death': '[1941-01-02..]'},
                      {'birth': '1838/1841', 'death': '194X'}):
            for span_deg in (180, 270, 360):
                self._every_line_fits(dates, span_deg)

    def _every_line_fits(self, dates, span_deg=180):
        # Measured on the path each line is actually drawn on, so a poster's
        # lower half (where the lines stack the other way) is held to it too.
        span = math.radians(span_deg)
        for depth in (5, 6):
            rings = _fan_rings_by_formula(depth, span)
            for name in (lambda n: f'Anc{n} Hartley',
                         lambda n: f'Anc{n} Wilhelmina Bartholomew Cartwright-Hartley',
                         lambda n: f'Anc{n} Wilhelmina Augusta Brandenburg'):
                svg = site._render_fan_svg(_fan_full_labels(depth, dates=dates, name=name), depth,
                                           span_deg=span_deg)
                paths = dict(_FAN_PATH_RE.findall(svg))
                for title, item in _fan_items(svg).items():
                    g = _fan_slot_of(title).bit_length() - 1
                    mode, r_in, r_out = rings[g - 1]
                    seg = span / 2 ** g
                    lines = [(item['fs'], pid, t) for pid, t in item['lines']]
                    lines += [(item['fy'], pid, t) for pid, t in item['years']]
                    for fs, pid, text in lines:
                        if mode == 'arc':
                            r = float(re.search(r' A([0-9.]+),', paths[pid]).group(1))
                            self.assertGreaterEqual(r, r_in)
                            self.assertLessEqual(r, r_out)
                            avail = r * seg - 2 * _FAN_PAD
                        else:
                            avail = min(_fan_line_length(paths[pid]), r_out - r_in - 2 * _FAN_PAD)
                        with self.subTest(span=span_deg, depth=depth, title=title, line=text):
                            self.assertLessEqual(len(text) * _FAN_CW * fs, avail + 0.5)
                    if mode == 'radial':
                        # Stacked lines fit across the narrow end of the cell.
                        w = r_in * seg - 2
                        self.assertLessEqual(len(lines) * _FAN_LH * item['fs'], w + 0.5)

    def test_a_redacted_ancestor_has_a_segment_and_no_text(self):
        labels = _fan_full_labels(5)
        labels[32] = {'name': '', 'url': None, 'redacted': True}
        svg = site._render_fan_svg(labels, 5)
        self.assertEqual(_fan_cell_count(svg), 62)
        self.assertEqual(len(_fan_labels(svg)), 61)
        self.assertNotIn('Anc32', svg)

    def test_the_fan_is_byte_identical_across_two_renders(self):
        labels = _fan_full_labels(5, dates={'birth': '1840', 'death': '1941'})
        self.assertEqual(site._render_fan_svg(labels, 5), site._render_fan_svg(labels, 5))

    def test_the_canvas_holds_every_cell(self):
        for depth in (1, 3, 5, 6):
            svg = site._render_fan_svg(_fan_full_labels(depth), depth)
            w, h = map(float, re.search(r'viewBox="0 0 (\d+) (\d+)"', svg).groups())
            for x, y in re.findall(r'([-0-9.]+),([-0-9.]+)', svg):
                with self.subTest(depth=depth):
                    self.assertTrue(0 <= float(x) <= w and 0 <= float(y) <= h, (x, y, w, h))

    def test_fan_years_class_carries_no_font_size_in_css(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        m = re.search(r'^\.fan-years\s*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(m, '.fan-years rule not found in design/styles.css')
        self.assertNotIn('font-size', m.group(1))


class FanChartDepthTests(_Base):
    """The fan on a person's page, built through `fha site`."""

    def _seed_full_tree(self, depth):
        """Every ancestor slot filled down to `depth` generations, fathers in
        the even slots and mothers in the odd ones."""
        self._seed_person('p-0000000001', 'Subject Hartley', surname='Hartley')
        for num in range(2, 2 ** (depth + 1)):
            self._seed_person(f'p-{num:010d}', f'Anc{num} Hartley', surname='Hartley',
                              sex='M' if num % 2 == 0 else 'F')
            self._seed_rel(f'p-{num // 2:010d}', 'parent', f'p-{num:010d}')

    def _fan(self, pid='p-0000000001'):
        page = self._read(f'persons/{pid}.html')
        return re.search(r'<svg class="fan-chart.*?</svg>', page, re.S).group(0)


    def test_the_fan_is_byte_identical_across_two_builds(self):
        self._seed_full_tree(5)
        self._run()
        first = self._read('persons/p-0000000001.html')
        self._run()
        self.assertEqual(first, self._read('persons/p-0000000001.html'))


# The poster angles (08-4). Path coordinates are read back out of the SVG and
# checked against the geometry written down here, not against the renderer.
_FAN_POINT_RE = re.compile(r'(-?[0-9]+\.?[0-9]*),(-?[0-9]+\.?[0-9]*)')


def _fan_viewbox(svg):
    return tuple(float(v) for v in re.search(r'viewBox="([^"]+)"', svg).group(1).split())


class FanPosterGeometryTests(unittest.TestCase):
    """A fan can be set to 270 degrees or a full circle so a family can print
    a poster with every name readable and upright."""

    def _svg(self, depth, span_deg, **kw):
        return site._render_fan_svg(_fan_full_labels(depth, **kw), depth, span_deg=span_deg)

    def _segs(self, svg):
        return re.findall(r'<path class="fan-seg(?: fan-(?:line|seg-repeat)[a-z-]*)*" style="[^"]*" d="([^"]+)"/>', svg)

    def test_a_fan_of_any_other_angle_is_refused(self):
        with self.assertRaises(ValueError):
            site._render_fan_svg(_fan_full_labels(2), 2, span_deg=200)

    def test_poster_angles_cover_the_whole_span(self):
        # Each generation's cells run end to end around the hub, the first
        # starting at the fan's left edge, and together they cover the span.
        for span_deg in (270, 360):
            span = math.radians(span_deg)
            rings = _fan_rings_by_formula(4, span)
            svg = self._svg(4, span_deg)
            centre = rings[-1][2] + 14
            segs = self._segs(svg)
            for g in range(1, 5):
                widths, his = [], []
                for d in segs[(1 << g) - 2:(1 << (g + 1)) - 2]:
                    pts = [tuple(map(float, m)) for m in
                           _FAN_POINT_RE.findall(re.sub(r'A[0-9.,]+ [01] [01] [01] ', '', d))]
                    lo, hi = pts[0], pts[1]      # M outer-low, arc to outer-high
                    a_lo = math.atan2(centre - lo[1], lo[0] - centre)
                    a_hi = math.atan2(centre - hi[1], hi[0] - centre)
                    widths.append((a_hi - a_lo) % (2 * math.pi) or 2 * math.pi)
                    his.append(a_hi)
                self.assertAlmostEqual(sum(widths), span, places=1)
                want = math.pi / 2 + span / 2
                self.assertAlmostEqual(math.cos(his[0]), math.cos(want), places=1)
                self.assertAlmostEqual(math.sin(his[0]), math.sin(want), places=1)

    def test_every_cell_sits_inside_the_canvas(self):
        for span_deg in (180, 270, 360):
            svg = self._svg(6, span_deg)
            _x, _y, w, h = _fan_viewbox(svg)
            hub = re.findall(r'<path class="fan-seg fan-seg-subject" d="([^"]+)"', svg)
            for d in self._segs(svg) + hub:
                for x, y in _FAN_POINT_RE.findall(re.sub(r'A[0-9.,]+ [01] [01] [01] ', '', d)):
                    self.assertTrue(-0.5 <= float(x) <= w + 0.5, (span_deg, x, w))
                    self.assertTrue(-0.5 <= float(y) <= h + 0.5, (span_deg, y, h))
        # The full circle is as tall as it is wide.
        _x, _y, w, h = _fan_viewbox(self._svg(6, 360))
        self.assertEqual(w, h)

    def test_lower_half_arc_text_reads_upright(self):
        # Below the horizontal a curved name runs counter-clockwise (left to
        # right along the bottom), so it is not upside down; above it, clockwise.
        svg = self._svg(3, 360)
        paths = dict(_FAN_PATH_RE.findall(svg))
        rings = _fan_rings_by_formula(3, 2 * math.pi)
        checked = {'lower': 0, 'upper': 0}
        for title, item in _fan_items(svg).items():
            num = _fan_slot_of(title)
            g = num.bit_length() - 1
            if rings[g - 1][0] != 'arc':
                continue
            seg = 2 * math.pi / 2 ** g
            mid = 3 * math.pi / 2 - (num - 2 ** g) * seg - seg / 2
            m = re.fullmatch(r'M([-0-9.]+),([-0-9.]+) A[0-9.]+,[0-9.]+ 0 [01] ([01]) ([-0-9.]+),([-0-9.]+)',
                             paths[item['lines'][0][0]])
            self.assertIsNotNone(m, title)
            if math.sin(mid) < -1e-9:
                self.assertEqual(m.group(3), '0', title)
                checked['lower'] += 1
            else:
                self.assertEqual(m.group(3), '1', title)
                checked['upper'] += 1
        self.assertGreater(checked['lower'], 2)
        self.assertGreater(checked['upper'], 2)

    def test_lower_half_name_lines_stack_with_the_name_nearest_the_hub(self):
        # On the lower half the hub side is the top as read, so the name sits
        # at the smaller radius and the years under it at the larger.
        dates = {'birth': '1840', 'death': '1901'}
        svg = self._svg(3, 360, dates=dates, name=lambda n: 'Calvin George Hartley')
        paths = dict(_FAN_PATH_RE.findall(svg))
        rings = _fan_rings_by_formula(3, 2 * math.pi)
        seen = 0
        # every name here is the same, so number the cells by document order
        cells = re.findall(r'<(?:a|g)[^>]*>(<title>[^<]*</title><text class="fan-label".*?)</(?:a|g)>', svg, re.S)
        slots = [n for n in range(2, 2 ** 4)]
        self.assertEqual(len(cells), len(slots))
        for num, cell in zip(slots, cells):
            g = num.bit_length() - 1
            seg = 2 * math.pi / 2 ** g
            mid = 3 * math.pi / 2 - (num - 2 ** g) * seg - seg / 2
            if rings[g - 1][0] != 'arc' or math.sin(mid) >= -1e-9:
                continue
            ids = re.findall(r'href="#([^"]+)"', cell)
            if len(ids) < 2:
                continue
            radii = [float(re.match(r'M[-0-9.]+,[-0-9.]+ A([0-9.]+),', paths[i]).group(1)) for i in ids]
            self.assertEqual(radii, sorted(radii), num)
            seen += 1
        self.assertGreater(seen, 0)

    def test_full_circle_parents_use_horizontal_text(self):
        # At 360 degrees each parent is a half circle: the name runs straight
        # across, level, on whichever side the parent is.
        svg = self._svg(3, 360)
        self.assertEqual(_fan_rings_by_formula(3, 2 * math.pi)[0][0], 'radial')
        paths = dict(_FAN_PATH_RE.findall(svg))
        items = _fan_items(svg)
        for num in (2, 3):
            item = next(i for t, i in items.items() if _fan_slot_of(t) == num)
            for pid, _t in item['lines']:
                m = re.fullmatch(r'M([-0-9.]+),([-0-9.]+) L([-0-9.]+),([-0-9.]+)', paths[pid])
                self.assertIsNotNone(m, paths[pid])
                self.assertAlmostEqual(float(m.group(2)), float(m.group(4)), places=1)
            # and it reads left to right
            sx, ex = (float(paths[item['lines'][0][0]].split()[0].split(',')[0][1:]),
                      float(paths[item['lines'][0][0]].split()[1].split(',')[0][1:]))
            self.assertLess(sx, ex)

    def test_the_hub_matches_the_angle(self):
        half = self._svg(2, 180)
        sector = self._svg(2, 270)
        circle = self._svg(2, 360)
        self.assertRegex(half, r'<path class="fan-seg fan-seg-subject" d="M[^"]* A54\.0,54\.0 0 0 1 ')
        self.assertRegex(sector, r'<path class="fan-seg fan-seg-subject" d="M[-0-9.,]+ L[-0-9.,]+ '
                                 r'A54\.0,54\.0 0 1 1 [-0-9.,]+ Z"')
        self.assertRegex(circle, r'<circle class="fan-seg fan-seg-subject" cx="[0-9.]+" '
                                 r'cy="[0-9.]+" r="54"')

    def test_the_hub_names_the_subject_on_two_lines_when_it_fits(self):
        labels = _fan_full_labels(2)
        labels[1].update(name='Ada Hartley', surname='Hartley')
        hub = re.search(r'<text class="fan-label-subject".*?</text>',
                        site._render_fan_svg(labels, 2, span_deg=360), re.S).group(0)
        self.assertEqual(re.findall(r'<tspan[^>]*>([^<]*)</tspan>', hub), ['Ada', 'Hartley'])
        labels[1].update(name='Alexandrina Montgomery-Hartley', surname='Montgomery-Hartley')
        hub = re.search(r'<text class="fan-label-subject".*?</text>',
                        site._render_fan_svg(labels, 2, span_deg=360), re.S).group(0)
        self.assertNotIn('<tspan', hub)
        self.assertIn('Alexandrina', hub)

    def test_no_curved_name_runs_past_the_horizontal(self):
        # At 270 degrees a parent's cell runs from the upper half down past
        # the horizontal. Its name keeps to one side, so its last letters do
        # not tip past sideways; a lower-half name still runs left to right.
        for depth in (3, 5):
            svg = self._svg(depth, 270, name=lambda n: f'Anc{n} Montgomery-Fitzwilliam Hartley')
            centre = _fan_rings_by_formula(depth, math.radians(270))[-1][2] + 14
            checked = 0
            for d in dict(_FAN_PATH_RE.findall(svg)).values():
                m = re.fullmatch(r'M([-0-9.]+),([-0-9.]+) A[0-9.]+,[0-9.]+ 0 [01] ([01]) '
                                 r'([-0-9.]+),([-0-9.]+)', d)
                if m is None:
                    continue                      # a straight (radial) line
                ys = (float(m.group(2)), float(m.group(5)))
                below = [y > centre + 0.15 for y in ys]
                above = [y < centre - 0.15 for y in ys]
                self.assertFalse(any(below) and any(above), d)
                if any(below):
                    self.assertEqual(m.group(3), '0', d)
                checked += 1
            self.assertGreater(checked, 4)

    def test_the_270_hub_keeps_its_name_off_the_open_notch(self):
        # The 270-degree hub is open at the bottom; two lines of 15px text
        # centred on the hub's middle put the surname in that gap.
        labels = _fan_full_labels(2)
        labels[1].update(name='Margaret Hartley', surname='Hartley')
        svg = site._render_fan_svg(labels, 2, span_deg=270)
        hub = re.search(r'<text class="fan-label-subject" x="([0-9.]+)" y="([0-9.]+)"', svg)
        centre = float(hub.group(1))                     # the canvas is square
        self.assertEqual(re.findall(r'<tspan[^>]*>([^<]*)</tspan>', svg), ['Margaret', 'Hartley'])
        last_line_foot = float(hub.group(2)) + 0.6 * 15 + 15 / 2
        self.assertLessEqual(last_line_foot, centre + 3, svg)

    def test_the_half_fan_is_unchanged(self):
        # The default is what the fan drew before the poster angles existed.
        labels = _fan_full_labels(5, dates={'birth': '1840', 'death': '1941'})
        svg = site._render_fan_svg(labels, 5)
        self.assertEqual(svg, site._render_fan_svg(labels, 5, span_deg=180))
        self.assertIn('<text class="fan-label-subject" x="', svg)
        self.assertNotIn('<circle', svg)


class FanPosterSettingsTests(_Base):
    """`site.fan_degrees` and `site.fan_generations` in fha.yaml."""

    def _config(self, extra):
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: P-aaaaaaaaaa\nsite:\n{extra}', encoding='utf-8')

    def _seed_full_tree(self, depth):
        self._seed_person('p-0000000001', 'Subject Hartley', surname='Hartley')
        for num in range(2, 2 ** (depth + 1)):
            self._seed_person(f'p-{num:010d}', f'Anc{num} Hartley', surname='Hartley',
                              sex='M' if num % 2 == 0 else 'F')
            self._seed_rel(f'p-{num // 2:010d}', 'parent', f'p-{num:010d}')

    def _fan(self):
        page = self._read('persons/p-0000000001.html')
        return re.search(r'<svg class="fan-chart.*?</svg>', page, re.S).group(0)

    def _fan_warnings(self, res):
        return [m for m in res['messages'] if 'fan_' in m]


    def test_a_quoted_number_is_read_as_that_number(self):
        # `fan_degrees: "360"` is what he meant; the sister setting
        # home_pedigree_generations reads "6" the same way.
        for cfg, want in (({'fan_degrees': '360'}, (360, 5)),
                          ({'fan_generations': ' 6 '}, (180, 6))):
            with self.subTest(cfg=cfg):
                degrees, generations, warnings = site._fan_settings(cfg)
                self.assertEqual((degrees, generations), want)
                self.assertEqual(warnings, [])


class FanPrivateCardTests(_Base):
    """In the shared site a living relative who is an adult fills their place
    in the ancestor fan and the family chart as a card reading "Private", with
    nothing else on it, so the dead ancestors behind them can still be shown.
    The adult rule is #436's (`_SiteBuilder._tree_card_kind`, D20 read
    literally): a recorded child makes an adult, so a teenage parent is a
    private card too. The preview on his own machine shows everyone."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        self._claims = 0

    def _born(self, pid, date):
        self._claims += 1
        self._seed_claim(f'c-b{self._claims:09d}', 's-1111111111', 'birth', 'born',
                         date_edtf=date, persons=(pid,), roles={pid: 'child'})

    def _parent(self, child, parent):
        self._claims += 1
        cid = f'c-p{self._claims:09d}'
        self._seed_claim(cid, 's-1111111111', 'relationship', 'parent of',
                         persons=(child, parent), roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=cid)
        self._seed_rel(parent, 'child', child, claim_id=cid)

    def _seed_family(self):
        # Wren (dead) is the child of two living adults: Fenwick, born 1961,
        # and Jessamy, with no birth recorded but a child. Fenwick's parents
        # are dead. Kit (dead) is the child of Tobias, a living 16-year-old
        # (an adult by D20, since he has a recorded child), and Nell, living
        # with no birth recorded. Tobias's father Silas is dead.
        self._seed_person('p-wren000000', 'Wren Hartley', surname='Hartley', sex='F')
        self._seed_person('p-fenw000000', 'Fenwick Ford', surname='Ford', living='true')
        self._seed_person('p-jess000000', 'Jessamy Cole', surname='Cole', living='unknown',
                          sex='F')
        self._seed_person('p-hugh000000', 'Hugh Ford', surname='Ford')
        self._seed_person('p-maef000000', 'Mae Ford', surname='Ford', sex='F')
        self._born('p-fenw000000', '1961-07-14')
        self._parent('p-wren000000', 'p-fenw000000')
        self._parent('p-wren000000', 'p-jess000000')
        self._parent('p-fenw000000', 'p-hugh000000')
        self._parent('p-fenw000000', 'p-maef000000')
        self._seed_person('p-kitt000000', 'Kit Webb', surname='Webb')
        self._seed_person('p-tobi000000', 'Tobias Webb', surname='Webb', living='true')
        self._seed_person('p-nell000000', 'Nell Reed', surname='Reed', living='true', sex='F')
        self._seed_person('p-sila000000', 'Silas Webb', surname='Webb')
        self._born('p-tobi000000', '2010-02-03')
        self._parent('p-kitt000000', 'p-tobi000000')
        self._parent('p-kitt000000', 'p-nell000000')
        self._parent('p-tobi000000', 'p-sila000000')

    LIVING = {'p-fenw000000': ('Fenwick Ford', 'Fenwick', '1961'),
              'p-jess000000': ('Jessamy Cole', 'Jessamy'),
              'p-tobi000000': ('Tobias Webb', 'Tobias', '2010'),
              'p-nell000000': ('Nell Reed', 'Nell')}

    def _fan(self, pid):
        page = self._read(f'persons/{pid}.html')
        return re.search(r'<svg class="fan-chart.*?</svg>', page, re.S).group(0)


    def test_the_shared_site_never_carries_a_private_persons_name_id_or_dates(self):
        self._seed_family()
        self._run()
        for path in sorted(p for p in self.out_dir.rglob('*') if p.suffix in ('.html', '.json')):
            text = path.read_text(encoding='utf-8')
            for pid, words in self.LIVING.items():
                self.assertNotIn(pid, text, f'{pid} leaked into {path.name}')
                for word in words:
                    self.assertNotIn(word, text, f'{word!r} leaked into {path.name}')


class FanRepeatTests(_Base):
    """When cousins married, one great-grandfather fills two places in the
    ancestor fan. A relative should see that at a glance: both places share a
    colour, a dashed edge and a lettered badge (so colour is never the only
    clue), and each tooltip names the other place. A switch above the fan
    lights the father's or the mother's side. Nothing here may reveal a living
    person: a Private card is never grouped or coloured, and a repeat that is
    only visible through one is not shown."""

    TODAY = '2026-06-01'

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(site, '_today', return_value=self.TODAY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._seed_source('s-1111111111', 'Family record', source_type='vital')
        self._claims = 0

    def _parent(self, child, parent):
        self._claims += 1
        cid = f'c-p{self._claims:09d}'
        self._seed_claim(cid, 's-1111111111', 'relationship', 'parent of',
                         persons=(child, parent), roles={child: 'child', parent: 'parent'})
        self._seed_rel(child, 'parent', parent, claim_id=cid)
        self._seed_rel(parent, 'child', child, claim_id=cid)

    @staticmethod
    def _pid(key):
        return f'p-{key:0<10}'

    def _seed_cousins(self, *, mother_sex='F', mum_father_living=False, repeat=True):
        # Wren's father Dan (slot 2) and mother Mia (slot 3). Zed is Dan's
        # father's father (slot 8) and Mia's father's father (slot 12).
        people = {'wren': ('Wren Hartley', 'F'), 'dad0': ('Dan Hartley', 'M'),
                  'mum0': ('Mia Reed', mother_sex), 'gdad': ('Gus Hartley', 'M'),
                  'mdad': ('Ned Reed', 'M'), 'zed0': ('Zed Hartley', 'M'),
                  'zpar': ('Ira Hartley', 'M')}
        for key, (name, sex) in people.items():
            kw = {'surname': name.split()[1], 'sex': sex}
            if key == 'mdad' and mum_father_living:
                kw['living'] = 'true'
            self._seed_person(self._pid(key), name, **kw)
        ties = [('wren', 'dad0'), ('wren', 'mum0'), ('dad0', 'gdad'), ('gdad', 'zed0'),
                ('mum0', 'mdad'), ('zed0', 'zpar')]
        if repeat:
            ties.append(('mdad', 'zed0'))
        for child, parent in ties:
            self._parent(self._pid(child), self._pid(parent))
        if mum_father_living:
            self._seed_claim('c-born00001', 's-1111111111', 'birth', 'born',
                             date_edtf='1950-01-01', persons=(self._pid('mdad'),),
                             roles={self._pid('mdad'): 'child'})

    def _fan(self):
        page = self._read('persons/p-wren000000.html')
        return re.search(r'<svg class="fan-chart.*?</svg>', page, re.S).group(0)

    def _cells(self, fan):
        return re.findall(r'<path class="([^"]*fan-seg[^"]*)" style="([^"]*)"', fan)


    def test_no_side_known_means_no_switch(self):
        self._seed_cousins(mother_sex='')
        self.conn.execute("UPDATE persons SET sex = '' WHERE id = ?", (self._pid('dad0'),))
        self._run()
        self.assertNotIn('fan-mode', self._read('persons/p-wren000000.html'))


    def test_the_line_switch_does_not_dim_a_private_card(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertRegex(css, r'fan-mode-paternal:checked ~ \.chart-body \.fan-seg'
                              r'(:not\([^)]*\))*:not\(\.fan-seg-private\)')

    def test_the_switch_stays_off_the_printed_page(self):
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        self.assertIn('.fan-mode + label { display: none; }', css[css.index('@media print'):])


    def test_the_repeat_shows_at_every_fan_width(self):
        for deg in (180, 270, 360):
            labels = _fan_full_labels(4)
            labels[8]['pid'] = labels[12]['pid'] = 'p-zed0000000'
            svg = site._render_fan_svg(labels, 4, span_deg=deg)
            with self.subTest(span=deg):
                self.assertEqual(svg.count('fan-seg-repeat'), 2)
                self.assertEqual(svg.count('class="fan-repeat-mark"'), 2)

    def test_a_private_cell_and_a_blank_are_never_grouped(self):
        labels = _fan_full_labels(3)
        for num in (4, 6):
            labels[num].update({'private': True, 'pid': 'p-same000000'})
        for num in (5, 7):
            labels[num].update({'redacted': True, 'name': '', 'pid': 'p-blank00000'})
        self.assertNotIn('fan-seg-repeat', site._render_fan_svg(labels, 3))


class KnownAdultTests(_Base):
    """`_lib.is_known_adult`: who among the living may be drawn as a private
    card (owner decision D20, read literally): a recorded child, a recorded
    birth 18 or more years ago, or with no birth a baptism 18 or more years
    ago. The rule is #436's; these pin it from the fan's side."""

    TODAY = datetime.date(2026, 6, 1)

    def setUp(self):
        super().setUp()
        self._seed_source('s-1111111111', 'Family record', source_type='vital')

    def _adult(self, pid):
        from _lib import is_known_adult
        return is_known_adult(self.conn, pid, self.TODAY)

    def test_the_rule(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'born', date_edtf='2008-06-01',
                         persons=('p-aaaaaaaaaa',), roles={'p-aaaaaaaaaa': 'child'})
        self.assertTrue(self._adult('p-aaaaaaaaaa'), 'eighteen today')
        self._seed_person('p-bbbbbbbbbb', 'Bo Hartley', living='true')
        self._seed_claim('c-2222222222', 's-1111111111', 'birth', 'born', date_edtf='2008-06-02',
                         persons=('p-bbbbbbbbbb',), roles={'p-bbbbbbbbbb': 'child'},
                         status='suggested')
        self.assertFalse(self._adult('p-bbbbbbbbbb'), 'eighteen tomorrow, from an unreviewed claim')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-cccccccccc')
        self.assertTrue(self._adult('p-bbbbbbbbbb'), 'a recorded child makes an adult (D20)')
        self._seed_person('p-dddddddddd', 'Dee Hartley', living='true')
        self.assertFalse(self._adult('p-dddddddddd'), 'no birth and no child')
        self._seed_rel('p-dddddddddd', 'child', 'p-eeeeeeeeee')
        self.assertTrue(self._adult('p-dddddddddd'), 'no birth and a child')

    def test_a_childs_birth_record_naming_the_parent_is_not_the_parents_birth(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true', sex='F')
        self._seed_person('p-bbbbbbbbbb', 'Bo Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'born', date_edtf='2020',
                         persons=('p-bbbbbbbbbb', 'p-aaaaaaaaaa'),
                         roles={'p-bbbbbbbbbb': 'child', 'p-aaaaaaaaaa': 'parent'})
        self._seed_rel('p-aaaaaaaaaa', 'child', 'p-bbbbbbbbbb')
        self.assertTrue(self._adult('p-aaaaaaaaaa'))
        self.assertFalse(self._adult('p-bbbbbbbbbb'))

    def test_a_year_only_birth_counts_from_its_last_day(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'born', date_edtf='2008',
                         persons=('p-aaaaaaaaaa',), roles={'p-aaaaaaaaaa': 'child'})
        self.assertFalse(self._adult('p-aaaaaaaaaa'), 'born some time in 2008 may be seventeen')
        self.conn.execute("UPDATE claims SET date_max = '2008-12-31' WHERE id = 'c-1111111111'")
        self.assertFalse(self._adult('p-aaaaaaaaaa'))
        self.conn.execute("UPDATE claims SET date_edtf = '2007', date_min = '2007-01-01', "
                          "date_max = '2007-12-31' WHERE id = 'c-1111111111'")
        self.assertTrue(self._adult('p-aaaaaaaaaa'))

    def test_a_baptism_eighteen_years_ago_makes_an_adult_and_a_recent_one_proves_nothing(self):
        # Decision D20: a baptism only bounds the birth from above.
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'baptism', 'baptised', date_edtf='2000-03-04',
                         persons=('p-aaaaaaaaaa',), roles={'p-aaaaaaaaaa': 'child'})
        self.assertTrue(self._adult('p-aaaaaaaaaa'), 'baptised 26 years ago, so born by then')
        self._seed_person('p-bbbbbbbbbb', 'Bo Hartley', living='true')
        self._seed_claim('c-2222222222', 's-1111111111', 'baptism', 'baptised', date_edtf='2020',
                         persons=('p-bbbbbbbbbb',), roles={'p-bbbbbbbbbb': 'child'})
        self.assertFalse(self._adult('p-bbbbbbbbbb'), 'a recent baptism and no child')
        self._seed_rel('p-bbbbbbbbbb', 'child', 'p-cccccccccc')
        self.assertTrue(self._adult('p-bbbbbbbbbb'), 'a recent baptism says nothing; the child decides')

    def test_a_range_counts_from_its_last_day_and_an_open_end_is_not_an_adult(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'born', date_edtf='[..2007]',
                         persons=('p-aaaaaaaaaa',), roles={'p-aaaaaaaaaa': 'child'})
        self.assertTrue(self._adult('p-aaaaaaaaaa'), 'born before the end of 2007')
        self._seed_person('p-bbbbbbbbbb', 'Bo Hartley', living='true')
        self._seed_claim('c-2222222222', 's-1111111111', 'birth', 'born', date_edtf='[1990..]',
                         persons=('p-bbbbbbbbbb',), roles={'p-bbbbbbbbbb': 'child'})
        self.assertFalse(self._adult('p-bbbbbbbbbb'), 'born 1990 or later may be a child')

    def test_a_mistyped_birth_date_does_not_stop_the_site_or_make_an_adult(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', living='true')
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'born', date_edtf='2010-02-30',
                         persons=('p-aaaaaaaaaa',), roles={'p-aaaaaaaaaa': 'child'})
        self.assertFalse(self._adult('p-aaaaaaaaaa'), 'read by its year, 2010')
        self.conn.execute("UPDATE claims SET date_edtf = '1950-02-30' WHERE id = 'c-1111111111'")
        self.assertTrue(self._adult('p-aaaaaaaaaa'), 'read by its year, 1950')


class TreeFitScaleTests(unittest.TestCase):
    """#152 review fix (P2): `fha-tree.js`'s `fit()` (both the collapsible-
    tree `render()` copy and the `wrapStatic()` copy for the static home
    pedigree) must be able to compute a scale BELOW `MIN_SCALE` for a chart
    tall/wide enough to need one - `MIN_SCALE` bounds manual zoom-out only
    (the -/+ buttons, wheel, pinch), not what "Fit chart to view" is allowed
    to compute. At the deep end of a configured home pedigree
    (`home_pedigree_generations` 7-8, the documented max) with a
    substantially-populated tree, the drawn chart can need a scale under 0.1
    to fit the at-most-620px viewport - clamping fit()'s own computation
    through `clampScale()` (as before this fix) left part of the chart
    permanently out of view with no way to zoom out any further. A
    regression here textually reintroduces exactly that clamp."""

    def test_fit_does_not_clamp_through_min_scale(self):
        js = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-tree.js').read_text(encoding='utf-8')
        # The pre-fix shape, in both fit() copies: the whole Math.min(...)
        # fit computation wrapped in clampScale(...), which floors it at
        # MIN_SCALE. Must not appear anywhere in the file.
        self.assertEqual(js.count('clampScale(Math.min(vpW / (contentW + FIT_PAD * 2)'), 0)
        # The fixed shape: MAX_SCALE is still respected as a ceiling (so a
        # tiny chart does not over-zoom on Fit), MIN_SCALE is not consulted
        # at all - present once in render()'s fit() and once in
        # wrapStatic()'s.
        self.assertEqual(js.count('Math.min(MAX_SCALE, vpW / (contentW + FIT_PAD * 2)'), 2)

    def test_zoom_out_does_not_reverse_direction_below_min_scale(self):
        # #152 follow-up review fix (P2, finding 2): zoomAt() used to run its
        # computed next scale through clampScale() unconditionally - fine
        # normally, but once fit() (fixed above) parks the view BELOW
        # MIN_SCALE for a very deep pedigree, that plain clamp RAISES a
        # further zoom-OUT request back up to MIN_SCALE, reversing the
        # requested direction (e.g. an outward 0.8x zoom from 0.05 computes
        # 0.04, clampScale(0.04) returns 0.1 - zoom out actually zooms in
        # 2x). zoomAt() must instead route through the shared
        # nextZoomScale() helper, which only re-applies the floor for the
        # opposite (zoom-in) direction. Checked in both fit()/zoomAt() copies
        # (render() and wrapStatic()) and in both committed example-site
        # copies, alongside the template.
        for path in (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-tree.js',
                     ROOT / 'example-archive' / 'generated' / 'site' / 'vendor' / 'fha-tree.js',
                     ROOT / 'example-archive' / 'generated' / 'site-workbench' / 'vendor' / 'fha-tree.js'):
            with self.subTest(path):
                js = path.read_text(encoding='utf-8')
                self.assertIn('function nextZoomScale(sc, factor)', js)
                # The pre-fix shape must be gone from both zoomAt() copies.
                self.assertEqual(js.count('var next = clampScale(sc * factor);'), 0)
                # The fixed shape: present once per zoomAt() copy.
                self.assertEqual(js.count('var next = nextZoomScale(sc, factor);'), 2)

    def test_committed_showcase_vendor_copies_match_the_template(self):
        # The same staleness class #153 already fixed once for the
        # workbench showcase's stylesheet (CommittedShowcaseAssetTests): the
        # two example sites under example-archive/generated/ are committed,
        # browsable snapshots, so a fix that only touches
        # tools/templates/vendor/fha-tree.js still ships the old bug to
        # anyone reading those unless the committed copies are synced too.
        template = (ROOT / 'tools' / 'templates' / 'vendor' / 'fha-tree.js').read_text(encoding='utf-8')
        for rel in ('example-archive/generated/site/vendor/fha-tree.js',
                    'example-archive/generated/site-workbench/vendor/fha-tree.js'):
            with self.subTest(rel):
                self.assertEqual(
                    (ROOT / rel).read_text(encoding='utf-8'), template,
                    f'{rel} is stale - copy tools/templates/vendor/fha-tree.js over it verbatim.')


class VendoredLibraryTests(_Base):
    """Third-party code in tools/templates/vendor/ ships pinned and unmodified,
    with its licence beside it, so a reader of the site (or the person who
    maintains the archive) can always see what they are running and under what
    terms. D3 7.9.0 (ISC) is the first such library; the explorer (08-9) and the
    family map (09) load it with a plain <script> tag."""

    VENDOR = ROOT / 'tools' / 'templates' / 'vendor'
    LICENCES = VENDOR / 'licenses'
    # The project's own vendored code (MIT, part of Plaintext Family History)
    # needs no third-party licence file.
    OWN_CODE = {'fha-charts.js', 'fha-facts.js', 'fha-gallery.js', 'fha-home.js', 'fha-index.js', 'fha-map.js', 'fha-photo.js', 'fha-popup.js',
                'fha-records.js', 'fha-save-chart.js', 'fha-relate.js', 'fha-results.js', 'fha-search.js', 'fha-site.js', 'fha-source.js', 'fha-swarm.js',
                'fha-tree.js', 'fha-viewer.js', 'tree-adapter.js'}

    def _readme_entries(self):
        # Lines of licenses/README.txt that name a vendored file and its licence,
        # e.g. "d3.min.js: D3 7.9.0, ISC, see d3-ISC.txt".
        readme = (self.LICENCES / 'README.txt').read_text(encoding='utf-8')
        return dict(re.findall(r'^([\w.\-]+\.(?:js|css)): .*?see ([\w.\-]+\.txt)\s*$',
                               readme, flags=re.MULTILINE))

    def test_d3_is_vendored_at_the_pinned_version(self):
        d3 = self.VENDOR / 'd3.min.js'
        self.assertTrue(d3.is_file(), 'tools/templates/vendor/d3.min.js is missing')
        first_line = d3.read_text(encoding='utf-8').splitlines()[0]
        self.assertIn('v7.9.0', first_line)

    def test_every_third_party_vendor_file_names_its_licence(self):
        entries = self._readme_entries()
        third_party = sorted(p.name for p in self.VENDOR.iterdir()
                             if p.is_file() and p.name not in self.OWN_CODE)
        self.assertTrue(third_party, 'expected at least d3.min.js in vendor/')
        for name in third_party:
            with self.subTest(name):
                self.assertIn(name, entries,
                              f'{name} has no line in vendor/licenses/README.txt')
                self.assertTrue((self.LICENCES / entries[name]).is_file(),
                                f'{entries[name]} named for {name} does not exist')

    def test_the_licence_records_the_checksum_of_the_shipped_file(self):
        licence = (self.LICENCES / 'd3-ISC.txt').read_text(encoding='utf-8')
        m = re.search(r'sha256 ([0-9a-f]{64})', licence)
        self.assertIsNotNone(m, 'd3-ISC.txt must record the sha256 of d3.min.js')
        digest = hashlib.sha256((self.VENDOR / 'd3.min.js').read_bytes()).hexdigest()
        self.assertEqual(m.group(1), digest,
                         'd3.min.js does not match the sha256 pinned in d3-ISC.txt')

    def test_flextree_is_vendored_with_its_licence(self):
        # The explorer's couple layout (chart plan 08-9): d3-flextree 2.1.2,
        # WTFPL, ported from its source file to load from a script tag. It
        # must not bundle a second, older D3 (the published build does).
        js = (self.VENDOR / 'd3-flextree.js').read_text(encoding='utf-8')
        self.assertIn('af196220927218bbe7ac6cad8e059f56430befb6', js)
        self.assertIn("var version = '2.1.2';", js)
        self.assertIn('global.d3.hierarchy', js)
        self.assertIsNone(re.search(r'^\s*(import|export)\b', js, flags=re.MULTILINE))
        self.assertEqual(self._readme_entries().get('d3-flextree.js'), 'd3-flextree-WTFPL.txt')
        licence = (self.LICENCES / 'd3-flextree-WTFPL.txt').read_text(encoding='utf-8')
        self.assertIn('Version 2, December 2004', licence)
        self.assertIn('Changed for Plaintext Family History', licence)

    def test_every_licence_records_the_checksum_of_the_file_it_covers(self):
        # A notice says "Shipped as vendor/NAME, ... sha256 HEX"; the shipped
        # file must still be those bytes, so nobody edits a pinned copy unseen.
        for name, notice in sorted(self._readme_entries().items()):
            with self.subTest(name):
                text = (self.LICENCES / notice).read_text(encoding='utf-8')
                m = re.search(r'Shipped as vendor/' + re.escape(name)
                              + r',[^\n]*?sha256 ([0-9a-f]{64})', text)
                self.assertIsNotNone(m, f'{notice} must record the sha256 of {name}')
                digest = hashlib.sha256((self.VENDOR / name).read_bytes()).hexdigest()
                self.assertEqual(m.group(1), digest, f'{name} does not match {notice}')

    def test_a_site_build_carries_d3_and_its_licence(self):
        self._seed_person('p-aaaaaaaaaa', 'Solo')
        self._run(linked=True)
        self.assertTrue((self.out_dir / 'vendor' / 'd3.min.js').is_file())
        self.assertTrue((self.out_dir / 'vendor' / 'licenses' / 'd3-ISC.txt').is_file())
        self.assertTrue((self.out_dir / 'vendor' / 'licenses' / 'README.txt').is_file())

    def test_committed_showcase_vendor_folders_match_the_template(self):
        # Every file under the template vendor folder (licences included) must
        # match both committed showcase copies byte for byte, not only
        # fha-tree.js (TreeFitScaleTests covers that one file).
        for path in sorted(p for p in self.VENDOR.rglob('*') if p.is_file()):
            rel_inside = path.relative_to(self.VENDOR).as_posix()
            for showcase in ('example-archive/generated/site',
                             'example-archive/generated/site-workbench'):
                copy = ROOT / showcase / 'vendor' / rel_inside
                with self.subTest(copy):
                    self.assertTrue(copy.is_file(),
                                    f'{copy} is missing - rebuild or copy the vendor folder.')
                    self.assertEqual(copy.read_bytes(), path.read_bytes(),
                                     f'{copy} is stale - copy {path} over it verbatim.')


class FanChartStyleTests(unittest.TestCase):
    def test_fan_label_has_no_fixed_font_size(self):
        # Issue #116: _render_fan_svg() computes a per-label auto-shrink
        # font-size and writes it as an SVG presentation attribute; a CSS
        # font-size rule on .fan-label silently overrides that computed
        # value (SVG presentation attributes lose to any CSS rule, even a
        # plain class selector). Guard against reintroducing a fixed size.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        # Anchored to the start of a line so a selector quoted inside one of
        # the surrounding comments cannot stand in for the rule itself.
        m = re.search(r'^\.fan-label\s*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(m, '.fan-label rule not found in design/styles.css')
        self.assertNotIn('font-size', m.group(1))

    def test_ped_axis_label_uses_fill_not_color(self):
        # #115 review finding: _render_pedigree_svg emits the orientation
        # caption ('ancestors ->') as a raw SVG <text> element, not HTML in a
        # foreignObject - SVG text paint is controlled by `fill`, not `color`,
        # unless something bridges the two with `fill: currentColor` (nothing
        # in this stylesheet does). A `color:` rule here silently renders the
        # caption in the SVG default black instead of the intended muted
        # meta-text gray. The working precedent a few lines away, .fan-label,
        # correctly uses `fill` for its own raw SVG <text> - this rule must
        # match it.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        m = re.search(r'^\.ped-axis-label\s*\{([^}]*)\}', css, re.M | re.S)
        self.assertIsNotNone(m, '.ped-axis-label rule not found in design/styles.css')
        self.assertIn('fill:', m.group(1))
        self.assertNotIn('color:', m.group(1))

    def test_fan_chart_container_supplies_the_fallback_size(self):
        # Deleting the .fan-label size alone would leave a label with no
        # attribute inheriting the 1.05rem body text - a worse clip than the
        # 11px it replaced. The default belongs on the container, where it is
        # inherited and therefore loses to a label's own attribute.
        css = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        m = re.search(r'^\.fan-chart\s*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(m, '.fan-chart rule not found in design/styles.css')
        self.assertIn('font-size', m.group(1))


class TimelineFamilyRowsTests(_Base):
    """Margaret's page says her father died when she was 5 or 6 and when her
    daughter was born, in lighter lines between her own records, and each of
    her own records says how old she was. A living, unknown or restricted
    relative gives no row at all on the shared site (SPEC §21)."""

    M, F, E, B = 'p-m000000001', 'p-f000000001', 'p-e000000001', 'p-b000000001'

    def _family(self, *, margaret_sex='F', death=True, father_source_restricted=0,
                father_claim_restricted=False, tie_source_restricted=0,
                father_death_status='accepted', father_death_reviewed=None):
        M, F, E = self.M, self.F, self.E
        self._seed_person(M, 'Margaret Cole', surname='Cole', sex=margaret_sex)
        self._seed_person(F, 'Caleb Comstock Hartley', surname='Hartley', sex='M')
        self._seed_person(E, 'Ethel Cole', surname='Cole2', sex='F')
        self._seed_source('s-1111111111', 'Margaret vital records', source_type='vital-record')
        self._seed_claim('c-mb0000001', 's-1111111111', 'birth', 'Margaret born',
                         date_edtf='1871', persons=[M], roles={M: 'child'})
        if death:
            self._seed_claim('c-md0000001', 's-1111111111', 'death', 'Margaret died',
                             date_edtf='1923', persons=[M], roles={M: 'deceased'})
        self._seed_claim('c-mm0000001', 's-1111111111', 'residence', 'lived in Fairview',
                         date_edtf='1893', persons=[M])
        fm = None
        if father_claim_restricted:
            fm = ('---\nid: s-2222222222\ntitle: Caleb death\nsource_type: vital-record\n'
                  'citation: "A citation."\n---\n\n## Claims\n```yaml\n'
                  '- id: c-fd0000001\n  type: death\n  value: "private"\n'
                  '  status: accepted\n  restricted: true\n```\n')
        self._seed_source('s-2222222222', 'Caleb death', source_type='vital-record',
                          restricted=father_source_restricted, frontmatter=fm)
        self._seed_claim('c-fd0000001', 's-2222222222', 'death', 'Caleb died',
                         date_edtf='1877', place_text='Easton', persons=[F],
                         roles={F: 'deceased'}, status=father_death_status,
                         reviewed=father_death_reviewed)
        self._seed_source('s-3333333333', 'Family bible', source_type='vital-record',
                          restricted=tie_source_restricted)
        self._seed_claim('c-rel000001', 's-3333333333', 'relationship', 'Caleb is her father',
                         persons=[M, F], roles={M: 'child', F: 'parent'})
        self._seed_rel(M, 'parent', F, claim_id='c-rel000001')
        self._seed_rel(F, 'child', M, claim_id='c-rel000001')
        self._seed_source('s-4444444444', 'Ethel birth', source_type='vital-record')
        self._seed_claim('c-eb0000001', 's-4444444444', 'birth', 'Ethel birth entry',
                         date_edtf='1902', place_text='Fairview', persons=[E, M],
                         roles={E: 'child', M: 'parent'})
        self._seed_rel(E, 'parent', M, claim_id='c-eb0000001')
        self._seed_rel(M, 'child', E, claim_id='c-eb0000001')

    def _brother(self, *, living='false', born='1875'):
        B, F = self.B, self.F
        self._seed_person(B, 'Benjamin Hartley', surname='Hartley2', sex='M', living=living)
        self._seed_source('s-5555555555', 'Benjamin birth', source_type='vital-record')
        self._seed_claim('c-bb0000001', 's-5555555555', 'birth', 'Benjamin born',
                         date_edtf=born, persons=[B], roles={B: 'child'})
        self._seed_claim('c-brel00001', 's-5555555555', 'relationship', 'Caleb is his father',
                         persons=[B, F], roles={B: 'child', F: 'parent'})
        self._seed_rel(B, 'parent', F, claim_id='c-brel00001')
        self._seed_rel(F, 'child', B, claim_id='c-brel00001')

    def _timeline(self, *, linked=False):
        self._run(linked=linked)
        page = self._read(f'persons/{self.M}.html')
        start = page.index('Life at a glance</h2>')
        return page[start:page.index('</div>', page.index('class="timeline"', start))]

    def _family_events(self, *, linked=False):
        """The family events her timeline reads (`_family_events`), as
        (relation word, type, relative, other person), under the build's
        privacy line. Brothers' and sisters' rows are no longer drawn
        (TOOLING §12, "Life at a glance: one row per fact"), so who may be
        named among them is held here."""
        self._run(linked=linked)
        conn = site.open_index_db(self.archive_root, site._REQUIRED_TABLES, strict=False)
        try:
            b = site._SiteBuilder(conn, self.archive_root, {}, self.out_dir, linked=linked)
            with contextlib.redirect_stdout(io.StringIO()):
                b.prepare()
            return [(ev['relation'], ev['type'], ev['relative_id'], ev.get('other_id'))
                    for ev in b._family_events(self.M)['events']]
        finally:
            conn.close()

    def test_parent_death_shows_with_age(self):
        self._family()
        tl = self._timeline()
        self.assertIn('class="tl-family"', tl)
        self.assertRegex(tl, r'Father <a [^>]*>Caleb Comstock Hartley</a> died in Easton')
        # Her age, named, so it never reads as her father's.
        self.assertIn('<span class="tl-age">Margaret was 5 or 6</span>', tl)

    def test_child_birth_appears_once_as_family_row(self):
        self._family()
        tl = self._timeline()
        self.assertNotIn('Ethel birth entry', tl)
        rows = re.findall(r'<li class="tl-family">.*?</li>', tl, re.S)
        ethel = [r for r in rows if 'Ethel Cole' in r]
        self.assertEqual(len(ethel), 1)
        self.assertIn('Daughter <a', ethel[0])
        self.assertIn('born in Fairview', ethel[0])
        self.assertIn('Margaret was 30 or 31', ethel[0])
        self.assertEqual(tl.count('Ethel Cole'), 1)

    def test_child_birth_in_two_sources_appears_once(self):
        # Ethel's birth written in the register and again in the family
        # bible is one birth: one labelled row, no bare "birth" line with
        # her mother's age on it.
        self._family()
        self._seed_source('s-7777777777', 'Cole family bible', source_type='document')
        self._seed_claim('c-eb0000002', 's-7777777777', 'birth', 'Ethel born (bible)',
                         date_edtf='1902', persons=[self.E, self.M],
                         roles={self.E: 'child', self.M: 'parent'})
        tl = self._timeline()
        self.assertNotIn('Ethel born (bible)', tl)
        rows = re.findall(r'<li class="tl-family">.*?</li>', tl, re.S)
        self.assertEqual(len([r for r in rows if 'Ethel Cole' in r]), 1)

    def test_informant_line_carries_no_age_of_hers(self):
        # Margaret informed on her grandfather's death: the line is his
        # death, so "aged 18 or 19" must not follow "Josiah died, aged 82".
        self._family()
        G = 'p-g000000001'
        self._seed_person(G, 'Josiah Hartley', surname='Hartley5', sex='M')
        self._seed_source('s-6666666666', 'Josiah death certificate', source_type='vital-record')
        self._seed_claim('c-gd0000001', 's-6666666666', 'death', 'Josiah Hartley died, aged 82',
                         date_edtf='1890-04-02', persons=[G, self.M],
                         roles={G: 'deceased', self.M: 'informant'})
        tl = self._timeline()
        # A record she only informed on is no row of her life now (TOOLING
        # §12, "Life at a glance: one row per fact"), so no age of hers
        # follows it; her own death row still says how old she was. (Her
        # "lived in Fairview" names no place, so it makes no home row.)
        self.assertNotIn('Josiah', tl)
        self.assertRegex(tl, r'>Died.*?aged 51 or 52')

    def test_father_death_with_about_birth_gives_no_age(self):
        # Born "about 1871", father died 1870: he may have died before she
        # was born, so the row must not say "She was under a year old".
        self._family()
        self.conn.execute("UPDATE claims SET date_edtf='1871~', date_min='1870-01-01', "
                          "date_max='1872-12-31' WHERE id='c-mb0000001'")
        self.conn.execute("UPDATE claims SET date_edtf='1870', date_min='1870-01-01', "
                          "date_max='1870-12-31' WHERE id='c-fd0000001'")
        tl = self._timeline()
        father = re.search(r'<li class="tl-family">(?:(?!</li>).)*Father <a.*?</li>', tl, re.S).group(0)
        self.assertIn('died in Easton', father)
        self.assertNotIn('tl-age', father)

    def test_living_relative_gives_no_row(self):
        self._family()
        self._brother(living='true')
        tl = self._timeline()
        self.assertNotIn('Brother <a', tl)
        self.assertNotIn('Benjamin', tl)
        self.assertNotIn('Living Person', tl)
        self.assertNotIn(self.B, [e[2] for e in self._family_events()])
        # The private preview has him (a brother is no row of her timeline).
        self.assertIn(('brother', 'birth', self.B, None), self._family_events(linked=True))

    def test_unknown_relative_gives_no_row(self):
        self._family()
        self._brother(living='unknown')
        self.assertNotIn('Benjamin', self._timeline())

    def test_event_outside_lifespan_left_out(self):
        self._family()
        self._brother(born='1930')
        self.assertNotIn('Benjamin', self._timeline())

    def test_no_death_does_not_project_forward(self):
        self._family(death=False)
        self._brother(born='1875')
        self._seed_claim('c-bd0000001', 's-5555555555', 'death', 'Benjamin died',
                         date_edtf='1950', persons=[self.B], roles={self.B: 'deceased'})
        events = [(e[1], e[2]) for e in self._family_events()]
        self.assertIn(('birth', self.B), events)        # 1875, inside her life
        self.assertNotIn(('death', self.B), events)     # 1950, after her last record

    def test_restricted_claim_gives_no_row(self):
        self._family(father_claim_restricted=True)
        self.assertNotIn('Father <a', self._timeline())
        self.assertIn('Father <a', self._timeline(linked=True))

    def test_hard_restricted_source_gives_no_row(self):
        self._family(father_source_restricted=1)
        self.assertNotIn('Father <a', self._timeline())
        self.assertIn('Father <a', self._timeline(linked=True))

    def test_tie_on_restricted_source_gives_no_row(self):
        # The only record that he is her father is restricted (a DNA match,
        # say): the shared page does not say "her father" on its strength.
        self._family(tie_source_restricted=1)
        self.assertNotIn('Father <a', self._timeline())

    def test_parked_relative_claim_linked_only(self):
        self._family(father_death_status='suggested', father_death_reviewed='2026-01-01')
        self.assertNotIn('Father <a', self._timeline())
        tl = self._timeline(linked=True)
        self.assertRegex(tl, r'Father <a .*?unconfirmed - parked 2026-01-01')

    def test_accepted_record_beats_more_exact_parked_one_in_preview(self):
        # In his private preview, Ethel's birth he accepted (the bible, year
        # only) must not vanish behind a parked register entry with a day:
        # the family row rests on the accepted record.
        self._family()
        self._seed_source('s-7777777777', 'Fairview register', source_type='vital-record')
        self._seed_claim('c-eb0000002', 's-7777777777', 'birth', 'Ethel register entry',
                         date_edtf='1902-05-04', persons=[self.E, self.M],
                         roles={self.E: 'child', self.M: 'parent'},
                         status='suggested', reviewed='2026-01-01')
        tl = self._timeline(linked=True)
        ethel = [r for r in re.findall(r'<li class="tl-family">.*?</li>', tl, re.S)
                 if 'Ethel Cole' in r]
        self.assertEqual(len(ethel), 1)
        self.assertNotIn('unconfirmed', ethel[0])
        self.assertTrue(ethel[0].startswith('<li class="tl-family"><span class="tl-date">1902</span>'), ethel[0])

    def test_undated_accepted_record_does_not_hide_dated_family_row(self):
        # An accepted bible entry with no date cannot place Ethel's birth on
        # the timeline; the dated parked register entry still gives the
        # labelled row (flagged), not two bare "birth" lines.
        self._family()
        self.conn.execute("UPDATE claims SET date_edtf=NULL, date_min=NULL, date_max=NULL "
                          "WHERE id='c-eb0000001'")
        self._seed_source('s-7777777777', 'Fairview register', source_type='vital-record')
        self._seed_claim('c-eb0000002', 's-7777777777', 'birth', 'Ethel register entry',
                         date_edtf='1902-05-04', persons=[self.E, self.M],
                         roles={self.E: 'child', self.M: 'parent'},
                         status='suggested', reviewed='2026-01-01')
        tl = self._timeline(linked=True)
        self.assertRegex(tl, r'Daughter <a .*?unconfirmed')
        self.assertNotIn('Ethel register entry', tl)
        # The bible entry he accepted has no date, so it leaves the timeline
        # (plan A4), but the page still lists it among the records.
        self.assertNotIn('Ethel birth entry', tl)
        self.assertIn('s-4444444444.html', self._read(f'persons/{self.M}.html'))

    def test_undated_death_does_not_hide_dated_burial(self):
        # A will calls him "the late Caleb" (a death with no date); the
        # burial register dates him 1877. Her page still says he was buried.
        self._family()
        self.conn.execute("UPDATE claims SET date_edtf=NULL, date_min=NULL, date_max=NULL "
                          "WHERE id='c-fd0000001'")
        self._seed_claim('c-fbu000001', 's-2222222222', 'burial', 'Caleb buried',
                         date_edtf='1877-06-01', place_text='Easton', persons=[self.F],
                         roles={self.F: 'deceased'})
        tl = self._timeline()
        self.assertRegex(tl, r'Father <a [^>]*>Caleb Comstock Hartley</a> buried in Easton')

    def test_marriage_to_living_person_dropped(self):
        self._family()
        self._brother()
        self._seed_person('p-w000000001', 'Ada Moore', surname='Moore', sex='F', living='true')
        self._seed_claim('c-bm0000001', 's-5555555555', 'marriage', 'Benjamin married Ada',
                         date_edtf='1900', persons=[self.B, 'p-w000000001'],
                         roles={self.B: 'spouse', 'p-w000000001': 'spouse'})
        tl = self._timeline()
        self.assertNotIn('married', tl)
        self.assertNotIn('Ada', tl)
        self.assertNotIn('p-w000000001', [e[3] for e in self._family_events()])
        self.assertIn('p-w000000001', [e[3] for e in self._family_events(linked=True)])

    def test_sibling_marriage_to_deceased_person_shown(self):
        self._family()
        self._brother()
        self._seed_person('p-w000000001', 'Ada Moore', surname='Moore', sex='F')
        self._seed_claim('c-bm0000001', 's-5555555555', 'marriage', 'Benjamin married Ada',
                         date_edtf='1900', persons=[self.B, 'p-w000000001'],
                         roles={self.B: 'spouse', 'p-w000000001': 'spouse'})
        # The family events keep it; a brother's marriage is no row of her
        # timeline (TOOLING §12, "Life at a glance: one row per fact").
        self.assertIn(('brother', 'marriage', self.B, 'p-w000000001'), self._family_events())
        self.assertNotIn('Ada Moore', self._timeline())

    def test_record_naming_a_living_witness_still_gives_the_row(self):
        # SPEC §21: a record about the dead that also names a living person
        # keeps its fact; the row names only the relative, never the witness.
        self._family()
        self._seed_person('p-x000000001', 'Walter Living', surname='Living', sex='M',
                          living='true')
        self.conn.execute(
            'INSERT INTO claim_persons(claim_id, person_id, position, role) VALUES (?,?,?,?)',
            ('c-fd0000001', 'p-x000000001', 5, 'informant'))
        tl = self._timeline()
        self.assertIn('Father <a', tl)
        self.assertNotIn('Walter', tl)
        self.assertNotIn('Living Person', tl)

    def test_own_row_age(self):
        self._family()
        tl = self._timeline()
        # Her residence names no place, so it makes no row (TOOLING §12,
        # "Life at a glance: one row per fact"); her death row is her own.
        self.assertRegex(tl, r'>Died.*?<span class="tl-age">aged 51 or 52</span>')
        own_birth = re.search(r'<li[^>]*>(?:<img[^>]*>)?<span class="tl-date">1871</span><span class="tl-what">Born.*?</li>', tl, re.S).group(0)
        self.assertNotIn('tl-age', own_birth)

    def test_half_sibling_word(self):
        self._family()
        self._brother()
        # Brothers are no rows of her timeline now (TOOLING §12, "Life at a
        # glance: one row per fact"); the word is in the family events.
        self.assertIn(('brother', 'birth', self.B, None), self._family_events())  # his mother unrecorded: plain
        self._seed_person('p-mo00000001', 'Ann Cole', surname='Cole3', sex='F')
        self._seed_person('p-mo00000002', 'Sarah Lane', surname='Lane', sex='F')
        self._seed_claim('c-mrel00001', 's-3333333333', 'relationship', 'Ann is her mother',
                         persons=[self.M, 'p-mo00000001'],
                         roles={self.M: 'child', 'p-mo00000001': 'parent'})
        self._seed_rel(self.M, 'parent', 'p-mo00000001', claim_id='c-mrel00001')
        self._seed_rel('p-mo00000001', 'child', self.M, claim_id='c-mrel00001')
        self._seed_claim('c-brel00002', 's-5555555555', 'relationship', 'Sarah is his mother',
                         persons=[self.B, 'p-mo00000002'],
                         roles={self.B: 'child', 'p-mo00000002': 'parent'})
        self._seed_rel(self.B, 'parent', 'p-mo00000002', claim_id='c-brel00002')
        self._seed_rel('p-mo00000002', 'child', self.B, claim_id='c-brel00002')
        self.assertIn(('half-brother', 'birth', self.B, None), self._family_events())

    def test_by_request_relative_gives_no_row_anywhere_on_the_page(self):
        # A brother who asked to be left out (SPEC §19 by-request): no row,
        # no name, no date, and his marriage gives nothing either.
        self._family()
        self._seed_person(self.B, 'Benjamin Hartley', surname='Hartley2', sex='M',
                          frontmatter_extra='restricted: by-request')
        self._seed_source('s-5555555555', 'Benjamin birth', source_type='vital-record')
        self._seed_claim('c-bb0000001', 's-5555555555', 'birth', 'Benjamin born',
                         date_edtf='1875', persons=[self.B], roles={self.B: 'child'})
        self._seed_rel(self.B, 'parent', self.F, claim_id='c-rel000001')
        self._seed_rel(self.F, 'child', self.B, claim_id='c-rel000001')
        tl = self._timeline()
        self.assertNotIn('Benjamin', tl)
        self.assertNotIn('1875', tl)
        self.assertNotIn('Brother <a', tl)

    def test_restricted_parent_is_no_route_to_a_sibling(self):
        # The only tie between Margaret and Benjamin runs through a father
        # marked restricted: the shared page says nothing of either.
        self._family()
        self._brother()
        meta = self.archive_root / 'people'
        caleb = next(meta.glob(f'*{self.F}.md'))
        caleb.write_text(caleb.read_text(encoding='utf-8').replace(
            'name: Caleb', 'restricted: true\nname: Caleb'), encoding='utf-8')
        tl = self._timeline()
        self.assertNotIn('Benjamin', tl)
        self.assertNotIn('Caleb', tl)

    def test_sibling_through_a_living_parent_shows_without_naming_the_parent(self):
        # Owner decision D16: a tie may pass through a living or unknown
        # person, who is never named. Her father left at living: unknown
        # still makes Benjamin her brother; the father gets no row.
        self._family()
        self._brother()
        self.conn.execute("UPDATE persons SET living = 'unknown' WHERE id = ?", (self.F,))
        tl = self._timeline()
        self.assertIn(('brother', 'birth', self.B, None), self._family_events())
        self.assertNotIn('Caleb', tl)
        self.assertNotIn('Living Person', tl)

    def test_half_brother_when_his_other_parent_is_living(self):
        # "Half" rests on both other parents being recorded and different,
        # the rule fha relate uses; a living mother of his still counts,
        # and is never named.
        self._family()
        self._brother()
        self._seed_person('p-mo00000001', 'Ann Cole', surname='Cole3', sex='F')
        self._seed_person('p-mo00000002', 'Sarah Lane', surname='Lane', sex='F',
                          living='true')
        self._seed_claim('c-mrel00001', 's-3333333333', 'relationship', 'Ann is her mother',
                         persons=[self.M, 'p-mo00000001'],
                         roles={self.M: 'child', 'p-mo00000001': 'parent'})
        self._seed_rel(self.M, 'parent', 'p-mo00000001', claim_id='c-mrel00001')
        self._seed_rel('p-mo00000001', 'child', self.M, claim_id='c-mrel00001')
        self._seed_claim('c-brel00002', 's-5555555555', 'relationship', 'Sarah is his mother',
                         persons=[self.B, 'p-mo00000002'],
                         roles={self.B: 'child', 'p-mo00000002': 'parent'})
        self._seed_rel(self.B, 'parent', 'p-mo00000002', claim_id='c-brel00002')
        self._seed_rel('p-mo00000002', 'child', self.B, claim_id='c-brel00002')
        tl = self._timeline()
        self.assertIn(('half-brother', 'birth', self.B, None), self._family_events())
        self.assertNotIn('Sarah', tl)

    def test_shared_death_record_stays_her_own_line(self):
        # One record of a house fire names Margaret and her son as deceased:
        # her own death line stays, and her daughter's death is a family row.
        self._family(death=False)
        self._seed_claim('c-ed0000001', 's-4444444444', 'death', 'Both died in the fire',
                         date_edtf='1920', persons=[self.M, self.E],
                         roles={self.M: 'deceased', self.E: 'deceased'})
        tl = self._timeline()
        # Her row says it the timeline's way (TOOLING §12, "Life at a
        # glance: one row per fact").
        self.assertRegex(tl, r'<span class="tl-what">Died')
        self.assertRegex(tl, r'Daughter <a [^>]*>Ethel Cole</a> died')

    def test_unknown_sex_uses_name(self):
        self._family(margaret_sex='')
        tl = self._timeline()
        # The row needs no pronoun: it opens on the tie, not on her.
        self.assertIn('Father <a', tl)
        self.assertIn('Margaret was 5 or 6', tl)
        self.assertNotIn("Margaret's father", tl)

    def test_legend_only_with_family_rows(self):
        self._family()
        self.assertIn('timeline-legend', self._read_page_after_run())
        self.conn.execute('DELETE FROM relationships')
        self.assertNotIn('timeline-legend', self._read_page_after_run())

    def _read_page_after_run(self):
        self._run()
        return self._read(f'persons/{self.M}.html')

    def test_build_is_byte_identical(self):
        self._family()
        self._brother()
        first = self._read_page_after_run()
        second = self._read_page_after_run()
        self.assertEqual(first, second)


class CommittedShowcaseAssetTests(unittest.TestCase):
    """`_copy_assets` writes design/styles.css into every build's assets/
    (without its notes, except in the workbench), and the two example sites
    under example-archive/generated/ are committed as browsable showcases. A
    stylesheet fix that stops at design/ therefore still ships the old bug to
    anyone reading those - which is how the #116 fix first landed."""

    def test_committed_showcase_stylesheets_match_the_design_package(self):
        design = (ROOT / 'design' / 'styles.css').read_text(encoding='utf-8')
        for rel, want in (('example-archive/generated/site/assets/styles.css',
                           site._css_without_comments(design)),
                          ('example-archive/generated/site-workbench/assets/styles.css', design)):
            with self.subTest(rel):
                self.assertEqual(
                    (ROOT / rel).read_text(encoding='utf-8'), want,
                    f'{rel} is stale. Rebuild the standalone showcase with\n'
                    '  python3 tools/fha.py index --root example-archive\n'
                    '  python3 tools/fha.py site --root example-archive --standalone '
                    '--out generated/site\n'
                    'and copy design/styles.css over the site-workbench snapshot '
                    '(that one is built by `fha serve` and cannot be rebuilt '
                    'reproducibly - it embeds a per-process CSRF token).')


class LookupIndexesLeaveTheSiteUnchangedTests(unittest.TestCase):
    """The index cache's lookup indexes (PR #229) are a speed-up only: a
    site built from a cache that has them must be byte-for-byte the site
    built from one that does not. An index can change the order SQLite hands
    rows back in, and a page that shows rows in "whatever order the query
    returned" would then reshuffle - a source's file list, a person's
    relatives - with nothing in the archive changed. The queries whose order
    reaches a page name their order; this test is what notices when one
    stops doing so, or when a new index starts to matter.

    Built from a copy of the example archive plus one source whose `files:`
    list is NOT in path order (the front image first, its back second, and
    "back" sorts before "front"), so a file list that fell back to path or
    index order would show up as a diff rather than pass by luck."""

    _REORDER_SID = 'S-9q8w7e6r5t'
    _REORDER_SOURCE = f"""---
id: {_REORDER_SID}
title: Postcard, front and back
source_type: photo
files:
  - file: photos/postcard-front_{_REORDER_SID}.jpg
    role: front
  - file: photos/postcard-back_{_REORDER_SID}.jpg
    role: back
  - file: photos/postcard-album-page_{_REORDER_SID}.jpg
    role: context
---

## Notes
A postcard kept in the family album.
"""

    def _text_files(self, out: Path) -> dict[str, bytes]:
        return {
            p.relative_to(out).as_posix(): p.read_bytes()
            for p in out.rglob('*')
            if p.is_file() and p.name != '.fha-site'
            and p.suffix.lower() in {'.html', '.css', '.js', '.json', '.txt', '.md', '.svg'}
        }

    def test_site_is_identical_with_and_without_the_lookup_indexes(self) -> None:
        import shutil
        import index as index_mod
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'archive'
            shutil.copytree(ROOT / 'example-archive', root,
                            ignore=shutil.ignore_patterns('generated', '.cache'))
            (root / 'sources' / 'photos' / f'postcard_{self._REORDER_SID}.md').write_text(
                self._REORDER_SOURCE, encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()),                     contextlib.redirect_stderr(io.StringIO()):
                index_mod.build_index(root, {})
            db_path = root / '.cache' / 'index.sqlite'
            conn = sqlite3.connect(str(db_path))
            try:
                lookup = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%'")]
                # The fixture row must be there, and out of path order, or
                # this test cannot see a file list fall back to path order.
                files = [r[0] for r in conn.execute(
                    'SELECT path FROM source_files WHERE source_id = ? ORDER BY rowid',
                    (self._REORDER_SID.lower(),))]
            finally:
                conn.close()
            self.assertEqual(len(lookup), 8, lookup)
            self.assertEqual(len(files), 3)
            self.assertNotEqual(files, sorted(files))

            def build(out: Path) -> dict[str, bytes]:
                with contextlib.redirect_stdout(io.StringIO()),                         contextlib.redirect_stderr(io.StringIO()):
                    res = site.run_site(root, out, linked=False)
                self.assertEqual(res['status'], 'ok', res['messages'])
                return self._text_files(out)

            with_indexes = build(Path(tmp) / 'site-with')
            self.assertIn(f'sources/{self._REORDER_SID.lower()}.html', with_indexes)

            conn = sqlite3.connect(str(db_path))
            try:
                for name in lookup:
                    conn.execute(f'DROP INDEX {name}')
                conn.commit()
            finally:
                conn.close()
            without_indexes = build(Path(tmp) / 'site-without')

            self.assertEqual(sorted(with_indexes), sorted(without_indexes))
            changed = [rel for rel in sorted(with_indexes)
                       if with_indexes[rel] != without_indexes[rel]]
            self.assertEqual(changed, [], 'pages that changed when the lookup indexes '
                             'were dropped (a query whose row order reaches the page '
                             'lost its ORDER BY)')


# Every picture this class checks is a derivative fha site makes with Pillow;
# without it nothing is published, so there is nothing to withhold.
@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class MarkedLivingAfterTaggingTests(unittest.TestCase):
    """#235, as the owner would hit it, on a copy of the example archive.

    A photo is tagged to Frances, the site is built, and then Frances's record
    is changed to `living: true` and `fha index` is run - but not
    `fha photoindex`. Changing her record makes the photo catalog out of date
    (#48), and the shareable site used to publish her photos anyway as the
    homepage hero, a homepage `![[…]]` embed, and someone else's profile
    photo, without a word.

    The real tools run end to end: `fha index`, an `fha photoindex` scan
    (only exiftool is stood in for, reporting the P-id keyword
    `fha photoindex tag-person` writes), and `fha site` twice into the same
    folder, as a person rebuilding their site would."""

    FRANCES = 'p-83e768cacb'
    # Each kind of picture, by the photo the example archive shows that way.
    HERO = 'coronado-tent-city-postcard'      # fha.yaml site: hero:
    EMBED = 'hartley-family-gathering'        # notes/home.md ![[…]]
    PROFILE = 'thomas-hartley-portrait'       # Thomas's profile_photo:

    @classmethod
    def setUpClass(cls) -> None:
        import shutil
        import index as index_mod
        import photoindex
        from _lib import load_fha_yaml
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        cfg = load_fha_yaml(root)
        tagged = {f'{stem}.jpg' for stem in (cls.HERO, cls.EMBED, cls.PROFILE)}

        def exiftool(paths):
            return [{'SourceFile': str(p),
                     **({'Keywords': [cls.FRANCES]} if Path(p).name in tagged else {})}
                    for p in paths]

        out = tmp / 'site'
        quiet = io.StringIO()
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet), \
                unittest.mock.patch.object(photoindex, '_run_exiftool', exiftool):
            index_mod.build_index(root, cfg)
            photoindex.run_scan(root, cfg)
            cls.before = site.run_site(root, out, linked=False)
            cls.media_before = cls._media(out)
            record = next(root.glob(f'people/**/hartley__frances_{cls.FRANCES}.md'))
            text = record.read_text(encoding='utf-8')
            assert 'living: false' in text, 'the example archive changed shape'
            record.write_text(text.replace('living: false', 'living: true'), encoding='utf-8')
            index_mod.build_index(root, cfg)
            cls.catalog_status = site.photoindex_status(root, cfg)[0]
            cls.after = site.run_site(root, out, linked=False)
        cls.media_after = cls._media(out)
        cls.pages_after = '\n'.join(
            p.read_text(encoding='utf-8', errors='replace') for p in out.rglob('*')
            if p.is_file() and p.suffix in ('.html', '.json', '.js'))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @staticmethod
    def _media(out: Path) -> list[str]:
        return sorted(p.name for p in (out / 'media').rglob('*') if p.is_file())

    def _assert_ships_where_placed_after_marking_living(self, stem: str, subdir: str) -> None:
        # Before: the picture was published.
        self.assertEqual(self.before['status'], 'ok', self.before['messages'])
        self.assertIn(site.media_file_name(f'{stem}.jpg'), self.media_before)
        # The state the bug needs: the catalog is out of date, not absent.
        self.assertEqual(self.catalog_status, 'stale')
        # After: the owner placed it by hand, so it ships where it was put
        # (owner decision on #622), and the build says it shows someone
        # living - which proves the out-of-date catalog was read. Every
        # automatic use (a strip, a source page's own image) still drops it.
        self.assertEqual(self.after['status'], 'ok', self.after['messages'])
        self.assertTrue(hand_picked_warnings(self.after, f'{stem}.jpg', 'shows someone living'),
                        self.after['messages'])
        self.assertIn(f'media/{subdir}/' + site.media_file_name(f'{stem}.jpg'), self.pages_after)
        self.assertNotIn(f'media/people/' + site.media_file_name(f'photos/{stem}.jpg'),
                         self.pages_after)
        self.assertNotIn(self.FRANCES, '\n'.join(
            m for m in self.after['messages'] if HAND_PICKED_WARNING in m))

    def test_the_homepage_hero_ships_with_a_warning(self):
        self._assert_ships_where_placed_after_marking_living(self.HERO, 'hero')

    def test_a_homepage_embed_ships_with_a_warning(self):
        self._assert_ships_where_placed_after_marking_living(self.EMBED, 'embeds')

    def test_another_persons_chosen_portrait_that_shows_her_ships_with_a_warning(self):
        self._assert_ships_where_placed_after_marking_living(self.PROFILE, 'profiles')

    def test_the_build_says_the_check_used_the_out_of_date_catalog(self):
        # The other profile photos still publish, checked only against the
        # tags the catalog held at its last scan - and the build has to say so,
        # once. A record's scan filed under documents/ (the example's newspaper
        # clipping) is one the catalog never holds, so it is checked as with a
        # fresh catalog and never makes the build say the catalog missed it.
        warnings = [m for m in self.after['messages']
                    if 'checked for tags naming living people only against' in m]
        self.assertEqual(len(warnings), 1, self.after['messages'])
        self.assertFalse([m for m in self.after['messages'] if 'never seen' in m], self.after['messages'])
        self.assertIn('out of date', warnings[0])
        self.assertIn('fha photoindex', warnings[0])
        self.assertIn('home page', warnings[0])
        self.assertIn('person pages', warnings[0])


# Every picture these classes check is a derivative fha site makes with
# Pillow; without it nothing is published, so there is nothing to withhold.
@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class WithheldSourcePictureTests(unittest.TestCase):
    """A photo filed with a source the shareable site leaves out shows as the
    hero, an embed or a portrait when the owner placed it there, with a
    warning, and opens nothing else: the source keeps no page (owner decision
    on #622, SPEC §21 "Photos the owner placed by hand"; #236 audit for how
    the source is recognised).

    On a copy of the example archive, a snapshot filed as a private source
    (`rights: publication_ok: false`) is named as the homepage hero, embedded
    in the homepage text, and set as Thomas's profile photo - which also puts
    it in his descendants tree. The photo file carries no `SOURCE:` keyword,
    as a file attached by hand may not, so even a fresh photo catalog does not
    know which source it belongs to. Before the fix it published in all three
    places with the catalog fresh, out of date or missing. The source's own
    page was withheld the whole time."""

    THOMAS = 'p-de957bcda1'
    SID = 's-5h7k9m2p4s'
    STEM = 'private-snap'

    @classmethod
    def setUpClass(cls) -> None:
        import shutil
        import index as index_mod
        import photoindex
        from _lib import load_fha_yaml
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        root = tmp / 'archive'
        shutil.copytree(ROOT / 'example-archive', root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        shutil.copy2(root / 'photos' / 'bradford-home-1954.jpg',
                     root / 'photos' / f'{cls.STEM}.jpg')
        (root / 'sources' / 'photos' / f'{cls.STEM}_{cls.SID}.md').write_text(
            f'---\nid: {cls.SID}\naliases: [{cls.SID}]\ntitle: Private snapshot\n'
            'source_type: photo\nsource_class: original\nrepository: family collection\n'
            'citation: Private snapshot\nrights:\n  publication_ok: false\n'
            f'files:\n  - file: photos/{cls.STEM}.jpg\n    role: front\n---\n',
            encoding='utf-8')
        cfgp = root / 'fha.yaml'
        cfg_text = cfgp.read_text(encoding='utf-8')
        assert 'image: coronado-tent-city-postcard.jpg' in cfg_text
        cfgp.write_text(cfg_text.replace('image: coronado-tent-city-postcard.jpg',
                                         f'image: {cls.STEM}.jpg'), encoding='utf-8')
        home = root / 'notes' / 'home.md'
        home.write_text(home.read_text(encoding='utf-8')
                        + f'\n![[{cls.STEM}.jpg|A private snapshot]]\n', encoding='utf-8')
        thomas = next(root.glob(f'people/**/hartley__thomas_edward_{cls.THOMAS}.md'))
        text = thomas.read_text(encoding='utf-8')
        assert 'profile_photo: thomas-hartley-portrait.jpg' in text
        thomas.write_text(text.replace('profile_photo: thomas-hartley-portrait.jpg',
                                       f'profile_photo: {cls.STEM}.jpg'), encoding='utf-8')
        cfg = load_fha_yaml(root)
        cls.builds = {}
        quiet = io.StringIO()
        no_keywords = lambda paths: [{'SourceFile': str(p)} for p in paths]  # noqa: E731
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet), \
                unittest.mock.patch.object(photoindex, '_run_exiftool', no_keywords):
            index_mod.build_index(root, cfg)
            photoindex.run_scan(root, cfg)
            cls._build(root, cfg, tmp, 'fresh')
            # Any record edit leaves the catalog out of date (#48).
            frances = next(root.glob('people/**/hartley__frances_p-83e768cacb.md'))
            frances.write_text(frances.read_text(encoding='utf-8') + '\n', encoding='utf-8')
            index_mod.build_index(root, cfg)
            cls._build(root, cfg, tmp, 'stale')
            (root / '.cache' / 'photos.sqlite').unlink()
            cls._build(root, cfg, tmp, 'absent')

    @classmethod
    def _build(cls, root, cfg, tmp, state):
        out = tmp / f'site-{state}'
        res = site.run_site(root, out, linked=False)
        media = [p.relative_to(out).as_posix() for p in (out / 'media').rglob('*') if p.is_file()]
        pages = {p.relative_to(out).as_posix(): p.read_text(encoding='utf-8', errors='replace')
                 for p in out.rglob('*') if p.is_file() and p.suffix in ('.html', '.json')}
        cls.builds[state] = (site.photoindex_status(root, cfg)[0], res, media, pages)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _assert_published_where_placed(self, state, subdir):
        status, res, media, pages = self.builds[state]
        self.assertEqual(status, state)
        self.assertEqual(res['status'], 'ok', res['messages'])
        # The source's own page is still withheld, and nothing links it.
        self.assertNotIn(f'sources/{self.SID.lower()}.html', pages)
        self.assertFalse([n for n, t in pages.items() if f'{self.SID.lower()}.html' in t])
        self.assertIn(f'media/{subdir}/' + site.media_file_name(f'{self.STEM}.jpg'), media)
        self.assertTrue(hand_picked_warnings(res, self.STEM, 'record is kept off'),
                        res['messages'])

    def test_the_hero_ships_where_placed_with_a_fresh_catalog(self):
        self._assert_published_where_placed('fresh', 'hero')

    def test_the_hero_ships_where_placed_with_an_out_of_date_catalog(self):
        self._assert_published_where_placed('stale', 'hero')

    def test_the_hero_ships_where_placed_with_no_catalog(self):
        self._assert_published_where_placed('absent', 'hero')

    def test_an_embed_ships_where_placed_with_a_fresh_catalog(self):
        self._assert_published_where_placed('fresh', 'embeds')

    def test_an_embed_ships_where_placed_with_an_out_of_date_catalog(self):
        self._assert_published_where_placed('stale', 'embeds')

    def test_an_embed_ships_where_placed_with_no_catalog(self):
        self._assert_published_where_placed('absent', 'embeds')

    def test_a_profile_photo_ships_where_placed_with_a_fresh_catalog(self):
        self._assert_published_where_placed('fresh', 'profiles')

    def test_a_profile_photo_ships_where_placed_with_an_out_of_date_catalog(self):
        self._assert_published_where_placed('stale', 'profiles')

    def test_a_profile_photo_ships_where_placed_with_no_catalog(self):
        self._assert_published_where_placed('absent', 'profiles')


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class MergedDuplicatePhotoTests(_Base):
    """A photo tagged to a duplicate record that was merged into a living
    person is that living person's photo (#236 audit).

    `fha confirm merge` keeps the duplicate as a tombstone that still says
    `living: false`, with `merged_into:` naming the survivor, and the tag in
    the photo file still names the old id. The site has to follow the merge."""

    def setUp(self) -> None:
        super().setUp()
        from PIL import Image
        img = self.archive_root / 'photos' / '1950' / 'reunion.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        (self.archive_root / 'fha.yaml').write_text('roots:\n  photos: photos\n', encoding='utf-8')
        home = self.archive_root / 'notes' / 'home.md'
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_text('Welcome.\n\n![[reunion.png|The reunion]]\n', encoding='utf-8')
        self._seed_person('p-aaaaaaaaaa', 'Living Larry', living='true', surname='Larry')
        # The duplicate, recorded as deceased before anyone knew it was Larry.
        self._seed_person('p-dddddddddd', 'Larry Dup', living='false', surname='Dup')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-aaaaaaaaaa' "
                          "WHERE id = 'p-dddddddddd'")
        # A deceased relative in the same photo: it would be on his strip.
        self._seed_person('p-bbbbbbbbbb', 'Grandpa Gone')

    def _catalog(self, *, fresh):
        pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
        pconn.executescript(PHOTOS_DDL)
        pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                      ('photos/1950/reunion.png', 'g1', 1, ''))
        for ref in ('p-dddddddddd', 'p-bbbbbbbbbb'):
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          ('photos/1950/reunion.png', ref, 'pid-keyword'))
        pconn.commit()
        pconn.close()
        db = self.archive_root / '.cache' / 'photos.sqlite'
        if not fresh:
            long_ago = time.time() - 10_000
            os.utime(db, (long_ago, long_ago))
            return
        far_future = time.time() + 10_000
        os.utime(db, (far_future, far_future))
        photo = self.archive_root / 'photos' / '1950' / 'reunion.png'
        write_path_manifest(
            photoindex_manifest_path(self.archive_root),
            {path_to_alias(photo, 'photos', {}, self.archive_root): photo.stat().st_mtime,
             **photoindex_record_manifest(self.archive_root)})

    def _published(self):
        """Pictures of the photo the site picked itself (strips, faces); the
        homepage embed is placed by hand and ships regardless (#622)."""
        media = self.out_dir / 'media'
        return sorted(p.relative_to(self.out_dir).as_posix() for p in media.rglob('*')
                      if p.is_file() and 'reunion' in p.name
                      and '/embeds/' not in p.as_posix()) if media.is_dir() else []

    def _assert_seen_as_living(self, res):
        # The hand-placed embed ships, and its warning says the photo shows
        # someone living: proof the merge was followed to Larry.
        self.assertTrue(hand_picked_warnings(res, 'reunion.png', 'shows someone living'),
                        res['messages'])

    def test_the_embed_ships_and_is_seen_as_his_with_a_fresh_catalog(self):
        self._catalog(fresh=True)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self._assert_seen_as_living(res)
        self.assertNotIn('Larry', self._read('index.html'))

    def test_the_deceased_relatives_photo_strip_leaves_it_out(self):
        self._catalog(fresh=True)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self.assertNotIn('reunion', self._read('persons/p-bbbbbbbbbb.html'))

    def test_the_embed_ships_and_is_seen_as_his_with_an_out_of_date_catalog(self):
        self._catalog(fresh=False)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self._assert_seen_as_living(res)

    def test_the_merge_is_followed_through_a_chain_to_the_survivor(self):
        # Merged twice: dup -> an older duplicate -> Larry.
        self._seed_person('p-eeeeeeeeee', 'Larry Older Dup', living='false', surname='Older')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-aaaaaaaaaa' "
                          "WHERE id = 'p-eeeeeeeeee'")
        self.conn.execute("UPDATE persons SET merged_into = 'P-eeeeeeeeee' "
                          "WHERE id = 'p-dddddddddd'")
        self._catalog(fresh=True)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self._assert_seen_as_living(res)

    def test_a_photo_strip_leaves_out_a_photo_filed_with_a_withheld_source(self):
        # The same source rule reaches the strips: the catalog row has no
        # source (the file carries no SOURCE: keyword), but the index knows
        # the photo is filed with a private source.
        self.conn.execute("UPDATE persons SET merged_into = NULL, status = 'active' "
                          "WHERE id = 'p-dddddddddd'")
        self._seed_source('s-9999999999', 'Private snapshot', source_type='photo',
                          publication_ok=0)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-9999999999', 'photos/1950/reunion.png', 'front'))
        (self.archive_root / 'notes' / 'home.md').write_text('Welcome.\n', encoding='utf-8')
        self._catalog(fresh=True)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self.assertNotIn('reunion', self._read('persons/p-bbbbbbbbbb.html'))

    def test_a_merge_loop_ends_and_keeps_the_photo_out(self):
        # A hand-edited loop must not hang the build. Two records pointing at
        # each other leave no survivor anyone can read, so the photo stays
        # out the way an unknown person's does (#237: fail closed), and the
        # build names the record to fix.
        self.conn.execute("UPDATE persons SET living = 'false', merged_into = 'p-bbbbbbbbbb' "
                          "WHERE id = 'p-dddddddddd'")
        self.conn.execute("UPDATE persons SET merged_into = 'p-dddddddddd' "
                          "WHERE id = 'p-bbbbbbbbbb'")
        self._catalog(fresh=True)
        res = self._run(linked=False)
        self.assertEqual(self._published(), [], res['messages'])
        self._assert_seen_as_living(res)
        self.assertTrue(any('loops back on itself' in m and 'merged_into:' in m
                            for m in res['messages']), res['messages'])


class MergedDuplicateClaimTests(_Base):
    """A claim written by hand with a merged duplicate's old id is about the
    person it was merged into (#237).

    `fha confirm merge` moves existing claims to the survivor, but a claim
    typed in later with the old id still names the tombstone, which says
    `living: false`. If the survivor is living, that claim's words - and any
    name in it - must stay out of the shared site, as they would for a claim
    naming the living person directly."""

    LARRY = 'p-aaaaaaaaaa'     # living survivor
    DUP = 'p-dddddddddd'       # tombstone, merged into Larry
    GRANDPA = 'p-bbbbbbbbbb'   # deceased relative, gets a page
    SECRET = 'Lodged on Quillfeather Lane'
    WEDDING = 'Thistlecombe Chapel'
    PLACE_FACT = 'Boarded at Wrenhollow Farm'

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(self.LARRY, 'Larry Quist', living='true', surname='Quist')
        self._seed_person(self.DUP, 'Lars Quistdup', living='false', surname='Quistdup')
        self._merge(self.DUP, self.LARRY)
        self._seed_person(self.GRANDPA, 'Grandpa Gone', surname='Gone')
        self._seed_source('s-1111111111', 'Household census', people=(self.GRANDPA,),
                          source_type='other')
        self._seed_claim('c-1111111111', 's-1111111111', 'residence', self.SECRET,
                         date_edtf='1950', persons=(self.GRANDPA, self.DUP))
        self._seed_source('s-2222222222', 'Wedding register')
        self._seed_claim('c-2222222222', 's-2222222222', 'marriage',
                         f'Married at {self.WEDDING}', date_edtf='1952',
                         place_text=self.WEDDING, persons=(self.GRANDPA, self.DUP),
                         roles={self.GRANDPA: 'spouse', self.DUP: 'spouse'})
        self.conn.execute("INSERT INTO places(id, name) VALUES ('l-1111111111', 'Wrenhollow')")
        self._seed_source('s-3333333333', 'Farm ledger')
        self._seed_claim('c-3333333333', 's-3333333333', 'residence', self.PLACE_FACT,
                         date_edtf='1953', persons=(self.GRANDPA, self.DUP))
        self.conn.execute("UPDATE claims SET place_id = 'l-1111111111' WHERE id = 'c-3333333333'")
        # A fact about Grandpa alone, from the same census, still publishes.
        self._seed_claim('c-4444444444', 's-1111111111', 'occupation', 'Worked as a cooper',
                         date_edtf='1950', persons=(self.GRANDPA,))

    def _merge(self, pid, into):
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = ? WHERE id = ?",
                          (into, pid))

    def _all_output(self):
        return '\n'.join(p.read_text(encoding='utf-8', errors='replace')
                         for p in self.out_dir.rglob('*')
                         if p.is_file() and p.suffix in ('.html', '.json', '.js'))

    def _assert_withheld(self, res):
        grandpa = self._read(f'persons/{self.GRANDPA}.html')
        self.assertIn('Worked as a cooper', grandpa)   # the page itself is there
        everything = self._all_output()
        for text in (self.SECRET, self.WEDDING, self.PLACE_FACT, 'Quist', 'Larry', 'Lars'):
            self.assertNotIn(text, everything, (text, res['messages']))
        # The census residence is about Grandpa too, so it stays, without
        # its wording, and its source keeps its page (SPEC §21, 2026-11-23);
        # the page never lists or labels the living survivor.
        census = self._read('sources/s-1111111111.html')
        self.assertNotIn(site._LIVING_LABEL, census)
        self.assertNotIn(self.LARRY, census)

    def test_a_claim_naming_the_old_id_of_a_living_person_stays_out(self):
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self._assert_withheld(res)

    def test_the_merge_is_followed_through_a_chain(self):
        # Merged twice: Lars -> an older duplicate -> Larry.
        self._seed_person('p-eeeeeeeeee', 'Lorne Quistold', living='false', surname='Quistold')
        self._merge('p-eeeeeeeeee', self.LARRY)
        self._merge(self.DUP, 'P-eeeeeeeeee')
        res = self._run(linked=False)
        self._assert_withheld(res)

    def test_a_merge_loop_fails_closed_and_says_which_record_to_fix(self):
        self._seed_person('p-eeeeeeeeee', 'Lorne Quistold', living='false', surname='Quistold')
        self._merge('p-eeeeeeeeee', self.DUP)
        self._merge(self.DUP, 'p-eeeeeeeeee')
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self._assert_withheld(res)
        warning = [m for m in res['messages'] if 'loops back on itself' in m]
        self.assertTrue(warning, res['messages'])
        self.assertIn('fha index', warning[0])

    def test_a_merge_into_a_person_not_in_the_index_fails_closed(self):
        self._merge(self.DUP, 'p-zzzzzzzzzz')
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        self._assert_withheld(res)
        self.assertTrue(any('p-zzzzzzzzzz' in m and 'merged_into:' in m
                            for m in res['messages']), res['messages'])

    def test_a_merge_into_a_restricted_person_keeps_their_sources_facts_out(self):
        # The survivor is deceased but asked to be left out (by-request). The
        # census lists the old id in its `people:`; its facts about Grandpa
        # must stay out, as they do for a source naming the survivor.
        survivor = self.archive_root / 'people' / f'quist__test_{self.LARRY}.md'
        survivor.write_text(f'---\nid: {self.LARRY}\nname: Larry Quist\n'
                            'restricted: by-request\n---\n# Larry Quist\n', encoding='utf-8')
        self.conn.execute("UPDATE persons SET living = 'false' WHERE id = ?", (self.LARRY,))
        self.conn.execute('INSERT INTO source_people(source_id, person_id) VALUES (?,?)',
                          ('s-1111111111', self.DUP))
        res = self._run(linked=False)
        grandpa = self._read(f'persons/{self.GRANDPA}.html')
        self.assertNotIn('Worked as a cooper', grandpa, res['messages'])
        self.assertNotIn(self.SECRET, grandpa)

    def test_people_who_were_never_merged_are_shown_as_before(self):
        self.conn.execute("UPDATE persons SET status = 'active', merged_into = NULL "
                          "WHERE id = ?", (self.DUP,))
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        grandpa = self._read(f'persons/{self.GRANDPA}.html')
        for text in (self.SECRET, self.WEDDING, 'Worked as a cooper'):
            self.assertIn(text, grandpa, res['messages'])
        self.assertIn(self.PLACE_FACT, self._read('places/l-1111111111.html'))
        self.assertTrue((self.out_dir / 'sources' / 's-1111111111.html').exists())
        self.assertFalse(any('merged_into:' in m for m in res['messages']), res['messages'])

    def test_a_broken_chain_warning_names_the_record_whose_line_is_broken(self):
        # Lars -> Lorne -> a person not in the index: the line to fix is in
        # Lorne's record, so Lars's warning names Lorne's file, not his own.
        self._seed_person('p-eeeeeeeeee', 'Lorne Quistold', living='false', surname='Quistold')
        self._merge(self.DUP, 'p-eeeeeeeeee')
        self._merge('p-eeeeeeeeee', 'p-zzzzzzzzzz')
        res = self._run(linked=False)
        lars = [m for m in res['messages'] if '(p-dddddddddd)' in m]
        self.assertTrue(lars, res['messages'])
        self.assertIn('quistold__test_p-eeeeeeeeee.md', lars[0])

    def test_an_id_the_index_does_not_hold_is_treated_as_before(self):
        # A claim naming an id that is in no record is a dangling reference
        # (lint's job), not a merge: no crash, and nothing new withheld.
        self.conn.execute("UPDATE claim_persons SET person_id = 'p-yyyyyyyyyy' "
                          "WHERE person_id = ?", (self.DUP,))
        res = self._run(linked=False)
        self.assertEqual(res['status'], 'ok', res['messages'])
        grandpa = self._read(f'persons/{self.GRANDPA}.html')
        self.assertIn(self.SECRET, grandpa, res['messages'])


class MergedDuplicateNameTests(_Base):
    """An old merged id shows the person it was merged into (#237 audit).

    `fha confirm merge` leaves the duplicate's `name:` on the tombstone, and
    leaves prose `[[P-old]]` mentions for gradual cleanup. When the duplicate
    came from an old tree recorded under a former name the survivor has since
    marked restricted (SPEC §18), showing the tombstone's name publishes that
    name. The survivor's name, page and restricted names govern instead."""

    WREN = 'p-aaaaaaaaaa'      # survivor, deceased
    OLD = 'p-dddddddddd'       # tombstone, recorded under the former name
    OSRIC = 'p-bbbbbbbbbb'     # deceased relative whose page mentions the old id

    def setUp(self) -> None:
        super().setUp()
        self._seed_person(self.WREN, 'Wren Talbot', surname='Talbot',
                          frontmatter_extra='name_variants:\n'
                                            '  - {value: Quenby Talbot, restricted: true}')
        self._seed_person(self.OLD, 'Quenby Talbot', surname='Talbotold', tier='stub')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = ? WHERE id = ?",
                          (self.WREN, self.OLD))

    def _osric(self, prose):
        self._seed_person(self.OSRIC, 'Osric Brindle', surname='Brindle',
                          body=f'# Osric Brindle\n\n## Biography\n\n{prose}\n')

    def _assert_no_former_name(self, res):
        for p in self.out_dir.rglob('*'):
            if p.is_file() and p.suffix in ('.html', '.json', '.js'):
                self.assertNotIn('Quenby', p.read_text(encoding='utf-8', errors='replace'),
                                 (p.name, res['messages']))

    def test_an_old_id_in_prose_shows_the_survivors_name_and_links_their_page(self):
        self._osric('Farmed with his sibling [[P-dddddddddd]].')
        res = self._run(linked=False)
        page = self._read(f'persons/{self.OSRIC}.html')
        self.assertIn('Wren Talbot', page, res['messages'])
        self.assertIn(f'href="{self.WREN}.html"', page)
        self._assert_no_former_name(res)

    def test_an_old_id_with_the_former_name_as_its_display_is_not_shown(self):
        self._osric('Farmed with [[P-dddddddddd|Quenby Talbot]].')
        res = self._run(linked=False)
        self.assertIn('Wren Talbot', self._read(f'persons/{self.OSRIC}.html'), res['messages'])
        self._assert_no_former_name(res)

    def test_a_family_tie_recorded_with_the_old_id_shows_the_survivor(self):
        self._osric('Farmed near Wexcombe.')
        self._seed_source('s-1111111111', 'Family register')
        self._seed_claim('c-rrrrrrrrrr', 's-1111111111', 'relationship', 'Parent of Wren',
                         persons=(self.OSRIC, self.OLD),
                         roles={self.OSRIC: 'parent', self.OLD: 'child'})
        self._seed_rel(self.OSRIC, 'child', self.OLD)
        self._seed_rel(self.OLD, 'parent', self.OSRIC)
        res = self._run(linked=False)
        self.assertIn('Wren Talbot', self._read(f'persons/{self.OSRIC}.html'), res['messages'])
        self._assert_no_former_name(res)

    def test_a_merged_duplicate_gets_no_page_of_its_own(self):
        # A hand-made tombstone that kept `tier: curated` is a redirect, not a
        # life: its old name must not get a page or a homepage entry.
        self.conn.execute("UPDATE persons SET tier = 'curated' WHERE id = ?", (self.OLD,))
        self._osric('Farmed near Wexcombe.')
        res = self._run(linked=False)
        self.assertFalse((self.out_dir / 'persons' / f'{self.OLD}.html').exists())
        self.assertTrue((self.out_dir / 'persons' / f'{self.WREN}.html').exists())
        self._assert_no_former_name(res)


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class WithheldSourcePathFormTests(_Base):
    """A private source's picture is recognised however its `files:` entry
    spells the path (#236 delta audit). Placed by hand as a homepage embed, it
    ships (owner decision on #622), and the warning saying its record is kept
    off the site is the proof it was recognised.

    The source check compares the file itself, not the text a record wrote:
    `photos/./x`, `photos/sub/../x` and a path through a junction or link
    all name the file a homepage embed resolves to, and a check that compared
    the strings let each of them publish."""

    def _make_link(self, link: Path, target: Path) -> None:
        try:
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(target), str(link))
            else:
                os.symlink(target, link, target_is_directory=True)
        except (OSError, AttributeError, NotImplementedError) as e:
            self.skipTest(f'cannot make a junction or link here: {e}')

    def _seed(self, stored: str, embed: str, picture: Path) -> None:
        from PIL import Image
        picture.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(picture)
        (self.archive_root / 'fha.yaml').write_text('roots:\n  photos: photos\n', encoding='utf-8')
        home = self.archive_root / 'notes' / 'home.md'
        home.parent.mkdir(parents=True, exist_ok=True)
        home.write_text(f'Welcome.\n\n![[{embed}|A private snapshot]]\n', encoding='utf-8')
        self._seed_person('p-bbbbbbbbbb', 'Grandpa Gone')
        self._seed_source('s-9999999999', 'Private snapshot', source_type='photo',
                          publication_ok=0)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-9999999999', stored, 'front'))

    def _fresh_catalog(self) -> None:
        import photoindex
        orig = photoindex._run_exiftool
        photoindex._run_exiftool = lambda paths: [{'SourceFile': str(p)} for p in paths]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                photoindex.run_scan(self.archive_root, {'roots': {'photos': 'photos'}})
        finally:
            photoindex._run_exiftool = orig
        far_future = time.time() + 10_000
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (far_future, far_future))

    def _assert_withheld(self, stem: str) -> None:
        """Recognised as the private source's file: shipped where placed,
        with the warning, and the source still has no page."""
        res = self._run(linked=False)
        self.assertTrue(hand_picked_warnings(res, stem, 'record is kept off'), res['messages'])
        self.assertFalse((self.out_dir / 'sources' / 's-9999999999.html').exists())
        self.assertNotIn('s-9999999999', self._read('index.html'))

    def _dot(self, *, fresh):
        self._seed('photos/./reunion.png', 'reunion.png',
                   self.archive_root / 'photos' / 'reunion.png')
        if fresh:
            self._fresh_catalog()
        self._assert_withheld('reunion')

    def _dotdot(self, *, fresh):
        (self.archive_root / 'photos' / 'sub').mkdir(parents=True)
        self._seed('photos/sub/../reunion.png', 'reunion.png',
                   self.archive_root / 'photos' / 'reunion.png')
        if fresh:
            self._fresh_catalog()
        self._assert_withheld('reunion')

    def _junction(self, *, fresh):
        import shutil
        outside = self.archive_root.parent / (self.archive_root.name + '-elsewhere')
        outside.mkdir()
        self.addCleanup(shutil.rmtree, outside, True)
        (self.archive_root / 'photos').mkdir(parents=True)
        self._make_link(self.archive_root / 'photos' / 'jn', outside)
        # Unlink the junction before the temp folder is removed, so the
        # cleanup never walks through it into the folder it points at.
        self.addCleanup(lambda: os.path.lexists(self.archive_root / 'photos' / 'jn')
                        and (os.rmdir if os.name == 'nt' else os.unlink)(
                            self.archive_root / 'photos' / 'jn'))
        self._seed('photos/jn/inner.png', 'photos/jn/inner.png', outside / 'inner.png')
        if fresh:
            self._fresh_catalog()
        self._assert_withheld('inner')

    def test_a_dot_in_the_files_entry_with_no_catalog(self):
        self._dot(fresh=False)

    def test_a_dot_in_the_files_entry_with_a_fresh_catalog(self):
        self._dot(fresh=True)

    def test_a_dotdot_in_the_files_entry_with_no_catalog(self):
        self._dotdot(fresh=False)

    def test_a_dotdot_in_the_files_entry_with_a_fresh_catalog(self):
        self._dotdot(fresh=True)

    def test_a_files_entry_through_a_junction_with_no_catalog(self):
        self._junction(fresh=False)

    def test_a_files_entry_through_a_junction_with_a_fresh_catalog(self):
        self._junction(fresh=True)

    def test_a_link_with_another_name_to_the_private_file_stays_home(self):
        # A public record lists photos/snapshot.png, a link with a name of
        # its own to the file a private record lists. Its source page must
        # keep that picture home. The build skips the real-path lookup for a
        # file whose name no private record's file carries (#679), so this
        # proves a link under another name still gets the full check.
        target = self.archive_root / 'photos' / 'reunion.png'
        self._seed('photos/reunion.png', 'reunion.png', target)
        try:
            os.symlink(target, self.archive_root / 'photos' / 'snapshot.png')
        except (OSError, NotImplementedError) as e:
            self.skipTest(f'cannot make a file link here: {e}')
        self._seed_source('s-8888888888', 'Family album', source_type='photo')
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-8888888888', 'photos/snapshot.png', 'front'))
        self._run(linked=False)
        page = self._read('sources/s-8888888888.html')
        self.assertIn('image kept in the archive', page)
        self.assertNotIn(site.media_file_name('snapshot.png'), page)

    def test_an_entry_that_cannot_be_checked_does_not_reach_a_file_by_name(self):
        # The private source's file sits on a drive that is not plugged in.
        # A file name alone never makes a photo a source's (#622), so the
        # picture on disk with the same name ships, unwarned.
        self._seed('documents/elsewhere/reunion.png', 'reunion.png',
                   self.archive_root / 'photos' / 'reunion.png')
        (self.archive_root / 'fha.yaml').write_text(
            'roots:\n  photos: photos\n  documents: Z:/unplugged-drive/documents\n',
            encoding='utf-8')
        res = self._run(linked=False)
        self.assertIn('media/embeds/' + site.media_file_name('reunion.png'),
                      self._read('index.html'))
        self.assertFalse([m for m in res['messages'] if HAND_PICKED_WARNING in m
                          or 'left out of the site' in m], res['messages'])


@unittest.skipUnless(site._PIL_AVAILABLE, 'Pillow not installed')
class SameNameIsNotASourceTests(_Base):
    """A private source lists photos/1895/reunion.png, which cannot be found.
    An unrelated photos/other/reunion.png only shares its name, and a file
    name alone never makes a photo a source's (owner decision on #622; SPEC
    §21): it ships wherever it may, with no hold, no warning and nothing
    about the private source."""

    TITLE = 'Zelda Quill private album'

    def _seed(self, kind, name='reunion.png'):
        from PIL import Image
        img = self.archive_root / 'photos' / 'other' / name
        img.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGB', (60, 40), (10, 20, 30)).save(img)
        cfg = 'roots:\n  photos: photos\n'
        if kind == 'hero':
            cfg += f'site:\n  hero: photos/other/{name}\n'
        (self.archive_root / 'fha.yaml').write_text(cfg, encoding='utf-8')
        if kind == 'embed':
            home = self.archive_root / 'notes' / 'home.md'
            home.parent.mkdir(parents=True, exist_ok=True)
            home.write_text(f'Welcome.\n\n![[photos/other/{name}|The reunion]]\n',
                            encoding='utf-8')
        self._seed_person('p-bbbbbbbbbb', 'Grandpa Gone')
        # The private source: its one file is not where it says.
        self._seed_source('s-9999999999', self.TITLE, source_type='photo', publication_ok=0,
                          citation=self.TITLE)
        self.conn.execute('INSERT INTO source_files(source_id, path, role) VALUES (?,?,?)',
                          ('s-9999999999', 'photos/1895/reunion.png', 'front'))
        if kind == 'strip':
            pconn = sqlite3.connect(str(self.archive_root / '.cache' / 'photos.sqlite'))
            pconn.executescript(PHOTOS_DDL)
            pconn.execute('INSERT INTO photos(path, group_id, is_primary, caption) VALUES (?,?,?,?)',
                          (f'photos/other/{name}', 'g1', 1, ''))
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          (f'photos/other/{name}', 'p-bbbbbbbbbb', 'pid-keyword'))
            pconn.execute('INSERT INTO photo_keywords(path, keyword) VALUES (?,?)',
                          (f'photos/other/{name}', 'PUBLISH: Family Site'))
            pconn.commit()
            pconn.close()
            db = self.archive_root / '.cache' / 'photos.sqlite'
            far_future = time.time() + 10_000
            os.utime(db, (far_future, far_future))
            write_path_manifest(
                photoindex_manifest_path(self.archive_root),
                {path_to_alias(img, 'photos', {}, self.archive_root): img.stat().st_mtime,
                 **photoindex_record_manifest(self.archive_root)})

    def _published(self, stem):
        media = self.out_dir / 'media'
        names = {site.media_file_name(f'photos/other/{stem}.png')}
        return [p.name for p in media.rglob('*')
                if p.is_file() and p.name in names] if media.is_dir() else []

    def _check_ships(self, kind):
        self._seed(kind)
        res = self._run(linked=False)
        self.assertTrue(self._published('reunion'), res['messages'])
        # No hold and no hand-placed warning: the name proves nothing.
        self.assertFalse([m for m in res['messages'] if 'left out of the site' in m
                          or 'because you placed it there' in m], res['messages'])
        # Nothing about the private source: not in a message, not in any file.
        for m in res['messages']:
            self.assertNotIn(self.TITLE, m)
            self.assertNotIn('9999999999', m)
        for f in self.out_dir.rglob('*'):
            if f.is_file() and f.suffix in ('.html', '.json', '.js', '.css', '.txt'):
                text = f.read_text(encoding='utf-8', errors='replace')
                self.assertNotIn(self.TITLE, text, f)
        return res

    def test_a_hero_sharing_a_name_with_a_missing_private_file_ships(self):
        self._check_ships('hero')

    def test_an_embed_sharing_a_name_with_a_missing_private_file_ships(self):
        self._check_ships('embed')

    def test_a_marked_strip_photo_sharing_the_name_ships(self):
        self._check_ships('strip')
        self.assertIn(site.media_file_name('photos/other/reunion.png'),
                      self._read('persons/p-bbbbbbbbbb.html'))


class ChartCaseTests(_Base):
    """The hard family shapes (tests/chart_cases.py, C1 to C18) through the
    site build as it is today: a man with five wives, a niece who married her
    uncle, a person who is their own ancestor must each still get a finished
    site, pages that read, and charts that draw. These pin behaviour that must
    never regress; the chart changes that follow (fan, fading, couples in the
    explorer) add their own assertions against the same cases."""

    def _case(self, name):
        # A fresh archive per case: ids repeat from case to case.
        self.tearDown()
        self.setUp()
        return chart_cases.build_case(self.conn, self.archive_root, name)

    def _every_svg(self, page):
        return re.findall(r'<svg\b.*?</svg>', page, flags=re.S)

    def _parse_svg(self, svg):
        # The family chart's cards are XHTML inside <foreignObject>, so bare
        # ampersands are escaped before the XML parser sees them.
        import xml.etree.ElementTree as ET
        text = re.sub(r'&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)', '&amp;', svg)
        return ET.fromstring(f'<root xmlns:xlink="http://www.w3.org/1999/xlink">{text}</root>')

    def test_every_case_builds_a_site_with_readable_pages_and_charts(self):
        from html.parser import HTMLParser
        for name in chart_cases.CASE_NAMES:
            for linked in (False, True):
                with self.subTest(case=name, linked=linked):
                    case = self._case(name)
                    res = self._run(linked=linked)
                    self.assertIn(res.exit_code, (site.EXIT_CLEAN, site.EXIT_WARNINGS))
                    pages = sorted((self.out_dir / 'persons').glob('*.html'))
                    self.assertTrue(pages)
                    if linked:   # a linked build names everyone, so the seed has a page
                        self.assertIn(case['seed'], {p.stem for p in pages})
                    for page in pages:
                        text = page.read_text(encoding='utf-8')
                        HTMLParser(convert_charrefs=True).feed(text)
                        for svg in self._every_svg(text):
                            self._parse_svg(svg)


    def test_a_person_who_is_their_own_ancestor_still_gets_a_finished_site(self):
        # C12: A's parent is B, B's parent is C, C's parent is A. The walks
        # that fill the fan and the explorer must stop.
        case = self._case('C12')
        res = self._run(linked=True)
        self.assertIn(res.exit_code, (site.EXIT_CLEAN, site.EXIT_WARNINGS))
        self.assertTrue((self.out_dir / 'persons' / f"{case['seed']}.html").exists())


    def test_the_linked_preview_names_the_living_in_c13(self):
        # The control for the test above: the names are in the archive.
        case = self._case('C13')
        self._run(linked=True)
        page = self._read(f"persons/{case['people']['living_child']}.html")
        self.assertIn('Jessamy Hartley', page)


    def _fan_svg(self, case):
        page = self._read(f"persons/{case['seed']}.html")
        return next(s for s in self._every_svg(page) if 'class="fan-chart' in s[:200])


    def test_two_builds_of_a_case_are_byte_identical(self):
        # The determinism every chart change must keep, on the case with the
        # most repeated people (C5).
        outputs = []
        for _ in range(2):
            case = self._case('C5')
            self._run(linked=True)
            outputs.append(self._read(f"persons/{case['seed']}.html"))
        self.assertEqual(outputs[0], outputs[1])


class GravesTests(_Base):
    """Graves to visit (09 PR 5): a relative who wants to stand at a great-
    grandmother's grave finds the cemetery, its map and its directions on her
    page, and every family grave in one list."""

    SRC = 's-1111111111'

    def setUp(self) -> None:
        super().setUp()
        self._seed_source(self.SRC, 'Burial register')
        self._seed_place('l-1111111111', 'Fairview', hierarchy='Fairview, Kansas',
                         lat=39.8, lon=-95.6)
        self._seed_place('l-2222222222', 'Fairview Cemetery', within='l-1111111111',
                         lat=39.81, lon=-95.61)

    def _seed_place(self, lid, name, *, hierarchy=None, within=None, lat=None, lon=None):
        self.conn.execute(
            'INSERT INTO places(id, name, hierarchy, within, lat, lon) VALUES (?,?,?,?,?,?)',
            (lid, name, hierarchy, within, lat, lon))

    def _seed_burial(self, cid, pid, *, place_id=None, place_text=None, date='1901',
                     status='accepted', source=None, date_min=None, date_max=None):
        self.conn.execute(
            'INSERT INTO claims(id, source_id, type, value, status, date_edtf, date_min, '
            'date_max, place_id, place_text) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (cid, source or self.SRC, 'burial', 'Buried', status, date,
             date_min or f'{date[:4]}-01-01', date_max or f'{date[:4]}-12-31',
             place_id, place_text))
        self.conn.execute(
            'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,0)', (cid, pid))

    def test_person_page_names_the_grave_with_map_and_directions(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self._run()
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('class="burial-visit"', html)
        self.assertIn('Buried at <a href="../places/l-2222222222.html">Fairview Cemetery</a>', html)
        self.assertIn('Fairview, Kansas', html)            # the parent's hierarchy
        self.assertIn('mlat=39.81&amp;mlon=-95.61#map=16/39.81/-95.61', html)
        self.assertIn('directions?to=39.81%2C-95.61', html)

    def test_cemetery_without_coordinates_uses_the_town_it_is_within(self):
        self._seed_place('l-3333333333', 'Old Churchyard', within='l-1111111111')
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-3333333333')
        self._run()
        html = self._read('persons/p-aaaaaaaaaa.html')
        self.assertIn('directions?to=39.8%2C-95.6', html)
        self.assertIn('#map=16/39.8/-95.6', html)

    def test_two_accepted_burials_pick_the_same_one_as_the_summary_row(self):
        self._seed_place('l-4444444444', 'Hilltop Cemetery', lat=40.0, lon=-96.0)
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        # The exact date wins, in the summary row and in the block alike.
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-4444444444',
                          date='1900/1905', date_min='1900-01-01', date_max='1905-12-31')
        self._seed_burial('c-2222222222', 'p-aaaaaaaaaa', place_id='l-2222222222',
                          date='1901-03-04', date_min='1901-03-04', date_max='1901-03-04')
        self._run()
        html = self._read('persons/p-aaaaaaaaaa.html')
        block = html.split('<p class="burial-visit">')[1].split('</p>')[0]
        self.assertIn('l-2222222222.html', block)
        self.assertNotIn('l-4444444444', block)
        summary = html.split('<dl class="summary">')[1].split('</dl>')[0]
        self.assertIn('Fairview Cemetery', summary)
        self.assertNotIn('Hilltop Cemetery', summary)

    def test_graves_page_groups_people_by_cemetery(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley', surname='Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Ben Hartley', surname='Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222', date='1901')
        self._seed_burial('c-2222222222', 'p-bbbbbbbbbb', place_id='l-2222222222', date='1899')
        self._run()
        html = self._read('graves.html')
        self.assertEqual(html.count('directions?to=39.81%2C-95.61'), 1)   # one block per cemetery
        self.assertLess(html.index('Ben Hartley'), html.index('Ada Hartley'))  # earlier first
        # Directions is a plain button now (plan Z2); the note about the
        # internet is gone, as on the place page's Elsewhere box.
        self.assertNotIn('need an internet connection', html)
        self.assertNotIn('graves.html', self._read('index.html'))   # off the home page (#851)
        self.assertIn('graves.html', self._read('places.html'))

    def test_burial_with_only_place_text_goes_under_other_burial_places(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_text='Back field, Dunmore')
        self._run()
        html = self._read('graves.html')
        self.assertIn('Other burial places', html)
        self.assertIn('Back field, Dunmore', html)
        self.assertNotIn('openstreetmap.org/directions', html)
        self.assertNotIn('burial-visit', self._read('persons/p-aaaaaaaaaa.html'))

    def test_a_shared_site_leaves_out_living_restricted_and_dna_burials(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Larry Living', living='true')
        self._seed_person('p-cccccccccc', 'Rita Restricted',
                          frontmatter_extra='restricted: by-request')
        self._seed_person('p-dddddddddd', 'Dana Dna')
        self._seed_source('s-2222222222', 'Match list', source_type='dna')
        self._seed_source('s-3333333333', 'Private letter')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self._seed_burial('c-2222222222', 'p-bbbbbbbbbb', place_id='l-2222222222')
        self._seed_burial('c-3333333333', 'p-cccccccccc', place_id='l-2222222222',
                          source='s-3333333333')
        self._seed_burial('c-4444444444', 'p-dddddddddd', place_id='l-2222222222',
                          source='s-2222222222')
        self._run()
        graves = self._read('graves.html')
        self.assertIn('Ada Hartley', graves)
        for name in ('Larry Living', 'Rita Restricted', 'Dana Dna'):
            self.assertNotIn(name, graves)
        self.assertNotIn('burial-visit', self._read('persons/p-dddddddddd.html'))

    def test_the_linked_preview_still_leaves_out_the_living(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Larry Living', living='true')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self._seed_burial('c-2222222222', 'p-bbbbbbbbbb', place_id='l-2222222222')
        self._run(linked=True)
        graves = self._read('graves.html')
        self.assertIn('Ada Hartley', graves)
        self.assertNotIn('Larry Living', graves)

    def test_a_parked_burial_stays_off_both_surfaces(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222',
                          status='suggested')
        self._run(linked=True)
        self.assertFalse((self.out_dir / 'graves.html').exists())
        self.assertNotIn('burial-visit', self._read('persons/p-aaaaaaaaaa.html'))

    def test_no_burials_means_no_page_no_link_and_a_stale_page_is_removed(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self._run()
        self.assertTrue((self.out_dir / 'graves.html').exists())
        self.conn.execute("UPDATE claims SET status = 'suggested'")
        self._run()
        self.assertFalse((self.out_dir / 'graves.html').exists())
        self.assertNotIn('graves.html', self._read('index.html'))

    def test_page_count_includes_the_graves_page_only_when_there_is_one(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        without = self._run()['pages']
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        # The cemetery has coordinates, so the burial also puts a pin on the
        # family map: graves.html and map.html are both new. The cemetery
        # gets its own page too: with nothing at it before, it read as an
        # empty address and had none (SPEC §15).
        self.assertEqual(self._run()['pages'], without + 3)
        self.assertTrue((self.out_dir / 'graves.html').is_file())
        self.assertTrue((self.out_dir / 'map.html').is_file())

    def test_two_builds_are_byte_identical(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_person('p-bbbbbbbbbb', 'Ben Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self._seed_burial('c-2222222222', 'p-bbbbbbbbbb', place_text='Somewhere')
        self._run()
        first = self._read('graves.html')
        self._run()
        self.assertEqual(first, self._read('graves.html'))

    def test_places_links_the_graves_list_even_with_no_registered_places(self):
        # A family whose burials are written only as words ("Back field,
        # Dunmore") still finds the graves list, from the Places page (the
        # home page does not carry it, #851).
        self.conn.execute('DELETE FROM places')
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_text='Back field, Dunmore')
        self._run()
        self.assertTrue((self.out_dir / 'graves.html').exists())
        self.assertIn('href="graves.html"', self._read('places.html'))
        self.assertNotIn('graves.html', self._read('index.html'))

    def test_graves_list_keeps_the_plot_written_on_the_record(self):
        # "Section B, Lot 47" is what a visitor needs at the cemetery gate.
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222',
                          place_text='Fairview Cemetery, Section B, Lot 47')
        self._run()
        self.assertIn('Section B, Lot 47', self._read('graves.html'))

    def test_graves_list_shows_a_burial_date_written_only_in_words(self):
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222', date='1901')
        self.conn.execute("UPDATE claims SET date_edtf = NULL, value = 'Spring of the flood year'")
        self._run()
        self.assertIn('Spring of the flood year', self._read('persons/p-aaaaaaaaaa.html'))
        self.assertIn('Spring of the flood year', self._read('graves.html'))

    def test_graves_row_with_no_date_does_not_put_buried_before_a_sentence(self):
        # Record wording is a sentence; "buried Ada Hartley was buried..." reads
        # as nonsense on the list a relative prints for the cemetery trip.
        self._seed_person('p-aaaaaaaaaa', 'Ada Hartley')
        self._seed_burial('c-1111111111', 'p-aaaaaaaaaa', place_id='l-2222222222')
        self.conn.execute(
            "UPDATE claims SET date_edtf = NULL, value = 'Ada Hartley was buried beside her husband'")
        self._run()
        graves = self._read('graves.html')
        self.assertIn('Ada Hartley was buried beside her husband', graves)
        self.assertNotIn('buried Ada Hartley', graves)


class PersonKinshipLineTests(_Base):
    """Under a direct-line ancestor's name: their family-tree number, and
    never how they are related to the home person (the relationship page
    gives that when a reader asks). A shared page never rests the number on
    a tie the site may not show, and never names a person it hides (owner
    decision D16)."""

    H, F, GF, GGM = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-cccccccccc', 'p-dddddddddd'

    def _seed_line(self, *, gf_ggm_source=None, gf_ggm_status='accepted',
                   hub_living='false', father_extra='', father_living='false'):
        """H -> F -> GF -> GGM, each edge on its own claim and source.
        GGM is H's father's father's mother: number 9."""
        self._seed_person(self.H, 'Hubert Hartley', living=hub_living, surname='Hartley')
        self._seed_person(self.F, 'Frank Hartley', living=father_living, surname='Hartley',
                          frontmatter_extra=father_extra)
        self._seed_person(self.GF, 'George Hartley', surname='Hartley')
        self._seed_person(self.GGM, 'Gertrude Hartley', surname='Hartley', sex='F')
        edges = [(self.H, self.F, 'c-1111111111', 's-1111111111'),
                 (self.F, self.GF, 'c-2222222222', 's-2222222222'),
                 (self.GF, self.GGM, 'c-3333333333', 's-3333333333')]
        for child, parent, cid, sid in edges:
            kwargs = {}
            status = 'accepted'
            if (child, parent) == (self.GF, self.GGM):
                kwargs = gf_ggm_source or {}
                status = gf_ggm_status
            self._seed_source(sid, f'Source {sid}', **kwargs)
            self._seed_claim(cid, sid, 'relationship', 'parent', status=status,
                             persons=(child, parent),
                             reviewed='2026-01-01' if status != 'accepted' else None)
            self._seed_rel(child, 'parent', parent, claim_id=cid)
            self._seed_rel(parent, 'child', child, claim_id=cid)

    def _fha(self, *, home=None, extra=''):
        home_line = f'site:\n  home_person: {home}\n' if home else ''
        (self.archive_root / 'fha.yaml').write_text(
            f'roots: {{}}\nroot_person: P-aaaaaaaaaa\n{extra}{home_line}', encoding='utf-8')

    def _page(self, pid):
        return self._read(f'persons/{pid}.html')

    def _assert_nowhere(self, needle):
        for p in self.out_dir.rglob('*'):
            if p.is_file():
                self.assertNotIn(needle, p.read_bytes(), p.name)

    def _kin(self, pid):
        m = re.search(r'<p class="kin-line">(.*?)</p>', self._page(pid), re.S)
        return m.group(1) if m else None

    def test_great_grandmother_line_and_number(self):
        self._seed_line()
        self._fha()
        self._run()
        kin = self._kin(self.GGM)
        self.assertIn('ancestor no. 9', kin)
        self.assertNotIn('great-grandmother', kin)
        self.assertNotIn('Hubert', kin)
        self.assertNotIn('See how', self._page(self.GGM))

    def test_the_home_person_gets_no_line(self):
        self._seed_line()
        self._fha()
        self._run()
        self.assertIsNone(self._kin(self.H))

    def test_root_generation_children_shifts_the_number(self):
        self._seed_line()
        self._fha(extra='root_generation: children\n')
        self._run()
        self.assertIn('ancestor no. 17', self._kin(self.GGM))

    def test_home_person_sets_the_number(self):
        # Counted from the home person: Frank's no. 5, not the root
        # person's no. 9.
        self._seed_line()
        self._fha(home='P-bbbbbbbbbb')
        self._run()
        kin = self._kin(self.GGM)
        self.assertNotIn('grandmother', kin)
        self.assertIn('ancestor no. 5', kin)
        self.assertIn('ancestor no. 2', self._kin(self.GF))
        self.assertIsNone(self._kin(self.F))
        self._run(linked=True)
        self.assertIn('ancestor no. 5', self._kin(self.GGM))

    def test_workbench_counts_from_the_home_person_when_root_person_is_missing(self):
        # A mistyped root_person: the number is counted from the home person.
        self._seed_line()
        (self.archive_root / 'fha.yaml').write_text(
            'roots: {}\nroot_person: P-zzzzzzzzzz\nsite:\n  home_person: P-bbbbbbbbbb\n',
            encoding='utf-8')
        self._run(linked=True, workbench=True)
        kin = self._kin(self.GGM)
        self.assertIn('ancestor no. 5', kin)
        self.assertNotIn('grandmother', kin)

    def test_workbench_gives_the_number_and_no_words(self):
        self._seed_line()
        self._fha()
        self._run(linked=True, workbench=True)
        kin = self._kin(self.GGM)
        self.assertIn('ancestor no. 9', kin)
        self.assertNotIn('Your', kin)

    def test_living_hub_hands_off_and_is_never_named(self):
        self._seed_line(hub_living='true')
        self._fha()
        self._run()
        # The number is counted from the nearest ancestor who has died, so
        # it never counts generations from the hidden living hub.
        self.assertIn('ancestor no. 5', self._kin(self.GGM))
        self.assertIn('ancestor no. 2', self._kin(self.GF))
        self._assert_nowhere(b'Hubert')

    def test_a_living_person_on_the_walk_is_passed_through_never_named(self):
        # D16: the tie runs through a living father; his name stays off the site.
        self._seed_line(father_living='true')
        self._fha(home='P-aaaaaaaaaa')
        self._run()
        self.assertIn('ancestor no. 9', self._kin(self.GGM))
        self._assert_nowhere(b'Frank')

    def test_a_by_request_person_on_the_walk_cuts_the_tie(self):
        self._seed_line(father_extra='restricted: by-request')
        self._fha()
        self._run()
        self.assertIsNone(self._kin(self.GF))
        self.assertIsNone(self._kin(self.GGM))
        self._run(linked=True)
        self.assertIn('ancestor no. 9', self._kin(self.GGM))

    def test_restricted_source_tie_is_not_used_but_linked_shows_it(self):
        self._seed_line(gf_ggm_source={'restricted': 1})
        self._fha()
        self._run()
        self.assertIsNone(self._kin(self.GGM))
        self._run(linked=True)
        self.assertIn('ancestor no. 9', self._kin(self.GGM))

    def test_dna_source_tie_is_not_used(self):
        self._seed_line(gf_ggm_source={'source_type': 'dna'})
        self._fha()
        self._run()
        self.assertIsNone(self._kin(self.GGM))

    def test_unaccepted_tie_is_not_used_but_linked_shows_it(self):
        self._seed_line(gf_ggm_status='suggested')
        self._fha()
        self._run()
        self.assertIsNone(self._kin(self.GGM))
        self._run(linked=True)
        self.assertIn('ancestor no. 9', self._kin(self.GGM))

    def test_unrelated_person_has_no_line(self):
        self._seed_line()
        self._seed_person('p-eeeeeeeeee', 'Ellis Elsewhere', surname='Elsewhere')
        self._fha()
        self._run()
        self.assertNotIn('kin-line', self._page('p-eeeeeeeeee'))

    def test_bad_root_generation_warns_once_and_drops_numbers_only(self):
        self._seed_line()
        self._fha(extra='root_generation: child\n')
        res = self._run()
        warned = [m for m in res['messages'] if 'family-tree numbers' in m]
        self.assertEqual(len(warned), 1)
        self.assertNotIn('ancestor no.', self._page(self.GGM))
        self.assertIsNone(self._kin(self.GGM))


class AhnentafelEdgeFilterTests(_Base):
    """build_ahnentafel_map(edge_ok=...): a tie the caller refuses is not
    walked, so a number is never worked out through it."""

    def _chain(self):
        from _lib import build_ahnentafel_map
        self.build = build_ahnentafel_map
        for pid, sex in (('p-aaaaaaaaaa', 'M'), ('p-bbbbbbbbbb', 'M'), ('p-cccccccccc', 'F')):
            self._seed_person(pid, pid, sex=sex)
        self._seed_source('s-1111111111')
        for cid, child, parent in (('c-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                                   ('c-2222222222', 'p-bbbbbbbbbb', 'p-cccccccccc')):
            self._seed_claim(cid, 's-1111111111', 'relationship', 'parent',
                             persons=(child, parent))
            self._seed_rel(child, 'parent', parent, claim_id=cid)
        self.conn.commit()

    def test_allow_everything_matches_the_unfiltered_map(self):
        self._chain()
        self.assertEqual(self.build(self.conn, 'p-aaaaaaaaaa', edge_ok=lambda r: True),
                         self.build(self.conn, 'p-aaaaaaaaaa'))
        self.assertEqual(self.build(self.conn, 'p-aaaaaaaaaa'),
                         {'p-aaaaaaaaaa': 1, 'p-bbbbbbbbbb': 2, 'p-cccccccccc': 5})

    def test_a_refused_tie_drops_that_parent_and_everyone_above(self):
        self._chain()
        got = self.build(self.conn, 'p-aaaaaaaaaa',
                         edge_ok=lambda r: r['claim_id'] != 'c-1111111111')
        self.assertEqual(got, {'p-aaaaaaaaaa': 1})

    def test_refusing_the_father_leaves_an_unsexed_mother_in_her_own_slot(self):
        # The shared site must give her the same number as the folders (3),
        # not the father's number (2) just because his tie is hidden.
        from _lib import build_ahnentafel_map
        self._seed_person('p-aaaaaaaaaa', 'p-aaaaaaaaaa', sex='M')
        self._seed_person('p-bbbbbbbbbb', 'p-bbbbbbbbbb', sex='M')
        self._seed_person('p-cccccccccc', 'p-cccccccccc', sex='U')
        self._seed_person('p-dddddddddd', 'p-dddddddddd', sex='F')
        self._seed_source('s-1111111111')
        for cid, child, parent in (('c-1111111111', 'p-aaaaaaaaaa', 'p-bbbbbbbbbb'),
                                   ('c-2222222222', 'p-aaaaaaaaaa', 'p-cccccccccc'),
                                   ('c-3333333333', 'p-cccccccccc', 'p-dddddddddd')):
            self._seed_claim(cid, 's-1111111111', 'relationship', 'parent',
                             persons=(child, parent))
            self._seed_rel(child, 'parent', parent, claim_id=cid)
        self.conn.commit()
        full = build_ahnentafel_map(self.conn, 'p-aaaaaaaaaa')
        got = build_ahnentafel_map(self.conn, 'p-aaaaaaaaaa',
                                   edge_ok=lambda r: r['claim_id'] != 'c-1111111111')
        self.assertEqual(full['p-cccccccccc'], 3)
        self.assertEqual(got, {'p-aaaaaaaaaa': 1, 'p-cccccccccc': 3, 'p-dddddddddd': 7})

    def test_a_hidden_second_father_does_not_take_the_shown_fathers_number(self):
        # A DNA-only second father must not cost the legal father (and his
        # whole line) their numbers on the shared site.
        from _lib import build_ahnentafel_map
        H, DAN, FRANK, MARY, GRETA = ('p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-ffffffffff',
                                      'p-gggggggggg', 'p-hhhhhhhhhh')
        for pid, sex in ((H, 'M'), (DAN, 'M'), (FRANK, 'M'), (MARY, 'F'), (GRETA, 'F')):
            self._seed_person(pid, pid, sex=sex)
        self._seed_source('s-1111111111')
        for cid, child, parent in (('c-1111111111', H, DAN), ('c-2222222222', H, FRANK),
                                   ('c-3333333333', H, MARY), ('c-4444444444', FRANK, GRETA)):
            self._seed_claim(cid, 's-1111111111', 'relationship', 'parent',
                             persons=(child, parent))
            self._seed_rel(child, 'parent', parent, claim_id=cid)
        self.conn.commit()
        got = build_ahnentafel_map(self.conn, H,
                                   edge_ok=lambda r: r['claim_id'] != 'c-1111111111')
        self.assertEqual(got, {H: 1, FRANK: 2, MARY: 3, GRETA: 5})

    def test_a_hidden_second_father_does_not_push_the_shown_father_to_a_mothers_number(self):
        # No mother recorded: the legal father must still read no. 2, not 3,
        # or the number hints that a hidden father holds no. 2.
        from _lib import build_ahnentafel_map
        H, DAN, FRANK, GRETA = 'p-aaaaaaaaaa', 'p-bbbbbbbbbb', 'p-ffffffffff', 'p-hhhhhhhhhh'
        for pid, sex in ((H, 'M'), (DAN, 'M'), (FRANK, 'M'), (GRETA, 'F')):
            self._seed_person(pid, pid, sex=sex)
        self._seed_source('s-1111111111')
        for cid, child, parent in (('c-1111111111', H, DAN), ('c-2222222222', H, FRANK),
                                   ('c-4444444444', FRANK, GRETA)):
            self._seed_claim(cid, 's-1111111111', 'relationship', 'parent',
                             persons=(child, parent))
            self._seed_rel(child, 'parent', parent, claim_id=cid)
        self.conn.commit()
        got = build_ahnentafel_map(self.conn, H,
                                   edge_ok=lambda r: r['claim_id'] != 'c-1111111111')
        self.assertEqual(got, {H: 1, FRANK: 2, GRETA: 5})

    def test_one_allowed_claim_keeps_the_parent(self):
        self._chain()
        self._seed_claim('c-9999999999', 's-1111111111', 'relationship', 'parent',
                         persons=('p-aaaaaaaaaa', 'p-bbbbbbbbbb'))
        self._seed_rel('p-aaaaaaaaaa', 'parent', 'p-bbbbbbbbbb', claim_id='c-9999999999')
        self.conn.commit()
        got = self.build(self.conn, 'p-aaaaaaaaaa',
                         edge_ok=lambda r: r['claim_id'] == 'c-9999999999')
        self.assertEqual(got['p-bbbbbbbbbb'], 2)


if __name__ == '__main__':
    unittest.main()


class PersonPageHeadTests(_Base):
    """The top of a person's page (#606): who this was in the first screen.
    A line of years, age and other names under the title; the owner's own
    one-sentence summary; up to three tags; Key facts showing died or
    buried, never both; a drawn picture where no photo is; an invitation when almost
    nothing is known; the page's own menu; and how to cite the page, with a
    date read from the records so two builds print the same page."""

    PID = 'p-aaaaaaaaaa'

    def _seed_life(self, extra=''):
        self._seed_person(self.PID, 'Thomas Hartley', surname='Hartley',
                          frontmatter_extra=extra)
        self._seed_source('s-1111111111', 'Record', people=(self.PID,))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         persons=(self.PID,), reviewed='2026-06-01')
        self._seed_claim('c-2222222222', 's-1111111111', 'death', 'Died', date_edtf='1941',
                         persons=(self.PID,), reviewed='2026-07-15')
        self._seed_claim('c-3333333333', 's-1111111111', 'burial', 'Buried', date_edtf='1941',
                         persons=(self.PID,), reviewed='2026-07-15')

    def test_one_line_of_years_age_and_other_names(self):
        self._seed_life('also_known_as: [T. E. Hartley]')
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        line = re.search(r'<p class="alt-names person-line">(.*?)</p>', html, re.S).group(1)
        self.assertIn('1840 to 1941', line)
        self.assertIn('aged 100 or 101', line)        # year-only dates: both ages
        self.assertIn('also recorded as T. E. Hartley', line)

    def test_age_counts_the_birthday(self):
        # Born on the last day of 1840, died on the first day of 1941: 100,
        # not 101, because the records give the day.
        self._seed_person(self.PID, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Record', people=(self.PID,))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1840-12-31',
                         persons=(self.PID,))
        self._seed_claim('c-2222222222', 's-1111111111', 'death', 'Died', date_edtf='1941-01-01',
                         persons=(self.PID,))
        self._run()
        line = re.search(r'<p class="alt-names person-line">(.*?)</p>',
                         self._read(f'persons/{self.PID}.html'), re.S).group(1)
        self.assertIn('aged 100', line)
        self.assertNotIn('101', line.split('aged', 1)[1])

    def test_the_owners_summary_and_every_tag(self):
        self._seed_life('summary: Railroad bookkeeper in Fairview.\n'
                        'tags: [railroad, veteran, lodge, Railroad]')
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        self.assertIn('<p class="person-summary">Railroad bookkeeper in Fairview.</p>', html)
        # Every tag shows on every build, each once, opening its page
        # (SPEC §9, plan H).
        self.assertEqual(html.count('class="tag-pill"'), 3)
        self.assertIn('<a href="../tags/lodge.html">lodge</a>', html)
        self._run(linked=True)
        html = self._read(f'persons/{self.PID}.html')
        self.assertEqual(html.count('class="tag-pill"'), 3)

    def test_died_or_buried_never_both(self):
        self._seed_life()
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        self.assertIn('Died</dt>', html)
        self.assertNotIn('Buried</dt>', html)

    def test_buried_shows_when_no_death_is_known(self):
        self._seed_person(self.PID, 'Thomas Hartley', surname='Hartley')
        self._seed_source('s-1111111111', 'Record', people=(self.PID,))
        self._seed_claim('c-3333333333', 's-1111111111', 'burial', 'Buried', date_edtf='1941',
                         persons=(self.PID,))
        self._run()
        self.assertIn('Buried</dt>', self._read(f'persons/{self.PID}.html'))

    def test_a_page_with_almost_nothing_shows_what_there_is_and_no_filler(self):
        self._seed_person(self.PID, 'Calvin Hartley', surname='Hartley')
        for linked in (False, True):
            self._run(linked=linked)
            html = self._read(f'persons/{self.PID}.html')
            self.assertNotIn('Almost nothing is recorded', html)
            self.assertNotIn('thin-invite', html)
            self.assertNotIn('Life at a glance', html)
            self.assertIn('Calvin Hartley', html)
            self.assertIn('class="person-portrait portrait-placeholder"', html)

    def test_a_page_with_a_life_has_the_life_sections(self):
        self._seed_life()
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        self.assertNotIn('Almost nothing is recorded', html)
        self.assertIn('Life at a glance', html)

    def test_cite_line_dates_from_the_records(self):
        self._seed_life()
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        cite = re.search(r'<p class="cite-page">(.*?)</p>', html, re.S).group(1)
        self.assertIn('"Thomas Hartley (1840 to 1941)."', cite)
        self.assertIn('Facts last checked 15 July 2026.', cite)

    def test_the_page_menu_lists_only_sections_on_the_page(self):
        self._seed_person(self.PID, 'Thomas Hartley', surname='Hartley',
                          body='# Thomas Hartley\n\n## Biography\nHe kept the books.\n\n'
                               '## Research Notes\nCheck the lodge roster.\n')
        self._seed_source('s-1111111111', 'Record', people=(self.PID,))
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         persons=(self.PID,))
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        menu = re.search(r'<nav class="page-menu"[^>]*>(.*?)</nav>', html, re.S)
        self.assertIsNotNone(menu)
        anchors = re.findall(r'href="#([\w-]+)"', menu.group(1))
        self.assertIn('life-story', anchors)
        self.assertNotIn('stories', anchors)                 # no stories written
        for anchor in anchors:
            with self.subTest(anchor):
                self.assertIn(f'id="{anchor}"', html)

    def test_a_short_page_has_no_menu(self):
        self._seed_life()
        self._run()
        self.assertNotIn('class="page-menu"', self._read(f'persons/{self.PID}.html'))

    def test_a_living_persons_summary_never_ships(self):
        self._seed_person(self.PID, 'Alex Hartley', surname='Hartley', living='true',
                          frontmatter_extra='summary: Lives in Topeka with two dogs.')
        self._run()
        shipped = ''.join(p.read_text(encoding='utf-8', errors='ignore')
                          for p in self.out_dir.rglob('*') if p.is_file()
                          and p.suffix in ('.html', '.js', '.json'))
        self.assertNotIn('Topeka', shipped)


class PersonPageHeadAuditTests(_Base):
    """Review fixes on the head of the person page (#606)."""

    PID = 'p-aaaaaaaaaa'
    KID = 'p-bbbbbbbbbb'

    def test_a_living_relative_linked_in_the_summary_is_not_named(self):
        # "father of [[Nell]]" in Grandpa's summary must not put his living
        # daughter's name or record code on the shared site.
        self._seed_person(self.PID, 'Ezra Quill', surname='Quill',
                          frontmatter_extra=f'summary: Farmer and father of [[{self.KID}|Nell Quill]].')
        self._seed_person(self.KID, 'Nell Quill', surname='Quill', living='true', sex='F')
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        summary = re.search(r'<p class="person-summary">(.*?)</p>', html, re.S).group(1)
        self.assertNotIn('Nell', summary)
        self.assertNotIn(self.KID, summary)
        self.assertNotIn('[[', summary)
        self.assertIn('Living Person', summary)

    def test_a_source_cited_only_in_the_summary_is_in_the_sources_list(self):
        self._seed_person(self.PID, 'Ezra Quill', surname='Quill',
                          frontmatter_extra='summary: Railroad worker [[s-2222222222]].')
        self._seed_source('s-2222222222', 'Railroad pay ledger')
        self._run()
        html = self._read(f'persons/{self.PID}.html')
        summary = re.search(r'<p class="person-summary">(.*?)</p>', html, re.S).group(1)
        num = re.search(r'<sup class="fn-ref"><a href="[^"]*"[^>]*>(\d+)<', summary).group(1)
        self.assertRegex(html, f'<li class="rrow[^"]*" id="fn-{num}"')
        self.assertIn('Railroad pay ledger', html.split('id="records"', 1)[1])

    def test_last_checked_never_comes_from_a_hidden_record(self):
        self._seed_person(self.PID, 'Ezra Quill', surname='Quill')
        self._seed_source('s-1111111111', 'Census', people=(self.PID,))
        self._seed_source('s-2222222222', 'Asylum record', people=(self.PID,), restricted=1)
        self._seed_claim('c-1111111111', 's-1111111111', 'birth', 'Born', date_edtf='1840',
                         persons=(self.PID,), reviewed='2026-01-05')
        self._seed_claim('c-2222222222', 's-2222222222', 'residence', 'Admitted', date_edtf='1890',
                         persons=(self.PID,), reviewed='2026-11-30')
        self._run()
        cite = re.search(r'<p class="cite-page">(.*?)</p>',
                         self._read(f'persons/{self.PID}.html'), re.S).group(1)
        self.assertIn('5 January 2026', cite)
        self.assertNotIn('30 November 2026', cite)

    def test_an_unsourced_death_estimate_never_hides_a_proved_burial(self):
        self._seed_person(self.PID, 'Ezra Quill', surname='Quill', frontmatter_extra='death: 1901~')
        self._seed_source('s-1111111111', 'Cemetery record', people=(self.PID,))
        self._seed_claim('c-3333333333', 's-1111111111', 'burial', 'Buried', date_edtf='1901-05-02',
                         persons=(self.PID,))
        self._run(linked=True, workbench=True)
        self.assertIn('Buried</dt>', self._read(f'persons/{self.PID}.html'))

    def test_a_yes_or_no_summary_is_not_shown_as_true_or_false(self):
        self._seed_person(self.PID, 'Ezra Quill', surname='Quill', frontmatter_extra='summary: No')
        self._run()
        self.assertNotIn('class="person-summary"', self._read(f'persons/{self.PID}.html'))

    def test_the_invitation_uses_a_plain_name(self):
        self.assertEqual(site._invite_name('"Peggy" Quill'), 'Peggy')
        self.assertEqual(site._invite_name('Unknown Quill'), 'Unknown Quill')
        self.assertEqual(site._invite_name('Ezra Quill'), 'Ezra')
