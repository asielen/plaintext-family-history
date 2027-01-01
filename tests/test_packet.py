"""
test_packet.py - fha packet: the gather/copy/redact/zip contract.

Fixtures only (AGENTS_TOOLING §5): every test builds a synthetic
`.cache/index.sqlite` (and `.cache/photos.sqlite` where photos are involved)
from index.py's and photoindex.py's own DDL inside a temp tree.

One thread runs through the photo tests and is worth stating once: a packet
ships **logical photos**, not scans. Group expansion puts the back and the crop
of a matched front in the bundle, so every README caution about a photo is a
statement about the group and is counted over the files actually copied - a
name-match whose matched variant has gone off disk still warns while a sibling
travels, and a group that put nothing in the bundle warns about nothing
(PR #42 round 2).
"""

import os
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

import packet
from index import _DDL as INDEX_DDL
from photoindex import _DDL as PHOTOS_DDL
from _lib import (
    LEGACY_RESEARCH_NOTES_FENCE_EXAMPLE,
    index_manifest_path, path_to_alias, photoindex_manifest_path,
    photoindex_record_manifest, record_path_manifest, render_person_body_scaffold,
    write_path_manifest,
)


def _make_index(archive_root: Path) -> sqlite3.Connection:
    cache = archive_root / '.cache'
    cache.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache / 'index.sqlite'))
    conn.executescript(INDEX_DDL)
    conn.row_factory = sqlite3.Row
    return conn


def _make_photos_db(archive_root: Path) -> sqlite3.Connection:
    cache = archive_root / '.cache'
    cache.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(cache / 'photos.sqlite'))
    conn.executescript(PHOTOS_DDL)
    conn.row_factory = sqlite3.Row
    return conn


def _insert_claim(conn, cid, source_id, ctype, value, *, date_edtf=None,
                  place_text=None, status='accepted', persons=(),
                  confidence=None, reviewed=None):
    conn.execute(
        '''INSERT INTO claims(id, source_id, type, date_edtf, place_text, value, status,
                              confidence, reviewed)
           VALUES (?,?,?,?,?,?,?,?,?)''',
        (cid, source_id, ctype, date_edtf, place_text, value, status, confidence, reviewed),
    )
    for pos, pid in enumerate(persons):
        conn.execute(
            'INSERT INTO claim_persons(claim_id, person_id, position) VALUES (?,?,?)',
            (cid, pid, pos),
        )


class PacketTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.archive_root = Path(self._tmp.name)
        # The resolve_root_arg chokepoint refuses a --root that carries no
        # fha.yaml (round-2 finding 10), so the CLI-path test needs the
        # fixture to look like a real archive, not just a dir with a .cache.
        (self.archive_root / 'fha.yaml').write_text('roots: {}\n', encoding='utf-8')
        self.conn = _make_index(self.archive_root)
        self.out_dir = self.archive_root / 'out'

    def tearDown(self) -> None:
        self.conn.close()
        self._tmp.cleanup()

    def _commit_fresh(self) -> None:
        self.conn.commit()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'index.sqlite', (future, future))
        # #48: this synthetic index.sqlite is hand-built via raw DDL/INSERTs,
        # bypassing build_index/upsert_source - the only two places that
        # write the #48 path manifest - so without this, open_index_db's
        # additive manifest check finds no manifest at all and (correctly,
        # per the bootstrapping rule) reads every real file _seed_person/
        # _seed_source already wrote as newly "added", i.e. stale. Called
        # here, after every seed call in a test has run (every test that
        # wants a fresh index calls this last), so the manifest always
        # matches whatever real files that test actually created.
        write_path_manifest(
            index_manifest_path(self.archive_root), record_path_manifest(self.archive_root))

    def _commit_photos_fresh(self, pconn) -> None:
        """The photos.sqlite counterpart to `_commit_fresh` - same #48 reason:
        a synthetic photos.sqlite, hand-built and committed after
        `_seed_person`/`_seed_source` (and sometimes a real photo file
        written straight to `photos/` before this call) already put real
        files on disk, needs a matching `.cache/photos_manifest.json` or
        `photoindex_status`'s additive manifest check reads those real files
        as newly "added" (no manifest = bootstrap-stale) and reports
        `no-photoindex` regardless of what the synthetic photo rows say.
        Covers both halves `photoindex_status` checks: the photos-root walk
        (only the real files a test actually wrote under `photos/`, if any -
        the synthetic rows above reference paths that mostly do not exist on
        disk and must not be manifested as if they did) and
        `photoindex_record_manifest` (people/sources-photos).
        """
        pconn.commit()
        photos_dir = self.archive_root / 'photos'
        manifest = {
            path_to_alias(p, 'photos', {}, self.archive_root): p.stat().st_mtime
            for p in (photos_dir.rglob('*') if photos_dir.is_dir() else []) if p.is_file()
        }
        manifest.update(photoindex_record_manifest(self.archive_root))
        write_path_manifest(photoindex_manifest_path(self.archive_root), manifest)

    def _seed_person(self, pid='p-aaaaaaaaaa', name='Test Person', living='false',
                     tier='curated', surname='Person', status='active', merged_into=None):
        profile_path = self.archive_root / 'people' / f'{surname.lower()}__test_{pid}.md'
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        profile_path.write_text(f'---\nid: {pid}\nname: {name}\n---\n# {name}\n', encoding='utf-8')
        rel = profile_path.relative_to(self.archive_root).as_posix()
        self.conn.execute(
            'INSERT INTO persons(id, name, surname, living, tier, status, merged_into, path) '
            'VALUES (?,?,?,?,?,?,?,?)',
            (pid, name, surname, living, tier, status, merged_into, rel),
        )
        return profile_path

    def _seed_source(self, sid, title, *, restricted=0, source_type=None, asset_rel=None,
                     create_asset=True, persons=('p-aaaaaaaaaa',), publication_ok=None):
        src_path = self.archive_root / 'sources' / 'other' / f'{sid}.md'
        src_path.parent.mkdir(parents=True, exist_ok=True)
        src_path.write_text(f'---\nid: {sid}\ntitle: {title}\n---\n## Claims\n', encoding='utf-8')
        rel = src_path.relative_to(self.archive_root).as_posix()
        self.conn.execute(
            'INSERT INTO sources(id, title, source_type, restricted, publication_ok, path) '
            'VALUES (?,?,?,?,?,?)',
            (sid, title, source_type, restricted, publication_ok, rel),
        )
        for pid in persons:
            self.conn.execute(
                'INSERT INTO source_people(source_id, person_id) VALUES (?,?)', (sid, pid),
            )
        if asset_rel:
            if create_asset:
                asset_path = self.archive_root / asset_rel
                asset_path.parent.mkdir(parents=True, exist_ok=True)
                asset_path.write_bytes(b'fake-bytes')
            self.conn.execute(
                'INSERT INTO source_files(source_id, path) VALUES (?,?)', (sid, asset_rel),
            )
        return src_path

    def test_not_found(self):
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-zzzzzzzzzz', self.out_dir)
        self.assertEqual(result['status'], 'not-found')

    def test_not_curated_refused(self):
        self._seed_person(tier='stub')
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'not-curated')

    def test_living_subject_refused(self):
        self._seed_person(living='unknown')
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'living-subject')
        self.assertFalse(self.out_dir.exists())

    def test_merged_tombstone_redirects_to_survivor(self):
        self._seed_person(pid='p-bbbbbbbbbb', name='Survivor Person', surname='Survivor')
        self._seed_person(
            pid='p-aaaaaaaaaa', name='Old Record', surname='Old',
            status='merged', merged_into='p-bbbbbbbbbb',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        self.assertTrue(any('merged into' in m for m in result['messages']))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Survivor Person', readme)

    def test_merge_redirect_to_living_survivor_refuses(self):
        self._seed_person(pid='p-bbbbbbbbbb', name='Survivor Person', surname='Survivor', living='true')
        self._seed_person(
            pid='p-aaaaaaaaaa', name='Old Record', surname='Old',
            status='merged', merged_into='p-bbbbbbbbbb',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'living-subject')

    def test_merge_chain_cycle_does_not_hang(self):
        self._seed_person(
            pid='p-aaaaaaaaaa', name='A', surname='A',
            status='merged', merged_into='p-bbbbbbbbbb',
        )
        self._seed_person(
            pid='p-bbbbbbbbbb', name='B', surname='B',
            status='merged', merged_into='p-aaaaaaaaaa',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertTrue(any('cycle detected' in m for m in result['messages']))

    def test_stale_index_refuses_before_export(self):
        profile = self._seed_person()
        self._seed_source('s-1111111111', 'Source One')
        self._commit_fresh()
        future = time.time() + 10
        os.utime(profile, (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'no-index')
        self.assertFalse(self.out_dir.exists())

    def test_basic_packet_zips_profile_and_sources(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Source One', asset_rel='documents/other/file1.txt')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth', 'born 1900',
                      date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        packet_dir = result['packet_dir']
        self.assertTrue((packet_dir / 'README.txt').exists())
        self.assertTrue((packet_dir / 'timeline.md').exists())
        self.assertTrue(any((packet_dir / 'profile').iterdir()))
        self.assertTrue(any((packet_dir / 'sources').iterdir()))
        self.assertTrue((packet_dir / 'files' / 'file1.txt').exists())

        timeline_text = (packet_dir / 'timeline.md').read_text(encoding='utf-8')
        self.assertIn('born 1900', timeline_text)

        self.assertTrue(result['zip_path'].exists())
        with zipfile.ZipFile(result['zip_path']) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.endswith('README.txt') for n in names))
        self.assertTrue(any(n.endswith('file1.txt') for n in names))

    # ── issue #78: a generational suffix must not reach the packet filename ──
    # as the surname. `_seed_person(surname='')` simulates a person with no
    # indexed surname - the `person['surname'] or person_name.split()[-1]`
    # fallback is exactly where the bug lived (the indexed-surname branch
    # short-circuits before the fallback runs, so it was never broken - the
    # "with an indexed surname" cases below are regression coverage, not
    # guard cases).

    _SUFFIXES = ['Jr', 'Sr', 'II', 'III', 'IV', 'V']

    def _packet_zip_name(self, pid):
        result = packet.run_packet(self.archive_root, pid, self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        return result['zip_path'].name

    def test_suffix_without_indexed_surname_is_not_taken_as_surname(self):
        # GUARD (issue #78 case 2): no indexed surname, the last-token
        # fallback used to name the deliverable `packet_jr_...zip`. A
        # distinct pid per suffix (same archive) keeps each packet's
        # output path from colliding with the last.
        for i, suffix in enumerate(self._SUFFIXES):
            with self.subTest(suffix=suffix):
                pid = f'p-suffix{i:03d}aa'
                self._seed_person(pid=pid, name=f'Roy Eugene Dodson {suffix}', surname='')
                self._commit_fresh()
                zip_name = self._packet_zip_name(pid)
                self.assertTrue(zip_name.startswith('packet_dodson_'), zip_name)

    def test_suffix_with_indexed_surname_unaffected(self):
        # Indexed surname present: `person['surname'] or ...` short-circuits
        # before the fallback, so this was never broken - regression
        # coverage per the issue's own suggested test list.
        for i, suffix in enumerate(self._SUFFIXES):
            with self.subTest(suffix=suffix):
                pid = f'p-suffix{i:03d}bb'
                self._seed_person(pid=pid, name=f'Roy Eugene Dodson {suffix}', surname='Dodson')
                self._commit_fresh()
                zip_name = self._packet_zip_name(pid)
                self.assertTrue(zip_name.startswith('packet_dodson_'), zip_name)

    def test_mononym_unchanged(self):
        self._seed_person(name='Cher', surname='')
        self._commit_fresh()
        zip_name = self._packet_zip_name('p-aaaaaaaaaa')
        self.assertTrue(zip_name.startswith('packet_cher_'), zip_name)

    def test_surname_genuinely_at_the_end_unchanged(self):
        self._seed_person(name='Roy Eugene Dodson', surname='')
        self._commit_fresh()
        zip_name = self._packet_zip_name('p-aaaaaaaaaa')
        self.assertTrue(zip_name.startswith('packet_dodson_'), zip_name)

    def test_a_person_with_no_name_left_to_split_still_gets_a_packet(self):
        # GUARD: the suffix-stripping fallback has to be able to REACH the
        # `or 'person'` default below it. A record whose `name:` is
        # whitespace, filed under a stem with no `{surname}__` slot for the
        # indexer to read, leaves both the indexed surname and the name
        # tokens empty - and the fallback raised IndexError on the way
        # past, so the packet came out as "something went wrong" instead
        # of a deliverable named for nobody in particular.
        self._seed_person(name='   ', surname='')
        self._commit_fresh()
        zip_name = self._packet_zip_name('p-aaaaaaaaaa')
        self.assertTrue(zip_name.startswith('packet_person_'), zip_name)

    def test_a_placeholder_surname_never_names_the_deliverable(self):
        # GUARD: `unknown__unknown_P-….md` indexes with the title-cased
        # surname "Unknown", and that slug outlives the placeholder - a
        # human types a real name into the record and `fha lint --fix-ids`
        # has not renamed the file yet. Roy Dodson's packet came out as
        # `packet_unknown_….zip`; a packet filename is a naming surface,
        # so it asks `_lib.is_placeholder_name` like every other one.
        self._seed_person(name='Roy Dodson', surname='Unknown')
        self._commit_fresh()
        zip_name = self._packet_zip_name('p-aaaaaaaaaa')
        self.assertTrue(zip_name.startswith('packet_dodson_'), zip_name)

    def test_a_placeholder_on_both_sides_falls_through_to_the_default(self):
        # ... and with nothing but placeholders, the `or 'person'` default
        # is still what answers - never `packet_none_….zip`.
        self._seed_person(name='None', surname='unknown')
        self._commit_fresh()
        zip_name = self._packet_zip_name('p-aaaaaaaaaa')
        self.assertTrue(zip_name.startswith('packet_person_'), zip_name)

    def test_timeline_tags_parked_and_low_confidence_claims(self):
        # Owner decision 2026-07-22: a packet is family research material, so
        # parked claims (suggested + reviewed:) stay in its timeline - tagged, same words as
        # fha views timeline - and an accepted-low claim carries its flag.
        self._seed_person()
        self._seed_source('s-1111111111', 'Source One', asset_rel='documents/other/file1.txt')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth', 'born 1900',
                      date_edtf='1900', persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-bbbbbbbbbb', 's-1111111111', 'residence', 'maybe Topeka',
                      date_edtf='1905', status='suggested', reviewed='2026-03-01',
                      persons=['p-aaaaaaaaaa'])
        _insert_claim(self.conn, 'c-cccccccccc', 's-1111111111', 'occupation', 'maybe a miller',
                      date_edtf='1910', confidence='low', persons=['p-aaaaaaaaaa'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        text = (result['packet_dir'] / 'timeline.md').read_text(encoding='utf-8')
        self.assertIn('maybe Topeka', text)
        self.assertIn('[unconfirmed - parked 2026-03-01]', text)
        self.assertIn('maybe a miller', text)
        self.assertIn('[low confidence]', text)
        for line in text.splitlines():
            if 'born 1900' in line:
                self.assertNotIn('[unconfirmed', line)
                self.assertNotIn('[low confidence]', line)

    def test_missing_source_asset_reported_in_readme_and_messages(self):
        self._seed_person()
        self._seed_source(
            's-1111111111', 'Source One',
            asset_rel='documents/other/missing.txt', create_asset=False,
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(any('missing on disk' in m for m in result['messages']))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Missing files', readme)
        self.assertIn('documents/other/missing.txt', readme)

    def test_existing_output_refused_without_overwrite(self):
        self._seed_person()
        self._commit_fresh()
        first = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        sentinel = first['packet_dir'] / 'sentinel.txt'
        sentinel.write_text('keep', encoding='utf-8')

        second = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(second['status'], 'output-exists')
        self.assertTrue(sentinel.exists())

    def test_overwrite_replaces_existing_output(self):
        self._seed_person()
        self._commit_fresh()
        first = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        sentinel = first['packet_dir'] / 'sentinel.txt'
        sentinel.write_text('remove', encoding='utf-8')

        second = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, overwrite=True,
        )
        self.assertEqual(second['status'], 'ok')
        self.assertFalse(sentinel.exists())

    def test_dry_run_writes_nothing(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Source One', asset_rel='documents/other/file1.txt')
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, dry_run=True,
        )
        self.assertEqual(result['status'], 'dry-run')
        self.assertFalse(self.out_dir.exists())

    def test_cmd_packet_external_out_prints_absolute_path(self):
        self._seed_person()
        self._commit_fresh()
        external_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(external_tmp.cleanup)
        external = Path(external_tmp.name) / 'packet-out'
        args = Namespace(
            root=str(self.archive_root), spec_root=None, person_id='p-aaaaaaaaaa',
            out=str(external), include_research=False, include_restricted=False,
            include_dna=False, no_photos=True, dry_run=False, overwrite=False,
        )
        stdout = StringIO()
        stderr = StringIO()

        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = packet._cmd_packet(args)

        self.assertEqual(code, 0)
        self.assertIn(str(external), stdout.getvalue())

    def test_the_readme_names_a_source_by_the_title_written_for_relatives(self):
        # SPEC §14: a packet shows `display_title:` wherever it shows the
        # source's title; the record's own file keeps its filing title.
        self._seed_person()
        self._seed_source('s-1111111111', 'Potentially T.E. reciting poetry (check)')
        self.conn.execute(
            "UPDATE sources SET display_title = 'Recites at the church social, March 1879' "
            "WHERE id = 's-1111111111'")
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('[S-1111111111] Recites at the church social, March 1879', readme.replace('s-1111111111', 'S-1111111111'))
        self.assertNotIn('Potentially', readme)

    def test_restricted_source_excluded_by_default(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1)
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Excluded sources', readme)
        self.assertIn('s-1111111111', readme)
        self.assertNotIn('Included sources', readme)
        self.assertFalse((result['packet_dir'] / 'sources').exists())

    def test_restricted_source_included_with_flag(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1)
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_restricted=True,
        )
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)
        self.assertTrue(any((result['packet_dir'] / 'sources').iterdir()))

    def test_not_for_publication_source_excluded_by_default(self):
        # SPEC A.6: `rights.publication_ok: false` keeps a source out of every
        # export exactly as `restricted` does - a cousin's packet must not
        # carry a scan the archive was told it may not share.
        self._seed_person()
        self._seed_source('s-1111111111', 'Studio Portrait', publication_ok=0,
                          asset_rel='documents/other/portrait_s-1111111111.jpg')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Excluded sources', readme)
        self.assertIn('s-1111111111', readme)
        self.assertIn('(not cleared for sharing)', readme)
        self.assertNotIn('Studio Portrait', readme)
        self.assertNotIn('Included sources', readme)
        self.assertFalse((result['packet_dir'] / 'sources').exists())

    def test_not_for_publication_source_opens_like_restricted(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Studio Portrait', publication_ok=0)
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_restricted=True,
        )
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)

    def test_publication_ok_true_is_shared(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Studio Portrait', publication_ok=1)
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)

    def test_ephemera_source_with_only_a_claim_link_still_gathered(self):
        # SPEC #14 (round-3 Codex finding, PR #191 follow-up): an ephemera
        # source is invisible on person-scoped surfaces "as long as its
        # `## Claims` block also stays person-free too" - the promise is
        # NOT unconditional on an empty frontmatter `people:` alone.
        # `_source_ids_for_person` selects a source through claim_persons
        # (any claim's own `persons:`) UNION source_people (the frontmatter
        # `people:` list), so a source with no source_people row at all -
        # empty `people:`, the ephemera shape - but one claim naming the
        # person is still gathered into their packet. This documents the
        # actual mechanism (not a bug): only a `people:`-empty AND
        # claims-empty ephemera source - the ordinary, expected case - stays
        # truly unreachable from a person's packet.
        self._seed_person()
        self._seed_source('s-1111111111', 'Old Clipping', source_type='ephemera', persons=())
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'note',
                      'Mentions the family in passing', status='accepted',
                      persons=['p-aaaaaaaaaa'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)
        self.assertTrue(any((result['packet_dir'] / 'sources').iterdir()))

    def test_dna_source_excluded_even_with_include_restricted(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'DNA Source', restricted=1, source_type='dna')
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_restricted=True,
        )
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Excluded sources', readme)
        self.assertIn('(DNA)', readme)

    def test_dna_source_excluded_with_include_dna_alone(self):
        # SPEC §21: DNA opens only when --include-dna is passed as well as
        # --include-restricted, so a cousin's packet never carries a DNA
        # result because one flag was typed.
        self._seed_person()
        self._seed_source('s-1111111111', 'DNA Source', restricted=1, source_type='dna')
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_dna=True,
        )
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('(DNA)', readme)
        self.assertNotIn('Included sources', readme)

    def test_dna_source_included_with_both_flags(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'DNA Source', restricted=1, source_type='dna')
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_restricted=True, include_dna=True,
        )
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)

    def test_living_other_person_named_in_caution(self):
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Living Person', living='true', surname='Other')
        self._seed_source('s-1111111111', 'Joint Source')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence', 'lived together',
                      persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        self.assertIn('Living Person', readme)

    def test_living_unknown_other_person_named_in_caution(self):
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Unknown Living Person', living='unknown', surname='Other')
        self._seed_source('s-1111111111', 'Joint Source')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence', 'lived together',
                      persons=['p-aaaaaaaaaa', 'p-bbbbbbbbbb'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        self.assertIn('Unknown Living Person', readme)

    def test_merged_duplicate_of_a_living_person_named_in_caution(self):
        # The source names a duplicate record that was merged into a living
        # person; the tombstone still says living: false. The README must
        # still warn that a living person is in the packet (#237).
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Still Living', living='true', surname='Other')
        self._seed_person(pid='p-cccccccccc', name='Old Duplicate', living='false', surname='Dup')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-bbbbbbbbbb' "
                          "WHERE id = 'p-cccccccccc'")
        self._seed_source('s-1111111111', 'Joint Source')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence', 'lived together',
                      persons=['p-aaaaaaaaaa', 'p-cccccccccc'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        # Named as the survivor: the duplicate's own name may be a former
        # name the survivor marked restricted (#237 audit).
        self.assertIn('Still Living [p-bbbbbbbbbb]', readme)
        self.assertNotIn('Old Duplicate', readme)

    def _seed_merged_living(self):
        self._seed_person(pid='p-bbbbbbbbbb', name='Still Living', living='true', surname='Other')
        self._seed_person(pid='p-cccccccccc', name='Old Duplicate', living='false', surname='Dup')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-bbbbbbbbbb' "
                          "WHERE id = 'p-cccccccccc'")

    def test_merged_duplicate_named_only_in_prose_gets_caution_as_survivor(self):
        profile_path = self._seed_person()
        self._seed_merged_living()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\nRaised alongside [P-cccccccccc].\n',
            encoding='utf-8',
        )
        self.conn.execute(
            "INSERT INTO citations(token, kind, path, line) VALUES ('p-cccccccccc', 'P', ?, 4)",
            (profile_path.relative_to(self.archive_root).as_posix(),),
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Still Living [p-bbbbbbbbbb]', readme)
        self.assertNotIn('Old Duplicate', readme)

    def test_duplicate_merged_into_the_subject_is_not_another_person(self):
        # A stub (living: unknown) folded into the packet's own subject is the
        # subject; the caution must not list the subject as "another" person,
        # and its `unknown` does not hold the subject back: the subject's own
        # explicit `living: false` wins (#304 round 5, owner's rule).
        self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Stub Of Subject', living='unknown',
                          surname='Stub')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-aaaaaaaaaa' "
                          "WHERE id = 'p-cccccccccc'")
        self._seed_source('s-1111111111', 'Joint Source')
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'residence', 'lived there',
                      persons=['p-cccccccccc'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('CAUTION: this packet', readme)

    def test_living_duplicate_merged_into_the_subject_holds_the_packet(self):
        # #304: a record merged into the subject that says, explicitly,
        # `living: true` hands him its claims, so the packet treats him as
        # living - and the refusal names the merged file whose line to change.
        self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Stub Of Subject', living='true',
                          surname='Stub')
        self.conn.execute("UPDATE persons SET status = 'merged', merged_into = 'p-aaaaaaaaaa' "
                          "WHERE id = 'p-cccccccccc'")
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'living-subject')
        self.assertIn('p-cccccccccc', ' '.join(result['messages']))

    def test_excluded_source_claims_omitted_from_timeline(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Restricted Source', restricted=1)
        _insert_claim(self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'birth', 'secret fact',
                      date_edtf='1900', persons=['p-aaaaaaaaaa'])
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        timeline_text = (result['packet_dir'] / 'timeline.md').read_text(encoding='utf-8')
        self.assertNotIn('secret fact', timeline_text)

    def test_no_photos_flag_skips_photoindex_requirement(self):
        self._seed_person()
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse((result['packet_dir'] / 'photos').exists())

    def test_missing_photoindex_refuses_unless_no_photos(self):
        self._seed_person()
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'no-photoindex')

    def test_photo_group_expansion_pulls_in_back_variant(self):
        self._seed_person()
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        front = photos_dir / 'portrait.jpg'
        back = photos_dir / 'portrait-back.jpg'
        front.write_bytes(b'front')
        back.write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/portrait.jpg', 'g1')")
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/portrait-back.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/portrait.jpg', 'p-aaaaaaaaaa', 'pid-keyword')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        photos_out = result['packet_dir'] / 'photos'
        self.assertTrue((photos_out / 'portrait.jpg').exists())
        self.assertTrue((photos_out / 'portrait-back.jpg').exists())

    def test_copy_failure_on_existing_asset_reported_not_raised(self):
        self._seed_person()
        self._seed_source('s-1111111111', 'Source One', asset_rel='documents/other/file1.txt')
        self._commit_fresh()

        real_copy2 = packet.shutil.copy2

        def flaky_copy2(src, dst):
            if Path(src).name == 'file1.txt':
                raise PermissionError('file1.txt is locked')
            return real_copy2(src, dst)

        with unittest.mock.patch.object(packet.shutil, 'copy2', side_effect=flaky_copy2):
            result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        self.assertTrue(any('could not copy' in m for m in result['messages']))
        self.assertFalse((result['packet_dir'] / 'files' / 'file1.txt').exists())

    def test_structural_write_failure_is_reported_not_raised(self):
        self._seed_person()
        self._commit_fresh()

        with unittest.mock.patch.object(packet, '_zip_directory', side_effect=OSError('disk full')):
            result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'write-failed')
        self.assertTrue(any('disk full' in m for m in result['messages']))
        self.assertFalse(any(self.out_dir.glob('packet_*')))

    def test_missing_photo_reported_in_readme_and_messages(self):
        self._seed_person()
        self._commit_fresh()

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/ghost.jpg', 'p-aaaaaaaaaa', 'pid-keyword')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(any('photo missing on disk' in m for m in result['messages']))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Missing files', readme)
        self.assertIn('ghost.jpg', readme)

    def test_reconcile_missing_photo_is_skipped_and_explained(self):
        # `fha photoindex reconcile` keeps a vanished photo as the synthetic
        # key 'MISSING:photos/…' so its caption survives. A packet copies real
        # bytes, so the live back scan ships, the vanished front does not, and
        # the README says so under its real path (no MISSING: jargon, and no
        # 'photos/1' style half-key).
        self._seed_person()
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        (photos_dir / 'portrait-back.jpg').write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photos(path, group_id) VALUES ('MISSING:photos/portrait.jpg', 'g1')"
        )
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/portrait-back.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('MISSING:photos/portrait.jpg', 'p-aaaaaaaaaa', 'pid-keyword')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')

        photos_out = result['packet_dir'] / 'photos'
        self.assertTrue((photos_out / 'portrait-back.jpg').exists())
        self.assertFalse(any(p.name.startswith('MISSING') for p in photos_out.iterdir()))

        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('photo not on disk, so not copied: photos/portrait.jpg', readme)
        self.assertNotIn('MISSING:', readme)
        self.assertTrue(any(
            'fha photoindex reconcile' in m and 'photos/portrait.jpg' in m
            for m in result['messages']
        ))

    def test_missing_photo_row_not_counted_as_unverified(self):
        # The README's "matched by name only" count describes files the
        # recipient can actually open in photos/, so a name-matched photo whose
        # whole group is off disk - nothing of it copied - must not inflate it.
        self._seed_person()
        self._commit_fresh()

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photos(path, group_id) VALUES ('MISSING:photos/guess.jpg', 'g1')"
        )
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('MISSING:photos/guess.jpg', 'p-aaaaaaaaaa', 'name-match')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('matched by name only', readme)
        self.assertIn('photo not on disk, so not copied: photos/guess.jpg', readme)

    def test_name_match_caution_survives_when_only_matched_variant_is_missing(self):
        # The name match is a fact about the physical photo, not about one scan
        # of it: the vanished front is what carried the unverified match, but
        # the live back of the same group is what ships - so the recipient must
        # still be told the photo in photos/ was picked by name alone.
        self._seed_person()
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        (photos_dir / 'guess-back.jpg').write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photos(path, group_id) VALUES ('MISSING:photos/guess.jpg', 'g1')"
        )
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/guess-back.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('MISSING:photos/guess.jpg', 'p-aaaaaaaaaa', 'name-match')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue((result['packet_dir'] / 'photos' / 'guess-back.jpg').exists())
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('1 photo(s) in photos/ are matched by name only', readme)

    def test_verified_tag_anywhere_in_group_lifts_the_name_match_caution(self):
        # A group the person is tagged into by P-id keyword is verified as a
        # whole, so a weaker name-match row left on a sibling variant must not
        # make the packet call the copied photos unverified.
        self._seed_person()
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        (photos_dir / 'sure-front.jpg').write_bytes(b'front')
        (photos_dir / 'sure-back.jpg').write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/sure-front.jpg', 'g1')")
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/sure-back.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/sure-front.jpg', 'p-aaaaaaaaaa', 'pid-keyword'), "
            "('photos/sure-back.jpg', 'p-aaaaaaaaaa', 'name-match')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('matched by name only', readme)

    def test_living_person_tagged_only_on_missing_variant_still_cautioned(self):
        # The vanished front scan keeps its tags through reconcile, and the
        # live back scan of the same physical photo does ship - so the caution
        # about a living person must not disappear with the file.
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Living Cousin', living='unknown',
                          surname='Cousin')
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        (photos_dir / 'group-back.jpg').write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photos(path, group_id) VALUES ('MISSING:photos/group.jpg', 'g1')"
        )
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/group-back.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/group-back.jpg', 'p-aaaaaaaaaa', 'pid-keyword'), "
            "('MISSING:photos/group.jpg', 'p-bbbbbbbbbb', 'pid-keyword')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        self.assertIn('Living Cousin', readme)

    def test_living_person_from_a_wholly_missing_group_is_not_cautioned(self):
        # The mirror of the test above: when every variant of that photo is off
        # disk, nothing of it reaches the bundle - so naming the living person
        # in the README would put a name in the packet that the packet does not
        # otherwise contain.
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Living Cousin', living='unknown',
                          surname='Cousin')
        self._commit_fresh()

        pconn = _make_photos_db(self.archive_root)
        pconn.execute(
            "INSERT INTO photos(path, group_id) VALUES ('MISSING:photos/gone.jpg', 'g1')"
        )
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('MISSING:photos/gone.jpg', 'p-aaaaaaaaaa', 'pid-keyword'), "
            "('MISSING:photos/gone.jpg', 'p-bbbbbbbbbb', 'pid-keyword')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Living Cousin', readme)
        self.assertIn('photo not on disk, so not copied: photos/gone.jpg', readme)

    def test_missing_profile_file_is_refused_on_the_privacy_arm(self):
        """A profile that is not on disk is refused as unreadable, not as a
        missing file.

        This case used to land on `write-failed`, several hundred lines later,
        because the profile copy checks `exists()`. That was an accident of
        ordering, not a safeguard: the subject's `restricted:` marker had
        already been read as "no marker" and the export had already been
        allowed. The refusal now happens at the privacy gate that owns the
        question, before any output directory is created, so it holds however
        the rest of the build is reordered.
        """
        profile_path = self._seed_person()
        profile_path.unlink()
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'restricted-subject')
        self.assertTrue(any('left out of exports' in m for m in result['messages']))
        self.assertFalse(self.out_dir.exists())

    def test_living_person_named_only_in_prose_gets_caution(self):
        profile_path = self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Prose Only Living', living='true', surname='Other')
        # No claim_persons/source_people row for p-bbbbbbbbbb - only a bare
        # [P-id] token in the copied profile prose.
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\nRaised alongside [P-bbbbbbbbbb].\n',
            encoding='utf-8',
        )
        self.conn.execute(
            "INSERT INTO citations(token, kind, path, line) VALUES "
            "('p-bbbbbbbbbb', 'P', ?, 4)",
            (profile_path.relative_to(self.archive_root).as_posix(),),
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        self.assertIn('Prose Only Living', readme)

    def test_out_dir_inside_record_tree_refused(self):
        self._seed_person()
        self._commit_fresh()

        for subdir in ('sources', 'people', 'notes'):
            result = packet.run_packet(
                self.archive_root, 'p-aaaaaaaaaa', self.archive_root / subdir / 'packets',
                no_photos=True,
            )
            self.assertEqual(result['status'], 'bad-output-path')

    def test_include_research_warns_when_no_research_file_exists(self):
        self._seed_person()
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, include_research=True,
        )
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(any('--include-research' in m for m in result['messages']))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('research notes', readme)

    def test_dry_run_with_overwrite_does_not_delete_existing_output(self):
        self._seed_person()
        self._commit_fresh()
        first = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        sentinel = first['packet_dir'] / 'sentinel.txt'
        sentinel.write_text('keep', encoding='utf-8')

        second = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
            no_photos=True, dry_run=True, overwrite=True,
        )
        self.assertEqual(second['status'], 'dry-run')
        self.assertTrue(sentinel.exists())

    def test_out_dir_inside_arbitrary_record_subdir_refused(self):
        # Broadened rule: anything inside the archive whose top-level
        # component isn't literally 'out' is refused, not just the three
        # named record trees - e.g. a custom internal scratch dir.
        self._seed_person()
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.archive_root / 'scratch' / 'packets',
            no_photos=True,
        )
        self.assertEqual(result['status'], 'bad-output-path')

    def test_out_dir_nested_under_out_is_allowed(self):
        self._seed_person()
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.archive_root / 'out' / 'nested',
            no_photos=True,
        )
        self.assertEqual(result['status'], 'ok')

    def test_source_image_expands_to_photo_group_siblings(self):
        self._seed_person()
        self._seed_source(
            's-1111111111', 'Source One', asset_rel='photos/scan-front.jpg',
        )
        self._commit_fresh()

        back = self.archive_root / 'photos' / 'scan-back.jpg'
        back.write_bytes(b'back')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/scan-front.jpg', 'g1')")
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/scan-back.jpg', 'g1')")
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        photos_out = result['packet_dir'] / 'photos'
        self.assertTrue((photos_out / 'scan-front.jpg').exists())
        self.assertTrue((photos_out / 'scan-back.jpg').exists())

    def _seed_photo_with_left_out_relative(self, marker: str) -> None:
        """Thomas (p-aaaaaaaaaa) alone on solo.jpg, and with Wilbur, whose
        record says `restricted: {marker}`, on the front of a group photo
        that has a back scan."""
        self._seed_person()
        wilbur = self._seed_person(pid='p-bbbbbbbbbb', name='Wilbur Quentin Pellow',
                                   surname='Pellow')
        wilbur.write_text('---\nid: p-bbbbbbbbbb\nname: Wilbur Quentin Pellow\n'
                          f'restricted: {marker}\n---\n# Wilbur Quentin Pellow\n',
                          encoding='utf-8')
        self._commit_fresh()
        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        for name in ('group.jpg', 'group-back.jpg', 'solo.jpg'):
            (photos_dir / name).write_bytes(name.encode())
        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/group.jpg', 'g1')")
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/group-back.jpg', 'g1')")
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/solo.jpg', 'g2')")
        for path, ref, via in (('photos/group-back.jpg', 'p-aaaaaaaaaa', 'pid-keyword'),
                               ('photos/group.jpg', 'p-bbbbbbbbbb', 'face-tag'),
                               ('photos/solo.jpg', 'p-aaaaaaaaaa', 'pid-keyword')):
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          (path, ref, via))
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

    def _packet_photos_and_text(self, **flags) -> tuple[set[str], str]:
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   overwrite=True, **flags)
        self.assertEqual(result['status'], 'ok', result['messages'])
        folder = result['packet_dir']
        photos = {p.name for p in (folder / 'photos').glob('*')} if (folder / 'photos').is_dir() else set()
        text = '\n'.join(p.read_text(encoding='utf-8', errors='replace')
                         for p in folder.rglob('*') if p.is_file() and p.suffix in ('.md', '.txt'))
        return photos, text + '\n'.join(result['messages'])

    def test_a_photo_group_tagged_with_a_by_request_relative_is_left_out(self):
        # A by-request relative vanishes from packet content (SPEC §21):
        # the photo carries his face, and its keywords his P-id. The whole
        # group goes, the back scan too, and nothing says why.
        self._seed_photo_with_left_out_relative('by-request')
        for flags in ({}, {'include_restricted': True}):
            photos, text = self._packet_photos_and_text(**flags)
            self.assertEqual(photos, {'solo.jpg'}, flags)
            self.assertNotIn('pellow', text.lower())
            self.assertNotIn('p-bbbbbbbbbb', text.lower())
            self.assertNotIn('group', text.lower())

    def test_a_plainly_restricted_relatives_photo_ships_with_the_flag(self):
        self._seed_photo_with_left_out_relative('true')
        photos, _text = self._packet_photos_and_text()
        self.assertEqual(photos, {'solo.jpg'})
        photos, _text = self._packet_photos_and_text(include_restricted=True)
        self.assertEqual(photos, {'solo.jpg', 'group.jpg', 'group-back.jpg'})

    def test_photo_only_living_person_gets_caution(self):
        self._seed_person()
        self._seed_person(pid='p-bbbbbbbbbb', name='Photo Only Living', living='true', surname='Other')
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        photo = photos_dir / 'group.jpg'
        photo.write_bytes(b'group')

        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/group.jpg', 'g1')")
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/group.jpg', 'p-aaaaaaaaaa', 'pid-keyword')"
        )
        pconn.execute(
            "INSERT INTO photo_people(path, person_ref, via) VALUES "
            "('photos/group.jpg', 'p-bbbbbbbbbb', 'face-tag')"
        )
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('CAUTION', readme)
        self.assertIn('Photo Only Living', readme)

    def test_photo_tagged_with_a_merged_duplicate_of_a_living_person_gets_caution(self):
        # The photo's tag still names the old id (tags in photo files are
        # never rewritten); the caution names the living survivor (#237).
        self._seed_person()
        self._seed_merged_living()
        self._commit_fresh()

        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir(parents=True, exist_ok=True)
        (photos_dir / 'group.jpg').write_bytes(b'group')
        pconn = _make_photos_db(self.archive_root)
        pconn.execute("INSERT INTO photos(path, group_id) VALUES ('photos/group.jpg', 'g1')")
        for ref, via in (('p-aaaaaaaaaa', 'pid-keyword'), ('p-cccccccccc', 'face-tag')):
            pconn.execute('INSERT INTO photo_people(path, person_ref, via) VALUES (?,?,?)',
                          ('photos/group.jpg', ref, via))
        self._commit_photos_fresh(pconn)
        pconn.close()
        future = time.time() + 5
        os.utime(self.archive_root / '.cache' / 'photos.sqlite', (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'ok', result['messages'])
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Still Living [p-bbbbbbbbbb]', readme)
        self.assertNotIn('Old Duplicate', readme)

    def test_merged_alias_sources_still_gathered(self):
        # p-aaaaaaaaaa is merged into the survivor p-bbbbbbbbbb; a source
        # citing the old, merged-away id must still appear in the
        # survivor's packet (SPEC §8.8).
        self._seed_person(pid='p-bbbbbbbbbb', name='Survivor Person', surname='Survivor')
        self._seed_person(
            pid='p-aaaaaaaaaa', name='Old Identity', surname='Old',
            status='merged', merged_into='p-bbbbbbbbbb',
        )
        self._seed_source('s-1111111111', 'Old Alias Source', persons=('p-aaaaaaaaaa',))
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-bbbbbbbbbb', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        sources_out = result['packet_dir'] / 'sources'
        self.assertTrue((sources_out / 's-1111111111.md').exists())

    def test_stale_photoindex_refuses_unless_no_photos(self):
        self._seed_person()
        self._commit_fresh()
        pconn = _make_photos_db(self.archive_root)
        self._commit_photos_fresh(pconn)
        pconn.close()
        photos_dir = self.archive_root / 'photos'
        photos_dir.mkdir()
        photo = photos_dir / 'newer.jpg'
        photo.write_bytes(b'new')
        future = time.time() + 10
        os.utime(photo, (future, future))

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir)
        self.assertEqual(result['status'], 'no-photoindex')
        self.assertFalse(self.out_dir.exists())

    # ── AI-draft prose in the profile copy (round-2 S1) ───────────────────────

    def _seed_research(self, text):
        research_path = self.archive_root / 'people' / 'research_p-aaaaaaaaaa.md'
        research_path.parent.mkdir(parents=True, exist_ok=True)
        research_path.write_text(text, encoding='utf-8')
        self.conn.execute(
            "INSERT INTO person_files(person_id, kind, path, generated) VALUES "
            "('p-aaaaaaaaaa', 'research', ?, 0)",
            (research_path.relative_to(self.archive_root).as_posix(),),
        )
        return research_path

    def test_unaccepted_draft_prose_withheld_from_profile_copy(self):
        # The AI-pass contract is unqualified: prose still inside
        # <!-- AI-DRAFT --> markers never ships on any export path, and no
        # packet flag opens it (acceptance is `fha confirm draft`, a human
        # gate, not an export switch). Accepted prose ships with its
        # provenance marker removed.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\n'
            'Accepted paragraph about the farm.\n<!-- AI-ACCEPTED 2026-05-01 -->\n\n'
            'Unreviewed draft paragraph.\n<!-- AI-DRAFT 2026-06-30 claims: [] -->\n\n'
            '## Notes\n\nHuman-written note.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('Unreviewed draft paragraph', copied)
        self.assertNotIn('AI-DRAFT', copied)
        self.assertIn('Accepted paragraph about the farm.', copied)
        self.assertNotIn('AI-ACCEPTED', copied)
        self.assertIn('Human-written note.', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn(
            '1 draft paragraph awaiting your review was left out of '
            f'{profile_path.name}; it stays in your archive.', readme)

    def test_accepted_marker_removed_without_readme_note(self):
        # An AI-ACCEPTED marker is provenance, not withheld content: the
        # prose ships, the comment goes, and the README counts nothing.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\n'
            'Accepted paragraph.\n<!-- AI-ACCEPTED 2026-05-01 -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertIn('Accepted paragraph.', copied)
        self.assertNotIn('AI-ACCEPTED', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Left out for privacy', readme)

    def test_purpose_block_and_sources_region_stripped_from_profile_copy(self):
        # #75/#76: the visible purpose block, and the `## Sources`
        # GENERATED-BEGIN/END region, are scaffolding for the working
        # archive - instructions for whoever edits the record in place, not
        # content for a relative reading a static export. Neither belongs
        # in a shipped copy, and the Sources region is not just stripped of
        # its markers but dropped whole (it names sources by archive-
        # relative path with none of the packet's own privacy filtering).
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n'
            "> **This person's record - yours to write.** The main page for "
            "this person: summary,\n"
            '> biography, relationships.\n\n'
            '## Sources\n'
            '<!-- GENERATED-BEGIN sources-index by sources-index on 2026-08-01 -->\n\n'
            '*(Generated by `sources-index` - do not edit; regenerate instead.)*\n\n'
            '**Census:** [[S-1111111111]]\n\n'
            '<!-- GENERATED-END sources-index -->\n\n'
            '## Biography\n\nAccepted paragraph about the farm.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('yours to write', copied)
        self.assertNotIn('GENERATED-BEGIN', copied)
        self.assertNotIn('GENERATED-END', copied)
        self.assertNotIn('S-1111111111', copied)
        self.assertNotIn('## Sources', copied)
        self.assertIn('# Test Person', copied)
        self.assertIn('## Biography', copied)
        self.assertIn('Accepted paragraph about the farm.', copied)

    def test_a_quotation_typed_under_the_notice_ships_with_the_copy(self):
        """A quotation he puts straight under the notice, with no blank line
        between, is his; the relative gets it, in the profile, a source and
        the research file, whatever the line ends."""
        from _lib import (
            PERSON_PURPOSE_BLOCK, PROOF_PURPOSE_BLOCK, RESEARCH_PURPOSE_BLOCK,
            SOURCE_PURPOSE_BLOCK)
        quote = '\n> "He was the kindest man in Fairview."\n\n'
        for source_notice in (SOURCE_PURPOSE_BLOCK, PROOF_PURPOSE_BLOCK):
            for nl in ('\n', '\r\n'):
                for is_person, title, notice in (
                        (True, '# Test Person\n\n', PERSON_PURPOSE_BLOCK),
                        (False, '# Research\n\n', RESEARCH_PURPOSE_BLOCK),
                        (False, '', source_notice)):
                    with self.subTest(notice=notice[:40], nl=nl):
                        text = f'---\nid: x\n---\n\n{title}{notice}{quote}## Notes\nA note.\n'
                        self.assertEqual(
                            text.replace(notice + '\n', '').replace('\n', nl),
                            packet._strip_scaffolding_blocks(
                                text.replace('\n', nl), is_person_profile=is_person))

    def test_his_own_quotation_where_the_notice_was_ships_with_the_copy(self):
        text = '---\nid: x\n---\n\n> "He was kind."\n\n## Notes\nA note.\n'
        self.assertEqual(text, packet._strip_scaffolding_blocks(text, is_person_profile=False))

    def test_summary_region_stripped_from_profile_copy(self):
        # SPEC §16: the Born/Died/.../Children lines under the title are a
        # generated region read from the index with none of the packet's
        # privacy filtering (a living child is named there), so the copy
        # ships without it - like `## Sources`.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n'
            '<!-- GENERATED-BEGIN summary by fha views summary on 2026-11-17 -->\n\n'
            '*(Written by `fha views summary` from accepted claims.)*\n\n'
            '**Born:** 1840 [[S-1111111111]]\n'
            '**Children:** [[p-bbbbbbbbbb|Living Grandchild]] [[S-1111111111]]\n\n'
            '<!-- GENERATED-END summary -->\n\n'
            '## Biography\n\nAccepted paragraph about the farm.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('GENERATED-BEGIN', copied)
        self.assertNotIn('Living Grandchild', copied)
        self.assertNotIn('**Born:**', copied)
        self.assertIn('# Test Person', copied)
        self.assertIn('Accepted paragraph about the farm.', copied)

    def test_unfilled_sections_stripped_from_profile_copy(self):
        # #125: a §16 section nobody has written yet holds only the record
        # template's own authoring instructions. They are addressed to the
        # archive owner; a relative opening this packet reads them as what
        # the family had to say about the person, with no way to tell the
        # difference. Same rule the purpose block and the `## Sources`
        # region already follow, one level down.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            + render_person_body_scaffold('Test Person').replace(
                '## Biography\nWrite their story',
                '## Biography\nHe kept bees behind the barn.\n\n## Zzz Kept\nWrite their story',
            ),
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('Open questions, hunches, and brick walls', copied)
        self.assertNotIn("aren't blood relatives", copied)
        self.assertNotIn("A hunch you're not ready to publish", copied)
        self.assertNotIn('## Stories', copied)
        self.assertNotIn('## Research Notes', copied)
        self.assertNotIn('## Friends & Family', copied)
        # What the human wrote ships; so does a heading he invented, whatever
        # it holds - this strip answers "was it written", never "is it wanted".
        self.assertIn('## Biography', copied)
        self.assertIn('He kept bees behind the barn.', copied)
        self.assertIn('## Zzz Kept', copied)
        self.assertIn('Write their story in plain sentences', copied)

    # ── <!-- private --> fenced prose (the profile template's promise) ───────
    # The template tells the genealogist a fenced note stays "out of a shared
    # copy". A packet is a copy handed to a relative, so a hunch about a
    # living cousin he fenced off must not travel in it - not in the profile,
    # not in a research file, not in a source record's notes.

    def _profile_copy(self, result):
        return next((result['packet_dir'] / 'profile').glob('*.md')).read_text(
            encoding='utf-8')

    def test_private_fence_withheld_from_profile_copy(self):
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe kept bees behind the barn.\n\n'
            '## Stories\n\nThe barn burned in 1910.\n\n'
            '<!-- private -->\nAunt May thinks the fire was set on purpose.\n'
            '<!-- /private -->\n\n'
            '## Research Notes\n\nCheck the 1880 census.\n\n'
            '<!-- private -->\nA living cousin says he left after a falling-out.\n'
            '<!-- /private -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = self._profile_copy(result)
        self.assertNotIn('living cousin', copied)
        self.assertNotIn('set on purpose', copied)
        self.assertNotIn('private -->', copied)          # no stray markers either
        self.assertIn('He kept bees behind the barn.', copied)
        self.assertIn('The barn burned in 1910.', copied)
        self.assertIn('Check the 1880 census.', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn(
            f'2 notes you marked private were left out of {profile_path.name}; '
            'they stay in your archive.', readme)

    def test_unterminated_private_fence_withholds_to_end(self):
        # Fail closed: an opener with no closer hides everything after it
        # rather than guess where the private part was meant to stop.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe kept bees.\n\n'
            '<!-- private -->\nA hunch about a living cousin.\n\n'
            '## Research Notes\n\nMore private-adjacent notes.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = self._profile_copy(result)
        self.assertIn('He kept bees.', copied)
        self.assertNotIn('living cousin', copied)
        self.assertNotIn('private-adjacent', copied)

    def test_private_fence_around_a_draft_withholds_both(self):
        # Ordering guard. The draft stripper cuts back to the previous
        # heading, which would swallow a fence OPENER sitting above the draft
        # and strand the rest of the fenced text with only its closer - if
        # drafts ran first, "Secret B" would ship. Fences are resolved first.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nPublic paragraph.\n\n'
            '<!-- private -->\nSecret A.\n\nDrafted paragraph.\n'
            '<!-- AI-DRAFT 2026-06-30 claims: [] -->\n\nSecret B.\n<!-- /private -->\n\n'
            '## Stories\n\nA told story.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = self._profile_copy(result)
        for hidden in ('Secret A', 'Secret B', 'Drafted paragraph', 'AI-DRAFT', 'private -->'):
            self.assertNotIn(hidden, copied)
        self.assertIn('A told story.', copied)

    def test_all_private_section_ships_like_an_unwritten_one(self):
        # A section holding nothing but fenced prose is empty once the fence
        # is resolved; its bare heading must not promise the relative content.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe kept bees.\n\n'
            '## Research Notes\n<!-- private -->\nOnly a hunch.\n<!-- /private -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        copied = self._profile_copy(result)
        self.assertNotIn('Only a hunch', copied)
        self.assertNotIn('## Research Notes', copied)
        self.assertIn('## Biography', copied)

    def test_scaffolded_placeholder_still_dropped_with_fence_pass(self):
        # The Research Notes placeholder embeds a `<!-- private -->` EXAMPLE.
        # Resolving fences before the unfilled-section check would change the
        # placeholder's words so it no longer matched, and the rest of the
        # template's instructions would ship. The placeholder must still go.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            + render_person_body_scaffold('Test Person').replace(
                '## Biography\nWrite their story',
                '## Biography\nHe kept bees.\n\n## Zzz Kept\nWrite their story'),
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        copied = self._profile_copy(result)
        self.assertNotIn('Open questions, hunches, and brick walls', copied)
        self.assertNotIn('## Research Notes', copied)
        self.assertIn('He kept bees.', copied)

    def test_fencing_a_drafts_last_paragraph_keeps_the_whole_draft_out(self):
        # Round-1 review P1: the fence erased the draft's end marker, and the
        # draft's first paragraph shipped as if it had been accepted.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nPublic bit.\n'
            '<!-- AI-ACCEPTED 2026-05-01 -->\n\n'
            'DRAFT-PARA-1 he probably deserted.\n\n<!-- private -->\nDRAFT-PARA-2.\n'
            '<!-- AI-DRAFT 2026-06-30 claims: [] -->\n<!-- /private -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = self._profile_copy(result)
        self.assertIn('Public bit.', copied)
        self.assertNotIn('DRAFT-PARA-1', copied)
        self.assertNotIn('DRAFT-PARA-2', copied)

    def test_nested_private_fence_withheld_from_profile_copy(self):
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nPublic.\n\n<!-- private -->\nouter\n'
            '<!-- private -->\ninner\n<!-- /private -->\nOUTER-TAIL-SECRET\n<!-- /private -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        copied = self._profile_copy(result)
        self.assertIn('Public.', copied)
        self.assertNotIn('OUTER-TAIL-SECRET', copied)

    def test_living_relative_named_only_inside_a_fence_is_not_named_in_readme(self):
        # Round-1 review P1: the README caution listed living people from the
        # index's citations, taken before the fence was applied - so the one
        # person he fenced off was named, with their ID, on the README.
        profile_path = self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Cousin Ruth', living='true',
                          surname='Other')
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe kept bees.\n\n'
            '<!-- private -->\n[[P-cccccccccc|Ruth]] may be his daughter.\n'
            '<!-- /private -->\n',
            encoding='utf-8',
        )
        self.conn.execute(
            "INSERT INTO citations(token, kind, path, line) VALUES ('p-cccccccccc', 'P', ?, 9)",
            (profile_path.relative_to(self.archive_root).as_posix(),),
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Cousin Ruth', readme)
        self.assertNotIn('P-cccccccccc', readme)

    def test_guessed_relationship_stays_home(self):
        # SPEC §9/§17a: a `relationships:` entry marked `status: hypothesis`
        # is his own unproved guess - the tree may draw it, but exports leave
        # it out. A packet handed to a cousin must not state "Walter Doe was
        # his father" when that is only a hunch. The sourced entry still ships.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\nrelationships:\n'
            '  - to: "[[Mary Doe]]"\n    type: parent\n    source: "[[s-1111111111]]"\n'
            '  - to: "[[Walter Doe]]"\n    type: parent\n    status: hypothesis\n'
            '---\n# Test Person\n\n## Biography\n\nHe kept bees.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('Walter Doe', copied)
        self.assertNotIn('hypothesis', copied)
        self.assertIn('Mary Doe', copied)
        self.assertIn('He kept bees.', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('1 family tie you marked as a guess was left out', readme)

    def test_only_guessed_relationships_drop_the_key(self):
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\nrelationships:\n'
            '  - to: "[[Walter Doe]]"\n    type: parent\n    status: hypothesis\n'
            'tier: curated\n---\n# Test Person\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('Walter Doe', copied)
        self.assertNotIn('relationships:', copied)
        self.assertIn('tier: curated', copied)

    def test_living_relative_named_outside_the_fence_is_still_cautioned(self):
        # The other half: a mention that does ship keeps its caution.
        profile_path = self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Cousin Ruth', living='true',
                          surname='Other')
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe taught [[P-cccccccccc|Ruth]] to keep bees.\n',
            encoding='utf-8',
        )
        self.conn.execute(
            "INSERT INTO citations(token, kind, path, line) VALUES ('p-cccccccccc', 'P', ?, 7)",
            (profile_path.relative_to(self.archive_root).as_posix(),),
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Cousin Ruth [p-cccccccccc]', readme)

    def test_fence_opened_above_a_heading_keeps_his_last_biography_paragraph(self):
        # Round-2 review of #305: a fence opened above `## Research Notes`
        # holding a draft re-inserted the draft marker where the fence was,
        # so the draft cut reached back and dropped his own last Biography
        # paragraph - and the README then called it a draft.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\nHe was born in 1875.\n\n'
            'HUMAN-LAST-BIO-PARA he kept bees.\n\n'
            '<!-- private -->\n## Research Notes\nDraft hunch.\n'
            '<!-- AI-DRAFT 2026-07-01 claude-x - v1 -->\n<!-- /private -->\n\n'
            '## Stories\nHUMAN-STORY.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        copied = self._profile_copy(result)
        self.assertIn('HUMAN-LAST-BIO-PARA', copied)
        self.assertIn('HUMAN-STORY', copied)
        self.assertNotIn('Draft hunch', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('draft paragraph', readme)
        self.assertIn('1 note you marked private was left out', readme)

    def test_living_relative_linked_by_name_is_cautioned_unless_fenced(self):
        # Round-2 review: the caution read only ID tokens from the copies, so
        # a living cousin linked by name (`[[Cousin Ruth]]`, the form Obsidian
        # autocompletes) was no longer named. Names resolve through the
        # index's alias map, as the index itself does; a fenced one stays out.
        profile_path = self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Cousin Ruth', living='true',
                          surname='Other')
        self._seed_person(pid='p-dddddddddd', name='Aunt May', living='true',
                          surname='May')
        self.conn.executemany(
            'INSERT INTO aliases(alias, canonical_id, kind) VALUES (?,?,?)',
            [('cousin ruth', 'p-cccccccccc', 'name'), ('aunt may', 'p-dddddddddd', 'name')])
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe taught [[Cousin Ruth]] to keep bees.\n\n'
            '<!-- private -->\n[[Aunt May]] may be his daughter.\n<!-- /private -->\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Cousin Ruth [p-cccccccccc]', readme)
        self.assertNotIn('Aunt May', readme)

    def test_ambiguous_name_link_is_not_guessed(self):
        # Two records share the alias: the index refuses to resolve it, and so
        # does the caution - it never names one of them on a guess.
        profile_path = self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Ruth A', living='true', surname='A')
        self._seed_person(pid='p-dddddddddd', name='Ruth B', living='true', surname='B')
        self.conn.executemany(
            'INSERT INTO aliases(alias, canonical_id, kind) VALUES (?,?,?)',
            [('ruth', 'p-cccccccccc', 'name'), ('ruth', 'p-dddddddddd', 'name')])
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nHe taught [[Ruth]] to keep bees.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Ruth A', readme)
        self.assertNotIn('Ruth B', readme)

    def test_living_person_on_an_unreadable_source_whose_photo_ships_is_cautioned(self):
        # Round-2 review: a source whose Claims block cannot be parsed stays
        # home, but its files still ship. Its `people:` list must still put a
        # living relative in the caution - her photo is in the packet.
        self._seed_person()
        self._seed_person(pid='p-cccccccccc', name='Aunt May', living='true', surname='May')
        src = self._seed_source('s-2222222222', 'Photo of aunt', asset_rel='documents/aunt.jpg',
                                persons=('p-aaaaaaaaaa', 'p-cccccccccc'))
        src.write_text('---\nid: s-2222222222\ntitle: Photo\n---\n## Claims\n\n'
                       '```yaml\n- id: [unclosed\n```\n', encoding='utf-8')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertTrue((result['packet_dir'] / 'files' / 'aunt.jpg').exists())
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Aunt May [p-cccccccccc]', readme)

    def test_research_draft_caution_ignores_a_draft_only_inside_a_fence(self):
        # The draft went out with the fence, so warning the relative about
        # "unreviewed draft text" in that file would be untrue. (The heading
        # matters: without a boundary above the fence, the draft grammar
        # counts "Try probate." as part of the draft, and the caution is
        # then right.)
        self._seed_person()
        self._seed_research(
            '# Research\n\nTry probate.\n\n## Hunches\n<!-- private -->\nhunch\n'
            '<!-- AI-DRAFT 2026-06-30 claims: [] -->\n<!-- /private -->\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('unreviewed draft text', readme)

    def test_research_draft_caution_kept_when_draft_text_still_travels(self):
        # The other half: a draft whose LAST paragraph he fenced still ships
        # its earlier paragraph in the research copy (research is a byte copy
        # by design), so the README must still say the file holds draft text.
        self._seed_person()
        self._seed_research(
            '# Research\n\n## Leads\nDRAFT-LEAD-1.\n\n<!-- private -->\nDRAFT-LEAD-2.\n'
            '<!-- AI-DRAFT 2026-06-30 claims: [] -->\n<!-- /private -->\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        copied = (result['packet_dir'] / 'profile' / 'research_p-aaaaaaaaaa.md').read_text(
            encoding='utf-8')
        self.assertIn('DRAFT-LEAD-1', copied)
        self.assertNotIn('DRAFT-LEAD-2', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('unreviewed draft text', readme)

    def test_template_example_fence_is_not_counted_as_his_note(self):
        # A filled-in Research Notes that still carries the example fence
        # older scaffolds wrote (profiles made before plan 19 4b keep it until
        # the archive's migration removes it): the example is dropped, but it
        # is not a note he wrote.
        profile_path = self._seed_person()
        body = render_person_body_scaffold('Test Person')
        start = body.index('## Research Notes\n')
        end = body.index('\n## ', start + 1)
        legacy = ('## Research Notes\nOpen questions, hunches, and brick walls.\n\n'
                  + LEGACY_RESEARCH_NOTES_FENCE_EXAMPLE + '\n\nCheck the 1880 census.\n')
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            + body[:start] + legacy + body[end:],
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        copied = self._profile_copy(result)
        self.assertIn('Check the 1880 census.', copied)
        self.assertNotIn("A hunch you're not ready to publish", copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('marked private', readme)

    def test_private_fence_withheld_from_research_copy(self):
        self._seed_person()
        self._seed_research(
            '# Research\n\nTry the county probate index.\n\n'
            '<!-- private -->\nThe living cousin may be his grandson.\n<!-- /private -->\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        self.assertEqual(result['status'], 'ok')
        copied = (result['packet_dir'] / 'profile' / 'research_p-aaaaaaaaaa.md').read_text(
            encoding='utf-8')
        self.assertIn('Try the county probate index.', copied)
        self.assertNotIn('his grandson', copied)
        self.assertNotIn('private -->', copied)

    def test_private_fence_withheld_from_source_record_copy(self):
        self._seed_person()
        src = self._seed_source('s-1111111111', 'Letter')
        src.write_text(
            '---\nid: s-1111111111\ntitle: Letter\n---\n## Claims\n\n## Notes\n\n'
            'A letter from 1902.\n\n<!-- private -->\nThe sender may be alive.\n'
            '<!-- /private -->\n',
            encoding='utf-8')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').rglob('s-1111111111.md')).read_text(
            encoding='utf-8')
        self.assertIn('A letter from 1902.', copied)
        self.assertNotIn('may be alive', copied)
        self.assertNotIn('private -->', copied)

    def _transcript_packet(self, text: str):
        self._seed_person()
        rel = 'documents/letters/letter-transcript_s-1111111111.md'
        self._seed_source('s-1111111111', 'Letter', asset_rel=rel)
        (self.archive_root / rel).write_bytes(text.encode('utf-8'))
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = result['packet_dir'] / 'files' / 'letter-transcript_s-1111111111.md'
        return result, copied.read_bytes()

    def test_a_transcripts_working_notes_stay_home(self):
        # A packet is a copy handed to a relative: the notes under
        # "## Transcriber's notes" stay in the archive, the words go.
        result, copied = self._transcript_packet(
            '> My parents were living in Fairview.\n\n## Transcriber\'s notes\n\n'
            'Claim c-0000000001 joined two sentences; corrected 2026-08-16.\n')
        self.assertIn(b'My parents were living in Fairview.', copied)
        self.assertNotIn(b'c-0000000001', copied)
        self.assertNotIn(b"Transcriber's notes", copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('working notes', readme)

    def test_a_private_fence_in_a_transcript_stays_home(self):
        _result, copied = self._transcript_packet(
            'Dear sister.\n<!-- private -->\nAunt owes us money.\n<!-- /private -->\n')
        self.assertIn(b'Dear sister.', copied)
        self.assertNotIn(b'owes us money', copied)
        self.assertNotIn(b'private -->', copied)

    def test_a_transcript_not_in_utf8_stays_home_with_a_warning(self):
        # It cannot be read for notes or fences, so it is not copied at all.
        self._seed_person()
        rel = 'documents/letters/letter-transcript_s-1111111111.txt'
        self._seed_source('s-1111111111', 'Letter', asset_rel=rel)
        (self.archive_root / rel).write_bytes(
            "Jos\u00e9 came home.\n\n## Transcriber's notes\n\nc-0000000001\n".encode('cp1252'))
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        self.assertFalse((result['packet_dir'] / 'files' / 'letter-transcript_s-1111111111.txt').exists())
        warned = [m for m in result['messages'] if 'letter-transcript_s-1111111111.txt' in m]
        self.assertEqual(len(warned), 1, result['messages'])
        self.assertIn('UTF-8', warned[0])
        # The relative reading the packet learns a file stayed home.
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('letter-transcript_s-1111111111.txt was left out', readme)

    def test_a_transcript_with_nothing_to_cut_ships_byte_identical(self):
        text = '# Transcript\r\n\r\n[Page 1]\r\nDear sister.\r\n<!-- AI-DRAFT 2026-12-01 m -->\r\n'
        _result, copied = self._transcript_packet(text)
        self.assertEqual(copied, text.encode('utf-8'))

    def test_pre_75_profile_with_no_purpose_block_ships_unchanged(self):
        # No backfill/migration tooling (#75/#76 done-when): an
        # older-shaped record that never had a purpose block or a Sources
        # region to begin with must ship exactly as it always did - the
        # stripper is a no-op on text that carries nothing to strip.
        profile_path = self._seed_person()
        original = (
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nAn old-shape record.\n'
        )
        profile_path.write_text(original, encoding='utf-8')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'profile').glob('*.md')).read_text(encoding='utf-8')
        self.assertEqual(copied, original)

    def test_damaged_draft_marker_fails_packet_build(self):
        # A marker missing its "-->" means draft can no longer be told from
        # accepted prose. The profile is the packet's required centerpiece,
        # so the build fails structurally (write-failed), the same posture as
        # a private name that could not be separated out - never a verbatim
        # profile copy.
        profile_path = self._seed_person()
        profile_path.write_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\n---\n'
            '# Test Person\n\n## Biography\n\nDraft text.\n<!-- AI-DRAFT 2026-06-30\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'write-failed')
        self.assertTrue(any('draft marker' in m and profile_path.name in m
                            for m in result['messages']))
        self.assertTrue(any('-->' in m for m in result['messages']))
        self.assertFalse(any(self.out_dir.glob('packet_*')))

    def test_research_copy_with_draft_marker_gets_readme_caution(self):
        # Research files ship as byte copies (documented round-2 scope
        # decision: working notes, not publication prose) - the draft text
        # travels with them, so the README must say so in one plain line.
        self._seed_person()
        self._seed_research(
            '# Research\n\nA half-drafted lead.\n<!-- AI-DRAFT 2026-06-30 -->\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        self.assertEqual(result['status'], 'ok')
        copied = (result['packet_dir'] / 'profile' / 'research_p-aaaaaaaaaa.md').read_text(
            encoding='utf-8')
        self.assertIn('AI-DRAFT', copied)   # byte copy, by scope decision
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('unreviewed draft text', readme)
        # ...and the always-on privacy caution names the unredacted risk too.
        self.assertIn('not redacted', readme)

    def test_source_copy_with_draft_marker_gets_readme_caution(self):
        # A cousin handed a packet before he has read the AI's written proof
        # argument (weigh-evidence) must be told those sections are an
        # unreviewed draft, not his conclusion. Source records ship whole,
        # like research, so the README says so in one plain line.
        self._seed_person()
        src = self._seed_source('s-aaaaaaaaaa', 'When Test Person was born')
        src.write_text(
            src.read_text(encoding='utf-8')
            + '\n## Conclusion\n\nAbout 1840.\n'
            '<!-- AI-DRAFT 2026-11-24 test - proof argument (conclusion) -->\n',
            encoding='utf-8')
        clean = self._seed_source('s-bbbbbbbbbb', 'A plain record')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('unreviewed draft text', readme)
        self.assertIn('s-aaaaaaaaaa.md', readme)
        self.assertNotIn(clean.name + ' may', readme)

    def test_source_copy_without_draft_marker_has_no_draft_caution(self):
        self._seed_person()
        self._seed_source('s-bbbbbbbbbb', 'A plain record')
        self._commit_fresh()
        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('unreviewed draft text', readme)

    def test_research_copy_always_warns_it_is_unredacted(self):
        # Research ships byte-for-byte (not run through the restricted/deadname
        # redaction the profile and sources get), so ANY --include-research must
        # warn the recipient - even with no AI-DRAFT marker - that the notes may
        # name living/restricted people. The draft-specific line only appears
        # when a marker is actually present.
        self._seed_person()
        self._seed_research('# Research\n\nClean notes naming a cousin.\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('not redacted', readme)             # the privacy caution
        self.assertIn('living or restricted', readme)
        self.assertNotIn('unreviewed draft text', readme)  # no draft marker present

    def test_research_copy_strips_the_purpose_block(self):
        # #75/§16a: a research file carries its own visible purpose block
        # (_lib.RESEARCH_PURPOSE_BLOCK) exactly like a profile or a source
        # record - scaffolding for the working archive, not content for the
        # family - so --include-research must not ship it verbatim, the same
        # way the profile and source copies already strip theirs. Everything
        # else about the research copy (byte-for-byte, unredacted) is
        # unchanged - only the purpose block goes.
        self._seed_person()
        self._seed_research(
            '# Research\n\n'
            "> **This person's research workspace - yours to write.** Open "
            'questions,\n> hunches, and searches performed live here.\n\n'
            '## Research Notes\nClean notes naming a cousin.\n')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True, include_research=True)
        self.assertEqual(result['status'], 'ok')
        copied = (result['packet_dir'] / 'profile' / 'research_p-aaaaaaaaaa.md').read_text(
            encoding='utf-8')
        self.assertNotIn('research workspace - yours to write', copied)
        self.assertIn('Clean notes naming a cousin.', copied)   # the real content survives

    def test_a_packet_folder_it_cannot_read_fails_instead_of_shipping_short(self):
        """A packet zip that could not read part of itself is not handed over.

        The bundle goes to a relative who cannot check it against the archive,
        so a zip silently missing the source a claim rests on is a false
        success that travels. The walk fails closed onto the existing
        write-failed arm, which also clears the half-built folder.
        """
        self._seed_person()
        self._seed_source('s-1111111111', 'A letter',
                          asset_rel='documents/letters/letter.pdf')
        self._commit_fresh()
        with unittest.mock.patch('os.scandir', new=_scandir_denying('/files')):
            result = packet.run_packet(
                self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'write-failed')
        text = '\n'.join(result['messages'])
        self.assertIn('could not be read', text)
        self.assertIn('fha packet', text)
        # Nothing half-built is left behind to block or mislead a retry.
        self.assertFalse(any(self.out_dir.glob('*.zip')))
        self.assertFalse(any(q.is_dir() for q in self.out_dir.glob('*')))

    # ── A privacy marker that could not be read is not a missing marker ────────
    #
    # `restricted:` lives in the record file and nowhere else for a person, so
    # the export decision is made by READING a file. Every one of these tests
    # is the same shape: the marker cannot be read, and the question is which
    # way the gate falls. The pre-fix answer was "include" in all of them, and
    # the packet is the person's entire material.
    #
    # `_lib.read_record` is why the shape is easy to miss: it does not raise
    # for the ordinary failures. A gone file, a permission error and malformed
    # YAML all come back as an E010 entry in `parse_errors` with `meta` empty,
    # so an `except` arm alone guards almost nothing - and a record with no
    # frontmatter block at all comes back with `meta` empty and NO parse error,
    # which is the shape that shipped a written packet.

    def _profile_text(self, text: str, pid='p-aaaaaaaaaa'):
        """Seed the standard curated subject, then replace their profile text.

        The index row keeps `tier: curated` / `living: false` while the file on
        disk no longer says either. That divergence is the whole scenario: it
        is what a restore-from-backup (unzip preserves the old mtime, so the
        index still looks fresh), a truncated write, or a half-finished
        hand-edit leaves behind. `_commit_fresh` after the rewrite reproduces
        the fresh-index half.
        """
        profile_path = self._seed_person(pid=pid)
        profile_path.write_text(text, encoding='utf-8')
        self._commit_fresh()
        return profile_path

    def test_subject_with_no_frontmatter_is_not_exported(self):
        """The reachable shape: frontmatter gone, index still says curated.

        Nothing errors. `FRONT_RE` does not match, so `read_record` reports no
        parse error and hands back an empty `meta`; `_redact_profile_text`
        returns `(text, 0)` for the same reason and the profile is byte-copied.
        Pre-fix this wrote a complete packet - profile, timeline, sources, zip -
        for a person whose file may have said `restricted: by-request` an hour
        ago. There is nowhere left in the file for the marker to live, so the
        only honest reading is "unknown", and unknown is withheld.
        """
        self._profile_text('# Test Person\n\nBorn in Kansas.\n')

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'restricted-subject')
        self.assertFalse(self.out_dir.exists())
        text = '\n'.join(result['messages'])
        self.assertIn('left out of exports', text)
        self.assertIn('fha lint', text)

    def test_subject_whose_frontmatter_will_not_parse_is_not_exported(self):
        """The `parse_errors` route: malformed frontmatter YAML.

        `read_record` returns E010 and an empty `meta` rather than raising, so
        the pre-fix `except Exception` arm never fired and the marker read as
        absent. The frontmatter fence is intact here, so `_redact_profile_text`
        finds a block to work on, finds no `name_variants`, and reports nothing
        to strip - the profile shipped verbatim, malformed YAML and all.
        """
        self._profile_text(
            '---\nid: p-aaaaaaaaaa\nname: Test Person\nrestricted: [unclosed\n---\n# Test Person\n'
        )

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'restricted-subject')
        self.assertFalse(self.out_dir.exists())

    def test_subject_whose_frontmatter_is_not_a_block_of_fields_is_not_exported(self):
        """Frontmatter that parses to a scalar, not a mapping.

        `meta` is then a string, and the pre-fix `meta.get('restricted')` raised
        `AttributeError` into the `except` arm - which set the marker to None
        and carried on. An exception on the read is the same failure as a parse
        error: the marker was not read.
        """
        self._profile_text('---\njust a sentence, not fields\n---\n# Test Person\n')

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'restricted-subject')
        self.assertFalse(self.out_dir.exists())

    def test_subject_with_an_empty_frontmatter_block_still_exports(self):
        """The boundary, pinned: a block that is present and states nothing.

        This is the line the fix draws, and it is drawn deliberately. A
        frontmatter block that parses is the record SAYING it carries no
        restriction - the same reading every other consumer makes of an absent
        key. No block at all is a record that cannot say anything. Only the
        second is treated as unknown, so the guard cannot creep into refusing
        ordinary records with nothing to declare.

        (A bare `---\\n---\\n` is not this case: `_lib.FRONT_RE` wants a content
        line between the fences, so that file has no frontmatter block as far as
        every tool here is concerned, and the test below holds it to the
        withhold arm.)
        """
        self._profile_text('---\n\n---\n# Test Person\n')

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')

    def test_subject_with_only_a_doubled_fence_is_not_exported(self):
        """`---\\n---\\n` reads as no frontmatter, and is withheld on that reading.

        Worth pinning because it looks like the empty block above and is not
        one. The rule the fix applies is "does this file have a frontmatter
        block the shared reader can see", and the answer here is no - so it
        must be withheld, consistently with the reader every other tool uses,
        rather than by some second opinion about what the fences meant.
        """
        self._profile_text('---\n---\n# Test Person\n')

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'restricted-subject')

    def test_traversal_files_entry_excluded_not_bundled(self):
        """A '..'-escaping files: entry must never be resolved and copied.

        `source_files.path` is a straight copy of the source record's own
        hand-editable `files:` entry (SPEC #14) - a hand-edited or corrupted
        entry like 'documents/../../outside-secret.tif' resolves outside the
        configured documents root. Before the fix, `_resolve_source_files`
        trusted the resolved path outright and `_copy_into` would
        `shutil.copy2` whatever it found there straight into the packet - a
        bundle the archive owner hands to a family member, so this was a real
        privacy leak of an arbitrary readable file, not just a data-integrity
        issue. The asset must be reported excluded, and the file outside the
        archive must never be touched or appear in the packet.
        """
        self._seed_person()
        outside = self.archive_root.parent / 'outside-secret.tif'
        outside.write_bytes(b'not part of the archive at all')
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        self._seed_source(
            's-1111111111', 'Traversal Source',
            asset_rel='documents/../../outside-secret.tif', create_asset=False,
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        files_dir = result['packet_dir'] / 'files'
        if files_dir.exists():
            self.assertNotIn('outside-secret.tif', [p.name for p in files_dir.rglob('*')])
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('outside-secret.tif', readme)
        self.assertIn('resolves outside', readme)
        self.assertTrue(outside.exists(), 'the file outside the archive must never be touched')
        self.assertEqual(outside.read_bytes(), b'not part of the archive at all')

    def test_symlink_loop_during_containment_check_is_excluded_not_crashed(self):
        """A `Path.resolve()` symlink loop must degrade to an excluded asset,
        never an uncaught traceback and no packet at all.

        `_is_under_root` calls `.resolve()` on both the candidate path and
        each configured root; a symlink loop (most likely a corrupted or
        maliciously crafted filesystem entry) makes `.resolve()` raise
        `RuntimeError` rather than return - and unlike ValueError/OSError,
        `_is_under_root` did not catch it (round-2 #163 audit finding).
        `_resolve_source_files` runs before the packet build's own guarded
        write block and the CLI applies no exception translation here, so
        before the fix this turned one malformed filesystem entry into a bare
        crash instead of the graceful "omitted with a warning" every other
        resolution failure already gets.

        Simulated via a monkeypatch rather than a real filesystem symlink
        loop: creating one needs a privilege this test environment does not
        have (Windows requires an elevated/Developer-Mode symlink privilege
        even for an ordinary symlink, let alone a self-referential one), and
        the exception a loop raises is a documented pathlib contract, not
        behavior that differs by how the loop was made.
        """
        self._seed_person()
        self._seed_source(
            's-1111111111', 'Loop Source',
            asset_rel='documents/other/loop.tif', create_asset=False,
        )
        self._commit_fresh()

        real_is_under_root = packet._is_under_root

        def looping_is_under_root(path, root):
            if path.name == 'loop.tif':
                raise RuntimeError('Symlink loop from loop.tif')
            return real_is_under_root(path, root)

        with unittest.mock.patch.object(packet, '_is_under_root',
                                        side_effect=looping_is_under_root):
            result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                       no_photos=True)

        self.assertEqual(result['status'], 'ok')
        files_dir = result['packet_dir'] / 'files'
        if files_dir.exists():
            self.assertNotIn('loop.tif', [p.name for p in files_dir.rglob('*')])
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('loop.tif', readme)
        self.assertIn('symlink loop', readme)

    def test_symlink_loop_message_omits_raw_exception_text(self):
        """The symlink-loop note must not echo `Path.resolve()`'s own
        exception text into README.txt (issue #170 finding 1, round-3
        audit).

        `.resolve()` raises `RuntimeError` carrying the absolute, OS-resolved
        filename it looped on - which can be just as revealing of the
        owner's username or drive layout as the raw `files:` entry the
        symlink-loop branch already stopped interpolating verbatim. Before
        the fix, the branch below wrote `{e}` straight into the note; now it
        is a fixed, generic phrase with no exception text at all.
        """
        self._seed_person()
        self._seed_source(
            's-1111111111', 'Loop Source',
            asset_rel='documents/other/loop.tif', create_asset=False,
        )
        self._commit_fresh()

        real_is_under_root = packet._is_under_root
        leaky_text = r'C:\Users\andrew\AppData\Local\Temp\loop-junction\loop.tif'

        def looping_is_under_root(path, root):
            if path.name == 'loop.tif':
                raise RuntimeError(
                    f"[WinError 1921] Symbolic link loop: '{leaky_text}'")
            return real_is_under_root(path, root)

        with unittest.mock.patch.object(packet, '_is_under_root',
                                        side_effect=looping_is_under_root):
            result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                       no_photos=True)

        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('symlink loop', readme)
        self.assertNotIn(leaky_text, readme)
        self.assertNotIn('andrew', readme)
        self.assertNotIn('WinError', readme)

    def test_absolute_files_entry_path_redacted_to_basename_in_readme(self):
        """A `files:` entry that is a hand-edited absolute local path (not a
        portable alias) must appear in README.txt as a basename only, never
        the full path (issue #170 finding 1, round-3 audit).

        `_resolve_source_files` already keeps the asset itself out of the
        packet (it resolves outside the configured roots), but before the
        fix it still copied the raw absolute string verbatim into the
        'resolves outside' note - disclosing the owner's username and drive
        layout to whoever the packet is handed to. An ordinary relative
        alias (the '..'-traversal case covered by
        `test_traversal_files_entry_excluded_not_bundled` above) is a
        different case and must still print in full - only a string that
        actually looks like an absolute filesystem path is redacted.
        """
        self._seed_person()
        absolute_path = r'C:\Users\andrew\Secret Folder\private-scan.tif'
        self._seed_source(
            's-1111111111', 'Absolute Path Source',
            asset_rel=absolute_path, create_asset=False,
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir,
                                   no_photos=True)

        self.assertEqual(result['status'], 'ok')
        files_dir = result['packet_dir'] / 'files'
        if files_dir.exists():
            self.assertNotIn('private-scan.tif', [p.name for p in files_dir.rglob('*')])
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('resolves outside', readme)
        self.assertIn('private-scan.tif', readme)
        self.assertNotIn('andrew', readme)
        self.assertNotIn('Secret Folder', readme)
        self.assertNotIn(absolute_path, readme)

    def test_redact_asset_path_leaves_ordinary_aliases_untouched(self):
        """`_redact_asset_path` is a no-op on the normal, portable alias
        forms `files:` entries are meant to hold - only something that
        actually looks like an absolute filesystem path is redacted
        (issue #170 finding 1). A plain alias is useful diagnostic
        information for a hand-fix, not a leak.
        """
        self.assertEqual(
            packet._redact_asset_path('documents/census/scan.jpg'),
            'documents/census/scan.jpg')
        self.assertEqual(
            packet._redact_asset_path('documents/../../outside-secret.tif'),
            'documents/../../outside-secret.tif')
        self.assertEqual(
            packet._redact_asset_path('photos/1880/portrait.jpg'),
            'photos/1880/portrait.jpg')

    def test_redact_asset_path_basenames_absolute_and_drive_relative_paths(self):
        """Both a fully-rooted absolute path and a Windows drive-relative
        one ('C:foo', no separator after the colon - the same escape
        `_validate_dest_subpath` in process.py already guards against) are
        redacted to a basename (issue #170 finding 1)."""
        self.assertEqual(
            packet._redact_asset_path(r'C:\Users\andrew\Secret Folder\private-scan.tif'),
            'private-scan.tif')
        self.assertEqual(
            packet._redact_asset_path(r'C:private-scan.tif'),
            'private-scan.tif')

    def test_redact_asset_path_basenames_home_directory_shorthand(self):
        """`~user/...` leaks a literal username through the exact same gap
        as an absolute path, on any OS - `pathlib` never treats `~` as
        meaningful on its own, and nothing here expands it (adversarial
        review, round-4 audit)."""
        self.assertEqual(
            packet._redact_asset_path('~jane_doe/Documents/secret.pdf'),
            'secret.pdf')
        self.assertEqual(
            packet._redact_asset_path('~/Documents/secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_basenames_bare_home_shorthand_with_no_path(self):
        """A BARE `~user` (or `~user/`, or `~`) with no further path
        component has nothing real for PureWindowsPath to extract - `.name`
        returns the shorthand itself unchanged, so it still leaked the
        username even after the round-5 fix above handled `~user/...`
        (Codex review, round-6 audit)."""
        self.assertEqual(packet._redact_asset_path('~jane_doe'), '(unnamed path)')
        self.assertEqual(packet._redact_asset_path('~jane_doe/'), '(unnamed path)')
        self.assertEqual(packet._redact_asset_path('~/'), '(unnamed path)')

    def test_redact_asset_path_basenames_posix_absolute_path_on_windows(self):
        """A POSIX-style absolute path ('/Users/name/...', no drive letter)
        is NOT `is_absolute()` under `WindowsPath` - Windows "absolute"
        requires a drive or UNC root - so it used to sail through
        `_redact_asset_path` whole and unredacted on a Windows archive
        owner's machine (adversarial review, round-4 audit)."""
        self.assertEqual(
            packet._redact_asset_path('/Users/jane_doe/Documents/secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_basenames_windows_backslash_leading_separator(self):
        """A bare leading backslash with no drive letter ('\\Users\\...',
        drive-relative-to-current-drive) is also foreign to a portable
        alias and must not pass through unredacted."""
        self.assertEqual(
            packet._redact_asset_path('\\Users\\jane_doe\\secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_basenames_trailing_separator_home_directory(self):
        """A genuine absolute path (no `~` anywhere) that ends AT a home
        directory, with a trailing separator and nothing after it, has no
        real file component - `PureWindowsPath('/Users/jane_doe/').name`
        still returns `'jane_doe'`, the username, because whatever
        follows the last separator in a path ending WITH one is empty by
        definition. Neither of these starts with `~`, so the round-6
        bare-shorthand check never saw them (Codex review, round-7 audit,
        issue #170 finding 1)."""
        self.assertEqual(
            packet._redact_asset_path('/Users/jane_doe/'), '(unnamed path)')
        self.assertEqual(
            packet._redact_asset_path('C:\\Users\\jane_doe\\'), '(unnamed path)')

    def test_redact_asset_path_basenames_home_directory_no_trailing_separator(self):
        """The same leak as the trailing-separator shape above, reached by
        simply dropping the trailing slash: `/Users/jane_doe` and
        `C:\\Users\\jane_doe` still end EXACTLY at the home directory,
        with nothing real after it, so `.name` is still just the username.
        This is not literally what Codex's finding quoted, but it is the
        same bug one keystroke away, and there is no `~` sigil here either
        to lean on - `_is_bare_directory_reference` recognizes the shape
        directly by checking that the path stops exactly at a `Users`/`home`
        child of its root, with nothing beyond it (round-7 audit)."""
        self.assertEqual(
            packet._redact_asset_path('/Users/jane_doe'), '(unnamed path)')
        self.assertEqual(
            packet._redact_asset_path(r'C:\Users\jane_doe'), '(unnamed path)')
        self.assertEqual(
            packet._redact_asset_path('/home/jane_doe'), '(unnamed path)')

    def test_redact_asset_path_home_directory_check_does_not_over_redact(self):
        """The home-directory-root check must not fire on a real file that
        merely lives somewhere under a home directory (still a normal,
        useful basename), nor on an unrelated absolute path that happens to
        have a `Users`- or `home`-named directory somewhere in its middle
        (not immediately under the root, and not the last component)."""
        self.assertEqual(
            packet._redact_asset_path('/Users/jane_doe/Documents/secret.pdf'),
            'secret.pdf')
        self.assertEqual(
            packet._redact_asset_path(r'C:\Users\jane_doe\Documents\secret.pdf'),
            'secret.pdf')
        self.assertEqual(
            packet._redact_asset_path('/data/home/report.pdf'), 'report.pdf')

    def test_redact_asset_path_macos_volume_mount_point_root(self):
        """`/Volumes/<name>` is a macOS mount point, exactly as guaranteed
        to be a directory - never a file - as `/Users/<name>`: every mounted
        volume (local or network) appears there. Adversarial review, round 8
        audit: this shape used to fall through to the ordinary basename
        extraction, showing the volume's own name as if it were a file."""
        self.assertEqual(
            packet._redact_asset_path('/Volumes/jane_doe'), '(unnamed path)')
        self.assertEqual(
            packet._redact_asset_path('/Volumes/jane_doe/'), '(unnamed path)')
        # A real file living ON a mounted volume is unaffected - still just
        # a normal, useful basename.
        self.assertEqual(
            packet._redact_asset_path('/Volumes/ExternalDrive/report.pdf'), 'report.pdf')

    def test_redact_asset_path_unicode_separator_lookalikes_still_redact(self):
        """A Unicode character that visually resembles `/` or `\\` but isn't
        one defeats `PureWindowsPath`'s parsing and the leading-character
        checks alike, which recognize only the two real ASCII separators -
        collapsing a multi-component path into what looks like a single
        opaque "basename" and shipping the owner's username and full
        directory structure straight through instead of a redacted basename
        (adversarial review, round 8 audit). Each of these starts with a
        REAL `/`, so `looks_foreign` already catches it - the leak is
        specifically in how much of the path counts as the "basename" once
        the homoglyph separators inside it are (or aren't) recognized."""
        self.assertEqual(
            packet._redact_asset_path('/Users⁄jane_doe⁄secret.pdf'),
            'secret.pdf')
        self.assertEqual(
            packet._redact_asset_path('/Users／jane_doe／secret.pdf'),
            'secret.pdf')
        self.assertEqual(
            packet._redact_asset_path('/Users∕jane_doe∕secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_unicode_separator_lookalike_as_the_very_first_character(self):
        """The harder direction of the same bug: a path that is ENTIRELY
        homoglyph-separated, with no real ASCII separator anywhere - not
        even leading - never trips `looks_foreign` at all without
        normalizing first, so the whole thing used to pass through
        completely unredacted rather than merely under-redacted."""
        self.assertEqual(
            packet._redact_asset_path('⁄Users⁄jane_doe⁄secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_unicode_lookalike_in_an_ordinary_alias_is_untouched(self):
        """The normalization used to classify/split a foreign path must
        never leak into what is actually SHOWN for an ordinary, already-
        portable alias - a relative alias containing one of these
        characters as genuine text (not functioning as a separator) is
        returned completely unchanged, not silently rewritten."""
        self.assertEqual(
            packet._redact_asset_path('documents/receipts/1⁄dividend.pdf'),
            'documents/receipts/1⁄dividend.pdf')

    def test_redact_asset_path_still_passes_through_ordinary_aliases(self):
        """The character-level check must not become so eager it starts
        redacting normal, safe relative aliases."""
        self.assertEqual(
            packet._redact_asset_path('documents/census/1900_S-1111111111.jpg'),
            'documents/census/1900_S-1111111111.jpg')
        self.assertEqual(
            packet._redact_asset_path('photos/1900s/family_S-2222222222.jpg'),
            'photos/1900s/family_S-2222222222.jpg')

    def test_redact_asset_path_strips_leading_whitespace_before_classifying(self):
        """A hand-edit made through a YAML editor can leave the value quoted
        with surrounding whitespace preserved, e.g. `" /Users/andrew/Secret/
        scan.pdf"` (a space before the leading `/`). Every character-position
        check in `_redact_asset_path` reads `normalized[0]`/`[1]`
        positionally, so the leading space alone used to defeat all of them
        at once and let the whole absolute path - username and directory
        layout included - through unredacted (post-merge Codex review of
        #176, round-9 audit, issue #170 finding 1 follow-up)."""
        self.assertEqual(
            packet._redact_asset_path(' /Users/jane_doe/Secret/scan.pdf'),
            'scan.pdf')
        self.assertEqual(
            packet._redact_asset_path('\t/Users/jane_doe/Secret/scan.pdf'),
            'scan.pdf')
        self.assertEqual(
            packet._redact_asset_path('  C:\\Users\\jane_doe\\Secret Folder\\private-scan.tif  '),
            'private-scan.tif')
        self.assertEqual(
            packet._redact_asset_path(' ~jane_doe/Documents/secret.pdf'),
            'secret.pdf')
        # Whitespace-padded bare-directory and lookalike-separator shapes
        # must still be recognized once stripped, not just the plain case.
        self.assertEqual(
            packet._redact_asset_path(' /Users/jane_doe/'), '(unnamed path)')
        self.assertEqual(
            packet._redact_asset_path(' /Users⁄jane_doe⁄secret.pdf'),
            'secret.pdf')

    def test_redact_asset_path_preserves_whitespace_on_a_genuine_alias(self):
        """The fix for the leading-whitespace leak must not start silently
        rewriting an ORDINARY alias's spelling - only classification and
        basename extraction run against a stripped copy; a portable, non-
        foreign entry (whitespace and all) is returned completely
        unchanged, exactly as `_redact_asset_path`'s no-op contract already
        promises for a normal alias."""
        self.assertEqual(
            packet._redact_asset_path(' documents/census/scan.jpg'),
            ' documents/census/scan.jpg')
        self.assertEqual(
            packet._redact_asset_path('photos/1880/portrait.jpg  '),
            'photos/1880/portrait.jpg  ')

    def test_unreadable_source_is_left_out_with_its_files(self):
        """A source whose own record cannot be read takes its assets with it.

        `_source_copy_plan` already refuses to COPY such a record, so the
        pre-fix leak was not the .md: it was everything hanging off the
        source-level decision, which fell back to the index's 0/1 and read
        `not restricted`. The source was counted as included, so its scan was
        copied into files/ and its title was printed in the README - for a
        record that may have carried `restricted: by-request`.
        """
        self._seed_person()
        src_path = self._seed_source(
            's-1111111111', 'Private Title',
            asset_rel='documents/other/scan.jpg',
        )
        src_path.unlink()
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        self.assertFalse((result['packet_dir'] / 'files').exists())
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Private Title', readme)
        self.assertIn('Excluded sources', readme)
        self.assertIn('(could not be read)', readme)
        self.assertTrue(any('could not be read' in m for m in result['messages']))

    def test_unreadable_source_is_not_opened_by_include_restricted(self):
        """The no-override half, and the more serious one.

        The index column is a boolean, so an unreadable record that falls back
        to it cannot express `restricted: by-request` - the one type AGENTS.md
        contract item 6 says is honored everywhere with no override. Falling
        back silently turned a no-override restriction into a plain one that
        `--include-restricted` opens. An unreadable record therefore opens
        under no flag at all, because `by-request` is exactly what cannot be
        ruled out.
        """
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Private Title')
        src_path.unlink()
        self._commit_fresh()

        result = packet.run_packet(
            self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True,
            include_restricted=True, include_dna=True,
        )

        self.assertEqual(result['status'], 'ok')
        self.assertFalse((result['packet_dir'] / 'sources').exists())
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Private Title', readme)
        self.assertIn('(could not be read)', readme)

    def test_unreadable_source_claims_stay_off_the_timeline(self):
        """GUARD - this one passes pre-fix, and says so on purpose.

        The timeline is generated from the index, not from the record, so a
        source dropped at the gather step can still leak its facts there if the
        filter set is not updated with it. Pre-fix that was already held, by a
        different mechanism: `_source_copy_plan` marked the record `unsafe` and
        `run_packet` subtracted `unsafe_source_ids` from the timeline's source
        set. Moving the withhold up to classification must not lose that, so
        this pins the outcome rather than the mechanism - the proof of the fix
        lives in its two neighbours above.
        """
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Private Title')
        _insert_claim(
            self.conn, 'c-aaaaaaaaaa', 's-1111111111', 'death',
            'cause of death was suicide', persons=['p-aaaaaaaaaa'],
        )
        src_path.unlink()
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        timeline = (result['packet_dir'] / 'timeline.md').read_text(encoding='utf-8')
        self.assertNotIn('suicide', timeline)

    def test_source_with_unparseable_frontmatter_is_left_out(self):
        """Route 2 for a source: the frontmatter itself will not parse.

        Distinct from the gone-file case above because the file opens fine -
        `read_record` reports E010 and hands back an empty `meta` rather than
        raising, which is what made the marker read as absent. The `restricted:`
        key could be sitting in the very text that would not parse.
        """
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Private Title')
        src_path.write_text(
            '---\nid: s-1111111111\nrestricted: [unclosed\n---\n## Claims\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('Private Title', readme)
        self.assertIn('(could not be read)', readme)

    def test_source_with_unparseable_claims_keeps_its_source_level_verdict(self):
        """The narrowing, pinned: a broken CLAIMS block is not a broken marker.

        The first draft of this fix asked `read_record` for `parse_errors`,
        which also carries claims-block failures - so a source whose claims YAML
        would not parse was excluded at the source level and its scan was
        dropped with it. That is over-reach: the frontmatter opened fine and
        said what it says, and the claim-level guard already handles the claims
        (`_source_copy_plan` marks the record unsafe, so the record and its
        claims are withheld while the assets, which carry no claim YAML, still
        ship). The marker read and the claims read are separate questions with
        separately correct answers; this holds them apart.
        """
        self._seed_person()
        src_path = self._seed_source(
            's-1111111111', 'Ordinary Title', asset_rel='documents/other/scan.jpg',
        )
        src_path.write_text(
            '---\nid: s-1111111111\ntitle: Ordinary Title\n---\n'
            '## Claims\n```yaml\n- {broken: [\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)
        self.assertNotIn('(could not be read)', readme)
        # The record itself is still withheld by the claim-level guard...
        self.assertEqual(list((result['packet_dir'] / 'sources').glob('*')), [])
        self.assertTrue(any('left out of sources/' in m for m in result['messages']))
        # ...while the asset, which carries no claim YAML, still travels.
        self.assertTrue((result['packet_dir'] / 'files' / 'scan.jpg').exists())

    def test_purpose_block_stripped_from_an_ordinary_source_copy(self):
        # The common case: a source with no restricted claim never enters
        # `_source_copy_plan`'s 'redact' bucket and used to go straight to a
        # byte copy - but #75's purpose block still must not ship. This is
        # the regression the redact-only source test above cannot catch,
        # since a source with something to redact takes a different code
        # path than the ordinary one nearly every source actually uses.
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\nid: s-1111111111\ntitle: Ordinary Title\nsource_type: letter\n---\n'
            "> **This source's record - yours to write.** The citation and "
            "claims for one piece\n"
            "> of evidence. `fha process` scaffolded this file; everything "
            "below is yours to\n"
            '> correct and add to.\n\n'
            '## Claims\n```yaml\n```\n\n'
            '## Notes\nA note about the letter.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('yours to write', copied)
        self.assertIn('## Claims', copied)
        self.assertIn('## Notes', copied)
        self.assertIn('A note about the letter.', copied)

    def test_purpose_block_stripped_from_a_redacted_source_copy(self):
        # The other branch: a source WITH a restricted claim being withheld
        # goes through `_copy_redacted_source` instead - the purpose block
        # must not survive that path either.
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Restricted Source', restricted=0)
        src_path.write_text(
            '---\nid: s-1111111111\ntitle: Restricted Source\nsource_type: letter\n---\n'
            "> **This source's record - yours to write.** The citation and "
            "claims for one piece\n"
            "> of evidence. `fha process` scaffolded this file; everything "
            "below is yours to\n"
            '> correct and add to.\n\n'
            '## Claims\n```yaml\n'
            '- value: "Cause of death: suicide"\n'
            '  type: death\n'
            '  persons: [p-aaaaaaaaaa]\n'
            '  id: c-1111111111\n'
            '  status: accepted\n'
            '  restricted: true\n'
            '```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('yours to write', copied)
        self.assertNotIn('suicide', copied)   # the restricted claim itself is still cut

    def test_non_portable_files_entry_redacted_in_the_copied_source_record(self):
        """The P1 half of issue #170 finding 1 that #176's fix missed
        (post-merge Codex review, round-9 audit): `_redact_asset_path`
        protected the missing-asset SENTENCE in README.txt, but the source's
        own RECORD - copied verbatim into the packet's sources/ folder -
        still carried the raw `files:` entry in its frontmatter untouched.
        This is the "build the real thing and grep the real output" proof:
        an actual packet, built from a source record whose `files:` entry
        is a real absolute path off the archive owner's machine, must not
        leak that path anywhere in its OWN COPIED RECORD FILE - not just in
        README.txt (already covered by
        `test_absolute_files_entry_path_redacted_to_basename_in_readme`
        above).

        This source has no restricted claim, so it takes the ordinary
        `_copy_source_with_scaffolding_stripped` path, not
        `_copy_redacted_source` - the leak's more common branch, since most
        sources carry nothing to withhold.
        """
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: C:\\Users\\jane_doe\\Secret Folder\\private-scan.tif\n'
            '    is_primary: true\n'
            '    original_filename: private-scan.tif\n'
            '---\n'
            '## Claims\n```yaml\n```\n\n'
            '## Notes\nA note about the letter.\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('Secret Folder', copied)
        self.assertNotIn('C:\\Users', copied)
        # The record is still a real, useful record: everything else about
        # the entry - and the rest of the file - is untouched.
        self.assertIn('file: private-scan.tif', copied)
        self.assertIn('is_primary: true', copied)
        self.assertIn('original_filename: private-scan.tif', copied)
        self.assertIn('A note about the letter.', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_non_portable_files_entry_redacted_alongside_claim_redaction(self):
        """Same leak, the OTHER copy branch: a source WITH a restricted
        claim goes through `_copy_redacted_source` instead of
        `_copy_source_with_scaffolding_stripped` - the files: redaction
        must run there too, not just on the more common ordinary-source
        path above."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Restricted Source', restricted=0)
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Restricted Source\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: /Users/jane_doe/Documents/private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n'
            '- value: "Cause of death: suicide"\n'
            '  type: death\n'
            '  persons: [p-aaaaaaaaaa]\n'
            '  id: c-1111111111\n'
            '  status: accepted\n'
            '  restricted: true\n'
            '```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('suicide', copied)   # the restricted claim is still cut too
        self.assertIn('file: private-scan.tif', copied)
        self.assertIn('is_primary: true', copied)

    # ── Round-10 audit: four more bypasses of the files: redaction surface ─────
    #
    # Four more P1 findings landed on this exact surface in a single post-merge
    # review pass, after six already-patched rounds (#170 finding 1's own
    # docstrings, round-3 through round-9). Each test below is the same "build
    # a real packet and grep the real output" proof the earlier rounds used:
    # a source record carrying one specific disguised shape of a foreign
    # `files:` path, and an assertion that the raw path is absent from BOTH
    # README.txt and the copied source record - or, for the two shapes that
    # cannot be safely rewritten at all, that the record was left out of
    # sources/ entirely rather than shipped unredacted.

    def test_multiline_block_scalar_files_entry_is_left_out_not_half_redacted(self):
        """Finding 1: a hand-edited `file:` value written as a YAML literal
        block scalar (`file: |` with the real path on an INDENTED
        CONTINUATION line) parses correctly - `yaml.safe_load` joins the
        continuation into one string, and that combined value is classified
        as foreign exactly like any other absolute path - but the old
        `_rewrite_file_key_in_entry` only ever rewrote the `file: |` HEADER
        line, leaving the continuation line (and the real path it still
        holds) completely untouched in the exported record. The fix refuses
        to line-surgery a block scalar at all and fails the whole record
        closed instead, so nothing half-redacted - still carrying its raw
        path on a leftover continuation line - ever reaches sources/."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: |\n'
            '      /Users/jane_doe/Secret Folder/private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        self.assertTrue(any(
            'could not be safely rewritten' in m for m in result['messages']
        ))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_source_record_unreadable_at_copy_time_is_left_out_not_byte_copied(self):
        """Finding 2: `_source_copy_plan` reads each included source's record
        once, early, through `read_record`, to decide redact/unsafe/byte-copy
        - but the actual COPY step reads the same file a SECOND time, moments
        later, through `read_text_exact`. If the record becomes undecodable
        in that window (a race, or a genuinely corrupted/foreign-encoded
        file), the old fallback here byte-copied the ORIGINAL bytes
        unchanged - which means the files: redaction never even ran, so a
        foreign `files:` entry in a record this function could not decode
        still shipped raw. The fix fails closed: an unreadable record is
        left out of sources/ with a warning, never byte-copied around a
        redaction it could not perform.

        `read_text_exact` (not `read_record`'s own decode) is patched to
        fail for only this one file, simulating the record going bad in the
        window between the two reads without disturbing `_source_copy_plan`'s
        earlier, successful read of the same file.
        """
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: C:\\Users\\jane_doe\\Secret Folder\\private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        real_read_text_exact = packet.read_text_exact

        def _flaky_read(path):
            if Path(path).name == 's-1111111111.md':
                raise UnicodeDecodeError(
                    'utf-8', b'\xff', 0, 1, 'simulated post-plan corruption')
            return real_read_text_exact(path)

        with unittest.mock.patch('packet.read_text_exact', side_effect=_flaky_read):
            result = packet.run_packet(
                self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        # The copy-time warning: the privacy gate reads the marker through
        # `_lib.read_restriction_marker`, which this patch does not reach,
        # so only the copy step sees the simulated corruption.
        self.assertTrue(any('could not read' in m for m in result['messages']))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_source_record_unreadable_at_copy_time_alongside_claim_redaction(self):
        """Same race as above, the OTHER copy branch: a source WITH a
        restricted claim goes through `_copy_redacted_source` instead of
        `_copy_source_with_scaffolding_stripped` - that branch already
        failed closed on a read error before this round (it never had the
        byte-copy fallback bug), but this pins it stays that way alongside
        the sibling function's fix."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Restricted Source', restricted=0)
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Restricted Source\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: /Users/jane_doe/Documents/private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n'
            '- value: "Cause of death: suicide"\n'
            '  type: death\n'
            '  persons: [p-aaaaaaaaaa]\n'
            '  id: c-1111111111\n'
            '  status: accepted\n'
            '  restricted: true\n'
            '```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        real_read_text_exact = packet.read_text_exact

        def _flaky_read(path):
            if Path(path).name == 's-1111111111.md':
                raise UnicodeDecodeError(
                    'utf-8', b'\xff', 0, 1, 'simulated post-plan corruption')
            return real_read_text_exact(path)

        with unittest.mock.patch('packet.read_text_exact', side_effect=_flaky_read):
            result = packet.run_packet(
                self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        # The copy-time warning: the privacy gate reads the marker through
        # `_lib.read_restriction_marker`, which this patch does not reach,
        # so only the copy step sees the simulated corruption.
        self.assertTrue(any('could not read' in m for m in result['messages']))

    def test_files_entry_as_a_mapping_instead_of_a_list_is_left_out(self):
        """Finding 3: a hand-edited archive where `files:` holds a MAPPING
        (`files:` followed by an indented `file: /path` with no leading
        `- `, YAML-parsed shape as `{'file': '/path'}`) rather than the list
        every reader downstream expects. `yaml.safe_load` happily returns a
        dict here, and the old check treated 'present but not a list'
        identically to 'absent' - returning the frontmatter completely
        unchanged - so this shape shipped its raw path straight through, in
        both README.txt and the copied record. The fix distinguishes
        'genuinely absent' from 'present but malformed' and fails the
        record closed for the latter."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  file: /Users/jane_doe/Secret Folder/private-scan.tif\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        self.assertTrue(any(
            'could not be safely rewritten' in m for m in result['messages']
        ))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_file_uri_files_entry_redacted_to_basename(self):
        """Finding 4: a hand-edited `file:` value written as a `file://`
        URI (`file:///Users/alice/Secret/private.pdf` - the form a
        browser's address bar or a "Copy as URI" menu item produces) is not
        recognized as foreign by any of the leading-character checks: it
        starts with `f`, has no colon at the drive-letter position, and
        `Path(...).is_absolute()` does not consider a URI string absolute
        either. Recognizing the `file://` scheme closes this: the value
        redacts to a basename only, exactly like every other foreign shape,
        in both README.txt and the copied source record."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: file:///Users/jane_doe/Secret Folder/private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('Secret Folder', copied)
        self.assertNotIn('file://', copied)
        self.assertIn('file: private-scan.tif', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_redact_asset_path_recognizes_file_uri_scheme(self):
        """Unit-level pin of `_redact_asset_path`'s new `file://` check
        (finding 4) across the two realistic URI shapes: the triple-slash
        absolute form (empty authority) and the two-slash host-relative
        form. Neither the scheme name nor any host component ever survives
        into the returned basename."""
        self.assertEqual(
            packet._redact_asset_path('file:///Users/jane_doe/Secret/private.pdf'),
            'private.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path('FILE:///Users/jane_doe/Secret/private.pdf'),
            'private.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path('file://myserver/share/private.pdf'),
            'private.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path('file:///Users/jane_doe/'),
            '(unnamed path)',
        )

    def test_files_entry_with_two_file_key_lines_is_left_out_not_guessed(self):
        """Adversarial pass, round-10: an entry where a SECOND line also
        matches `file:`-shaped syntax (here, inside a `notes:` block scalar
        that happens to start a line with the literal text `file: ...`) is
        ambiguous - which one is the real `files:` key is not this line-
        surgery function's call to make. The old code silently rewrote
        whichever match `re.subn(..., count=1)` found FIRST and never
        checked for a second one; picking the wrong line, or picking the
        right line while leaving a second real path-shaped line untouched,
        are both a leak. The fix counts every match and fails closed unless
        there is exactly one."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: /Users/jane_doe/Secret Folder/private-scan.tif\n'
            '    is_primary: true\n'
            '    notes: |\n'
            '      file: this line also matches file: syntax\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_leading_zero_width_space_does_not_defeat_classification(self):
        """Adversarial pass, round-10, this function's own extra pass after
        the four Codex-found bypasses above: a ZERO-WIDTH SPACE (U+200B) -
        or a byte-order mark, or any other Unicode FORMAT character -
        sitting at the very start of the value is not whitespace by
        Python's own `str.isspace()`, so it survives `.strip()` untouched
        and defeats the leading-character classification checks exactly
        like the round-9 leading-SPACE bug, just invisibly. Not a
        contrived shape: a UTF-8-with-BOM save or a browser-address-bar
        copy-paste leaves exactly this."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        zwsp = chr(0x200b)   # ZERO WIDTH SPACE - invisible in a text editor
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            f'  - file: "{zwsp}/Users/jane_doe/Secret Folder/private-scan.tif"\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('Secret Folder', copied)
        self.assertIn('file: private-scan.tif', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_redact_asset_path_strips_invisible_format_chars_before_classifying(self):
        """Unit-level pin of `_strip_invisible_format_chars`: a zero-width
        space, a byte-order mark, and a left-to-right mark in front of an
        absolute path all redact to a basename, exactly like a visible
        leading space already does; the same characters embedded in an
        ORDINARY portable alias (not at a classification-relevant position)
        must not trigger any rewrite at all."""
        zwsp = chr(0x200b)      # ZERO WIDTH SPACE
        bom = chr(0xfeff)       # BYTE ORDER MARK / ZERO WIDTH NO-BREAK SPACE
        ltr_mark = chr(0x200e)  # LEFT-TO-RIGHT MARK
        self.assertEqual(
            packet._redact_asset_path(f'{zwsp}/Users/jane_doe/secret.pdf'),
            'secret.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path(f'{bom}/Users/jane_doe/secret.pdf'),
            'secret.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path(f'{ltr_mark}/Users/jane_doe/secret.pdf'),
            'secret.pdf',
        )
        ordinary = f'documents/receipts/1{zwsp}dividend.pdf'
        self.assertEqual(packet._redact_asset_path(ordinary), ordinary)

    # ── Round-11 audit: four more bypasses, post-merge Codex review of #197 ────
    #
    # Same surface, same posture (fail closed rather than half-redact or ship
    # unexamined), a fourth review pass after round-10's own four findings.
    # Each test below is again "build a real packet and grep the real output".

    def test_block_scalar_reversed_modifier_order_is_left_out_not_half_redacted(self):
        """Finding 1: a YAML block scalar header may write its indentation
        indicator and its chomping indicator in EITHER order - `|2-` and
        `|-2` are both legal spellings of the same "indent 2, strip"
        literal block scalar, and `yaml.safe_load` accepts both identically.
        The old `_BLOCK_SCALAR_VALUE_RE` only matched chomping-then-digit
        (`|-2`), so `|2-` did not read as a block scalar header at all - it
        fell through to the ordinary single-line rewrite path, which
        replaced the `file: |2-` HEADER with the redacted value and
        reported success (one substitution), while the real absolute path
        kept sitting untouched on the continuation line right below it.
        That is worse than the round-10 bug it sits beside: it is not a
        record merely left out, it is a record that ships CLAIMING to have
        been redacted while still carrying the leak. The fix recognizes
        both orders and refuses the rewrite for either, so the whole
        record fails closed instead - out of sources/ entirely, never
        half-redacted."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: |2-\n'
            '      /Users/jane_doe/Secret Folder/private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        self.assertTrue(any(
            'could not be safely rewritten' in m for m in result['messages']
        ))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_files_entry_bare_scalar_in_list_is_left_out_not_skipped(self):
        """Finding 2: a hand-edited `files:` list whose entries are bare
        scalars (`files: [/Users/alice/Secret/private.pdf]`) instead of
        `{file: ..., role: ...}` mappings. Every check in the old redaction
        loop only ever looked at `item.get('file')` AFTER already assuming
        `item` was a dict - a bare string entry has no `.get` to call, so
        the old code's `isinstance(item, dict) and ...` guard just quietly
        evaluated False and moved on to the next entry, never even
        recognizing there was a raw path sitting right there to check. The
        fix distinguishes 'nothing to redact in this entry' from 'this
        entry could not even be examined' and fails the record closed for
        the latter, the same posture already used for a malformed Claims
        entry."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files: [/Users/jane_doe/Secret Folder/private-scan.tif]\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        self.assertTrue(any(
            'could not be safely rewritten' in m for m in result['messages']
        ))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_files_entry_bare_scalar_block_list_is_left_out_not_skipped(self):
        """Same as above, the block-list shape (`files:` / `  - /path`, no
        `- file:` mapping at all) rather than the inline flow shape - the
        old redaction loop's block-form arm has the identical
        `isinstance(item, dict) and ...` guard, and the identical silent
        pass-through for a bare bullet."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - /Users/jane_doe/Secret Folder/private-scan.tif\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        sources_dir = result['packet_dir'] / 'sources'
        self.assertEqual(list(sources_dir.glob('*.md')) if sources_dir.exists() else [], [])
        self.assertTrue(any(
            'could not be safely rewritten' in m for m in result['messages']
        ))
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_redact_asset_path_file_uri_directory_reference_without_trailing_slash(self):
        """Finding 3: `file:///Users/alice` (empty-authority URI, no
        trailing slash) must redact the same way the bare path
        `/Users/alice` already does - to `'(unnamed path)'`, since it names
        a directory (a user's home) with nothing safe to show as a
        basename. The old `file_uri_match` regex consumed every leading
        slash greedily (`file://+`), which strips the scheme's own two
        slashes AND the absolute path's leading slash together for the
        empty-authority form - turning `/Users/alice` into the path part
        `Users/alice`, two components instead of three, which
        `_is_bare_directory_reference`'s directory-root check does not
        recognize as rooted at all. It fell through to a plain basename
        extraction and returned the bare username `alice`. The
        WITH-trailing-slash sibling of this shape already passed before
        this fix (the trailing-slash check does not need the leading slash
        to work), which is exactly why this narrower no-trailing-slash
        case slipped through review until now."""
        self.assertEqual(
            packet._redact_asset_path('file:///Users/jane_doe'),
            '(unnamed path)',
        )
        self.assertEqual(
            packet._redact_asset_path('file:///home/jane_doe'),
            '(unnamed path)',
        )
        # The two-slash host-relative form, and an ordinary file living
        # under a URI-spelled home directory, must be unaffected by the
        # narrower slash-consumption - still redact to a normal basename.
        self.assertEqual(
            packet._redact_asset_path('file://myserver/share/private.pdf'),
            'private.pdf',
        )
        self.assertEqual(
            packet._redact_asset_path('file:///Users/jane_doe/secret.pdf'),
            'secret.pdf',
        )

    def test_file_uri_directory_reference_redacted_end_to_end(self):
        """The "build a real packet and grep the real output" proof for
        finding 3: a `files:` entry spelled as a directory-only `file://`
        URI must not leak the owner's username into either the copied
        source record or README.txt."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            'files:\n'
            '  - file: file:///Users/jane_doe\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertIn('file: (unnamed path)', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)

    def test_quoted_files_key_frontmatter_still_redacted(self):
        """Finding 4: a hand edit that spells the frontmatter key
        `"files":` (quoted) instead of the bare `files:` every scaffolded
        record actually writes. `yaml.safe_load` resolves both spellings
        to the identical key `'files'`, so the record parses exactly the
        same either way - but the old textual key search that locates the
        `files:` LINE (to know which span of `fm_text` to hand to the YAML
        reader) only ever matched the bare spelling. A quoted key therefore
        looked exactly like 'no files: key present at all', which is the
        legitimate absent-key no-op case, so the whole entry - including
        its real local path - passed through completely unexamined and
        unredacted, in both README.txt and the copied record."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            '"files":\n'
            '  - file: C:\\Users\\jane_doe\\Secret Folder\\private-scan.tif\n'
            '    is_primary: true\n'
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('Secret Folder', copied)
        self.assertIn('file: private-scan.tif', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_quoted_files_key_inline_flow_still_redacted(self):
        """Same as above, the inline-flow key-line shape
        (`"files": [{file: ..., role: ...}]`) - the quoted-key search feeds
        both the block-form and inline-form arms of
        `_redact_frontmatter_files_field`, so both must recognize it."""
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        src_path.write_text(
            '---\n'
            'id: s-1111111111\n'
            'title: Ordinary Title\n'
            'source_type: letter\n'
            "'files': [{file: /Users/jane_doe/Secret Folder/private-scan.tif, is_primary: true}]\n"
            '---\n'
            '## Claims\n```yaml\n```\n',
            encoding='utf-8',
        )
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', copied)
        self.assertNotIn('Secret Folder', copied)
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertNotIn('jane_doe', readme)
        self.assertNotIn('Secret Folder', readme)

    def test_pre_75_source_with_no_purpose_block_ships_unchanged(self):
        # No backfill/migration tooling: an older-shaped source record that
        # never had a purpose block ships exactly as it always did.
        self._seed_person()
        src_path = self._seed_source('s-1111111111', 'Ordinary Title')
        original = (
            '---\nid: s-1111111111\ntitle: Ordinary Title\n---\n## Claims\n'
        )
        src_path.write_text(original, encoding='utf-8')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)
        self.assertEqual(result['status'], 'ok')
        copied = next((result['packet_dir'] / 'sources').glob('*.md')).read_text(encoding='utf-8')
        self.assertEqual(copied, original)

    def test_readable_source_with_no_marker_is_still_included(self):
        """The guard against over-reach: an ordinary source still ships.

        The three tests above all withhold; this one proves the withhold is
        keyed on the read failing, not on the marker being absent. Without it a
        fix that excluded every source would pass the whole group.
        """
        self._seed_person()
        self._seed_source('s-1111111111', 'Ordinary Title',
                          asset_rel='documents/other/scan.jpg')
        self._commit_fresh()

        result = packet.run_packet(self.archive_root, 'p-aaaaaaaaaa', self.out_dir, no_photos=True)

        self.assertEqual(result['status'], 'ok')
        readme = (result['packet_dir'] / 'README.txt').read_text(encoding='utf-8')
        self.assertIn('Included sources', readme)
        self.assertIn('Ordinary Title', readme)
        self.assertTrue((result['packet_dir'] / 'files' / 'scan.jpg').exists())


def _scandir_denying(match: str):
    """An os.scandir stand-in that refuses the first listing of a path ending
    in `match`.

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
    refused = []

    def scandir(path='.'):
        # `match` is written with forward slashes; a Windows path arrives
        # with backslashes, so compare in one form. Only the first listing is
        # refused: that is the packet's walk. On Windows `shutil.rmtree` lists
        # folders by path too (on Linux it uses file descriptors, which never
        # match), and refusing its cleanup would fault the test, not the tool.
        if not refused and str(path).replace('\\', '/').endswith(match):
            refused.append(path)
            err = PermissionError(13, 'Permission denied')
            err.filename = str(path)
            raise err
        return real_scandir(path)

    return scandir


class ByRequestRelativeInACopiedSourceTests(unittest.TestCase):
    """A relative who asked to be left out (`restricted: by-request`) vanishes
    from a packet made for someone else, even when a source record the packet
    copies links him in its notes or lists him in its census household
    (SPEC §21). The fixture is the example archive with an invented boarder,
    Wilbur Quentin Pellow, added to the 1880 census of Thomas's household."""

    WILBUR = 'p-w7bvrq3n2x'
    THOMAS = 'p-de957bcda1'
    CENSUS = 'sources/census/1880-census-fairview-hartley-household_s-4f5f215e60.md'

    def setUp(self) -> None:
        import shutil
        import index as index_mod
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'archive'
        shutil.copytree(ROOT / 'example-archive', self.root,
                        ignore=shutil.ignore_patterns('generated', '.cache'))
        (self.root / 'people' / 'connections' / f'pellow__wilbur_quentin_{self.WILBUR}.md').write_bytes(
            (f'---\nid: {self.WILBUR}\nname: Wilbur Quentin Pellow\nliving: false\n'
             'tier: curated\nrestricted: by-request\n---\n\n# Wilbur Quentin Pellow\n').encode('utf-8'))
        self.census = self.root / self.CENSUS
        self.index = index_mod

    def _write_census(self, old: str, new: str) -> None:
        text = self.census.read_bytes().decode('utf-8')
        self.assertIn(old, text)
        self.census.write_bytes(text.replace(old, new, 1).encode('utf-8'))

    def _packet_text(self, **flags) -> tuple[str, str, str]:
        out = Path(tempfile.mkdtemp(dir=self._tmp.name))
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.index.build_index(self.root, {})
            res = packet.run_packet(self.root, self.THOMAS, out, no_photos=True, **flags)
        self.assertEqual(res['status'], 'ok', res['messages'])
        folder = Path(res['packet_dir'])
        everything = []
        for path in sorted(folder.rglob('*')):
            everything.append(path.name)
            if path.is_file() and path.suffix in ('.md', '.txt', '.json', '.html'):
                everything.append(path.read_text(encoding='utf-8', errors='replace'))
        copy = next(folder.rglob(Path(self.CENSUS).name)).read_text(encoding='utf-8')
        readme = (folder / 'README.txt').read_text(encoding='utf-8')
        return '\n'.join(everything), copy, readme

    def assert_no_wilbur(self, text: str) -> None:
        low = text.lower()
        for form in ('pellow', 'wilbur', 'quentin', self.WILBUR, self.WILBUR.upper()[2:].lower()):
            self.assertNotIn(form.lower(), low)

    def test_a_link_in_the_notes_reads_restricted_person(self) -> None:
        self._write_census(
            '## Notes\n',
            f'## Notes\nA boarder, [[{self.WILBUR}|Wilbur Quentin Pellow]], lodged with them.\n')
        everything, copy, readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('A boarder, [Restricted Person], lodged with them.', copy)
        self.assertIn('1 link in', readme)
        self.assertIn('[Restricted Person]', readme)
        # Everyone else in the record is untouched.
        self.assertIn('[[p-c4b26bb4bc|Ethel Hartley]]', copy)

    def test_a_link_in_the_title_reads_restricted_person(self) -> None:
        # A packet lists its records by title, in the README, the events page
        # and the copied record itself.
        text = self.census.read_bytes().decode('utf-8')
        title = next(ln for ln in text.splitlines() if ln.startswith('title:'))
        link = f'[[{self.WILBUR}|Wilbur Quentin Pellow]]'
        self._write_census(title, f'title: "1880 census with {link}"\n'
                                  f'display_note: >-\n  Shown to us\n  by {link}.')
        everything, copy, readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('1880 census with [Restricted Person]', readme)
        self.assertIn('title: "1880 census with [Restricted Person]"', copy)
        self.assertIn('  by [Restricted Person].', copy)

    def test_a_link_in_the_title_to_someone_whose_file_cannot_be_read(self) -> None:
        person = next(self.root.rglob(f'*{self.WILBUR}.md'))
        person.write_bytes(b'---\nid: ' + self.WILBUR.encode() + b'\nname: Wilb\xfcr Pellow\nliving: false\n---\n')
        title = next(ln for ln in self.census.read_text(encoding='utf-8').splitlines() if ln.startswith('title:'))
        self._write_census(title, f'title: "1880 census with [[{self.WILBUR}|Wilbur]]"')
        everything, _copy, readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('1880 census with [Restricted Person]', readme)

    def test_a_plain_restriction_opens_with_the_flag_and_by_request_never(self) -> None:
        self._write_census(
            '## Notes\n',
            f'## Notes\nA boarder, [[{self.WILBUR}|Wilbur Quentin Pellow]], lodged with them.\n')
        _all, copy, _readme = self._packet_text(include_restricted=True)
        self.assertNotIn('pellow', copy.lower())     # by-request: no flag opens it
        person = next(self.root.rglob(f'*{self.WILBUR}.md'))
        person.write_bytes(person.read_bytes().replace(b'restricted: by-request',
                                                       b'restricted: true'))
        _all, copy, _readme = self._packet_text()
        self.assertIn('A boarder, [Restricted Person], lodged', copy)
        _all, copy, _readme = self._packet_text(include_restricted=True)
        self.assertIn(f'[[{self.WILBUR}|Wilbur Quentin Pellow]]', copy)

    def test_a_household_row_of_his_is_left_out_without_a_trace(self) -> None:
        row = (f'  - person: "[[{self.WILBUR}|Wilbur Quentin Pellow]]"\n'
               '    answers: ["Pellow, Wilbur", Boarder, M, 22, Clerk, Ohio, Ohio, Ohio]\n')
        self._write_census('```\n\n## Notes\n', row + '```\n\n## Notes\n')
        everything, copy, readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertNotIn('Boarder', copy)
        self.assertNotIn('Restricted Person', copy)
        self.assertNotIn('Restricted Person', readme)
        # The other four rows are all still there, in order.
        self.assertIn(
            '    answers: ["---, Frances", Daughter, F, 4, "", Kansas, New York, New York]\n```',
            copy)
        self.assertEqual(copy.count('  - person: '), 4)

    def test_a_household_whose_rows_cannot_be_told_apart_is_withheld(self) -> None:
        # Rows written as one flow list: no row can be cut alone, and his
        # answers are as telling as his name, so the household stays home.
        text = self.census.read_bytes().decode('utf-8')
        start = text.index('rows:\n')
        end = text.index('```', start)
        self.census.write_bytes((
            text[:start]
            + f'rows: [{{person: "[[{self.WILBUR}|Wilbur Quentin Pellow]]", '
              'answers: ["Pellow, Wilbur", Boarder, M, 22, Clerk, Ohio, Ohio, Ohio]}]\n'
            + text[end:]).encode('utf-8'))
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertNotIn('Boarder', everything)
        self.assertIn('## Household\n```yaml\n```', copy)

    def test_a_link_in_the_research_file_reads_restricted_person(self) -> None:
        research = next(self.root.rglob(f'hartley__thomas_edward_research_{self.THOMAS}.md'))
        research.write_bytes(research.read_bytes() + (
            f'\nAsk [[{self.WILBUR}|Wilbur Quentin Pellow]] about the boarding house.\n'
        ).encode('utf-8'))
        everything, _copy, _readme = self._packet_text(include_research=True)
        self.assert_no_wilbur(everything)
        self.assertIn('Ask [Restricted Person] about the boarding house.', everything)

    def _add_claim(self, claim: str) -> None:
        self._write_census('## Claims\n```yaml\n', '## Claims\n```yaml\n' + claim + '\n')

    def test_a_link_in_his_landlords_own_profile_reads_restricted_person(self) -> None:
        profile = next(self.root.rglob(f'hartley__thomas_edward_{self.THOMAS}.md'))
        text = profile.read_bytes().decode('utf-8')
        self.assertIn('## Biography\n', text)
        profile.write_bytes(text.replace(
            '## Biography\n',
            f'## Biography\nHe lodged [[{self.WILBUR}|Wilbur Quentin Pellow]] for a year.\n',
            1).replace(
            'relationships:\n',
            f'relationships:\n  - to: "[[{self.WILBUR}|Wilbur Quentin Pellow]]"\n    type: friend\n',
            1).encode('utf-8'))
        everything, _copy, readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('He lodged [Restricted Person] for a year.', everything)
        self.assertIn('  - to: "[[p-075114a0f8|Caleb Comstock Hartley]]"', everything)
        self.assertIn(f'1 link in hartley__thomas_edward_{self.THOMAS}.md', readme)

    def test_the_source_people_list_drops_him_without_a_trace(self) -> None:
        self._write_census('people:\n',
                           f'people:\n  - "[[{self.WILBUR}|Wilbur Quentin Pellow]]"\n')
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('people:\n  - "[[p-de957bcda1|Thomas Edward Hartley]]"\n', copy)
        self.assertNotIn('Restricted Person', copy)

    def test_his_named_as_entry_is_left_out_without_a_trace(self) -> None:
        # SPEC §14 `named_as:` holds how the census prints his name. The
        # entry goes with him; Thomas's own entry stays as written.
        self._write_census('people:\n', (
            'named_as:\n'
            f'  - person: {self.WILBUR}\n'
            '    as_written: "Pellow, Wilbur Q., boarder"\n'
            '    identified_by: [full-name, household]\n'
            f'  - person: "[[{self.THOMAS}|Thomas Edward Hartley]]"\n'
            '    as_written: "Hartley, T. E."\n'
            '    identified_by: [initials, household]\n'
            'people:\n'))
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('as_written: Hartley, T. E.', copy)
        self.assertNotIn('Restricted Person', copy[:copy.index('\n---\n', 4)])

    def test_a_named_as_list_of_only_him_leaves_no_entry(self) -> None:
        self._write_census('people:\n', (
            f'named_as: [{{person: "[[{self.WILBUR}|Wilbur Quentin Pellow]]", '
            'as_written: "W. Q. Pellow"}]\npeople:\n'))
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertNotIn('as_written', copy)

    def test_a_claim_naming_him_stays_without_him(self) -> None:
        # Living as well: not even the README's living-relatives caution names him.
        person = next(self.root.rglob(f'*{self.WILBUR}.md'))
        person.write_bytes(person.read_bytes().replace(b'living: false', b'living: true'))
        self._add_claim(
            '- value: Wilbur Pellow boarded with Thomas Hartley\n'
            '  id: c-w7bvrq3n2y\n  type: residence\n'
            f'  persons: ["[[{self.THOMAS}|Thomas Edward Hartley]]", {self.WILBUR}]\n'
            f'  roles:\n    head: {self.THOMAS}\n    household_member: [{self.WILBUR}]\n'
            '  date: 1880-06\n  status: accepted\n  reviewed: 2026-06-12\n'
            '  confidence: medium\n  notes: Pellow is listed as a boarder.\n')
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('id: c-w7bvrq3n2y', copy)
        entry = copy[copy.index('id: c-w7bvrq3n2y') - 300:copy.index('id: c-w7bvrq3n2y') + 400]
        self.assertIn(f'[[{self.THOMAS}|Thomas Edward Hartley]]', entry)
        self.assertNotIn('household_member', entry)
        timeline = next(Path(self._tmp.name).rglob('timeline.md')).read_text(encoding='utf-8')
        self.assertIn(f'residence: [[{self.THOMAS}|Thomas Edward Hartley]]', timeline)

    def test_a_kept_claim_keeps_only_its_structured_fields(self) -> None:
        # The free-text fields name him as surely as the wording: an anchor
        # quoting the census line, a written place, an organisation, a free
        # subtype. Only his surname is typed in some of them.
        self._add_claim(
            '- value: Boarder in the Hartley house\n'
            '  id: c-w7bvrq3n2y\n  type: residence\n'
            f'  persons: ["[[{self.THOMAS}|Thomas Edward Hartley]]", {self.WILBUR}]\n'
            f'  roles:\n    head: {self.THOMAS}\n    household_member: [{self.WILBUR}]\n'
            '  date: 1880-06\n  place: l-7c1a9f4e22\n'
            '  place_text: "the Pellow room, Fairview City"\n'
            '  anchor: "line 14, Pellow, Wilbur, boarder"\n'
            '  value_org: Pellow and Sons\n  subtype: pellow lodging\n'
            '  status: accepted\n  reviewed: 2026-06-12\n  confidence: medium\n'
            '  information: primary\n  evidence: direct\n')
        everything, copy, _readme = self._packet_text()
        self.assertNotIn('pellow', everything.lower())
        self.assert_no_wilbur(everything)
        start = copy.index('id: c-w7bvrq3n2y')
        entry = copy[start - 80:copy.index('\n- ', start)]
        for kept in ('type: residence', 'date: 1880-06', 'place: l-7c1a9f4e22',
                     'information: primary', 'evidence: direct'):
            self.assertIn(kept, entry)
        for gone in ('anchor:', 'place_text:', 'value_org:', 'subtype:'):
            self.assertNotIn(gone, entry)
        timeline = next(Path(self._tmp.name).rglob('timeline.md')).read_text(encoding='utf-8')
        line = next(l for l in timeline.splitlines() if 'residence: [[' in l)
        self.assertNotIn('@', line)

    def _flow_people(self, extra: str) -> None:
        """Write the census `people:` list as one flow list over several
        lines (valid YAML that the entry-by-entry cut cannot follow)."""
        text = self.census.read_bytes().decode('utf-8')
        start = text.index('people:\n')
        end = text.index('places:\n', start)
        self.census.write_bytes((
            text[:start]
            + 'people: ["[[p-de957bcda1|Thomas Edward Hartley]]",\n'
              '  "[[p-cd795c61e0|Margaret A. Cole]]",' + extra + '\n'
              '  "[[p-c4b26bb4bc|Ethel Hartley]]"]\n'
            + text[end:]).encode('utf-8'))

    def test_a_flow_people_list_naming_nobody_left_out_ships_as_written(self) -> None:
        self._flow_people('')
        everything, copy, readme = self._packet_text()
        self.assertIn('people: ["[[p-de957bcda1|Thomas Edward Hartley]]",\n'
                      '  "[[p-cd795c61e0|Margaret A. Cole]]",\n', copy)
        self.assertNotIn('could not be', readme)

    def test_a_flow_people_list_naming_him_is_rewritten_without_him(self) -> None:
        self._flow_people(f'\n  "[[{self.WILBUR}|Wilbur Quentin Pellow]]",')
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertIn('[[p-c4b26bb4bc|Ethel Hartley]]', copy[:copy.index('\n---\n', 4)])
        self.assertIn('places:', copy)

    def test_a_claim_naming_his_merged_away_id_is_read_through_the_merge(self) -> None:
        # Wilbur stood godfather to Ethel. The claim lists him by an old id
        # merged into his record and gives the godparent role to the
        # survivor id; read as the index reads it, he is the godparent, so
        # the baptism is Ethel's and stays, without him.
        old = 'p-w7bvrq3n2w'
        (self.root / 'people' / 'stubs' / f'MERGED-INTO-{self.WILBUR}__pellow__w_{old}.md'
         ).write_bytes((f'---\nid: {old}\nname: W. Q. Pellow\nstatus: merged\n'
                        f'merged_into: {self.WILBUR}\nliving: false\ntier: stub\n---\n'
                        ).encode('utf-8'))
        self._add_claim(
            '- value: Ethel baptized, W. Q. Pellow godfather\n'
            '  id: c-w7bvrq3n2v\n  type: baptism\n'
            f'  persons: ["[[p-c4b26bb4bc|Ethel Hartley]]", {old}, {self.THOMAS}]\n'
            f'  roles:\n    child: p-c4b26bb4bc\n    godparent: [{self.WILBUR}]\n'
            f'    parent: [{self.THOMAS}]\n'
            '  date: 1873-05\n  status: accepted\n  reviewed: 2026-06-12\n'
            '  confidence: medium\n')
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertNotIn(old, everything)
        self.assertIn('id: c-w7bvrq3n2v', copy)

    def test_his_own_birth_is_left_out_whole(self) -> None:
        self._add_claim(
            '- value: Wilbur, son of Thomas Hartley, born 4 March 1858\n'
            '  id: c-w7bvrq3n2z\n  type: birth\n'
            f'  persons: [{self.WILBUR}, {self.THOMAS}]\n'
            f'  roles:\n    child: {self.WILBUR}\n    parent: {self.THOMAS}\n'
            '  date: 1858-03-04\n  status: accepted\n  reviewed: 2026-06-12\n'
            '  confidence: medium\n')
        everything, copy, _readme = self._packet_text()
        self.assert_no_wilbur(everything)
        self.assertNotIn('c-w7bvrq3n2z', everything)
        self.assertNotIn('1858-03-04', everything)
        self.assertIn('id: c-a63ebf9152', copy)     # the family's own claims stay


if __name__ == '__main__':
    unittest.main()
